import json
from urllib.parse import parse_qs

import pytest
import pytest_asyncio

from conftest import ROOT

agent_tools = pytest.importorskip("datasette_agent.tools")
NAMES = {"pxstat_docs", "search_pxstat", "pxstat_table_details", "show_pxstat_import_form"}


@pytest_asyncio.fixture(autouse=True)
async def downloaded(request, ds):
    """Most tests run as if someone had agreed to download the featured catalogs."""
    if request.node.get_closest_marker("no_catalog"):
        return
    from datasette_open_data_search.pxstat import get_catalogs

    catalogs = get_catalogs(ds)
    await catalogs.ensure_all(catalogs.featured())


async def call(ds, name, arguments, *, actor=ROOT, interactive=False):
    tools = {t.name: t for t in await agent_tools.get_agent_tools(ds)}
    return json.loads(
        await agent_tools.execute_agent_tool(
            tools[name], ds, actor, arguments=arguments, supports_browser_tasks=interactive
        )
    )


@pytest.mark.asyncio
async def test_tools_registered_with_guide(ds):
    tools = {t.name: t for t in await agent_tools.get_agent_tools(ds)}
    assert NAMES <= set(tools)
    docs = await call(ds, "pxstat_docs", {})
    for name in NAMES - {"pxstat_docs"}:
        assert name in docs["guide"]
    assert [p["host"] for p in docs["featured_portals"]] == ["data.cso.ie", "data.nisra.gov.uk"]


@pytest.mark.asyncio
async def test_search_one_portal(ds):
    result = await call(ds, "search_pxstat", {"q": "monthly unemployment", "portal": "data.cso.ie"})
    assert result["ok"] and result["total"] == 1
    assert result["results"] == [
        {
            "code": "MUM01",
            "title": "Seasonally Adjusted Monthly Unemployment",
            "frequency": "Monthly",
            "time": "Month",
            "from": "199801",
            "to": "202611",
            "periods": 2,
            "dimensions": ["Age Group", "Sex"],
            "updated": "2026-12-02",
        }
    ]
    result = await call(ds, "search_pxstat", {"q": "rent dublin", "portal": "data.cso.ie"})
    assert "note" in result
    result = await call(ds, "search_pxstat", {"q": "", "frequency": "Quarterly", "portal": "data.cso.ie"})
    assert [r["code"] for r in result["results"]] == ["XYZ01"]
    assert result["results"][0]["exceptional"] is True
    result = await call(ds, "search_pxstat", {"q": "zzz"})
    assert result["total"] == 0 and "message" in result


@pytest.mark.asyncio
async def test_search_defaults_to_first_featured_portal(ds):
    result = await call(ds, "search_pxstat", {"q": "rent"})
    assert "portals" not in result
    assert [(r.get("portal"), r["code"]) for r in result["results"]] == [(None, "RIA02")]


@pytest.mark.asyncio
async def test_search_several_portals(ds):
    result = await call(ds, "search_pxstat", {"q": "rent", "portal": ["data.cso.ie", "data.nisra.gov.uk"]})
    assert result["portals"] == ["data.cso.ie", "data.nisra.gov.uk"]
    assert {(r["portal"], r["code"]) for r in result["results"]} == {
        ("data.cso.ie", "RIA02"),
        ("data.nisra.gov.uk", "DUP01"),
    }


@pytest.mark.asyncio
async def test_custom_portal_needs_permission(ds):
    result = await call(ds, "search_pxstat", {"q": "fish", "portal": "data.example.org"}, actor=None)
    assert not result["ok"] and "permission" in result["error"]
    result = await call(ds, "search_pxstat", {"q": "fish", "portal": "data.example.org"})
    assert [r["code"] for r in result["results"]] == ["EX01"]


@pytest.mark.asyncio
async def test_details(ds):
    result = await call(ds, "pxstat_table_details", {"code": "HPM09"})
    assert result["ok"] and result["expected_rows"] == 12
    assert result["portal"] == "data.cso.ie"
    assert result["suggested_names"]["TLIST(M1)"] == "month_code"
    result = await call(ds, "pxstat_table_details", {"code": "MYE01T01"})
    assert result["portal"] == "data.nisra.gov.uk"
    assert "suggested_names" not in result
    result = await call(ds, "pxstat_table_details", {"code": "NOPE1"})
    assert result == {"ok": False, "error": "No table NOPE1 in the featured portals. Pass portal."}
    result = await call(ds, "pxstat_table_details", {"code": "DUP01"})
    assert "several portals" in result["error"]
    result = await call(ds, "pxstat_table_details", {"code": "NOPE1", "portal": "data.cso.ie"})
    assert result == {"ok": False, "error": "Ireland (CSO) has no table NOPE1."}


@pytest.mark.parametrize("interactive", [True, False])
@pytest.mark.asyncio
async def test_show_import_form_new_table(ds, pxstat, interactive):
    result = await call(
        ds,
        "show_pxstat_import_form",
        {
            "database": "data",
            "code": "HPM09",
            "name": {"TLIST(M1)": "month_code", "VALUE": "value"},
            "skip": ["UNIT"],
        },
        interactive=interactive,
    )
    assert result["ok"], result
    assert result["portal"] == "data.cso.ie"
    page, fragment = result["path"].split("#import-from-url?")
    assert page == "/data"
    assert parse_qs(fragment) == {
        "url": ["https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/HPM09/CSV/1.0/en"],
        "format": ["csv"],
        "table_name": ["hpm09_residential_property_price_index"],
        "name.TLIST(M1)": ["month_code"],
        "name.VALUE": ["value"],
        "skip": ["UNIT"],
        "metadata.title": ["HPM09: Residential Property Price Index"],
        "metadata.source": ["Central Statistics Office, Ireland (PxStat)"],
        "metadata.source_url": ["https://data.cso.ie/table/HPM09"],
        "metadata.license": ["CC BY 4.0"],
        "metadata.license_url": ["https://creativecommons.org/licenses/by/4.0/"],
        "expected_rows": ["12"],
    }
    assert result["expected_rows"] == 12
    assert "data-agent-panel-link" in result["_html"]
    assert "Ireland (CSO)" in result["_html"]
    assert "12 rows" in result["_html"]
    assert result.get("_panel_url") == (result["path"] if interactive else None)
    # Only catalogs, metadata and a CSV header line were fetched, never a full CSV.
    assert not [r for r in pxstat.requests if "ReadDataset" in r[1]]


@pytest.mark.asyncio
async def test_show_import_form_nisra(ds):
    result = await call(ds, "show_pxstat_import_form", {"database": "data", "code": "MYE01T01"})
    assert result["ok"], result
    params = parse_qs(result["path"].split("#import-from-url?")[1])
    assert params["url"] == [
        "https://ws-data.nisra.gov.uk/public/api.restful/PxStat.Data.Cube_API.ReadDataset/MYE01T01/CSV/1.0/en"
    ]
    assert params["metadata.license"] == ["Open Government Licence v3.0"]
    assert params["expected_rows"] == ["144"]


@pytest.mark.asyncio
async def test_show_import_form_existing_table(ds):
    result = await call(
        ds,
        "show_pxstat_import_form",
        {"database": "data", "code": "HSA06", "table": "cities", "name": {"Area": "name"}},
    )
    assert result["ok"], result
    page, fragment = result["path"].split("#import-from-url?")
    assert page == "/data/cities"
    params = parse_qs(fragment)
    assert "table_name" not in params
    assert params["name.Area"] == ["name"]
    # No metadata is available for this table, so there is no row count.
    assert "expected_rows" not in params


@pytest.mark.parametrize(
    "arguments,actor,error",
    [
        ({"database": "data", "code": "../x"}, ROOT, "Use a PxStat table code"),
        ({"database": "data", "code": "NOPE1"}, ROOT, "No table NOPE1"),
        ({"database": "data", "code": "DUP01"}, ROOT, "several portals"),
        ({"database": "archive", "code": "HPM09"}, ROOT, "A writable database is required."),
        ({"database": "data", "code": "HPM09"}, {"id": "append"}, "permission"),
        ({"database": "data", "code": "HPM09"}, None, "permission"),
        ({"database": "data", "code": "HPM09", "type": {"VALUE": "date"}}, ROOT, "Invalid settings"),
    ],
)
@pytest.mark.asyncio
async def test_show_import_form_errors(ds, arguments, actor, error):
    result = await call(ds, "show_pxstat_import_form", arguments, actor=actor)
    assert not result["ok"]
    assert error in result["error"]


# Without a downloaded catalog


@pytest.mark.no_catalog
@pytest.mark.asyncio
async def test_search_without_catalog_uses_pxstat_search(ds, pxstat):
    result = await call(ds, "search_pxstat", {"q": "price index", "portal": "data.cso.ie"})
    assert result["ok"]
    # Titles with more of the words come first.
    assert result["results"][0]["code"] == "HPM09"
    assert "download_catalog" in result["note"]
    assert pxstat.count("ReadCollection") == 0
    result = await call(ds, "search_pxstat", {"q": ""})
    assert not result["ok"] and "needs keywords" in result["error"]
    # Once the user agrees, the agent downloads the catalog.
    result = await call(ds, "search_pxstat", {"q": "price index", "download_catalog": True})
    assert result["ok"] and "note" not in result
    assert pxstat.count("ReadCollection") == 1


@pytest.mark.no_catalog
@pytest.mark.asyncio
async def test_details_and_import_without_catalog(ds, pxstat):
    result = await call(ds, "pxstat_table_details", {"code": "MYE01T01"})
    assert result["portal"] == "data.nisra.gov.uk" and result["expected_rows"] == 144
    result = await call(ds, "show_pxstat_import_form", {"database": "data", "code": "HPM09"})
    params = parse_qs(result["path"].split("#import-from-url?")[1])
    assert params["expected_rows"] == ["12"]
    assert pxstat.count("ReadCollection") == 0
    assert pxstat.count("ReadCollection", "https://ws-data.nisra.gov.uk") == 0
