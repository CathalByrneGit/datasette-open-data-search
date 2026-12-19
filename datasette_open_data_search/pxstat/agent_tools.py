"""Optional Datasette Agent tools for finding PxStat tables and proposing imports."""

import json
from importlib.resources import files
from urllib.parse import urlencode

from datasette_agent.tools import AgentTool
from datasette_import_from_url.agent_tools import show_import_url_form
from markupsafe import Markup

from . import BadRequest, get_catalogs, resolve_portals
from .catalog import FREQUENCIES, CatalogError, import_params, valid_code

MODEL_OUTPUT_CHARS = 10_000
PORTAL = {
    "type": "string",
    "description": (
        "Portal host or URL, e.g. data.cso.ie (Ireland) or data.nisra.gov.uk "
        "(Northern Ireland). Omit to look in every featured portal."
    ),
}
PORTALS = {
    "anyOf": [
        {"type": "string"},
        {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 5},
    ],
    "description": (
        "Portal host or URL to search, or a list of them, e.g. data.cso.ie (Ireland) "
        'or ["data.cso.ie", "data.nisra.gov.uk"] for both. Omit to search the first '
        "featured portal."
    ),
}


def get_agent_tools():
    return [
        AgentTool(
            name="pxstat_docs",
            description=(
                "Learn how to find official statistics tables on PxStat portals, such as "
                "the CSO for Ireland and NISRA for Northern Ireland, and suggest importing "
                "them. Read this before the other pxstat tools."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            fn=pxstat_docs,
        ),
        AgentTool(
            name="search_pxstat",
            description=(
                "Search the catalogs of PxStat statistics portals by keyword: the CSO "
                "(Ireland, about 13,000 tables) and NISRA (Northern Ireland, about 1,300) "
                "by default. Matches words in table codes, titles, dimension names and "
                "topics, with stemming. Returns the portal, code, title, frequency, time "
                "coverage and dimensions of each table."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "q": {
                        "type": "string",
                        "description": "Keywords or a table code, e.g. 'rent county' or 'HPM09'",
                    },
                    "portal": PORTALS,
                    "frequency": {
                        "type": "string",
                        "enum": list(FREQUENCIES.values()),
                        "description": "Only tables with this time frequency",
                    },
                    "topic": {
                        "type": "string",
                        "description": "Only tables with this theme, subject or product, as returned in results",
                    },
                    "updated_since": {
                        "type": "string",
                        "description": "Only tables updated on or after this ISO date, e.g. 2026-01-01",
                    },
                    "order": {
                        "type": "string",
                        "enum": ["relevance", "updated", "oldest", "code", "title", "periods"],
                        "description": "Default relevance, or updated when q is empty",
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                    "offset": {"type": "integer", "minimum": 0},
                    "download_catalog": {
                        "type": "boolean",
                        "description": (
                            "Download the portal's whole catalog to Datasette for full search, "
                            "browsing and topics. Only pass true after the user agrees."
                        ),
                    },
                },
                "additionalProperties": False,
            },
            fn=search_pxstat,
        ),
        AgentTool(
            name="pxstat_table_details",
            description=(
                "Fetch metadata for one PxStat table: subject, dimensions with example "
                "values, statistics and units, notes and the number of rows an import will "
                "create. For CSO tables it also gives the CSV column names and suggested "
                "snake_case column names."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Table code, e.g. HPM09"},
                    "portal": PORTAL,
                },
                "required": ["code"],
                "additionalProperties": False,
            },
            fn=pxstat_table_details,
        ),
        AgentTool(
            name="show_pxstat_import_form",
            description=(
                "Open the Import from URL dialog prefilled with a PxStat table's full CSV "
                "export, table metadata, license and row count, for the user to review. "
                "Does not fetch or import anything. Pass table to add rows to an existing "
                "table, or omit it to create a new table."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "database": {"type": "string", "description": "Writable database"},
                    "code": {"type": "string", "description": "PxStat table code"},
                    "portal": PORTAL,
                    "table": {"type": "string", "description": "Existing table to import into"},
                    "table_name": {
                        "type": "string",
                        "description": "New table name. Defaults to the code plus title words.",
                    },
                    "name": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                        "description": (
                            "CSV column to destination column names. Use suggested_names "
                            "from pxstat_table_details."
                        ),
                    },
                    "type": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "string",
                            "enum": ["text", "integer", "float"],
                        },
                        "description": "CSV column to new column types",
                    },
                    "skip": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "CSV columns to omit",
                    },
                },
                "required": ["database", "code"],
                "additionalProperties": False,
            },
            fn=show_pxstat_import_form,
        ),
    ]


def problem(message):
    return json.dumps({"ok": False, "error": message})


async def pxstat_docs(datasette, actor):
    guide = files(__package__).joinpath("agent_guide.md").read_text(encoding="utf-8")
    catalogs = get_catalogs(datasette)
    portals = [{"host": p.host, "name": p.name, "license": p.license} for p in catalogs.featured()]
    return json.dumps({"ok": True, "guide": guide, "featured_portals": portals})


def compact(result, show_portal):
    entry = {
        "portal": result["portal"] if show_portal else None,
        "code": result["code"],
        "title": result["title"],
        "frequency": result["frequency"],
        "time": result["time_label"],
        "from": result["first_period"],
        "to": result["last_period"],
        "periods": result["period_count"],
        "dimensions": result["dimensions"],
        "topic": " › ".join(filter(None, [result["subject"], result["product"]])) or None,
        "updated": (result["updated"] or "")[:10] or None,
    }
    if result["exceptional"]:
        entry["exceptional"] = True
    return {k: v for k, v in entry.items() if v not in (None, [], "")}


async def search_pxstat(
    datasette,
    actor,
    q="",
    portal=None,
    frequency=None,
    topic=None,
    updated_since=None,
    order="relevance",
    limit=10,
    offset=0,
    download_catalog=False,
):
    try:
        portals = await resolve_portals(datasette, actor, portal)
        catalogs = get_catalogs(datasette)
        missing = [p for p in portals if not await catalogs.has_catalog(p)]
        if missing and not download_catalog:
            return await search_without_catalog(
                catalogs, portals, missing, q, frequency, topic, updated_since, order, limit, offset
            )
        data = await catalogs.search(
            portals,
            q,
            frequency=frequency,
            subject=topic,
            updated_since=updated_since,
            order=order,
            limit=min(int(limit), 25),
            offset=offset,
        )
    except (BadRequest, CatalogError, ValueError, TypeError) as ex:
        return problem(str(ex))
    result = {"ok": True, "total": data["total"], "offset": data["offset"], "results": []}
    if len(portals) > 1:
        result["portals"] = [p.host for p in portals]
    if data["failed"]:
        result["unavailable_portals"] = data["failed"]
    if data["match"] == "any":
        result["note"] = "No table matched every word. Showing tables matching any word."
    size = len(json.dumps(result))
    for row in data["results"]:
        entry = compact(row, len(portals) > 1)
        size += len(json.dumps(entry, ensure_ascii=False)) + 1
        if size > MODEL_OUTPUT_CHARS:
            result["truncated"] = True
            break
        result["results"].append(entry)
    if not data["total"]:
        result["message"] = "No tables found. Try fewer or different words."
    return json.dumps(result, ensure_ascii=False)


async def search_without_catalog(
    catalogs, portals, missing, q, frequency, topic, updated_since, order, limit, offset
):
    """Search with PxStat's own search where Datasette has no catalog."""
    if not (q or "").strip():
        return problem(
            "PxStat's own search needs keywords. To browse without keywords, ask the user "
            "whether to download the catalog, then pass download_catalog: true."
        )
    rows = []
    for portal in portals:
        if portal in missing:
            rows += await catalogs.api_search(portal, q)
        else:
            data = await catalogs.search([portal], q, limit=100)
            rows += data["results"]
    frequency_code = next((k for k, v in FREQUENCIES.items() if v == frequency), frequency)
    if frequency:
        rows = [r for r in rows if frequency_code in (r["frequency_code"], r["frequency"])]
    if topic:
        rows = [r for r in rows if topic in (r["theme"], r["subject"], r["product"])]
    if updated_since:
        rows = [r for r in rows if (r["updated"] or "") >= updated_since]
    if order == "updated":
        rows.sort(key=lambda r: r["updated"] or "", reverse=True)
    limit = min(int(limit), 25)
    offset = int(offset)
    result = {
        "ok": True,
        "total": len(rows),
        "offset": offset,
        "results": [compact(r, len(portals) > 1) for r in rows[offset : offset + limit]],
        "note": (
            "Datasette has no copy of the catalog of "
            + " or ".join(p.name for p in missing)
            + ", so this used PxStat's own search: at most 100 tables per portal, loosely "
            "ranked, with no topics. If the results look thin, ask the user whether to "
            "download the catalog (about 25 MB for the CSO) and search again with "
            "download_catalog: true."
        ),
    }
    if len(portals) > 1:
        result["portals"] = [p.host for p in portals]
    if not rows:
        result["message"] = "No tables found. Try fewer or different words."
    return json.dumps(result, ensure_ascii=False)


async def locate(datasette, actor, portal, code):
    """Return (Portal, catalog entry or None) for a code, finding its portal if needed."""
    if not valid_code(code):
        raise BadRequest("Use a PxStat table code such as HPM09.")
    catalogs = get_catalogs(datasette)
    portals = await resolve_portals(datasette, actor, portal, default="featured")
    if len(portals) == 1:
        try:
            entry = await catalogs.get(portals[0], code)
        except CatalogError:
            entry = None
        return portals[0], entry
    found = await catalogs.find(portals, code)
    if not found:
        raise BadRequest(f"No table {code.upper()} in the featured portals. Pass portal.")
    if len(found) > 1:
        hosts = ", ".join(f["portal"] for f in found)
        raise BadRequest(f"{code.upper()} exists in several portals ({hosts}). Pass portal.")
    return catalogs.known(found[0]["portal"]), found[0]


async def pxstat_table_details(datasette, actor, code, portal=None):
    try:
        found, _ = await locate(datasette, actor, portal, code)
        details = await get_catalogs(datasette).details(found, code)
    except (BadRequest, CatalogError) as ex:
        return problem(str(ex))
    result = dict(ok=True, **details)
    result.pop("license_url", None)
    text = json.dumps(result, ensure_ascii=False)
    if len(text) > MODEL_OUTPUT_CHARS:
        for dimension in result["dimensions"]:
            dimension.pop("values", None)
        result["notes"] = [note[:500] for note in result["notes"]][:5]
        text = json.dumps(result, ensure_ascii=False)
    return text


async def show_pxstat_import_form(
    datasette,
    actor,
    *,
    database,
    code,
    portal=None,
    table=None,
    table_name=None,
    name=None,
    type=None,
    skip=None,
    context=None,
):
    catalogs = get_catalogs(datasette)
    try:
        found, entry = await locate(datasette, actor, portal, code)
    except (BadRequest, CatalogError) as ex:
        return problem(str(ex))
    details = None
    try:
        details = await catalogs.details(found, code)
    except CatalogError as ex:
        if entry is None:
            return problem(str(ex))
    entry = entry or details
    rows = details and details["expected_rows"]
    params = import_params(
        entry,
        found,
        existing=table is not None,
        expected_rows=rows,
        copyright=await catalogs.copyright(found),
    )
    arguments = {"database": database, "url": params.pop("url"), "format": "csv"}
    if table is not None:
        arguments["table"] = table
    else:
        arguments["table_name"] = table_name or params.get("table_name")
    params.pop("table_name", None)
    params.pop("format")
    for key, value in (("name", name), ("type", type), ("skip", skip)):
        if value:
            arguments[key] = value
    # Import from URL validates the destination, permissions and column options.
    result = json.loads(await show_import_url_form(datasette, actor, context=context, **arguments))
    if not result.get("ok"):
        return json.dumps(result)
    path = result["path"] + "&" + urlencode(params)
    html = Markup(
        '<p><a data-agent-panel-link href="{}"><strong>Review import of {}</strong></a>'
        " · {} / {}<br><small>{} · {}{}. Click Preview rows, then Start import.</small></p>"
    ).format(
        path,
        entry["code"],
        database,
        table or arguments["table_name"],
        found.name,
        entry["title"],
        f" · {rows:,} rows" if rows else "",
    )
    out = {
        "ok": True,
        "portal": found.host,
        "path": path,
        "expected_rows": rows,
        "_html": str(html),
        "message": result["message"],
    }
    if "_panel_url" in result:
        out["_panel_url"] = path
    return json.dumps(out)
