import copy
import time

import pytest

from datasette_open_data_search.pxstat import catalog, portals
from conftest import COLLECTION, HPM09_COLUMNS, METADATA, ROOT, wait_for_topics

CSO = "data.cso.ie"
NISRA = "data.nisra.gov.uk"
CSO_PORTAL = portals.BUILT_IN[0]


ANONYMOUS = object()


async def search(ds, actor=ROOT, status=200, **params):
    """Search, agreeing to download catalogs as the page does after consent."""
    params.setdefault("portal", CSO)
    params.setdefault("download", "1")
    if actor is ANONYMOUS:
        actor = None
    response = await ds.client.get("/-/open-data/pxstat/search.json", params=params, actor=actor)
    assert response.status_code == status, response.text
    return response.json()


def codes(data):
    return [r["code"] for r in data["results"]]


def catalogs(ds):
    return ds._ods_pxstat


# Parsing


def test_parse_collection():
    rows, copyright = catalog.parse_collection(COLLECTION)
    rows = {row[0]: row for row in rows}
    assert set(rows) == {"HPM09", "HSA06", "RIA02", "MUM01", "XYZ01", "DUP01"}
    hpm = rows["HPM09"]
    assert hpm[1] == "Residential Property Price Index"
    assert hpm[3:8] == ["M1", "Month", "2005 January", "2026 October", 3]
    assert hpm[8] == '["Type of Residential Property"]'
    assert rows["XYZ01"][9] == 1
    assert copyright == ("Central Statistics Office, Ireland", "https://www.cso.ie/")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-09-15T9:30:00.000Z", "2026-09-15T09:30:00.000Z"),
        ("2026-12-16T11:00:00Z", "2026-12-16T11:00:00Z"),
        (None, None),
    ],
)
def test_normalize_time(value, expected):
    assert catalog.normalize_time(value) == expected


def test_parse_collection_rejects_garbage():
    with pytest.raises(catalog.CatalogError):
        catalog.parse_collection({"error": "nope"})
    with pytest.raises(catalog.CatalogError):
        catalog.parse_collection({"result": {"link": {"item": []}}})


@pytest.mark.parametrize(
    "code,title,expected",
    [
        ("HPM09", "Residential Property Price Index", "hpm09_residential_property_price_index"),
        ("B0101", "2002 Population: % Change (1996–2002)", "b0101_2002_population_change_1996_2002"),
        ("X1", "", "x1"),
        ("F1004", "a " * 100, "f1004" + "_a" * 27),
    ],
)
def test_table_name(code, title, expected):
    assert catalog.table_name(code, title) == expected
    assert len(expected) <= 60


def test_parse_metadata():
    details = catalog.parse_metadata(CSO_PORTAL, "HPM09", METADATA)
    assert details["expected_rows"] == 12
    assert details["subject"] == "Prices"
    assert details["product"] == "House Prices"
    assert details["notes"] == ["See the release page (https://www.cso.ie/rppi) for more."]
    assert details["statistics"][0] == {
        "code": "HPM09C01",
        "label": "Residential Property Price Index",
        "unit": "Base 2015=100",
    }
    assert details["page_url"] == "https://data.cso.ie/table/HPM09"
    assert details["license"] == "CC BY 4.0"
    time_dimension = details["dimensions"][1]
    assert (time_dimension["first"], time_dimension["last"]) == ("2005 January", "2026 October")
    # Contact details are not passed on.
    assert "Someone" not in str(details)


def test_cso_columns_predicted_from_metadata():
    details = catalog.parse_metadata(portals.BUILT_IN[0], "HPM09", METADATA)
    assert details["csv_columns"] == HPM09_COLUMNS
    assert details["suggested_names"] == {
        "STATISTIC": "statistic_code",
        "Statistic Label": "statistic",
        "TLIST(M1)": "month_code",
        "Month": "month",
        "C02803V03373": "type_of_residential_property_code",
        "Type of Residential Property": "type_of_residential_property",
        "UNIT": "unit",
        "VALUE": "value",
    }


def test_metric_label_column_uses_its_label():
    # LRW10's metric dimension is labelled STATISTIC, giving "STATISTIC Label".
    dimensions = [{"id": "STATISTIC", "label": "STATISTIC", "role": "metric"}]
    assert catalog.csv_columns(dimensions)[:2] == ["STATISTIC", "STATISTIC Label"]


def test_other_portals_have_no_predicted_columns():
    details = catalog.parse_metadata(portals.BUILT_IN[1], "HPM09", METADATA)
    assert "csv_columns" not in details and "suggested_names" not in details


def test_suggested_names_are_unique():
    dimensions = [
        {"id": "C1", "label": "Value", "role": "classification"},
        {"id": "C2", "label": "Area", "role": "classification"},
        {"id": "C3", "label": "area", "role": "classification"},
    ]
    names = catalog.suggested_names(dimensions)
    assert set(names) == set(catalog.csv_columns(dimensions))
    assert len(set(names.values())) == len(names)
    assert names["VALUE"] == "value_2"


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://data.nisra.gov.uk/", "data.nisra.gov.uk"),
        ("data.cso.ie", "data.cso.ie"),
        ("https://ws.cso.ie/public/api.jsonrpc", "data.cso.ie"),
        ("HTTPS://Data.Example.org/table/X?y=1", "data.example.org"),
        ("https://data.example.org:8443/", None),
        ("https://user@data.example.org/", None),
        ("ftp://data.example.org/", None),
        ("localhost", None),
        ("127.0.0.1", None),
        ("", None),
    ],
)
def test_host_for(value, expected):
    assert portals.host_for(value) == expected


def test_configured_portals():
    config = {
        "language": "ga",
        "hide": ["data.nisra.gov.uk"],
        "portals": [
            {"site": "https://data.example.org", "name": "Example", "license": "CC0"},
            {"site": "data.cso.ie", "name": "CSO", "featured": False},
            "https://stats.example.net",
            {"api": "localhost"},
        ],
    }
    found = portals.configured_portals(config)
    assert set(found) == {"data.cso.ie", "data.example.org", "stats.example.net"}
    assert found["data.cso.ie"].name == "CSO"
    assert found["data.cso.ie"].api == "https://ws.cso.ie"
    assert found["data.cso.ie"].license == "CC BY 4.0"
    assert not found["data.cso.ie"].featured
    assert found["data.cso.ie"].language == "ga"
    assert found["data.example.org"].api == ""
    assert found["data.example.org"].license == "CC0"


# Searching one portal


@pytest.mark.asyncio
async def test_search_downloads_catalog_once(ds, pxstat):
    data = await search(ds, q="price")
    assert data["ok"]
    assert [p["host"] for p in data["portals"]] == [CSO]
    assert data["portals"][0]["table_count"] == 6
    await search(ds, q="rent")
    assert pxstat.count("ReadCollection") == 1
    assert pxstat.count("ReadCollection", "https://ws-data.nisra.gov.uk") == 0


@pytest.mark.asyncio
async def test_stemming_and_ranking(ds, pxstat):
    # Without topics, which would also match product names.
    pxstat.fail_topics = True
    # "prices" and "houses" are stemmed to match "Price" and "Houses".
    assert codes(await search(ds, q="house prices")) == ["HSA06"]
    assert set(codes(await search(ds, q="Prices"))) == {"HSA06", "HPM09"}
    # Dimension names are searchable.
    assert codes(await search(ds, q="bedrooms")) == ["RIA02"]
    # A code match comes first, and partial codes match by prefix.
    assert codes(await search(ds, q="hpm09"))[0] == "HPM09"
    assert codes(await search(ds, q="HPM")) == ["HPM09"]


@pytest.mark.asyncio
async def test_falls_back_to_any_word(ds):
    data = await search(ds, q="rent dublin")
    assert data["match"] == "any"
    assert set(codes(data)) == {"RIA02", "XYZ01"}
    data = await search(ds, q="zzz")
    assert data["total"] == 0 and data["match"] == "all"


@pytest.mark.asyncio
async def test_filters_orders_and_pages(ds):
    data = await search(ds, frequency="M1")
    assert set(codes(data)) == {"HPM09", "MUM01"}
    assert codes(await search(ds, frequency="Monthly", order="code")) == ["HPM09", "MUM01"]
    assert codes(await search(ds, order="updated"))[0] == "HPM09"
    assert codes(await search(ds, order="oldest"))[0] == "DUP01"
    assert codes(await search(ds, order="title"))[0] == "HSA06"
    assert codes(await search(ds, updated_since="2026-06-01", order="code")) == [
        "HPM09",
        "MUM01",
        "RIA02",
    ]
    first = await search(ds, order="code", limit=2)
    second = await search(ds, order="code", limit=2, page=2)
    assert first["total"] == 6
    assert codes(first) + codes(second) == ["DUP01", "HPM09", "HSA06", "MUM01"]
    result = first["results"][1]
    assert result["frequency"] == "Monthly"
    assert result["portal"] == CSO
    assert result["portal_name"] == "Ireland (CSO)"
    assert result["page_url"] == "https://data.cso.ie/table/HPM09"
    assert result["import"] == {
        "url": "https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/HPM09/CSV/1.0/en",
        "format": "csv",
        "metadata.title": "HPM09: Residential Property Price Index",
        "metadata.source": "Central Statistics Office, Ireland (PxStat)",
        "metadata.source_url": "https://data.cso.ie/table/HPM09",
        "metadata.license": "CC BY 4.0",
        "metadata.license_url": "https://creativecommons.org/licenses/by/4.0/",
        "table_name": "hpm09_residential_property_price_index",
    }


@pytest.mark.asyncio
async def test_bad_search_params(ds):
    for params in ({"order": "nope"}, {"limit": "x"}, {"portal": "localhost"}):
        response = await ds.client.get("/-/open-data/pxstat/search.json", params=params)
        assert response.status_code == 400
    response = await ds.client.post("/-/open-data/pxstat/search.json")
    assert response.status_code == 405


# Several portals


@pytest.mark.asyncio
async def test_search_defaults_to_first_featured_portal(ds):
    for portal in ("", []):
        data = await search(ds, portal=portal, q="rent")
        assert [p["host"] for p in data["portals"]] == [CSO]
        assert codes(data) == ["RIA02"]


@pytest.mark.asyncio
async def test_search_several_portals(ds, pxstat):
    data = await search(ds, portal=[CSO, NISRA, "ws.cso.ie"], q="rent")
    assert [p["host"] for p in data["portals"]] == [CSO, NISRA]
    assert {(r["portal"], r["code"]) for r in data["results"]} == {(CSO, "RIA02"), (NISRA, "DUP01")}
    nisra = next(r for r in data["results"] if r["portal"] == NISRA)
    assert nisra["portal_name"] == "Northern Ireland (NISRA)"
    assert nisra["import"]["url"].startswith("https://ws-data.nisra.gov.uk/public/api.restful/")
    assert nisra["import"]["metadata.source"] == "Northern Ireland Statistics and Research Agency (PxStat)"
    assert nisra["import"]["metadata.license"] == "Open Government Licence v3.0"
    assert nisra["page_url"] == "https://data.nisra.gov.uk/table/DUP01"
    # The portal can also be named by its API host or a URL.
    for value in ("ws-data.nisra.gov.uk", "https://data.nisra.gov.uk/table/x"):
        assert codes(await search(ds, portal=value, q="population")) == ["MYE01T01"]


@pytest.mark.asyncio
async def test_one_portal_failing_does_not_break_search(ds, pxstat, monkeypatch):
    original = pxstat.__call__

    async def fail_nisra(method, url, payload=None, **kwargs):
        if url.startswith("https://ws-data.nisra.gov.uk"):
            return 500, b""
        return await original(method, url, payload, **kwargs)

    monkeypatch.setattr(catalog.net, "http_request", fail_nisra)
    data = await search(ds, portal=[CSO, NISRA], q="rent")
    assert codes(data) == ["RIA02"]
    assert data["failed"] == {NISRA: "Northern Ireland (NISRA) returned HTTP 500."}
    response = await ds.client.get(
        "/-/open-data/pxstat/search.json",
        params={"portal": NISRA, "q": "rent", "download": "1"},
        actor=ROOT,
    )
    assert response.status_code == 502


@pytest.mark.asyncio
async def test_too_many_portals(ds):
    data = await search(ds, portal=[f"data{i}.example.org" for i in range(6)], status=400)
    assert data["error"] == "Search at most 5 portals at once."


@pytest.mark.asyncio
async def test_custom_portal_discovered_from_website(ds, pxstat):
    # Anonymous users cannot make the server contact new hosts.
    data = await search(ds, portal="https://data.example.org/", actor=ANONYMOUS, status=400)
    assert "permission to import from a URL" in data["error"]
    assert not [r for r in pxstat.requests if "example" in r[1]]

    data = await search(ds, portal="https://data.example.org/", actor=ROOT, q="fish")
    assert codes(data) == ["EX01"]
    result = data["results"][0]
    assert result["portal"] == "data.example.org"
    assert result["page_url"] == "https://data.example.org/table/EX01"
    assert result["import"]["url"] == (
        "https://ws.example.org/public/api.restful/PxStat.Data.Cube_API.ReadDataset/EX01/CSV/1.0/en"
    )
    # No known license, so the portal's copyright notice is shown instead.
    assert result["import"]["metadata.source"] == "data.example.org (PxStat)"
    assert result["import"]["metadata.license"] == "Example Copyright"
    assert result["import"]["metadata.license_url"] == "https://example.org/copyright"
    # Once added, anyone who can view the instance can search it, but it is
    # not searched by default.
    assert codes(await search(ds, portal="data.example.org", q="fish")) == ["EX01"]
    assert "EX01" not in codes(await search(ds, portal="", q="fish"))


@pytest.mark.asyncio
async def test_custom_portal_given_as_api_host(ds):
    data = await search(ds, portal="api.example.net", actor=ROOT, q="fish")
    assert codes(data) == ["EX01"]
    assert data["results"][0]["page_url"] is None
    assert "metadata.source_url" not in data["results"][0]["import"]


@pytest.mark.asyncio
async def test_not_a_pxstat_portal(ds):
    data = await search(ds, portal="nothing.example.com", actor=ROOT, status=400)
    assert data["error"] == "No PxStat portal found at nothing.example.com."


@pytest.mark.asyncio
async def test_custom_portals_can_be_disabled(tmp_path, pxstat):
    from datasette.app import Datasette

    db = tmp_path / "data.db"
    db.touch()
    ds = Datasette([str(db)], config={"plugins": {"datasette-open-data-search": {"pxstat": {"custom_portals": False}}}})
    ds.root_enabled = True
    await ds.invoke_startup()
    data = await search(ds, portal="data.example.org", actor=ROOT, status=400)
    assert "permission" in data["error"]


@pytest.mark.asyncio
async def test_custom_portals_are_evicted(ds, monkeypatch):
    monkeypatch.setattr(catalog, "MAX_CUSTOM_PORTALS", 1)
    await search(ds, portal="data.example.org", actor=ROOT)
    await search(ds, portal="api.example.net", actor=ROOT)
    db = ds.get_internal_database()
    hosts = {r[0] for r in (await db.execute("select distinct portal from ods_pxstat_tables")).rows}
    assert hosts == {"api.example.net"}


# Topics


@pytest.mark.asyncio
async def test_topics_enrich_search(ds, pxstat):
    await search(ds, q="price")
    await wait_for_topics(ds)
    # The product name makes "house prices" find the price index too.
    assert set(codes(await search(ds, q="house prices"))) == {"HSA06", "HPM09"}
    hpm = (await search(ds, q="HPM09"))["results"][0]
    # A table listed under several themes keeps the first.
    assert (hpm["theme"], hpm["subject"], hpm["product"]) == ("Economy", "Prices", "House Prices")
    assert codes(await search(ds, subject="Prices")) == ["HPM09"]
    assert codes(await search(ds, subject="Labour")) == ["MUM01"]
    response = await ds.client.get("/-/open-data/pxstat/subjects.json", params={"portal": CSO})
    assert response.json()["themes"] == [
        {"theme": "Economy", "subjects": [{"subject": "Housing", "count": 1}, {"subject": "Prices", "count": 1}]},
        {"theme": "Labour", "subjects": [{"subject": "Unemployment", "count": 1}]},
    ]
    cso = catalogs(ds).portals[CSO]
    assert (await catalogs(ds).state(cso))["topics_fetched_at"]

    # Topics survive a catalog refresh without fetching them again.
    await catalogs(ds).refresh(cso)
    assert pxstat.count("Navigation_API.Read") == 1
    assert (await search(ds, q="HPM09"))["results"][0]["product"] == "House Prices"


@pytest.mark.asyncio
async def test_topics_failure_is_not_fatal(ds, pxstat):
    pxstat.fail_topics = True
    assert (await search(ds, q="price"))["total"] == 2
    await wait_for_topics(ds)
    assert (await search(ds, q="price"))["total"] == 2
    assert not (await catalogs(ds).state(catalogs(ds).portals[CSO]))["topics_fetched_at"]
    response = await ds.client.get("/-/open-data/pxstat/subjects.json", params={"portal": CSO})
    assert response.json()["themes"] == []


# Caching


@pytest.mark.asyncio
async def test_catalog_unavailable(ds, pxstat):
    pxstat.fail_collection = True
    response = await ds.client.get(
        "/-/open-data/pxstat/search.json", params={"q": "x", "portal": CSO, "download": "1"}, actor=ROOT
    )
    assert response.status_code == 502
    assert response.json() == {"ok": False, "error": "Ireland (CSO) returned HTTP 503."}
    # A later search retries.
    pxstat.fail_collection = False
    assert (await search(ds, q="price"))["total"] == 2


@pytest.mark.asyncio
async def test_stale_catalog_refreshes_in_background(ds, pxstat):
    await search(ds, q="price")
    cat = catalogs(ds)
    await cat.db.execute_write(
        "update ods_pxstat_portals set fetched_at = ?", [time.time() - 2 * cat.max_age]
    )
    pxstat.fail_collection = True
    # Stale results are served while the refresh runs and fails.
    assert (await search(ds, q="price"))["total"] == 2
    await cat.state_for(cat.portals[CSO]).refreshing
    assert pxstat.count("ReadCollection") == 2
    assert (await search(ds, q="price"))["total"] == 2


# Table details


@pytest.mark.asyncio
async def test_table_details(ds, pxstat):
    response = await ds.client.get("/-/open-data/pxstat/tables/HPM09.json", params={"portal": CSO})
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] and data["expected_rows"] == 12
    assert data["csv_url"].endswith("/HPM09/CSV/1.0/en")
    assert data["csv_columns"][:2] == ["STATISTIC", "Statistic Label"]
    assert data["suggested_names"]["TLIST(M1)"] == "month_code"
    # Cached
    await ds.client.get("/-/open-data/pxstat/tables/hpm09.json", params={"portal": CSO})
    assert sum(1 for r in pxstat.requests if r[0] == "GET") == 1
    response = await ds.client.get("/-/open-data/pxstat/tables/ZZZ99.json", params={"portal": CSO})
    assert response.status_code == 404
    assert response.json()["error"] == "Ireland (CSO) has no table ZZZ99."
    assert (await ds.client.get("/-/open-data/pxstat/tables/a-b.json")).status_code == 404


@pytest.mark.asyncio
async def test_table_details_find_portal(ds):
    response = await ds.client.get("/-/open-data/pxstat/tables/MYE01T01.json")
    data = response.json()
    assert data["portal"] == NISRA
    assert data["expected_rows"] == 144
    assert "suggested_names" not in data
    response = await ds.client.get("/-/open-data/pxstat/tables/NOPE1.json")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_language_config(tmp_path, pxstat):
    from datasette.app import Datasette

    ds = Datasette(
        memory=True,
        config={"plugins": {"datasette-open-data-search": {"pxstat": {"language": "ga", "max_age_hours": 1, "prefetch": True}}}},
    )
    await ds.invoke_startup()
    data = await search(ds, q="price")
    assert data["results"][0]["csv_url"].endswith("/CSV/1.0/ga")
    assert pxstat.requests[0][2]["params"] == {"language": "ga"}
    assert catalogs(ds).max_age == 3600
    await wait_for_topics(ds)


# Asking before downloading a catalog


@pytest.mark.asyncio
async def test_search_needs_consent_to_download(ds, pxstat):
    response = await ds.client.get(
        "/-/open-data/pxstat/search.json", params={"q": "price", "portal": CSO}, actor=ROOT
    )
    assert response.status_code == 409
    assert response.json()["needs_download"] == [CSO]
    assert pxstat.count("ReadCollection") == 0
    # Anonymous users can't make Datasette download a catalog.
    response = await ds.client.get(
        "/-/open-data/pxstat/search.json", params={"q": "price", "portal": CSO, "download": "1"}
    )
    assert response.status_code == 403
    assert pxstat.count("ReadCollection") == 0
    # Once someone agreed, the catalog serves everyone.
    await search(ds, q="price")
    response = await ds.client.get(
        "/-/open-data/pxstat/search.json", params={"q": "price", "portal": CSO}
    )
    assert response.status_code == 200
    assert pxstat.count("ReadCollection") == 1


@pytest.mark.asyncio
async def test_portal_status_without_catalog(ds, pxstat):
    response = await ds.client.get("/-/open-data/pxstat/portal.json", params={"portal": CSO})
    data = response.json()
    assert data["portal"]["api"] == "https://ws.cso.ie"
    assert data["status"]["table_count"] == 0
    subjects = await ds.client.get("/-/open-data/pxstat/subjects.json", params={"portal": CSO})
    assert subjects.json()["themes"] == []
    # Table details read metadata, never the catalog.
    response = await ds.client.get("/-/open-data/pxstat/tables/HPM09.json", params={"portal": CSO})
    assert response.json()["expected_rows"] == 12
    assert pxstat.count("ReadCollection") == 0
