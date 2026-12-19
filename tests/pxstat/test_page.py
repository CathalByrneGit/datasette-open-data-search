"""The search page with PxStat portals, in a browser, against fake PxStat APIs."""

from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

from conftest import ROOT, wait_for_topics

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect
SEARCH = "http://localhost/-/open-data?database=data"
US = "api.us.socrata.com"


@pytest_asyncio.fixture
async def page(ds):
    socrata_calls = []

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
            # Socrata knows none of the hosts used here.
            domains = parse_qs(url.query).get("domains")
            # The page opens on San Francisco, upstream's default.
            if domains != ["data.sf.gov"]:
                socrata_calls.append(domains)
            return await route.fulfill(
                status=404, json={}, headers={"Access-Control-Allow-Origin": "*"}
            )
        # The browser never contacts PxStat portals: Datasette does.
        await route.abort()

    async with playwright.async_playwright() as p:
        chromium = await p.chromium.launch()
        page = await chromium.new_page()
        await page.route("**/*", dispatch)
        page.socrata_calls = socrata_calls
        try:
            yield page
        finally:
            await chromium.close()
    await wait_for_topics(ds)


@pytest.mark.asyncio
async def test_search_featured_pxstat_portal(page):
    await page.goto(SEARCH)
    await page.get_by_role("button", name="Ireland (CSO)").click()
    await expect(page.locator("#ods-status")).to_contain_text("tables in Ireland (CSO)")
    await expect(page.locator(".ods-pxstat")).to_be_visible()
    assert "portal=data.cso.ie" in page.url
    await page.fill("#ods-query", "property price")
    await page.press("#ods-query", "Enter")
    first = page.locator("#ods-results li").first
    await expect(first.locator(".ods-code")).to_have_text("HPM09")
    # Metadata adds the row count and, for the CSO, friendly column names.
    await expect(first.locator(".ods-meta")).to_contain_text("12 rows")
    href = await first.locator(".ods-import").get_attribute("href")
    params = parse_qs(href.split("#import-from-url?")[1])
    assert params["url"][0].endswith("/HPM09/CSV/1.0/en")
    assert params["expected_rows"] == ["12"]
    assert params["name.TLIST(M1)"] == ["month_code"]
    assert params["metadata.license"] == ["CC BY 4.0"]
    await page.uncheck("#ods-pxstat-names")
    href = await first.locator(".ods-import").get_attribute("href")
    assert "name." not in href
    # Featured PxStat portals never go to Socrata.
    assert page.socrata_calls == []


@pytest.mark.asyncio
async def test_filters_reset_when_portal_changes(page):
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
    await page.press("#ods-portal", "Enter")
    await expect(page.locator("#ods-status")).to_contain_text("1 table in data.example.org")
    await expect(page.locator("#ods-results .ods-code")).to_have_text("EX01")
    assert page.socrata_calls == [["data.example.org"]]
    await expect(page.locator(".ods-recent")).to_contain_text("data.example.org")
    # Next time the browser knows it is PxStat and skips Socrata.
    await page.goto(SEARCH + "&portal=data.example.org")
    await expect(page.locator("#ods-results .ods-code")).to_have_text("EX01")
    assert len(page.socrata_calls) == 1


@pytest.mark.asyncio
async def test_pasted_url_that_is_neither(page):
    await page.goto(SEARCH + "&portal=nothing.example")
    await expect(page.locator(".ods-error")).to_contain_text(
        "No Socrata or PxStat portal found for nothing.example"
    )
    await expect(page.locator(".ods-recent")).to_be_hidden()
