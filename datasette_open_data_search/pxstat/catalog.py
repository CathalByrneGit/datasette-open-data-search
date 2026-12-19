"""Cache PxStat catalogs in Datasette's internal database and search them.

Each PxStat portal publishes its whole catalog as one JSON-stat collection
(about 13,000 tables and 25 MB for the CSO). Browsers should not download that
on every visit, so the server fetches each portal's catalog once, keeps a
compact copy with a full-text index in the internal database, and refreshes it
in the background when it gets old.
"""

import asyncio
import csv
import json
import math
import re
import time
from dataclasses import dataclass, field, replace

from . import net
from .portals import PortalError, discover

CODE_RE = re.compile(r"^[A-Za-z0-9]{1,40}$")
FREQUENCIES = {
    "A1": "Annual",
    "H1": "Half-yearly",
    "Q1": "Quarterly",
    "M1": "Monthly",
    "W1": "Weekly",
    "D1": "Daily",
}
ORDERS = ("relevance", "updated", "oldest", "code", "title", "periods")
MAX_LIMIT = 50
DETAILS_TTL = 3600
DETAILS_CACHE_SIZE = 512
MAX_CUSTOM_PORTALS = 10

SCHEMA = """
create table if not exists ods_pxstat_tables (
    portal text not null,
    code text not null,
    title text not null,
    updated text,
    frequency text,
    time_label text,
    first_period text,
    last_period text,
    period_count integer,
    dimensions text not null default '[]',
    exceptional integer not null default 0,
    theme text,
    subject text,
    product text,
    primary key (portal, code)
);
create virtual table if not exists ods_pxstat_fts using fts5(
    code, title, dimensions, subject, product,
    content='ods_pxstat_tables',
    tokenize='porter unicode61 remove_diacritics 2'
);
-- Topics come from PxStat's slower navigation API. Keep them across catalog
-- refreshes so that a new catalog is searchable by subject straight away.
create table if not exists ods_pxstat_topics (
    portal text not null,
    code text not null,
    theme text,
    subject text,
    product text,
    primary key (portal, code)
);
create table if not exists ods_pxstat_portals (
    portal text primary key,
    api text,
    language text,
    fetched_at real,
    table_count integer,
    topics_fetched_at real,
    copyright text,
    copyright_url text
);
"""
APPLY_TOPICS = """
update ods_pxstat_tables set theme = t.theme, subject = t.subject, product = t.product
from ods_pxstat_topics t
where t.portal = ods_pxstat_tables.portal and t.code = ods_pxstat_tables.code
and ods_pxstat_tables.portal = ?
"""
REBUILD = "insert into ods_pxstat_fts(ods_pxstat_fts) values ('rebuild')"


class CatalogError(Exception):
    """A catalog or a table's metadata could not be fetched from PxStat."""


def valid_code(code):
    return isinstance(code, str) and bool(CODE_RE.match(code))


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_") or "column"


def table_name(code, title, max_length=60):
    """Suggest a short, SQL-friendly table name such as hpm09_residential_property."""
    name = code.lower()
    for word in slug(title).split("_"):
        if not word or word == "column" or len(name) + 1 + len(word) > max_length:
            break
        name += "_" + word
    return name


def parse_collection(data):
    """Turn a ReadCollection JSON-stat response into catalog rows and copyright."""
    try:
        items = data["result"]["link"]["item"]
    except (KeyError, TypeError):
        raise CatalogError("Unexpected catalog response from PxStat.") from None
    rows = {}
    copyrights = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        extension = item.get("extension") or {}
        code = extension.get("matrix")
        if not valid_code(code):
            continue
        copyright = extension.get("copyright") or {}
        if copyright.get("name"):
            key = (copyright.get("name"), copyright.get("href"))
            copyrights[key] = copyrights.get(key, 0) + 1
        dimensions = item.get("dimension") or {}
        role = item.get("role") or {}
        time_ids = role.get("time") or []
        metric_ids = set(role.get("metric") or [])
        frequency = time_label = first = last = None
        period_count = None
        if time_ids and time_ids[0] in dimensions:
            time_id = time_ids[0]
            match = re.match(r"^TLIST\((\w+)\)$", time_id)
            frequency = match[1] if match else None
            time_dimension = dimensions[time_id] or {}
            time_label = time_dimension.get("label")
            category = time_dimension.get("category") or {}
            index = category.get("index") or []
            labels = category.get("label") or {}
            if isinstance(index, dict):
                index = sorted(index, key=index.get)
            if index:
                ordered = sorted(index)
                first = labels.get(ordered[0], ordered[0])
                last = labels.get(ordered[-1], ordered[-1])
                period_count = len(index)
        labels = [
            (dimension or {}).get("label") or key
            for key, dimension in dimensions.items()
            if key not in metric_ids and key not in time_ids
        ]
        rows[code] = [
            code,
            str(item.get("label") or code),
            normalize_time(item.get("updated")),
            frequency,
            time_label,
            first,
            last,
            period_count,
            json.dumps(labels, ensure_ascii=False),
            1 if extension.get("exceptional") else 0,
        ]
    if not rows:
        raise CatalogError("The PxStat catalog was empty.")
    copyright = max(copyrights, key=copyrights.get) if copyrights else (None, None)
    return list(rows.values()), copyright


def normalize_time(value):
    """Zero-pad PxStat times such as 2026-09-15T9:30:00Z so they parse and sort."""
    if not isinstance(value, str):
        return None
    return re.sub(r"T(\d)(?=:)", r"T0\1", value)


def fts_query(q, any_term=False):
    terms = re.findall(r"\w+", q or "")
    if not terms:
        return None
    joiner = " OR " if any_term else " "
    return joiner.join('"{}"*'.format(term) for term in terms[:20])


def clean_note(text):
    """Convert PxStat's BBCode-style notes into plain text."""
    text = re.sub(r"\[url=([^\]]+)\](.*?)\[/url\]", r"\2 (\1)", text or "", flags=re.S)
    text = re.sub(r"\[/?[a-zA-Z]+(?:=[^\]]*)?\]", "", text)
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def csv_columns(dimensions):
    """Predict the columns of a CSO CSV export from its metadata.

    The CSO writes a code column named after each dimension's ID, then a
    label column named after its label, with " Label" added for the metric
    dimension, then UNIT and VALUE. Other PxStat portals name label columns
    differently, so this is only used for portals marked with column_names.
    """
    columns = []
    for dimension in dimensions:
        label = dimension["label"]
        columns += [dimension["id"], label + " Label" if dimension["role"] == "metric" else label]
    return columns + ["UNIT", "VALUE"]


def suggested_names(dimensions):
    """Map CSO CSV columns such as TLIST(M1) and C02803V03373 to snake_case names."""
    names = {}
    used = set()

    def add(column, name):
        if column in names:
            return
        base, n = name, 2
        while name in used:
            name, n = f"{base}_{n}", n + 1
        used.add(name)
        names[column] = name

    columns = csv_columns(dimensions)
    for dimension, (code_column, label_column) in zip(
        dimensions, zip(columns[0::2], columns[1::2])
    ):
        base = "statistic" if dimension["role"] == "metric" else slug(dimension["label"])
        add(label_column, base)
        add(code_column, base + "_code")
    add("UNIT", "unit")
    add("VALUE", "value")
    return names


def parse_metadata(portal, code, data):
    """Summarise a ReadMetadata JSON-stat response."""
    if not isinstance(data, dict) or not isinstance(data.get("dimension"), dict):
        raise CatalogError(f"Unexpected metadata for {code} from PxStat.")
    extension = data.get("extension") or {}
    role = data.get("role") or {}
    ids = data.get("id") or list(data["dimension"])
    sizes = data.get("size") or []
    dimensions = []
    statistics = []
    for position, key in enumerate(ids):
        dimension = data["dimension"].get(key) or {}
        category = dimension.get("category") or {}
        index = category.get("index") or []
        if isinstance(index, dict):
            index = sorted(index, key=index.get)
        labels = category.get("label") or {}
        size = sizes[position] if position < len(sizes) else len(index)
        kind = (
            "time"
            if key in (role.get("time") or [])
            else "metric"
            if key in (role.get("metric") or [])
            else "classification"
        )
        values = [labels.get(value, value) for value in index]
        entry = {"id": key, "label": dimension.get("label") or key, "role": kind, "size": size}
        if kind == "time" and values:
            entry["first"] = values[0]
            entry["last"] = values[-1]
        else:
            entry["values"] = values[:12]
            if len(values) > 12:
                entry["more_values"] = len(values) - 12
        dimensions.append(entry)
        if kind == "metric":
            units = category.get("unit") or {}
            for value in index:
                statistics.append(
                    {
                        "code": value,
                        "label": labels.get(value, value),
                        "unit": (units.get(value) or {}).get("label"),
                    }
                )
    expected_rows = (
        math.prod(sizes) if sizes and all(isinstance(s, int) for s in sizes) else None
    )
    notes = [clean_note(note) for note in data.get("note") or [] if isinstance(note, str)]
    subject = extension.get("subject") or {}
    product = extension.get("product") or {}
    return {
        "portal": portal.host,
        "code": code,
        "title": data.get("label") or code,
        "updated": normalize_time(data.get("updated")),
        "subject": subject.get("value"),
        "product": product.get("value"),
        "official": extension.get("official"),
        "experimental": extension.get("experimental"),
        "archived": extension.get("archive"),
        "reasons": extension.get("reasons") or [],
        "expected_rows": expected_rows,
        "statistics": statistics[:40],
        "dimensions": dimensions,
        "notes": [note for note in notes if note],
        "page_url": portal.page_url(code),
        "csv_url": portal.csv_url(code),
        "license": portal.license,
        "license_url": portal.license_url,
    } | (
        {"csv_columns": csv_columns(dimensions), "suggested_names": suggested_names(dimensions)}
        if portal.column_names
        else {}
    )


def format_row(row, portal):
    code = row["code"]
    frequency = row["frequency"]
    return {
        "portal": portal.host,
        "portal_name": portal.name,
        "code": code,
        "title": row["title"],
        "updated": row["updated"],
        "frequency": FREQUENCIES.get(frequency, frequency),
        "frequency_code": frequency,
        "time_label": row["time_label"],
        "first_period": row["first_period"],
        "last_period": row["last_period"],
        "period_count": row["period_count"],
        "dimensions": json.loads(row["dimensions"] or "[]"),
        "exceptional": bool(row["exceptional"]),
        "theme": row["theme"],
        "subject": row["subject"],
        "product": row["product"],
        "page_url": portal.page_url(code),
        "csv_url": portal.csv_url(code),
        "table_name": table_name(code, row["title"]),
    }


def parse_search_item(item, portal):
    """Turn a PxStat search API result into the shape of a catalog row."""
    code = item["MtrCode"]
    periods = [p for p in item.get("period") or [] if isinstance(p, str)]
    frequency = item.get("FrqCode")
    title = str(item.get("MtrTitle") or code)
    return {
        "portal": portal.host,
        "portal_name": portal.name,
        "code": code,
        "title": title,
        "updated": normalize_time(item.get("RlsLiveDatetimeFrom")),
        "frequency": FREQUENCIES.get(frequency, item.get("FrqValue")),
        "frequency_code": frequency,
        "time_label": item.get("FrqValue"),
        "first_period": periods[0] if periods else None,
        "last_period": periods[-1] if periods else None,
        "period_count": len(periods) or None,
        "dimensions": [
            c["ClsValue"] for c in item.get("classification") or []
            if isinstance(c, dict) and isinstance(c.get("ClsValue"), str)
        ],
        "exceptional": bool(item.get("RlsExceptionalFlag")),
        "theme": item.get("ThmValue"),
        "subject": item.get("SbjValue"),
        "product": item.get("PrcValue"),
        "page_url": portal.page_url(code),
        "csv_url": portal.csv_url(code),
        "table_name": table_name(code, title),
    }


def import_params(table, portal, *, existing=False, expected_rows=None, copyright=None):
    """Build the #import-from-url parameters for a catalog or metadata entry."""
    params = {
        "url": portal.csv_url(table["code"]),
        "format": "csv",
        "metadata.title": f"{table['code']}: {table['title']}",
    }
    params["metadata.source"] = f"{portal.source or portal.name} (PxStat)"
    if portal.page_url(table["code"]):
        params["metadata.source_url"] = portal.page_url(table["code"])
    copyright = copyright or {}
    # Portals added by URL have no known license. Show their copyright notice.
    license = portal.license or copyright.get("name")
    license_url = portal.license_url if portal.license else copyright.get("href")
    if license:
        params["metadata.license"] = license
    if license_url:
        params["metadata.license_url"] = license_url
    if not existing:
        params["table_name"] = table_name(table["code"], table["title"])
    if expected_rows:
        params["expected_rows"] = str(expected_rows)
    return params


async def jsonrpc(portal, method, params, timeout=120.0):
    payload = {"jsonrpc": "2.0", "method": method, "params": params}
    try:
        status, body = await net.http_request("POST", portal.jsonrpc_url, payload, timeout=timeout)
    except net.FetchError as ex:
        raise CatalogError(f"Could not reach {portal.name}: {ex}") from None
    if status != 200:
        raise CatalogError(f"{portal.name} returned HTTP {status}.")
    return body


def parse_json(body):
    try:
        return json.loads(body)
    except ValueError:
        raise CatalogError("PxStat returned invalid JSON.") from None


@dataclass
class PortalState:
    refreshing: asyncio.Task | None = None
    enriching: asyncio.Task | None = None
    last_error: str | None = None


@dataclass
class Catalogs:
    """The cached catalogs of every portal that has been searched."""

    datasette: object
    portals: dict  # Configured portals by host
    max_age: float = 24 * 3600
    _states: dict = field(default_factory=dict)
    _discovered: dict = field(default_factory=dict)
    _details: dict = field(default_factory=dict)
    _schema_ready: bool = False
    _metadata_slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(6))

    @property
    def db(self):
        return self.datasette.get_internal_database()

    def featured(self):
        return [p for p in self.portals.values() if p.featured]

    def state_for(self, portal):
        return self._states.setdefault(portal.host, PortalState())

    async def portal(self, host, *, allow_custom=False):
        """Return the Portal for a host, discovering its API if needed."""
        portal = self.portals.get(host) or self._discovered.get(host)
        if portal is None:
            if not allow_custom:
                raise PortalError(f"{host} is not one of this site's PxStat portals.")
            language = next(iter(self.portals.values())).language if self.portals else "en"
            portal = await discover(host, language)
            self._discovered[host] = portal
        elif not portal.api:
            found = await discover(host, portal.language)
            portal = replace(portal, api=found.api, site=portal.site or found.site)
            self.portals[host] = portal
        return portal

    def known(self, host):
        return self.portals.get(host) or self._discovered.get(host)

    async def ensure_schema(self):
        if self._schema_ready:
            return

        await self.db.execute_write_script(SCHEMA)
        self._schema_ready = True

    async def state(self, portal):
        await self.ensure_schema()
        row = (
            await self.db.execute(
                "select * from ods_pxstat_portals where portal = ?", [portal.host]
            )
        ).first()
        return dict(row) if row else None

    async def status(self, portals):
        out = []
        for portal in portals:
            state = await self.state(portal) or {}
            tasks = self.state_for(portal)
            out.append(
                {
                    **portal.to_json(),
                    "table_count": state.get("table_count") or 0,
                    "fetched_at": state.get("fetched_at"),
                    "topics_fetched_at": state.get("topics_fetched_at"),
                    "refreshing": bool(tasks.refreshing and not tasks.refreshing.done()),
                    "loading_topics": bool(tasks.enriching and not tasks.enriching.done()),
                    "error": tasks.last_error,
                }
            )
        return out

    async def refresh(self, portal):
        """Download a portal's catalog and replace the cached copy."""
        body = await jsonrpc(
            portal, "PxStat.Data.Cube_API.ReadCollection", {"language": portal.language}
        )
        rows, copyright = await asyncio.to_thread(lambda: parse_collection(parse_json(body)))
        await self.ensure_schema()
        configured = set(self.portals)

        def write(conn):
            with conn:
                previous = conn.execute(
                    "select language from ods_pxstat_portals where portal = ?", [portal.host]
                ).fetchone()
                if previous and previous[0] != portal.language:
                    conn.execute("delete from ods_pxstat_topics where portal = ?", [portal.host])
                    conn.execute(
                        "update ods_pxstat_portals set topics_fetched_at = null where portal = ?",
                        [portal.host],
                    )
                conn.execute("delete from ods_pxstat_tables where portal = ?", [portal.host])
                conn.executemany(
                    "insert into ods_pxstat_tables values "
                    "(?,?,?,?,?,?,?,?,?,?,?,null,null,null)",
                    [[portal.host, *row] for row in rows],
                )
                conn.execute(APPLY_TOPICS, [portal.host])
                conn.execute(
                    "insert into ods_pxstat_portals "
                    "(portal, api, language, fetched_at, table_count, copyright, copyright_url) "
                    "values (?, ?, ?, ?, ?, ?, ?) on conflict (portal) do update set "
                    "api = excluded.api, language = excluded.language, "
                    "fetched_at = excluded.fetched_at, table_count = excluded.table_count, "
                    "copyright = excluded.copyright, copyright_url = excluded.copyright_url",
                    [portal.host, portal.api, portal.language, time.time(), len(rows), *copyright],
                )
                # Forget the least recently fetched portals added by URL.
                stale = [
                    r[0]
                    for r in conn.execute(
                        "select portal from ods_pxstat_portals order by fetched_at desc"
                    ).fetchall()
                    if r[0] not in configured
                ][MAX_CUSTOM_PORTALS:]
                for host in stale:
                    for table in ("tables", "topics", "portals"):
                        conn.execute(f"delete from ods_pxstat_{table} where portal = ?", [host])
                conn.execute(REBUILD)

        await self.db.execute_write_fn(write)
        state = await self.state(portal)
        if not state.get("topics_fetched_at") or (
            time.time() - state["topics_fetched_at"] > self.max_age
        ):
            self.load_topics_in_background(portal)
        return len(rows)

    async def load_topics(self, portal):
        """Fetch theme, subject and product for every table, one theme at a time."""
        body = await jsonrpc(
            portal,
            "PxStat.System.Navigation.Navigation_API.Read",
            {"LngIsoCode": portal.language},
            timeout=60.0,
        )
        try:
            themes = [t["ThmCode"] for t in parse_json(body)["result"]]
        except (KeyError, TypeError):
            raise CatalogError("Unexpected navigation response from PxStat.") from None
        failed = False
        seen = set()
        for theme in themes:
            try:
                body = await jsonrpc(
                    portal,
                    "PxStat.System.Navigation.Navigation_API.Search",
                    {"LngIsoCode": portal.language, "ThmCode": theme},
                    timeout=600.0,
                )
                data = await asyncio.to_thread(parse_json, body)
            except CatalogError:
                failed = True
                continue
            rows = []
            for item in (data or {}).get("result") or []:
                code = item.get("MtrCode")
                # A table can appear under several themes. Keep the first.
                if valid_code(code) and code not in seen:
                    seen.add(code)
                    rows.append(
                        (portal.host, code, item.get("ThmValue"), item.get("SbjValue"), item.get("PrcValue"))
                    )

            def write(conn, rows=rows):
                with conn:
                    conn.executemany(
                        "insert or replace into ods_pxstat_topics values (?,?,?,?,?)", rows
                    )
                    conn.execute(APPLY_TOPICS, [portal.host])
                    conn.execute(REBUILD)

            await self.db.execute_write_fn(write)
        if not failed:
            await self.db.execute_write(
                "update ods_pxstat_portals set topics_fetched_at = ? where portal = ?",
                [time.time(), portal.host],
            )

    def load_topics_in_background(self, portal):
        tasks = self.state_for(portal)
        if tasks.enriching and not tasks.enriching.done():
            return tasks.enriching

        async def run():
            try:
                await self.load_topics(portal)
            except CatalogError:
                pass

        tasks.enriching = asyncio.get_running_loop().create_task(run())
        return tasks.enriching

    def refresh_in_background(self, portal):
        tasks = self.state_for(portal)
        if tasks.refreshing and not tasks.refreshing.done():
            return tasks.refreshing

        async def run():
            try:
                await self.refresh(portal)
                tasks.last_error = None
            except CatalogError as ex:
                # Keep serving any cached catalog. The next search retries.
                tasks.last_error = str(ex)

        tasks.refreshing = asyncio.get_running_loop().create_task(run())
        return tasks.refreshing

    def _usable(self, state, portal):
        return state and state["table_count"] and state["language"] == portal.language

    async def ensure(self, portal):
        """Make sure a portal's catalog is cached, refreshing a stale one in the background."""
        state = await self.state(portal)
        if not self._usable(state, portal):
            # Concurrent first searches share a single download.
            await asyncio.shield(self.refresh_in_background(portal))
            state = await self.state(portal)
            if not self._usable(state, portal):
                raise CatalogError(
                    self.state_for(portal).last_error
                    or f"The catalog of {portal.name} is not available."
                )
            return
        if time.time() - state["fetched_at"] > self.max_age:
            self.refresh_in_background(portal)

    async def has_catalog(self, portal):
        """Whether a portal's catalog is downloaded, or downloading now.

        Datasette downloads a catalog only once someone agrees to it.
        """
        tasks = self.state_for(portal)
        if tasks.refreshing and not tasks.refreshing.done():
            return True
        return bool(self._usable(await self.state(portal), portal))

    async def ensure_all(self, portals):
        """Ensure several catalogs. Returns the portals that failed, with errors."""
        results = await asyncio.gather(
            *(self.ensure(p) for p in portals), return_exceptions=True
        )
        failures = {}
        for portal, result in zip(portals, results):
            if isinstance(result, CatalogError):
                failures[portal.host] = str(result)
            elif isinstance(result, BaseException):
                raise result
        if failures and len(failures) == len(portals):
            raise CatalogError(" ".join(failures.values()))
        return failures

    async def subjects(self, portals):
        """Themes and subjects with table counts, once topics have loaded.

        Only portals whose catalog has been downloaded have topics.
        """
        portals = [p for p in portals if await self.has_catalog(p)]
        if not portals:
            return []
        await self.ensure_all(portals)
        hosts = [p.host for p in portals]
        marks = ",".join("?" * len(hosts))
        rows = (
            await self.db.execute(
                "select theme, subject, count(*) as n from ods_pxstat_tables "
                f"where subject is not null and portal in ({marks}) "
                "group by theme, subject order by theme, subject",
                hosts,
            )
        ).rows
        themes = {}
        for row in rows:
            themes.setdefault(row["theme"], []).append({"subject": row["subject"], "count": row["n"]})
        return [{"theme": theme, "subjects": subjects} for theme, subjects in themes.items()]

    async def copyright(self, portal):
        state = await self.state(portal) or {}
        return {"name": state.get("copyright"), "href": state.get("copyright_url")}

    async def search(
        self,
        portals,
        q="",
        *,
        frequency=None,
        subject=None,
        updated_since=None,
        order="relevance",
        limit=20,
        offset=0,
    ):
        failures = await self.ensure_all(portals)
        by_host = {p.host: p for p in portals if p.host not in failures}
        q = (q or "").strip()[:250]
        limit = max(1, min(int(limit), MAX_LIMIT))
        offset = max(0, int(offset))
        if order not in ORDERS:
            order = "relevance"
        if order == "relevance" and not q:
            order = "updated"
        params = {f"p{i}": host for i, host in enumerate(by_host)}
        where = [f"t.portal in ({','.join(':' + k for k in params)})"]
        if frequency:
            if frequency not in FREQUENCIES:
                lookup = {v.lower(): k for k, v in FREQUENCIES.items()}
                frequency = lookup.get(str(frequency).lower(), frequency)
            where.append("t.frequency = :frequency")
            params["frequency"] = frequency
        if subject:
            where.append("(t.subject = :subject or t.product = :subject or t.theme = :subject)")
            params["subject"] = str(subject)
        if updated_since:
            where.append("t.updated >= :updated_since")
            params["updated_since"] = str(updated_since)
        orders = {
            "relevance": (
                "(t.code = :exact) desc, "
                "bm25(ods_pxstat_fts, 10.0, 5.0, 1.0, 1.0, 2.0), t.updated desc"
            ),
            "updated": "t.updated desc, t.code",
            "oldest": "t.updated, t.code",
            "code": "t.code, t.portal",
            "title": "t.title collate nocase, t.code",
            "periods": "t.period_count desc, t.code",
        }
        params.update({"exact": q.upper(), "limit": limit, "offset": offset})
        match = "all"
        for any_term in (False, True):
            query = fts_query(q, any_term)
            clauses = list(where)
            if query:
                clauses.append("ods_pxstat_fts match :query")
                params["query"] = query
                source = (
                    "ods_pxstat_fts join ods_pxstat_tables t "
                    "on t.rowid = ods_pxstat_fts.rowid"
                )
            else:
                source = "ods_pxstat_tables t"
            order_by = orders["updated" if order == "relevance" and not query else order]
            where_sql = " where " + " and ".join(clauses)
            total = (
                await self.db.execute(f"select count(*) from {source}{where_sql}", params)
            ).single_value()
            if total or not query or any_term or len(re.findall(r"\w+", q)) < 2:
                break
            # No table matched every word. Fall back to tables matching any word.
            match = "any"
        rows = (
            await self.db.execute(
                f"select t.* from {source}{where_sql} order by {order_by} "
                "limit :limit offset :offset",
                params,
            )
        ).rows
        return {
            "q": q,
            "match": match if q else None,
            "order": order,
            "total": total,
            "offset": offset,
            "limit": limit,
            "results": [format_row(row, by_host[row["portal"]]) for row in rows],
            "failed": failures,
        }

    async def get(self, portal, code):
        """Return one table from a cached catalog, or None."""
        await self.ensure(portal)
        row = (
            await self.db.execute(
                "select * from ods_pxstat_tables where portal = ? and code = ? collate nocase",
                [portal.host, code],
            )
        ).first()
        return format_row(row, portal) if row else None

    async def find(self, portals, code):
        """Find which of these portals have a code.

        Downloaded catalogs are searched. Other portals are asked for the
        table's metadata, so finding a code never downloads a catalog.
        """
        ready = [p for p in portals if await self.has_catalog(p)]
        found = []
        if ready:
            await self.ensure_all(ready)
            hosts = {p.host: p for p in ready}
            rows = (
                await self.db.execute(
                    "select * from ods_pxstat_tables where code = ? collate nocase", [code]
                )
            ).rows
            found = [format_row(row, hosts[row["portal"]]) for row in rows if row["portal"] in hosts]
        for portal in portals:
            if portal in ready:
                continue
            try:
                found.append(await self.details(portal, code))
            except CatalogError:
                pass
        return found

    async def api_search(self, portal, q, limit=100):
        """Search with PxStat's own search API, without downloading the catalog.

        It returns at most 100 tables and ranks them loosely, so tables whose
        titles contain more of the words come first.
        """
        body = await jsonrpc(
            portal,
            "PxStat.System.Navigation.Navigation_API.Search",
            {"LngIsoCode": portal.language, "Search": q},
        )
        try:
            items = parse_json(body)["result"]
        except (KeyError, TypeError):
            items = None
        if not isinstance(items, list):
            raise CatalogError(f"Unexpected search response from {portal.name}.")
        words = [w for w in re.findall(r"\w+", q.lower()) if len(w) > 1]
        rows = []
        for position, item in enumerate(items):
            if not isinstance(item, dict) or not valid_code(item.get("MtrCode")):
                continue
            rows.append((position, parse_search_item(item, portal)))

        def rank(entry):
            position, row = entry
            title = (row["title"] or "").lower()
            return (-sum(w in title for w in words), position)

        rows.sort(key=rank)
        return [row for _, row in rows[:limit]]

    async def details(self, portal, code):
        """Fetch and cache a table's metadata, including the number of rows."""
        if not valid_code(code):
            raise CatalogError("Use a PxStat table code such as HPM09.")
        code = code.upper()
        key = (portal.host, portal.language, code)
        cached = self._details.get(key)
        if cached and time.time() - cached[0] < DETAILS_TTL:
            return cached[1]
        async with self._metadata_slots:
            try:
                status, body = await net.http_request("GET", portal.metadata_url(code), timeout=30.0)
            except net.FetchError as ex:
                raise CatalogError(f"Could not reach {portal.name}: {ex}") from None
            if status == 404:
                raise CatalogError(f"{portal.name} has no table {code}.")
            if status != 200:
                raise CatalogError(f"{portal.name} returned HTTP {status} for {code}.")
            result = parse_metadata(portal, code, parse_json(body))
        if len(self._details) >= DETAILS_CACHE_SIZE:
            self._details.pop(next(iter(self._details)))
        self._details[key] = (time.time(), result)
        return result
