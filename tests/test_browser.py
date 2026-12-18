"""Run with uv run --with playwright python -m pytest tests/test_browser.py."""

import re
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

playwright = pytest.importorskip("playwright.async_api")
expect = playwright.expect
pytest_plugins = ("test_open_data_search",)
pytestmark = pytest.mark.asyncio
SEARCH = "http://localhost/prefix/-/open-data"
SF = "data.sf.gov"
US = "api.us.socrata.com"
AUSTIN = "data.austintexas.gov"
PORTALS = "datasette-open-data-search.portals"


def dataset(domain=SF, key="yitu-d5am", name="Film locations"):
    return {
        "metadata": {"domain": domain},
        "resource": {"id": key, "name": name, "type": "dataset"},
    }


@pytest_asyncio.fixture
async def browser(ds):
    replies, calls, unexpected = [], [], []
    counts = {}

    async def dispatch(route):
        request = route.request
        url = urlsplit(request.url)
        if request.method == "GET" and url.netloc == "localhost":
            response = await ds.client.request(
                "GET", request.url, avoid_path_rewrites=True, actor={"id": "root"}
            )
            return await route.fulfill(
                status=response.status_code,
                content_type=response.headers.get("content-type"),
                body=response.content,
            )
        if (
            request.method == "GET"
            and url.scheme == "https"
            and url.netloc == US
            and url.path == "/api/catalog/v1"
            and replies
        ):
            calls.append((url.netloc, parse_qs(url.query)))
            reply = replies.pop(0)
            return await route.fulfill(
                status=reply if isinstance(reply, int) else 200,
                json=reply,
                headers={"Access-Control-Allow-Origin": "*"},
            )
        if (
            request.method == "GET"
            and url.scheme == "https"
            and (url.netloc, url.path) in counts
            and parse_qs(url.query) == {"$select": ["count(*)"]}
        ):
            reply = counts[url.netloc, url.path]
            return await route.fulfill(
                status=reply if isinstance(reply, int) else 200,
                json=reply,
                headers={"Access-Control-Allow-Origin": "*"},
            )
        # Includes accidental previews, CSV downloads or unverified hosts.
        unexpected.append(request.url)
        await route.abort()

    async with playwright.async_playwright() as p:
        chromium = await p.chromium.launch()
        page = await chromium.new_page()
        counts[AUSTIN, "/resource/yitu-d5am.json"] = [{"count": "83"}]
        counts[SF, "/resource/yitu-d5am.json"] = [{"count": "2214"}]
        counts[SF, "/resource/zero-0000.json"] = [{"count": "0"}]
        counts[SF, "/resource/only-0001.json"] = [{"count": 1}]
        counts[SF, "/resource/fail-0002.json"] = 429
        counts[SF, "/resource/null-0003.json"] = [{"count": None}]
        counts[SF, "/resource/huge-0004.json"] = [{"count": "9007199254740992"}]
        page.set_default_timeout(4000)
        await page.route("**/*", dispatch)
        yield page, replies, calls
        await chromium.close()
        assert not unexpected


async def test_datasette_selects(browser, ds):
    page, replies, _ = browser
    ds.add_memory_database("extra", name="extra")
    replies.append({"resultSetSize": 0, "results": []})
    await page.goto(SEARCH + "?database=data")
    for name in ("New table in", "Search in", "Sort by"):
        select = page.get_by_role("combobox", name=name)
        await expect(select).to_have_css("appearance", "none")
        await expect(select).to_have_css(
            "background-image", re.compile("image/svg\\+xml")
        )
    for width in (390, 1024):
        await page.set_viewport_size({"width": width, "height": 800})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        scope = await page.locator("#ods-scope").bounding_box()
        query = await page.locator("#ods-query").bounding_box()
        assert scope["height"] == query["height"]


@pytest.mark.parametrize("table", [None, "cities"])
async def test_import_dialog(browser, table):
    page, replies, calls = browser
    item = dataset(name="Cafés & parks")
    item["resource"]["columns_field_name"] = [
        "name",
        "location",
        ":@computed_region_abc",
    ]
    item["link"] = item["permalink"] = "https://unrelated.example/"
    item["resource"]["description"] = '<img src="https://unrelated.example/image">'
    replies.append(
        {
            "resultSetSize": 3,
            "results": [dataset("other.example"), dataset(key="../bad"), item],
        }
    )
    await page.goto(SEARCH + "?database=data" + ("&table=cities" if table else ""))
    await expect(page.locator("#ods-results li")).to_have_count(1)
    await expect(page.locator(".ods-meta")).to_contain_text("2,214 rows  ·  2 columns")
    await expect(page.locator("#ods-pagination")).to_be_hidden()
    await expect(page.locator(".ods-source")).to_have_attribute(
        "href", "https://data.sf.gov/d/yitu-d5am"
    )
    await expect(page.locator("#ods-results a[target]")).to_have_count(0)
    await expect(page.locator("#ods-results img")).to_have_count(0)
    link = page.get_by_role("link", name="Import Cafés & parks")
    href = urlsplit(await link.get_attribute("href"))
    assert href.path == "/prefix/data" + ("/cities" if table else "")
    export = "https://data.sf.gov/api/v3/views/yitu-d5am/export.csv"
    params = {
        "url": [export],
        "format": ["csv"],
        "expected_rows": ["2214"],
        "metadata.source_url": ["https://data.sf.gov/d/yitu-d5am"],
        "metadata.source": ["Cafés & parks"],
    }
    if not table:
        params["table_name"] = ["cafes_parks"]
    assert href.fragment.startswith("import-from-url?")
    assert parse_qs(href.fragment.split("?", 1)[1]) == params
    script = files("datasette_import_from_url").joinpath("static/import.js")
    if "#import-from-url" not in script.read_text():
        pytest.skip("Install datasette-import-from-url with fragment support")
    await link.click()
    dialog = page.get_by_role("dialog", name="Import from URL")
    await expect(dialog.get_by_label("URL", exact=True)).to_have_value(export)
    await expect(dialog.get_by_label("Format")).to_have_value("csv")
    assert len(calls) == 1


async def test_row_counts_are_optional(browser):
    page, replies, _ = browser
    keys = ["zero-0000", "only-0001", "fail-0002", "null-0003", "huge-0004"]
    replies.append(
        {"resultSetSize": len(keys), "results": [dataset(key=key) for key in keys]}
    )
    await page.goto(SEARCH)
    links = page.locator(".ods-import")
    await expect(links).to_have_count(len(keys))
    await expect(page.locator(".ods-meta")).to_have_text(
        ["0 rows", "1 row", "", "", ""]
    )
    for link, expected in zip(await links.all(), [None, ["1"], None, None, None]):
        fragment = urlsplit(await link.get_attribute("href")).fragment
        assert parse_qs(fragment.split("?", 1)[1]).get("expected_rows") == expected
    await expect(page.locator(".ods-error")).to_have_count(0)


async def test_search_and_page_through_results(browser):
    page, replies, calls = browser
    replies.extend(
        [
            {"resultSetSize": 0, "results": []},
            {"resultSetSize": 11, "results": [dataset()]},
            {"resultSetSize": 11, "results": [dataset(name="Page two")]},
            429,
        ]
    )
    await page.goto(SEARCH)
    await expect(page.locator("#ods-status")).to_contain_text("No datasets")
    await page.get_by_label("Portal URL").fill(
        "https://data.sfgov.org/browse?private=1#test"
    )
    await page.get_by_label("Search datasets").fill("film & TV")
    await page.get_by_role("button", name="Search", exact=True).click()
    await expect(page.locator(".ods-source")).to_have_text("Film locations")
    assert calls[-1] == (
        US,
        {
            "domains": [SF],
            "search_context": [SF],
            "only": ["datasets"],
            "q": ["film & TV"],
            "limit": ["10"],
            "offset": ["0"],
        },
    )
    assert "private" not in page.url
    await page.get_by_role("button", name="Next").click()
    await expect(page.locator(".ods-source")).to_have_text("Page two")
    assert calls[-1][1]["offset"] == ["10"]
    await expect(page.get_by_role("button", name="Next")).to_be_disabled()
    await page.get_by_role("button", name="Seattle").click()
    await expect(page.locator("#ods-status")).to_contain_text("Too many searches")
    assert calls[-1][1]["domains"] == ["data.seattle.gov"]
    await expect(page.locator(".ods-import")).to_have_count(0)


async def test_unknown_portal_does_not_retry_other_catalogs(browser):
    page, replies, calls = browser
    replies.append(404)
    await page.goto(SEARCH + "?portal=unknown.example")
    await expect(page.locator(".ods-error")).to_contain_text("unknown.example")
    assert [host for host, _ in calls] == [US]


async def test_catalog_sort_and_history(browser):
    page, replies, calls = browser
    item = dataset()
    item["resource"].update(
        createdAt="2020-06-15T10:00:00Z",
        data_updated_at="2024-06-15T10:00:00Z",
        updatedAt="2025-06-15T10:00:00Z",
        page_views={"page_views_total": 12345, "page_views_last_week": 1},
    )
    replies.extend(
        {
            "resultSetSize": 35,
            "results": [dict(item, resource=dict(item["resource"], name=name))],
        }
        for name in (
            "Default",
            "Latest",
            "Page two",
            "Reverse",
            "Restored",
            "Week",
            "Created",
        )
    )
    await page.goto(SEARCH + "?database=data&table=cities&order=unsupported&page=3")
    sort = page.get_by_role("combobox", name="Sort by")
    selected = sort.locator("option:checked")
    title = page.locator(".ods-source")
    meta = page.locator(".ods-meta")
    await expect(title).to_have_text("Default")
    await expect(selected).to_have_text("Most viewed (default)")
    await expect(meta).to_contain_text("12,345 views")
    assert calls[-1][1]["offset"] == ["20"]
    assert "order" not in calls[-1][1]

    await sort.select_option(label="Recently updated")
    await expect(title).to_have_text("Latest")
    await expect(meta).to_contain_text("2025")
    assert calls[-1][1]["order"] == ["updatedAt"]
    assert calls[-1][1]["offset"] == ["0"]
    params = parse_qs(urlsplit(page.url).query)
    assert params["order"] == ["updatedAt"]
    assert params["table"] == ["cities"] and "page" not in params

    await page.get_by_role("button", name="Next").click()
    await expect(title).to_have_text("Page two")
    assert calls[-1][1]["order"] == ["updatedAt"]
    assert calls[-1][1]["offset"] == ["10"]
    second_page = page.url

    await sort.select_option(label="Name (Z–A)")
    await expect(title).to_have_text("Reverse")
    assert calls[-1][1]["order"] == ["name DESC"]
    assert calls[-1][1]["offset"] == ["0"]
    await page.go_back()
    await expect(title).to_have_text("Restored")
    await expect(sort).to_have_value("updatedAt")
    assert page.url == second_page
    assert calls[-1][1]["offset"] == ["10"]

    await page.goto(SEARCH + "?q=film&order=page_views_last_week")
    await expect(title).to_have_text("Week")
    await expect(meta).to_contain_text("1 view last week")
    await expect(sort).to_have_value("page_views_last_week")
    assert calls[-1][1]["q"] == ["film"]
    assert calls[-1][1]["order"] == ["page_views_last_week"]

    await sort.select_option(label="Oldest first")
    await expect(title).to_have_text("Created")
    await expect(meta).to_contain_text("Created")
    await expect(meta).to_contain_text("2020")
    assert calls[-1][1]["order"] == ["createdAt ASC"]


async def test_catalog_sort_default_changes_with_search(browser):
    page, replies, calls = browser
    replies.extend(
        {"resultSetSize": 1, "results": [dataset(name=name)]}
        for name in ("Start", "Query", "Views", "Reset")
    )
    await page.goto(SEARCH)
    title = page.locator(".ods-source")
    sort = page.get_by_role("combobox", name="Sort by")
    await expect(title).to_have_text("Start")
    await page.get_by_label("Search datasets").fill("film")
    await page.get_by_role("button", name="Search", exact=True).click()
    await expect(title).to_have_text("Query")
    await expect(sort.locator("option:checked")).to_have_text("Relevance (default)")
    assert "order" not in calls[-1][1]
    await sort.select_option(label="Most viewed all time")
    await expect(title).to_have_text("Views")
    assert calls[-1][1]["order"] == ["page_views_total"]
    await sort.select_option(label="Relevance (default)")
    await expect(title).to_have_text("Reset")
    assert "order" not in calls[-1][1]
    assert "order" not in parse_qs(urlsplit(page.url).query)


async def test_region_sort_page_and_history(browser):
    page, replies, calls = browser
    replies.extend(
        {"resultSetSize": 23, "results": [dataset(name=name)]}
        for name in ("SF", "US", "Sorted", "Next page", "Previous page")
    )
    await page.goto(SEARCH + "?database=data&table=cities&portal=data.sf.gov&q=parking")
    scope = page.locator("#ods-scope")
    title = page.locator(".ods-source")
    await expect(title).to_have_text("SF")
    await expect(scope).to_have_value("portal")
    await expect(scope.locator("option")).to_have_text(["One portal", "US catalog"])
    await scope.select_option("us")
    await expect(title).to_have_text("US")
    await page.locator("#ods-order").select_option("updatedAt")
    await expect(title).to_have_text("Sorted")
    await page.get_by_role("button", name="Next").click()
    await expect(title).to_have_text("Next page")
    assert parse_qs(urlsplit(page.url).query) == {
        "database": ["data"],
        "table": ["cities"],
        "region": ["us"],
        "q": ["parking"],
        "order": ["updatedAt"],
        "page": ["2"],
    }
    await page.go_back()
    await expect(title).to_have_text("Previous page")
    await expect(scope).to_have_value("us")
    assert [host for host, _ in calls] == [US] * 5
    for _, params in calls[1:]:
        assert "domains" not in params and "search_context" not in params
        assert params["only"] == ["datasets"] and params["q"] == ["parking"]
    assert calls[-2][1]["offset"] == ["10"]
    assert calls[-1][1]["offset"] == ["0"]
    assert calls[-1][1]["order"] == ["updatedAt"]


async def saved_portals(page):
    return await page.evaluate(
        "key => JSON.parse(localStorage.getItem(key) || '[]')", PORTALS
    )


async def test_region_uses_each_verified_result_host(browser):
    page, replies, calls = browser
    # The same dataset ID on two portals must still request separate counts.
    items = [dataset(), dataset(AUSTIN, name="Vehicles")]
    items += [
        dataset(host)
        for host in (None, "localhost", "user@example.org", "bad.example/path")
    ]
    items.append(dataset(AUSTIN, key="bad"))
    replies.append({"resultSetSize": len(items), "results": items})
    await page.goto(SEARCH + "?region=us&database=data&table=cities")
    await expect(page.locator(".ods-domain")).to_have_text([SF, AUSTIN])
    await expect(page.locator(".ods-meta")).to_have_text(["2,214 rows", "83 rows"])
    assert calls[0][0] == US
    assert await saved_portals(page) == []
    for item, host, count in zip(
        await page.locator("#ods-results li").all(), [SF, AUSTIN], [2214, 83]
    ):
        source = f"https://{host}/d/yitu-d5am"
        await expect(item.locator(".ods-source")).to_have_attribute("href", source)
        href = urlsplit(await item.locator(".ods-import").get_attribute("href"))
        assert href.path == "/prefix/data/cities"
        params = parse_qs(href.fragment.split("?", 1)[1])
        assert params["url"] == [f"https://{host}/api/v3/views/yitu-d5am/export.csv"]
        assert params["metadata.source_url"] == [source]
        assert params["expected_rows"] == [str(count)]
        assert "table_name" not in params


@pytest.mark.parametrize("choice", ["domain", "import", "source"])
async def test_remember_portal_chosen_in_region(browser, choice):
    page, replies, calls = browser
    replies.append({"resultSetSize": 1, "results": [dataset(AUSTIN)]})
    await page.goto(SEARCH + "?region=us&q=vehicles")
    await expect(page.locator(".ods-domain")).to_be_visible()
    assert await saved_portals(page) == []
    if choice == "domain":
        replies.append(
            {"resultSetSize": 1, "results": [dataset(AUSTIN, name="Vehicles")]}
        )
        await page.locator(".ods-domain").click()
        await expect(page.locator(".ods-source")).to_have_text("Vehicles")
        await expect(page.locator("#ods-scope")).to_have_value("portal")
        params = parse_qs(urlsplit(page.url).query)
        assert params["portal"] == [AUSTIN] and "region" not in params
        assert calls[-1][1]["domains"] == calls[-1][1]["search_context"] == [AUSTIN]
    else:
        source = f"https://{AUSTIN}/d/yitu-d5am"
        await page.route(source, lambda route: route.fulfill(body="Portal"))
        await page.locator(".ods-" + choice).click()
        if choice == "source":
            await expect(page).to_have_url(source)
        else:
            await expect(page).to_have_url(re.compile(r"#import-from-url\?"))
    replies.append({"resultSetSize": 1, "results": [dataset()]})
    await page.goto(SEARCH)
    await expect(page.locator(".ods-source")).to_have_text("Film locations")
    assert await saved_portals(page) == [AUSTIN]
    await expect(page.locator(".ods-recent button[data-domain]")).to_have_text(AUSTIN)


async def test_custom_portal_remembers_only_host_and_can_forget(browser):
    page, replies, calls = browser
    empty = {"resultSetSize": 0, "results": []}
    results = {"resultSetSize": 1, "results": [dataset(AUSTIN, name="Vehicles")]}
    replies.extend([empty, 404, results, empty, results, empty])
    await page.goto(SEARCH)
    await expect(page.locator("#ods-status")).to_contain_text("No datasets")
    portal = page.get_by_label("Portal URL")
    submit = page.get_by_role("button", name="Search", exact=True)
    await portal.fill("unknown.example")
    await submit.click()
    await expect(page.locator(".ods-error")).to_be_visible()
    assert await saved_portals(page) == []
    await portal.fill(f"https://{AUSTIN}/catalog?private=secret#fragment")
    await submit.click()
    await expect(page.locator(".ods-source")).to_have_text("Vehicles")
    assert await saved_portals(page) == [AUSTIN]
    await page.get_by_role("button", name="San Francisco").click()
    await expect(page.locator("#ods-status")).to_contain_text("No datasets")
    recent = page.locator(".ods-recent button[data-domain]")
    await recent.click()
    await expect(page.locator(".ods-source")).to_have_text("Vehicles")
    assert calls[-1][1]["domains"] == [AUSTIN]
    assert await saved_portals(page) == [AUSTIN]
    await page.get_by_role("button", name="Forget " + AUSTIN).click()
    await expect(recent).to_have_count(0)
    await page.goto(SEARCH)
    await expect(page.locator("#ods-status")).to_contain_text("No datasets")
    assert await saved_portals(page) == []
    await expect(recent).to_have_count(0)


async def test_blocked_storage_does_not_break_search(browser):
    page, replies, _ = browser
    await page.add_init_script(
        """Object.defineProperty(window, 'localStorage', {
            get() { throw new DOMException('Storage unavailable', 'SecurityError'); }
        })"""
    )
    replies.extend(
        [
            {"resultSetSize": 0, "results": []},
            {"resultSetSize": 1, "results": [dataset(AUSTIN)]},
        ]
    )
    await page.goto(SEARCH)
    await expect(page.locator("#ods-status")).to_contain_text("No datasets")
    await page.get_by_label("Portal URL").fill(AUSTIN)
    await page.get_by_role("button", name="Search", exact=True).click()
    await expect(page.locator(".ods-source")).to_have_text("Film locations")
    await expect(page.locator(".ods-import")).to_be_visible()


async def test_catalog_failure_allows_switching_to_portal(browser):
    page, replies, calls = browser
    replies.extend([503, {"resultSetSize": 1, "results": [dataset()]}])
    await page.goto(SEARCH + "?region=us&q=film")
    await expect(page.locator(".ods-error")).to_contain_text("503")
    await expect(page.get_by_label("Portal URL")).to_be_hidden()
    await page.locator("#ods-scope").select_option("portal")
    await expect(page.locator(".ods-source")).to_have_text("Film locations")
    assert [host for host, _ in calls] == [US, US]
    assert calls[-1][1]["domains"] == [SF]
    assert calls[-1][1]["q"] == ["film"]
    await expect(page.locator(".ods-error")).to_have_count(0)


async def test_recent_portals_ignore_duplicates_and_invalid_hosts(browser):
    page, replies, calls = browser
    replies.extend([{"resultSetSize": 0, "results": []}] * 2)
    await page.goto(SEARCH)
    await expect(page.locator("#ods-status")).to_contain_text("No datasets")
    await page.evaluate(
        "([key, hosts]) => localStorage.setItem(key, JSON.stringify(hosts))",
        [PORTALS, [SF, AUSTIN, AUSTIN, None, "bad.example/path", "localhost", {}]],
    )
    await page.reload()
    await expect(page.locator(".ods-recent button[data-domain]")).to_have_text(AUSTIN)
    await expect(page.locator("#ods-status")).to_contain_text("No datasets")
    assert [params["domains"] for _, params in calls] == [[SF], [SF]]
