"""ONS search, details and agent tools, against a fake ONS."""

import json
from urllib.parse import parse_qs

import pytest
from datasette.app import Datasette

from datasette_open_data_search.ons import table_row

pytestmark = pytest.mark.asyncio
ROOT = {"id": "root"}
SEARCH = "/-/open-data/ons/search.json"


async def get(ds, path, **params):
    response = await ds.client.get(path, params=params, actor=ROOT)
    return response.status_code, response.json()


async def test_tables_search_with_topics_and_frequencies(ds, ons):
    status, data = await get(ds, SEARCH)
    assert status == 200
    # Newest first, without the static page or the table with no version.
    assert [r["code"] for r in data["results"]] == ["cpih01", "TS079", "wellbeing-quarterly"]
    assert data["table_count"] == 3
    assert data["topics"] == [
        {"topic": "Census 2021", "count": 1},
        {"topic": "Economy", "count": 1},
        {"topic": "People, population and community", "count": 1},
    ]
    assert data["frequencies"] == [
        {"code": "Q1", "label": "Quarterly", "count": 1},
        {"code": "M1", "label": "Monthly", "count": 1},
    ]
    cpih = data["results"][0]
    assert cpih["frequency"] == "Monthly"
    assert cpih["import"]["url"] == "https://download.ons.gov.uk/downloads/datasets/cpih01/editions/time-series/versions/67.csv"
    assert cpih["import"]["metadata.license"] == "Open Government Licence v3.0"
    # The list is fetched once and kept.
    await get(ds, SEARCH, q="census")
    assert ons.count("/v1/datasets?") == 1


@pytest.mark.parametrize(
    "params, codes",
    [
        ({"q": "consumer prices"}, ["cpih01"]),
        ({"q": "census"}, ["TS079"]),
        ({"subject": "Census 2021"}, ["TS079"]),
        ({"frequency": "Q1"}, ["wellbeing-quarterly"]),
        ({"order": "code"}, ["cpih01", "TS079", "wellbeing-quarterly"]),
        ({"order": "oldest"}, ["wellbeing-quarterly", "TS079", "cpih01"]),
    ],
)
async def test_tables_search_filters(ds, params, codes):
    status, data = await get(ds, SEARCH, **params)
    assert status == 200
    assert [r["code"] for r in data["results"]] == codes


async def test_tables_any_word_fallback(ds):
    status, data = await get(ds, SEARCH, q="sexual zebra")
    assert data["match"] == "any"
    assert [r["code"] for r in data["results"]] == ["TS079"]


async def test_table_details_resolve_csv_address(ds, ons):
    status, data = await get(ds, "/-/open-data/ons/tables/cpih01.json")
    assert status == 200
    assert data["expected_rows"] == 457 * 1 * 122
    assert data["bytes"] == 4702653
    # Import from URL won't follow redirects for an agent, so the file's own address.
    assert data["url"] == "https://static.ons.gov.uk/datasets/cpih01-time-series-v67.csv"
    assert data["dimensions"] == ["Time", "Geography", "Aggregate"]
    # Census tables don't redirect in the fake: keep the download address.
    status, data = await get(ds, "/-/open-data/ons/tables/TS079.json")
    assert data["expected_rows"] == 2979
    assert data["url"].startswith("https://download.ons.gov.uk/")
    requests = len(ons.requests)
    await get(ds, "/-/open-data/ons/tables/TS079.json")
    assert len(ons.requests) == requests


@pytest.mark.parametrize(
    "path, status, message",
    [
        ("/-/open-data/ons/tables/nope.json", 404, "ONS has no table nope."),
        ("/-/open-data/ons/tables/wellbeing-quarterly.json", 404, "has no CSV download"),
        ("/-/open-data/ons/series.json?uri=/etc/passwd", 400, "Pass a time series uri"),
    ],
)
async def test_details_errors(ds, path, status, message):
    response = await ds.client.get(path, actor=ROOT)
    assert response.status_code == status
    assert message in response.json()["error"]


async def test_series_search_and_details(ds, ons):
    status, data = await get(ds, SEARCH, type="series")
    assert status == 400
    assert "needs keywords" in data["error"]
    status, data = await get(ds, SEARCH, type="series", q="rpi housing", order="oldest")
    assert [r["code"] for r in data["results"]] == ["DOBP", "CHBF"]
    assert data["more"] is False
    status, data = await get(ds, "/-/open-data/ons/series.json", uri="/economy/inflationandpriceindices/timeseries/chbf/mm23")
    assert status == 200
    assert data["expected_rows"] == 479
    assert data["frequency"] == "Monthly"
    assert data["also"] == ["Quarterly", "Annual"]
    assert (data["first"], data["last"]) == ("1987 0", "1987 478")
    params = data["import"]
    assert params["json_key"] == "months"
    assert params["type.value"] == "float"
    assert params["skip"] == "label"


async def test_list_failure_and_bad_parameters(ds, ons):
    ons.fail_list = True
    status, data = await get(ds, SEARCH)
    assert status == 502
    assert "HTTP 503" in data["error"]
    for params in ({"type": "bad"}, {"order": "periods"}, {"frequency": "X1"}, {"page": "x"}):
        status, data = await get(ds, SEARCH, **params)
        assert status == 400


async def test_turned_off(tmp_path, ons):
    ds = Datasette(memory=True, config={"plugins": {"datasette-open-data-search": {"ons": False}}})
    response = await ds.client.get(SEARCH)
    assert response.status_code == 404
    assert not ons.requests


async def test_table_row_rejects_other_hosts():
    item = {"id": "x", "title": "X", "links": {"latest_version": {"href": "https://evil.example/v1/datasets/x/editions/a/versions/1"}}}
    assert table_row(item) is None


# Agent tools


async def call(ds, name, **arguments):
    from datasette_open_data_search.ons import agent_tools

    tool = {t.name: t for t in agent_tools.get_agent_tools()}[name]
    return json.loads(await tool.fn(ds, ROOT, **arguments))


async def test_agent_search(ds):
    pytest.importorskip("datasette_agent")
    result = await call(ds, "search_ons", q="census")
    assert result["ok"]
    assert [r["code"] for r in result["results"]] == ["TS079"]
    assert "Census 2021" in result["guide"]
    result = await call(ds, "search_ons", kind="series", q="rpi housing")
    assert result["results"][0] == {
        "code": "CHBF",
        "title": "RPI: Housing (Jan 1987=100)",
        "uri": "/economy/inflationandpriceindices/timeseries/chbf/mm23",
        "dataset": "MM23",
        "updated": "2026-12-16",
    }
    result = await call(ds, "search_ons", frequency="Monthly")
    assert [r["code"] for r in result["results"]] == ["cpih01"]


async def test_agent_import_form_for_table(ds):
    pytest.importorskip("datasette_agent")
    result = await call(ds, "show_ons_import_form", database="data", code="cpih01")
    assert result["ok"], result
    assert result["expected_rows"] == 55754
    params = parse_qs(result["path"].split("#import-from-url?")[1])
    assert params["url"] == ["https://static.ons.gov.uk/datasets/cpih01-time-series-v67.csv"]
    assert params["table_name"] == ["cpih01_consumer_prices_index_including_owner_occupiers"]
    assert params["metadata.source"] == ["Office for National Statistics"]
    assert params["expected_rows"] == ["55754"]


async def test_agent_import_form_for_series(ds):
    pytest.importorskip("datasette_agent")
    result = await call(
        ds, "show_ons_import_form", database="data", uri="/economy/inflationandpriceindices/timeseries/chbf/mm23"
    )
    assert result["ok"], result
    params = parse_qs(result["path"].split("#import-from-url?")[1])
    assert params["format"] == ["json"]
    assert params["json_key"] == ["months"]
    assert params["type.value"] == ["float"]
    assert params["skip"] == ["label"]
    assert params["expected_rows"] == ["479"]


async def test_agent_errors(ds):
    pytest.importorskip("datasette_agent")
    assert not (await call(ds, "ons_details"))["ok"]
    assert not (await call(ds, "ons_details", code="cpih01", uri="/x"))["ok"]
    result = await call(ds, "show_ons_import_form", database="nope", code="cpih01")
    assert not result["ok"]
