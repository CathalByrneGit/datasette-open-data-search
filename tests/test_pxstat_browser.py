"""PxStat portals in the browser. The browser calls PxStat's APIs directly,
so these tests answer those requests with fake PxStat responses."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect
pytest_plugins = ("test_open_data_search",)
pytestmark = pytest.mark.asyncio
SEARCH = "http://localhost/prefix/-/open-data?database=data"
US = "api.us.socrata.com"


def result(code, title, frequency="TLIST(M1)", periods=("2005 January", "2026 October")):
    return {
        "MtrCode": code,
        "MtrTitle": title,
        "FrqCode": frequency,
        "FrqValue": "Month",
        "period": list(periods),
        "classification": [{"ClsCode": "C1", "ClsValue": "Type of Residential Property"}],
        "SbjValue": "Prices",
        "PrcValue": "House Prices",
        "RlsLiveDatetimeFrom": "2026-12-16T11:00:00",
        "CprValue": "Example Copyright",
    }


SEARCH_RESULTS = [
    # PxStat's own ranking puts a weak match first.
    result("CPM24", "Consumer Price Index"),
    result("HPM09", "Residential Property Price Index"),
    result("RIA02", "Rent Index"),
]
METADATA = {
    "id": ["STATISTIC", "TLIST(M1)", "C02803V03373"],
    "size": [2, 262, 40],
    "role": {"metric": ["STATISTIC"], "time": ["TLIST(M1)"]},
    "dimension": {
        "STATISTIC": {"label": "Statistic"},
        "TLIST(M1)": {"label": "Month"},
        "C02803V03373": {"label": "Type of Residential Property"},
    },
}


@pytest_asyncio.fixture
async def page(ds):
    calls = []

    async def dispatch(route):
        request = route.request
        url = urlsplit(request.url)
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
        if url.netloc == US:
            calls.append(("socrata", parse_qs(url.query).get("domains")))
            return await route.fulfill(status=404, json={}, headers=cors)
        if request.method == "POST" and url.path == "/public/api.jsonrpc":
            payload = json.loads(request.post_data)
            calls.append((url.netloc, request.headers.get("content-type"), payload["params"]))
            matches = [r for r in SEARCH_RESULTS if url.netloc == "ws.cso.ie"]
            if url.netloc == "ws.example.org":
                matches = [result("EX01", "Example fish catch", "TLIST(A1)", ["2020"])]
            return await route.fulfill(json={"jsonrpc": "2.0", "result": matches}, headers=cors)
        if url.path.endswith("/PxStat.Config.Config_API.Ping") and url.netloc == "ws.example.org":
            calls.append((url.netloc, "ping"))
            return await route.fulfill(json={"jsonrpc": "2.0", "result": "success"}, headers=cors)
        if "/PxStat.Data.Cube_API.ReadMetadata/" in url.path:
            calls.append((url.netloc, "metadata"))
            return await route.fulfill(json=METADATA, headers=cors)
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


async def test_search_featured_portal_in_browser(page):
    await page.goto(SEARCH + "&portal=data.cso.ie")
    await expect(page.locator("#ods-status")).to_contain_text("needs keywords")
    await page.fill("#ods-query", "property price index")
    await page.press("#ods-query", "Enter")
    codes = page.locator("#ods-results .ods-code")
    # Titles with more of the words come first.
    await expect(codes).to_have_text(["HPM09", "CPM24", "RIA02"])
    first = page.locator("#ods-results li").first
    await expect(first.locator(".ods-meta")).to_contain_text("20,960 rows")
    await expect(first.locator(".ods-meta")).to_contain_text("Monthly")
    href = await first.locator(".ods-import").get_attribute("href")
    params = parse_qs(href.split("#import-from-url?")[1])
    assert params["url"] == [
        "https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/HPM09/CSV/1.0/en"
    ]
    assert params["table_name"] == ["hpm09_residential_property_price_index"]
    assert params["expected_rows"] == ["20960"]
    assert params["metadata.source"] == ["Central Statistics Office, Ireland (PxStat)"]
    assert params["metadata.source_url"] == ["https://data.cso.ie/table/HPM09"]
    assert params["metadata.license"] == ["CC BY 4.0"]
    assert params["name.Statistic Label"] == ["statistic"]
    assert params["name.TLIST(M1)"] == ["month_code"]
    assert params["name.C02803V03373"] == ["type_of_residential_property_code"]
    await page.uncheck("#ods-pxstat-names")
    assert "name." not in await first.locator(".ods-import").get_attribute("href")
    search_calls = [c for c in page.calls if c[0] == "ws.cso.ie" and c[1] != "metadata"]
    # A plain-text body avoids a CORS preflight.
    assert search_calls == [
        ("ws.cso.ie", "text/plain;charset=UTF-8", {"LngIsoCode": "en", "Search": "property price index"})
    ]
    assert not [c for c in page.calls if c[0] == "socrata" and c[1] != ["data.sf.gov"]]


async def test_sort_and_page_without_searching_again(page):
    await page.goto(SEARCH + "&portal=data.cso.ie&q=index&order=code")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["CPM24", "HPM09", "RIA02"])
    await page.select_option("#ods-pxstat-order", "title")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["CPM24", "RIA02", "HPM09"])
    assert "order=title" in page.url
    assert len([c for c in page.calls if c[0] == "ws.cso.ie" and c[1] != "metadata"]) == 1


async def test_nisra_has_no_friendly_names(page):
    await page.goto(SEARCH + "&portal=data.nisra.gov.uk&q=index")
    await expect(page.locator("#ods-status")).to_contain_text("Northern Ireland (NISRA)")
    await expect(page.locator("#ods-pxstat-names")).to_be_hidden()


async def test_pasted_api_address_found_to_be_pxstat(page):
    await page.goto(SEARCH)
    await page.fill("#ods-portal", "ws.example.org")
    await page.fill("#ods-query", "fish")
    await page.press("#ods-query", "Enter")
    await expect(page.locator(".ods-error")).to_contain_text("No Socrata portal found for ws.example.org")
    # The browser contacts the pasted host only when asked.
    assert ("ws.example.org", "ping") not in page.calls
    await page.get_by_role("button", name="Check for a PxStat API").click()
    await expect(page.locator("#ods-results .ods-code")).to_have_text("EX01")
    assert ("socrata", ["ws.example.org"]) in page.calls
    assert ("ws.example.org", "ping") in page.calls
    href = await page.locator(".ods-import").get_attribute("href")
    params = parse_qs(href.split("#import-from-url?")[1])
    assert params["metadata.license"] == ["Example Copyright"]
    assert "metadata.source_url" not in params
    await expect(page.locator(".ods-recent")).to_contain_text("ws.example.org")
    # Next time the browser knows it and goes straight to PxStat.
    socrata = len([c for c in page.calls if c[0] == "socrata"])
    await page.goto(SEARCH + "&portal=ws.example.org&q=fish")
    await expect(page.locator("#ods-results .ods-code")).to_have_text("EX01")
    assert len([c for c in page.calls if c[0] == "socrata"]) == socrata


async def test_featured_api_address_means_that_portal(page):
    await page.goto(SEARCH + "&portal=ws.cso.ie&q=rent")
    await expect(page.locator("#ods-status")).to_contain_text("in Ireland (CSO)")
    await expect(page.locator("#ods-pxstat-names")).to_be_visible()


async def test_neither_socrata_nor_pxstat(page):
    await page.goto(SEARCH + "&portal=nothing.example")
    await page.get_by_role("button", name="Check for a PxStat API").click()
    await expect(page.locator(".ods-error")).to_contain_text(
        "No PxStat API found at nothing.example either"
    )
    await expect(page.locator(".ods-recent")).to_be_hidden()
