"""The UK's Office for National Statistics in the browser. The browser calls
ONS's APIs directly, so these tests answer those requests with fake ONS
responses."""

from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect
pytest_plugins = ("test_open_data_search",)
pytestmark = pytest.mark.asyncio
SEARCH = "http://localhost/prefix/-/open-data?database=data"
API = "https://api.beta.ons.gov.uk/v1"
ONS = "United Kingdom (ONS)"


def dataset(id, title, edition="time-series", version=67, **extra):
    return {
        "id": id,
        "title": title,
        "description": extra.pop("description", ""),
        "keywords": extra.pop("keywords", []),
        "links": {"latest_version": {"href": f"{API}/datasets/{id}/editions/{edition}/versions/{version}"}},
        **extra,
    }


DATASETS = [
    dataset(
        "cpih01",
        "Consumer Prices Index including owner occupiers' housing costs (CPIH)",
        description="CPIH is the most comprehensive measure of inflation.",
        release_frequency="Monthly",
        last_updated="2026-02-18T09:00:00.000Z",
    ),
    dataset(
        "TS079",
        "Sexual orientation (detailed)",
        edition="2021",
        version=5,
        type="cantabular_flexible_table",
        last_updated="2024-01-15T09:00:00.000Z",
    ),
    # No CSV, or no version: not listed.
    dataset("static-thing", "A static page", type="static"),
    {"id": "no-version", "title": "No version", "links": {}},
]
VERSIONS = {
    "cpih01": {
        "downloads": {"csv": {"href": "https://download.ons.gov.uk/downloads/datasets/cpih01/editions/time-series/versions/67.csv", "size": "4702653"}},
        "dimensions": [{"name": "time"}, {"name": "geography"}, {"name": "aggregate"}],
        "release_date": "2026-02-18T00:00:00.000Z",
    },
    "TS079": {
        "downloads": {"csv": {"href": "https://download.ons.gov.uk/downloads/datasets/TS079/editions/2021/versions/5.csv", "size": "126946"}},
        "dimensions": [{"name": "ltla"}, {"name": "sexual_orientation_9a"}],
        "release_date": "2024-01-15T00:00:00.000Z",
    },
}
OPTIONS = {"time": 457, "geography": 1, "aggregate": 122, "ltla": 331, "sexual_orientation_9a": 9}
SERIES = [
    {"cdid": "CHBF", "dataset_id": "MM23", "title": "RPI: Housing (Jan 1987=100)",
     "uri": "/economy/inflationandpriceindices/timeseries/chbf/mm23", "release_date": "2026-12-16T00:00:00.000Z", "summary": ""},
    {"cdid": "DOBP", "dataset_id": "MM23", "title": "RPI: housing: rent (Jan 1987=100)",
     "uri": "/economy/inflationandpriceindices/timeseries/dobp/mm23", "release_date": "2026-12-16T00:00:00.000Z", "summary": ""},
]


def observations(prefix, count):
    return [{"date": f"{prefix} {i}", "value": "100.0"} for i in range(count)]


SERIES_DATA = {
    "months": observations("1987", 479),
    "quarters": observations("Q", 159),
    "years": observations("Y", 39),
    "description": {"unit": "Index, base year = 100", "releaseDate": "2026-12-16T00:00:00.000Z"},
}


@pytest_asyncio.fixture
async def page(ds):
    calls = []

    async def dispatch(route):
        request = route.request
        url = urlsplit(request.url)
        query = parse_qs(url.query)
        cors = {"Access-Control-Allow-Origin": "*"}
        if request.method == "GET" and url.netloc == "localhost":
            response = await ds.client.request(
                "GET", request.url, avoid_path_rewrites=True, actor={"id": "root"}
            )
            return await route.fulfill(
                status=response.status_code,
                content_type=response.headers.get("content-type"),
                body=response.content,
            )
        if url.netloc == "api.us.socrata.com":
            calls.append(("socrata", query.get("domains")))
            return await route.fulfill(json={"results": [], "resultSetSize": 0}, headers=cors)
        if url.netloc == "api.beta.ons.gov.uk":
            path = url.path.removeprefix("/v1")
            if path == "/datasets":
                calls.append(("list", query["offset"][0]))
                return await route.fulfill(json={"items": DATASETS, "total_count": len(DATASETS)}, headers=cors)
            if path == "/search":
                calls.append(("search", query["q"][0], query["content_type"][0]))
                return await route.fulfill(json={"count": 10932, "items": SERIES}, headers=cors)
            parts = path.split("/")
            if len(parts) == 7 and parts[1] == "datasets":
                calls.append(("version", parts[2]))
                return await route.fulfill(json=VERSIONS[parts[2]], headers=cors)
            if len(parts) == 10 and parts[7] == "dimensions":
                return await route.fulfill(json={"total_count": OPTIONS[parts[8]]}, headers=cors)
        if url.netloc == "www.ons.gov.uk" and url.path.endswith("/data"):
            calls.append(("series", url.path))
            return await route.fulfill(json=SERIES_DATA, headers=cors)
        calls.append(("aborted", request.url))
        await route.abort()

    async with playwright.async_playwright() as p:
        chromium = await p.chromium.launch()
        browser_page = await chromium.new_page()
        await browser_page.route("**/*", dispatch)
        browser_page.calls = calls
        try:
            yield browser_page
        finally:
            await chromium.close()


def import_params(href):
    return parse_qs(href.split("#import-from-url?")[1])


async def test_search_tables(page):
    await page.goto(SEARCH)
    await page.get_by_role("button", name=ONS, exact=True).click()
    await expect(page.get_by_role("button", name=ONS, exact=True)).to_have_attribute("aria-pressed", "true")
    await expect(page.locator("#ods-status")).to_have_text("2 tables in " + ONS)
    await page.fill("#ods-query", "consumer prices")
    await page.press("#ods-query", "Enter")
    await expect(page.locator("#ods-status")).to_have_text("1 table in " + ONS)
    first = page.locator("#ods-results li").first
    await expect(first.locator(".ods-code")).to_have_text("cpih01")
    # The latest version gives the size, and its dimensions the exact rows.
    await expect(first.locator(".ods-meta")).to_contain_text("55,754 rows")
    await expect(first.locator(".ods-meta")).to_contain_text("4.7 MB")
    await expect(first.locator(".ods-meta")).to_contain_text("Monthly")
    params = import_params(await first.locator(".ods-import").get_attribute("href"))
    assert params["url"] == ["https://download.ons.gov.uk/downloads/datasets/cpih01/editions/time-series/versions/67.csv"]
    assert params["format"] == ["csv"]
    assert params["expected_rows"] == ["55754"]
    assert params["table_name"] == ["cpih01_consumer_prices_index_including_owner_occupiers"]
    assert params["metadata.source"] == ["Office for National Statistics"]
    assert params["metadata.source_url"] == ["https://www.ons.gov.uk/datasets/cpih01"]
    assert params["metadata.license"] == ["Open Government Licence v3.0"]
    # The table list is fetched once. Socrata only sees the page's default
    # San Francisco search.
    assert [c for c in page.calls if c[0] == "list"] == [("list", "0")]
    assert [c for c in page.calls if c[0] in ("socrata", "aborted")] == [("socrata", ["data.sf.gov"])]


async def test_browse_newest_first(page):
    await page.goto(SEARCH + "&portal=www.ons.gov.uk")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["cpih01", "TS079"])
    census = page.locator("#ods-results li").nth(1)
    await expect(census.locator(".ods-meta")).to_contain_text("2,979 rows")
    await expect(census.locator(".ods-meta")).to_contain_text("Census 2021")
    await page.select_option("#ods-pxstat-order", "oldest")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["TS079", "cpih01"])
    assert "order=oldest" in page.url
    # "Longest series" is for PxStat only.
    await expect(page.locator('#ods-pxstat-order [value="periods"]')).to_be_hidden()


async def test_pasted_ons_address(page):
    await page.goto(SEARCH)
    await page.fill("#ods-portal", "https://www.ons.gov.uk/economy/inflationandpriceindices")
    await page.press("#ods-portal", "Enter")
    await expect(page.locator("#ods-status")).to_have_text("2 tables in " + ONS)
    await expect(page.locator("#ods-portal")).to_have_value("https://www.ons.gov.uk")
    await page.goto(SEARCH + "&portal=ons.gov.uk&q=census")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["TS079"])
    await expect(page.get_by_role("button", name=ONS, exact=True)).to_have_attribute("aria-pressed", "true")


async def test_time_series(page):
    await page.goto(SEARCH + "&portal=www.ons.gov.uk")
    await page.select_option("#ods-ons-type", "series")
    await expect(page.locator("#ods-status")).to_contain_text("needs keywords")
    assert "type=series" in page.url
    await page.fill("#ods-query", "rpi housing")
    await page.press("#ods-query", "Enter")
    await expect(page.locator("#ods-status")).to_have_text("2 time series in " + ONS)
    first = page.locator("#ods-results li").first
    await expect(first.locator(".ods-code")).to_have_text("CHBF")
    await expect(first.locator(".ods-meta")).to_contain_text("479 rows")
    await expect(first.locator(".ods-meta")).to_contain_text("Monthly (also quarterly, annual)")
    await expect(first.locator(".ods-description")).to_have_text("Index, base year = 100")
    params = import_params(await first.locator(".ods-import").get_attribute("href"))
    assert params["url"] == ["https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/chbf/mm23/data"]
    assert params["format"] == ["json"]
    assert params["json_key"] == ["months"]
    assert params["expected_rows"] == ["479"]
    assert params["type.value"] == ["float"]
    assert params["type.year"] == ["integer"]
    assert params["skip"] == ["label"]
    assert params["metadata.title"] == ["CHBF: RPI: Housing (Jan 1987=100)"]
    assert ("search", "rpi housing", "timeseries") in page.calls
    # The address restores the time series search.
    await page.reload()
    await expect(page.locator("#ods-ons-type")).to_have_value("series")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["CHBF", "DOBP"])


async def test_leaving_ons_resets_its_settings(page):
    await page.goto(SEARCH + "&portal=www.ons.gov.uk&type=series&q=rpi")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["CHBF", "DOBP"])
    await page.get_by_role("button", name="San Francisco").click()
    await expect(page.locator("#ods-status")).to_contain_text("San Francisco")
    assert "type=" not in page.url
    await expect(page.locator(".ods-ons-type")).to_be_hidden()
    await page.go_back()
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["CHBF", "DOBP"])
