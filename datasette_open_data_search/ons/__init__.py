"""The UK's Office for National Statistics (ONS) for open data search.

ONS publishes two kinds of data that import cleanly:

- Tables: about 340 tables in ONS's dataset API, about 290 of them from
  Census 2021, each with a tidy CSV download. ONS's search doesn't cover
  them, so Datasette keeps the list (about 470 KB) in memory and searches it,
  refreshing it daily. Each table's latest version gives its CSV, its size and
  the exact number of rows: one per combination of dimension options.
- Time series: about 11,000 single series, such as CHBF (RPI: Housing), found
  with ONS's own search. Each has clean JSON, so an import takes just its
  monthly, quarterly or yearly observations.

Every ONS host refuses requests without a User-Agent; net sends one.
"""

import asyncio
import json
import re
import time
from collections import OrderedDict
from urllib.parse import quote, urlencode, urlsplit

from datasette import Forbidden, Response

from ..pxstat import net
from ..pxstat.catalog import FREQUENCIES

PLUGIN = "datasette-open-data-search"
PATH = "/-/open-data/ons"
API = "https://api.beta.ons.gov.uk/v1"
SITE = "https://www.ons.gov.uk"
DOWNLOADS = "https://download.ons.gov.uk/downloads/datasets"
PORTAL = {
    "host": "www.ons.gov.uk",
    "aliases": ["ons.gov.uk", "api.beta.ons.gov.uk"],
    "name": "United Kingdom (ONS)",
    "source": "Office for National Statistics",
    "license": "Open Government Licence v3.0",
    "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
}
ORDERS = ("relevance", "updated", "oldest", "code", "title")
KINDS = ("tables", "series")
MAX_LIMIT = 50
SERIES_LIMIT = 100
CACHE_SIZE = 256
DETAILS_TTL = 3600
# ONS's top-level themes, from the path of a table's taxonomy link.
THEMES = {
    "businessindustryandtrade": "Business, industry and trade",
    "economy": "Economy",
    "employmentandlabourmarket": "Employment and labour market",
    "peoplepopulationandcommunity": "People, population and community",
}
CENSUS = "Census 2021"
# ONS's release frequencies, as the frequency filter's codes.
FREQUENCY_CODES = {
    "annual": "A1",
    "annually": "A1",
    "yearly": "A1",
    "quarterly": "Q1",
    "monthly": "M1",
    "weekly": "W1",
    "daily": "D1",
}
SERIES_KEYS = (("months", "Monthly"), ("quarters", "Quarterly"), ("years", "Annual"))
TABLE_ID = re.compile(r"[A-Za-z0-9_.-]{1,100}")
CDID = re.compile(r"[A-Za-z0-9]{1,12}")
SERIES_URI = re.compile(r"/[a-z0-9/_-]{1,300}", re.IGNORECASE)


class OnsError(Exception):
    pass


def config(datasette):
    value = (datasette.plugin_config(PLUGIN) or {}).get("ons", True)
    return {} if value is True else value


def enabled(datasette):
    return config(datasette) is not False


def text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def ons_url(value):
    """Only follow links to ONS's own hosts, over HTTPS."""
    try:
        url = urlsplit(value)
    except (TypeError, ValueError):
        return None
    host = url.hostname or ""
    if url.scheme == "https" and (host == "ons.gov.uk" or host.endswith(".ons.gov.uk")):
        return value
    return None


def table_name(code, title):
    name = re.sub(r"[^a-z0-9]+", "_", code.lower()).strip("_")
    for word in re.sub(r"[^a-z0-9]+", "_", title.lower()).split("_"):
        if not word:
            continue
        if len(name) + 1 + len(word) > 60:
            break
        name += "_" + word
    return name


def licence(params):
    params["metadata.source"] = PORTAL["source"]
    params["metadata.license"] = PORTAL["license"]
    params["metadata.license_url"] = PORTAL["license_url"]
    return params


def words(term):
    return [w for w in re.findall(r"\w+", (term or "").lower()) if len(w) > 1]


def table_row(item):
    """One table from ONS's dataset list, or None if it has no CSV."""
    if not isinstance(item, dict):
        return None
    code = text(item.get("id"))
    if not code or not TABLE_ID.fullmatch(code) or item.get("type") == "static":
        return None
    title = text(item.get("title")) or code
    links = item.get("links") if isinstance(item.get("links"), dict) else {}
    version = ons_url((links.get("latest_version") or {}).get("href"))
    match = version and re.search(r"/datasets/[^/]+/editions/([^/]+)/versions/(\d+)$", urlsplit(version).path)
    if not match:
        return None
    census = str(item.get("type") or "").startswith("cantabular")
    taxonomy = ons_url((links.get("taxonomy") or {}).get("href")) or ""
    theme = urlsplit(taxonomy).path.removeprefix("/v1/").split("/")[0]
    frequency = text(item.get("release_frequency"))
    code_for = FREQUENCY_CODES.get((frequency or "").lower())
    keywords = [k for k in item.get("keywords") or [] if isinstance(k, str)]
    page_url = f"{SITE}/datasets/{quote(code)}"
    return {
        "kind": "table",
        "code": code,
        "title": title,
        "description": text(item.get("description")) or "",
        "keywords": keywords,
        "topic": CENSUS if census else THEMES.get(theme, "Other"),
        "frequency": FREQUENCIES.get(code_for) or (frequency if frequency and frequency.lower() not in ("to be announced", "tbc") else None),
        "frequency_code": code_for,
        "edition": match[1],
        "version": version,
        "updated": text(item.get("last_updated")),
        "page_url": page_url,
        "import": licence(
            {
                # The latest version's CSV. ONS redirects it to the file;
                # table details give the file's own address.
                "url": f"{DOWNLOADS}/{quote(code)}/editions/{match[1]}/versions/{match[2]}.csv",
                "format": "csv",
                "metadata.title": f"{code}: {title}",
                "metadata.source_url": page_url,
                "table_name": table_name(code, title),
            }
        ),
    }


def series_row(item, position):
    if not isinstance(item, dict):
        return None
    cdid = text(item.get("cdid"))
    uri = text(item.get("uri"))
    if not cdid or not CDID.fullmatch(cdid) or not uri or not SERIES_URI.fullmatch(uri):
        return None
    title = text(item.get("title")) or cdid
    page_url = SITE + uri
    return {
        "kind": "series",
        "position": position,
        "code": cdid,
        "title": title,
        "dataset": text(item.get("dataset_id")),
        "uri": uri,
        "description": text(item.get("summary")) or "",
        "updated": text(item.get("release_date")),
        "page_url": page_url,
        "import": series_import(cdid, title, page_url, "months"),
    }


def series_import(cdid, title, page_url, key):
    return licence(
        {
            "url": page_url + "/data",
            "format": "json",
            "json_key": key,
            # ONS's JSON gives numbers as strings, and label repeats date.
            "type.value": "float",
            "type.year": "integer",
            "skip": "label",
            "metadata.title": f"{cdid}: {title}",
            "metadata.source_url": page_url,
            "table_name": table_name(cdid, title),
        }
    )


async def get_json(url, timeout=60.0):
    try:
        status, body = await net.http_request("GET", url, timeout=timeout)
    except net.FetchError as ex:
        raise OnsError(f"Could not reach ONS: {ex}") from None
    if status == 404:
        raise OnsError("ONS has no such table or series.")
    if status != 200:
        raise OnsError(f"ONS returned HTTP {status}. Try again.")
    try:
        return json.loads(body)
    except ValueError:
        raise OnsError("Unexpected response from ONS. Try again.") from None


class Cache(OrderedDict):
    def get_fresh(self, key, ttl):
        found = self.get(key)
        if found and time.monotonic() - found[0] < ttl:
            self.move_to_end(key)
            return found[1]
        return None

    def put(self, key, value):
        self[key] = (time.monotonic(), value)
        self.move_to_end(key)
        while len(self) > CACHE_SIZE:
            self.popitem(last=False)


class Ons:
    def __init__(self, max_age=24 * 3600):
        self.max_age = max_age
        self.tables = None
        self.fetched = 0.0
        self.lock = asyncio.Lock()
        self.details_cache = Cache()
        self.searches = Cache()

    async def table_list(self):
        """The cached table list, fetched when missing or older than max_age."""
        if self.tables is not None and time.monotonic() - self.fetched < self.max_age:
            return self.tables
        async with self.lock:
            if self.tables is not None and time.monotonic() - self.fetched < self.max_age:
                return self.tables
            try:
                items = []
                for offset in range(0, 20000, 1000):
                    data = await get_json(f"{API}/datasets?limit=1000&offset={offset}")
                    batch = data.get("items") if isinstance(data, dict) else None
                    if not isinstance(batch, list):
                        raise OnsError("Unexpected response from ONS. Try again.")
                    items.extend(batch)
                    if not batch or len(items) >= (data.get("total_count") or 0):
                        break
            except OnsError:
                # Keep searching an old list rather than none.
                if self.tables is not None:
                    return self.tables
                raise
            self.tables = [row for row in map(table_row, items) if row]
            self.fetched = time.monotonic()
            return self.tables

    async def search_tables(self, q="", topic=None, frequency=None, order="relevance", limit=10, offset=0):
        rows = await self.table_list()
        wanted = words(q)
        match = "all"
        if wanted:
            scored = []
            for row in rows:
                title = row["title"].lower()
                other = " ".join(
                    [row["code"], row["description"], row["topic"], *row["keywords"]]
                ).lower()
                in_title = sum(w in title for w in wanted)
                found = sum(w in title or w in other for w in wanted)
                scored.append((row, in_title * 2 + found, found == len(wanted)))
            matched = [(row, score) for row, score, every in scored if every]
            if not matched:
                match = "any"
                matched = [(row, score) for row, score, _ in scored if score]
        else:
            matched = [(row, 0) for row in rows]
        # Topic and frequency counts ignore their own filters, so each list
        # shows what choosing another value would find.
        topics, frequencies = {}, {}
        for row, _ in matched:
            if not frequency or row["frequency_code"] == frequency:
                topics[row["topic"]] = topics.get(row["topic"], 0) + 1
            if (not topic or row["topic"] == topic) and row["frequency_code"]:
                frequencies[row["frequency_code"]] = frequencies.get(row["frequency_code"], 0) + 1
        matched = [
            (row, score)
            for row, score in matched
            if (not topic or row["topic"] == topic) and (not frequency or row["frequency_code"] == frequency)
        ]
        newest = lambda pair: pair[0]["updated"] or ""
        if order == "relevance" and wanted:
            matched.sort(key=newest, reverse=True)
            matched.sort(key=lambda pair: pair[1], reverse=True)
        elif order in ("relevance", "updated"):
            matched.sort(key=newest, reverse=True)
        elif order == "oldest":
            matched.sort(key=newest)
        else:
            matched.sort(key=lambda pair: pair[0][order].lower())
        return {
            "kind": "tables",
            "total": len(matched),
            "match": match,
            "results": [row for row, _ in matched[offset : offset + limit]],
            "topics": sorted(({"topic": t, "count": n} for t, n in topics.items()), key=lambda t: (t["topic"] == "Other", t["topic"])),
            "frequencies": [{"code": c, "label": FREQUENCIES[c], "count": frequencies[c]} for c in FREQUENCIES if c in frequencies],
            "table_count": len(rows),
        }

    async def search_series(self, q, order="relevance", limit=10, offset=0):
        if not words(q):
            raise OnsError("Enter a search term. ONS's time series search needs keywords.")
        key = q.strip().lower()
        rows = self.searches.get_fresh(key, DETAILS_TTL)
        if rows is None:
            params = urlencode({"q": q.strip(), "content_type": "timeseries", "limit": SERIES_LIMIT})
            data = await get_json(f"{API}/search?{params}")
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise OnsError("Unexpected response from ONS. Try again.")
            rows = [row for row in (series_row(item, i) for i, item in enumerate(items)) if row]
            self.searches.put(key, rows)
        rows = list(rows)
        if order == "updated":
            rows.sort(key=lambda r: r["updated"] or "", reverse=True)
        elif order == "oldest":
            rows.sort(key=lambda r: r["updated"] or "")
        elif order in ("code", "title"):
            rows.sort(key=lambda r: r[order].lower())
        return {
            "kind": "series",
            "total": len(rows),
            "more": len(rows) >= SERIES_LIMIT,
            "results": rows[offset : offset + limit],
        }

    async def find_table(self, code):
        for row in await self.table_list():
            if row["code"].lower() == code.lower():
                return row
        raise OnsError(f"ONS has no table {code}.")

    async def table_details(self, code):
        row = await self.find_table(code)
        cached = self.details_cache.get_fresh(row["version"], DETAILS_TTL)
        if cached:
            return cached
        version = await get_json(row["version"])
        csv = (version.get("downloads") or {}).get("csv") or {} if isinstance(version, dict) else {}
        download = ons_url(csv.get("href"))
        if not download:
            raise OnsError(f"ONS table {row['code']} has no CSV download.")
        dimensions = [d for d in version.get("dimensions") or [] if isinstance(d, dict) and text(d.get("name"))]
        counts = await asyncio.gather(
            *(
                get_json(f"{row['version']}/dimensions/{quote(d['name'])}/options?limit=1")
                for d in dimensions
            )
        )
        totals = [c.get("total_count") if isinstance(c, dict) else None for c in counts]
        rows = None
        if totals and all(isinstance(n, int) and n >= 0 for n in totals):
            rows = 1
            for n in totals:
                rows *= n
        # Import from URL won't follow a redirect for an agent, so give the
        # file's own address.
        url = download
        try:
            url = ons_url(await net.redirect_location(download)) or download
        except net.FetchError:
            pass
        try:
            size = int(csv.get("size"))
        except (TypeError, ValueError):
            size = None
        details = {
            "kind": "table",
            "code": row["code"],
            "title": row["title"],
            "url": url,
            "expected_rows": rows,
            "bytes": size,
            "released": text(version.get("release_date")),
            "dimensions": [text(d.get("label")) or d["name"] for d in dimensions],
        }
        self.details_cache.put(row["version"], details)
        return details

    async def series_details(self, uri):
        if not uri or not SERIES_URI.fullmatch(uri) or "/timeseries/" not in uri:
            raise OnsError("Pass a time series uri such as /economy/inflationandpriceindices/timeseries/chbf/mm23.")
        cached = self.details_cache.get_fresh(uri, DETAILS_TTL)
        if cached:
            return cached
        data = await get_json(SITE + uri + "/data")
        description = data.get("description") if isinstance(data, dict) and isinstance(data.get("description"), dict) else {}
        found = [(key, label, data.get(key)) for key, label in SERIES_KEYS if isinstance(data.get(key), list) and data.get(key)]
        if not found:
            raise OnsError("This ONS series has no observations.")
        key, frequency, observations = found[0]
        label = lambda row: (text(row.get("date")) or text(row.get("label"))) if isinstance(row, dict) else None
        cdid = text(description.get("cdid")) or uri.rstrip("/").split("/")[-2].upper()
        title = text(description.get("title")) or cdid
        details = {
            "kind": "series",
            "code": cdid,
            "title": title,
            "dataset": text(description.get("datasetId")),
            "json_key": key,
            "expected_rows": len(observations),
            "frequency": frequency,
            "also": [f for k, f, _ in found[1:]],
            "first": label(observations[0]),
            "last": label(observations[-1]),
            "unit": text(description.get("unit")),
            "released": text(description.get("releaseDate")),
            "import": series_import(cdid, title, SITE + uri, key),
        }
        self.details_cache.put(uri, details)
        return details


def get_ons(datasette):
    ons = getattr(datasette, "_ods_ons", None)
    if ons is None:
        settings = config(datasette) or {}
        try:
            max_age = max(float(settings.get("max_age_hours", 24)), 0.0) * 3600
        except (TypeError, ValueError, AttributeError):
            max_age = 24 * 3600
        ons = Ons(max_age=max_age)
        datasette._ods_ons = ons
    return ons


def routes():
    return [
        (f"^{PATH}/search\\.json$", search_json),
        (f"^{PATH}/tables/(?P<code>[A-Za-z0-9_.-]{{1,100}})\\.json$", table_json),
        (f"^{PATH}/series\\.json$", series_json),
    ]


def error(message, status=400):
    return Response.json({"ok": False, "error": message}, status=status)


async def guard(datasette, request):
    if request.method != "GET":
        return Response.text("GET required", status=405, headers={"Allow": "GET"})
    if not enabled(datasette):
        return error("ONS search is turned off.", 404)
    if not await datasette.allowed(action="view-instance", actor=request.actor):
        raise Forbidden("view-instance")
    return None


def failed(ex):
    message = str(ex)
    return error(message, 404 if "has no" in message else 400 if "Enter" in message or "Pass" in message else 502)


async def search_json(datasette, request):
    if response := await guard(datasette, request):
        return response
    args = request.args
    kind = args.get("type") or "tables"
    order = args.get("order") or "relevance"
    if kind not in KINDS:
        return error("type must be tables or series.")
    if order not in ORDERS:
        return error("Unknown order.")
    frequency = args.get("frequency") or None
    if frequency and frequency not in FREQUENCIES:
        return error("Unknown frequency.")
    try:
        limit = max(1, min(int(args.get("limit") or 10), MAX_LIMIT))
        page = max(1, int(args.get("page") or 1))
    except ValueError:
        return error("limit and page must be integers.")
    ons = get_ons(datasette)
    try:
        if kind == "series":
            data = await ons.search_series(args.get("q", ""), order=order, limit=limit, offset=(page - 1) * limit)
        else:
            data = await ons.search_tables(
                args.get("q", ""),
                topic=args.get("subject") or None,
                frequency=frequency,
                order=order,
                limit=limit,
                offset=(page - 1) * limit,
            )
    except OnsError as ex:
        return failed(ex)
    return Response.json(dict(ok=True, page=page, **data), headers={"Cache-Control": "no-store"})


async def table_json(datasette, request):
    if response := await guard(datasette, request):
        return response
    try:
        details = await get_ons(datasette).table_details(request.url_vars["code"])
    except OnsError as ex:
        return failed(ex)
    return Response.json(dict(ok=True, **details))


async def series_json(datasette, request):
    if response := await guard(datasette, request):
        return response
    try:
        details = await get_ons(datasette).series_details(request.args.get("uri"))
    except OnsError as ex:
        return failed(ex)
    return Response.json(dict(ok=True, **details))
