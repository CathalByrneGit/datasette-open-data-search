"""Optional Datasette Agent tools for finding ONS tables and time series."""

import json
from urllib.parse import urlencode

from datasette_agent.tools import AgentTool
from datasette_import_from_url.agent_tools import show_import_url_form
from markupsafe import Markup

from ..pxstat.catalog import FREQUENCIES
from . import PORTAL, OnsError, enabled, get_ons

MODEL_OUTPUT_CHARS = 10_000
GUIDE = """The UK's Office for National Statistics (ONS) publishes two kinds of data that import cleanly, both under the Open Government Licence v3.0:

- Tables (kind "tables"): about 340 tables, about 290 of them from Census 2021, each a tidy CSV with an observation column and a code and label column per dimension. Search with no words to browse; filter by topic (such as "Census 2021" or "Economy") or frequency.
- Time series (kind "series"): about 11,000 single series, each with a short code (CDID) such as CHBF, RPI: Housing. Search needs keywords and returns at most 100. Each series imports as one row per month, or per quarter or year if it has no months.

1. Call search_ons. Prefer tables for breakdowns by area, age or category; prefer series for one headline figure over time.
2. Call ons_details with the code (tables) or uri (series) to see the row count, file size or frequency.
3. Call show_ons_import_form with a writable database and the same code or uri. The user reviews the dialog, clicks Preview rows, then Start import.

ONS refuses downloads without a User-Agent. If the preview fails with HTTP 403, Datasette's Import from URL needs updating to a version that sends one."""


def get_agent_tools():
    return [
        AgentTool(
            name="search_ons",
            description=(
                "Search the UK's Office for National Statistics: about 340 CSV tables "
                "(including Census 2021) or about 11,000 time series. Returns codes, "
                "titles, topics and frequencies. Read the guide in the result's 'guide' "
                "field the first time."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "q": {"type": "string", "description": "Keywords, e.g. 'consumer prices' or 'rpi housing'"},
                    "kind": {"type": "string", "enum": ["tables", "series"], "description": "Default tables"},
                    "topic": {"type": "string", "description": "Tables only: a topic as returned in results"},
                    "frequency": {"type": "string", "enum": list(FREQUENCIES.values()), "description": "Tables only"},
                    "order": {"type": "string", "enum": ["relevance", "updated", "oldest", "code", "title"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                    "offset": {"type": "integer", "minimum": 0},
                },
                "additionalProperties": False,
            },
            fn=search_ons,
        ),
        AgentTool(
            name="ons_details",
            description=(
                "Details of one ONS table (pass code, e.g. cpih01 or TS079) or time "
                "series (pass uri from search_ons): rows an import will create, file "
                "size or frequency, dimensions and release date."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Table code"},
                    "uri": {"type": "string", "description": "Time series uri"},
                },
                "additionalProperties": False,
            },
            fn=ons_details,
        ),
        AgentTool(
            name="show_ons_import_form",
            description=(
                "Open the Import from URL dialog prefilled with an ONS table's CSV or a "
                "time series' observations, with metadata, licence and row count, for the "
                "user to review. Does not import anything. Pass code for a table or uri "
                "for a series."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "database": {"type": "string", "description": "Writable database"},
                    "code": {"type": "string", "description": "Table code"},
                    "uri": {"type": "string", "description": "Time series uri"},
                    "table": {"type": "string", "description": "Existing table to import into"},
                    "table_name": {"type": "string", "description": "New table name"},
                    "name": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                        "description": "Source column to destination column names",
                    },
                    "skip": {"type": "array", "items": {"type": "string"}, "description": "Columns to omit"},
                },
                "required": ["database"],
                "additionalProperties": False,
            },
            fn=show_ons_import_form,
        ),
    ]


def problem(message):
    return json.dumps({"ok": False, "error": message})


def compact(row):
    entry = {
        "code": row["code"],
        "title": row["title"],
        "uri": row.get("uri"),
        "dataset": row.get("dataset"),
        "topic": row.get("topic"),
        "frequency": row.get("frequency"),
        "updated": (row.get("updated") or "")[:10] or None,
        "description": (row.get("description") or "")[:200] or None,
    }
    return {k: v for k, v in entry.items() if v}


async def search_ons(datasette, actor, q="", kind="tables", topic=None, frequency=None, order="relevance", limit=10, offset=0):
    if not enabled(datasette):
        return problem("ONS search is turned off on this site.")
    codes = {label: code for code, label in FREQUENCIES.items()}
    ons = get_ons(datasette)
    try:
        limit, offset = min(int(limit), 25), max(int(offset), 0)
        if kind == "series":
            data = await ons.search_series(q, order=order, limit=limit, offset=offset)
        else:
            data = await ons.search_tables(q, topic=topic, frequency=codes.get(frequency), order=order, limit=limit, offset=offset)
    except (OnsError, ValueError, TypeError) as ex:
        return problem(str(ex))
    result = {"ok": True, "kind": data["kind"], "total": data["total"], "offset": offset, "results": [], "guide": GUIDE}
    if data.get("topics"):
        result["topics"] = data["topics"]
    if data.get("more"):
        result["note"] = "ONS's search returns at most 100 series. Use more specific words."
    if data.get("match") == "any":
        result["note"] = "No table matched every word. Showing tables matching any word."
    size = len(json.dumps(result))
    for row in data["results"]:
        entry = compact(row)
        size += len(json.dumps(entry, ensure_ascii=False)) + 1
        if size > MODEL_OUTPUT_CHARS:
            result["truncated"] = True
            break
        result["results"].append(entry)
    if not data["total"]:
        result["message"] = "Nothing found. Try fewer or different words, or the other kind."
    return json.dumps(result, ensure_ascii=False)


async def details_for(datasette, code=None, uri=None):
    if bool(code) == bool(uri):
        raise OnsError("Pass code for a table or uri for a time series.")
    ons = get_ons(datasette)
    return await (ons.table_details(code) if code else ons.series_details(uri))


async def ons_details(datasette, actor, code=None, uri=None):
    if not enabled(datasette):
        return problem("ONS search is turned off on this site.")
    try:
        details = await details_for(datasette, code, uri)
    except OnsError as ex:
        return problem(str(ex))
    return json.dumps(dict(ok=True, **{k: v for k, v in details.items() if k != "import"}), ensure_ascii=False)


async def show_ons_import_form(datasette, actor, *, database, code=None, uri=None, table=None, table_name=None, name=None, skip=None, context=None):
    if not enabled(datasette):
        return problem("ONS search is turned off on this site.")
    ons = get_ons(datasette)
    try:
        details = await details_for(datasette, code, uri)
        params = dict((await ons.find_table(code))["import"]) if code else dict(details["import"])
    except OnsError as ex:
        return problem(str(ex))
    if code:
        # The file's own address: Import from URL won't follow a redirect here.
        params["url"] = details["url"]
    rows = details.get("expected_rows")
    if rows:
        params["expected_rows"] = rows
    arguments = {"database": database, "url": params.pop("url"), "format": params.pop("format")}
    default_name = params.pop("table_name")
    if table is not None:
        arguments["table"] = table
    else:
        arguments["table_name"] = table_name or default_name
    types = {k.removeprefix("type."): params.pop(k) for k in list(params) if k.startswith("type.")}
    skipped = [params.pop("skip")] if "skip" in params else []
    skipped += [s for s in skip or [] if s not in skipped]
    if types and table is None:
        arguments["type"] = types
    if skipped:
        arguments["skip"] = skipped
    if name:
        arguments["name"] = name
    if "json_key" in params:
        arguments["json_key"] = params.pop("json_key")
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
        details["code"],
        database,
        table or arguments["table_name"],
        PORTAL["name"],
        details["title"],
        f" · {rows:,} rows" if rows else "",
    )
    out = {"ok": True, "path": path, "expected_rows": rows, "_html": str(html), "message": result["message"]}
    if "_panel_url" in result:
        out["_panel_url"] = path
    return json.dumps(out)
