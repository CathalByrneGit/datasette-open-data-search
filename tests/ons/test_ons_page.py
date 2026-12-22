"""The search page with ONS, in a browser. Datasette talks to a fake ONS; the
browser talks only to Datasette."""

from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect
pytestmark = pytest.mark.asyncio
SEARCH = "http://localhost/-/open-data?database=data"
ONS = "United Kingdom (ONS)"


@pytest_asyncio.fixture
async def page(ds):
    outside = []

    async def dispatch(route):
        request = route.request
        url = urlsplit(request.url)
        if request.method == "GET" and url.netloc == "localhost":
            response = await ds.client.request("GET", request.url, avoid_path_rewrites=True, actor={"id": "root"})
            return await route.fulfill(
                status=response.status_code,
                content_type=response.headers.get("content-type"),
                body=response.content,
            )
        if url.netloc == "api.us.socrata.com":
            return await route.fulfill(
                json={"results": [], "resultSetSize": 0}, headers={"Access-Control-Allow-Origin": "*"}
            )
        # The browser never contacts ONS: Datasette does.
        outside.append(request.url)
        await route.abort()

    async with playwright.async_playwright() as p:
        chromium = await p.chromium.launch()
        browser_page = await chromium.new_page()
        await browser_page.route("**/*", dispatch)
        browser_page.outside = outside
        try:
            yield browser_page
        finally:
            await chromium.close()


def import_params(href):
    return parse_qs(href.split("#import-from-url?")[1])


async def test_tables_with_topic_and_frequency(page):
    await page.goto(SEARCH)
    await page.get_by_role("button", name=ONS, exact=True).click()
    await expect(page.locator("#ods-status")).to_have_text("3 tables in " + ONS)
    await expect(page.locator(".ods-pxstat-note")).to_contain_text("ONS’s list of 3 tables")
    await expect(page.locator("#ods-pxstat-subject option")).to_have_text(
        ["All topics", "Census 2021 (1)", "Economy (1)", "People, population and community (1)"]
    )
    # Only frequencies that tables have, with counts.
    await expect(page.locator('#ods-pxstat-frequency option[value="M1"]')).to_have_text("Monthly (1)")
    await expect(page.locator('#ods-pxstat-frequency option[value="A1"]')).to_be_hidden()
    await expect(page.locator(".ods-pxstat-names")).to_be_hidden()
    first = page.locator("#ods-results li").first
    await expect(first.locator(".ods-meta")).to_contain_text("55,754 rows")
    await expect(first.locator(".ods-meta")).to_contain_text("4.7 MB")
    # Datasette found the file behind the download link.
    params = import_params(await first.locator(".ods-import").get_attribute("href"))
    assert params["url"] == ["https://static.ons.gov.uk/datasets/cpih01-time-series-v67.csv"]
    assert params["expected_rows"] == ["55754"]
    await page.select_option("#ods-pxstat-subject", "Census 2021")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["TS079"])
    assert "subject=Census+2021" in page.url
    await page.reload()
    await expect(page.locator("#ods-pxstat-subject")).to_have_value("Census 2021")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["TS079"])
    assert page.outside == []


async def test_time_series(page):
    await page.goto(SEARCH + "&portal=ons.gov.uk&type=series&q=rpi+housing")
    await expect(page.locator("#ods-status")).to_have_text("2 time series in " + ONS)
    await expect(page.get_by_role("button", name=ONS, exact=True)).to_have_attribute("aria-pressed", "true")
    # Topic and frequency are for tables.
    await expect(page.locator("#ods-pxstat-subject")).to_be_hidden()
    first = page.locator("#ods-results li").first
    await expect(first.locator(".ods-meta")).to_contain_text("479 rows")
    await expect(first.locator(".ods-meta")).to_contain_text("Monthly (also quarterly, annual)")
    params = import_params(await first.locator(".ods-import").get_attribute("href"))
    assert params["json_key"] == ["months"]
    assert params["expected_rows"] == ["479"]
    assert page.outside == []


async def test_leaving_ons_restores_pxstat_filters(page):
    await page.goto(SEARCH + "&portal=www.ons.gov.uk&subject=Census+2021")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["TS079"])
    await page.get_by_role("button", name="San Francisco").click()
    await expect(page.locator("#ods-status")).to_contain_text("San Francisco")
    assert "subject=" not in page.url and "type=" not in page.url
    await expect(page.locator(".ods-ons-type")).to_be_hidden()
    await expect(page.locator('#ods-pxstat-frequency option[value="A1"]')).to_have_text("Annual")
    await page.go_back()
    await expect(page.locator("#ods-pxstat-subject")).to_have_value("Census 2021")
    await expect(page.locator("#ods-results .ods-code")).to_have_text(["TS079"])
