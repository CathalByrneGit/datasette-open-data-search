"""The search page with PxStat portals, in a browser, against fake PxStat APIs."""

import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

from conftest import ROOT, wait_for_topics
from datasette_open_data_search.pxstat import get_catalogs

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect
SEARCH = "http://localhost/-/open-data?database=data"
US = "api.us.socrata.com"
CONSENT = ".ods-pxstat-consent"
IN_CSO = re.compile(r"^\d+ tables? in Ireland \(CSO\)")


@pytest_asyncio.fixture
async def page(ds, pxstat):
    socrata_calls = []
    browser_api_calls = []

    async def dispatch(route):
        request = route.request
        url = urlsplit(request.url)
        if request.method == "GET" and url.netloc == "localhost":
            response = await ds.client.request(
                "GET", request.url, avoid_path_rewrites=True, actor=ROOT
            )
            return await route.fulfill(
                status=response.status_code,
                content_type=response.headers.get("content-type"),
                body=response.content,
            )
        if url.netloc == US:
            domains = parse_qs(url.query).get("domains")
            # The page opens on San Francisco, upstream's default.
            if domains != ["data.sf.gov"]:
                socrata_calls.append(domains)
            # Socrata knows none of the other hosts used here.
            return await route.fulfill(
                status=404, json={}, headers={"Access-Control-Allow-Origin": "*"}
            )
        if request.method == "POST" and url.path == "/public/api.jsonrpc":
            # Without a catalog, the browser uses PxStat's search API itself.
            payload = json.loads(request.post_data)
            browser_api_calls.append((url.netloc, payload["params"].get("Search")))
            status, body = await pxstat("POST", request.url, payload)
            return await route.fulfill(
                status=status,
                body=body,
                content_type="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
        await route.abort()

    async with playwright.async_playwright() as p:
        chromium = await p.chromium.launch()
        page = await chromium.new_page()
        await page.route("**/*", dispatch)
        page.socrata_calls = socrata_calls
        page.browser_api_calls = browser_api_calls
        try:
            yield page
        finally:
            await chromium.close()
    await wait_for_topics(ds)


async def download(ds, *hosts):
    catalogs = get_catalogs(ds)
    await catalogs.ensure_all([catalogs.known(h) for h in hosts])


@pytest.mark.asyncio
async def test_asks_before_downloading_catalog(page, pxstat):
    await page.goto(SEARCH)
    await page.get_by_role("button", name="Ireland (CSO)").click()
    await expect(page.locator(CONSENT)).to_be_visible()
    await expect(page.locator(CONSENT)).to_contain_text("Search all of Ireland (CSO)?")
    await expect(page.locator("#ods-status")).to_contain_text("needs keywords")
    await page.fill("#ods-query", "price index")
    await page.press("#ods-query", "Enter")
    # Meanwhile PxStat's own search, straight from the browser.
    first = page.locator("#ods-results li").first
    await expect(first.locator(".ods-code")).to_have_text("HPM09")
    await expect(page.locator("#ods-pxstat-subject")).to_be_hidden()
    await expect(first.locator(".ods-meta")).to_contain_text("12 rows")
    href = await first.locator(".ods-import").get_attribute("href")
    params = parse_qs(href.split("#import-from-url?")[1])
    assert params["url"][0] == (
        "https://ws.cso.ie/public/api.restful/PxStat.Data.Cube_API.ReadDataset/HPM09/CSV/1.0/en"
    )
    assert params["table_name"] == ["hpm09_residential_property_price_index"]
    assert params["metadata.license"] == ["CC BY 4.0"]
    assert params["name.TLIST(M1)"] == ["month_code"]
    assert page.browser_api_calls == [("ws.cso.ie", "price index")]
    assert pxstat.count("ReadCollection") == 0
    # Agreeing downloads the catalog and switches to Datasette's search.
    await page.get_by_role("button", name="Download the catalog").click()
    await expect(page.locator("#ods-status")).to_have_text(IN_CSO)
    await expect(page.locator(CONSENT)).to_be_hidden()
    await expect(page.locator("#ods-pxstat-subject")).to_be_visible()
    assert pxstat.count("ReadCollection") == 1


@pytest.mark.asyncio
async def test_declining_keeps_pxstat_search(page, pxstat):
    await page.goto(SEARCH + "&portal=data.cso.ie&q=price")
    await expect(page.locator(CONSENT)).to_be_visible()
    await page.get_by_role("button", name="No, use PxStat’s search").click()
    await expect(page.locator(CONSENT)).to_be_hidden()
    await expect(page.locator("#ods-results .ods-code").first).to_be_visible()
    # The choice is remembered, with a way back.
    await page.reload()
    await expect(page.locator("#ods-results .ods-code").first).to_be_visible()
    await expect(page.locator(CONSENT)).to_be_hidden()
    again = page.get_by_role("button", name="Download the full catalog")
    await expect(again).to_be_visible()
    assert pxstat.count("ReadCollection") == 0
    await again.click()
    await expect(page.locator("#ods-status")).to_have_text(IN_CSO)
    await expect(page.locator("#ods-pxstat-frequency")).to_be_visible()
    assert pxstat.count("ReadCollection") == 1


@pytest.mark.asyncio
async def test_failed_download_falls_back(page, pxstat):
    pxstat.fail_collection = True
    await page.goto(SEARCH + "&portal=data.cso.ie&q=price")
    await page.get_by_role("button", name="Download the catalog").click()
    await expect(page.locator(".ods-pxstat-note")).to_contain_text("returned HTTP 503")
    await expect(page.locator("#ods-results .ods-code").first).to_be_visible()
    await expect(page.locator(CONSENT)).to_be_visible()


@pytest.mark.asyncio
async def test_downloaded_catalog_is_used_without_asking(page, ds):
    await download(ds, "data.cso.ie")
    await page.goto(SEARCH)
    await page.get_by_role("button", name="Ireland (CSO)").click()
    await expect(page.locator("#ods-status")).to_contain_text("tables in Ireland (CSO)")
    await expect(page.locator(CONSENT)).to_be_hidden()
    assert page.browser_api_calls == []
    assert page.socrata_calls == []


@pytest.mark.asyncio
async def test_filters_reset_when_portal_changes(page, ds):
    await download(ds, "data.cso.ie", "data.nisra.gov.uk")
    await page.goto(SEARCH + "&portal=data.cso.ie&frequency=M1")
    await expect(page.locator("#ods-status")).to_contain_text("in Ireland (CSO)")
    await expect(page.locator("#ods-pxstat-frequency")).to_have_value("M1")
    await page.get_by_role("button", name="Northern Ireland (NISRA)").click()
    await expect(page.locator("#ods-status")).to_contain_text("in Northern Ireland (NISRA)")
    await expect(page.locator("#ods-pxstat-frequency")).to_have_value("")
    await expect(page.locator("#ods-pxstat-names")).to_be_hidden()
    await page.get_by_role("button", name="Chicago").click()
    await expect(page.locator(".ods-pxstat")).to_be_hidden()
    assert "frequency" not in page.url


@pytest.mark.asyncio
async def test_pasted_url_found_to_be_pxstat(page):
    await page.goto(SEARCH)
    await page.fill("#ods-portal", "https://data.example.org/")
    await page.fill("#ods-query", "fish")
    await page.press("#ods-query", "Enter")
    await expect(page.locator("#ods-results .ods-code")).to_have_text("EX01")
    assert page.socrata_calls == [["data.example.org"]]
    assert page.browser_api_calls == [("ws.example.org", "fish")]
    href = await page.locator(".ods-import").get_attribute("href")
    assert parse_qs(href.split("#import-from-url?")[1])["metadata.license"] == ["Example Copyright"]
    await expect(page.locator(".ods-recent")).to_contain_text("data.example.org")
    # Next time the browser knows it is PxStat and skips Socrata.
    await page.goto(SEARCH + "&portal=data.example.org&q=fish")
    await expect(page.locator("#ods-results .ods-code")).to_have_text("EX01")
    assert len(page.socrata_calls) == 1


@pytest.mark.asyncio
async def test_pasted_url_that_is_neither(page):
    await page.goto(SEARCH + "&portal=nothing.example")
    await expect(page.locator(".ods-error")).to_contain_text(
        "No Socrata or PxStat portal found for nothing.example"
    )
    await expect(page.locator(".ods-recent")).to_be_hidden()


@pytest.mark.asyncio
async def test_ons_hides_the_question(page):
    await page.goto(SEARCH)
    await page.get_by_role("button", name="Ireland (CSO)").click()
    await expect(page.locator(CONSENT)).to_be_visible()
    # ONS needs no question. Datasette can't reach it here.
    await page.get_by_role("button", name="United Kingdom (ONS)").click()
    await expect(page.locator("#ods-status")).to_contain_text("Could not reach ONS")
    await expect(page.locator(CONSENT)).to_be_hidden()
    await expect(page.locator(".ods-ons-type")).to_be_visible()
    await page.get_by_role("button", name="Ireland (CSO)").click()
    await expect(page.locator(CONSENT)).to_be_visible()
    await expect(page.locator(".ods-ons-type")).to_be_hidden()
    await expect(page.locator("#ods-pxstat-subject")).to_be_hidden()
