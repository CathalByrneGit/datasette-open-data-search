import re
import sqlite3
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from datasette.app import Datasette

pytestmark = pytest.mark.asyncio
ROOT = {"id": "root"}
SEARCH = "/-/open-data"
ODD_TABLE = "Places / cafés & parks #1"


@pytest_asyncio.fixture
async def ds(tmp_path):
    data = tmp_path / "data.db"
    archive = tmp_path / "archive.db"
    archive.touch()
    with sqlite3.connect(data) as conn:
        conn.execute("create table cities (name text)")
        conn.execute("create view city_view as select * from cities")
        conn.execute(f'create table "{ODD_TABLE}" (name text)')
    permissions = {
        "import-from-url": {"id": ["root", "editor", "append", "no-insert"]},
        "create-table": {"id": ["root", "editor", "write-only", "no-insert"]},
        "insert-row": {"id": ["root", "editor", "append", "write-only"]},
    }
    ds = Datasette(
        [str(data)],
        immutables=[str(archive)],
        config={"databases": {"data": {"permissions": permissions}}},
        settings={"base_url": "/prefix/"},
    )
    ds.root_enabled = True
    await ds.invoke_startup()
    try:
        yield ds
    finally:
        await ds.invoke_shutdown()


async def test_plugin_is_installed(ds):
    response = await ds.client.get("/-/plugins.json")
    assert response.status_code == 200
    installed_plugins = {p["name"] for p in response.json()}
    assert "datasette-open-data-search" in installed_plugins


@pytest.mark.parametrize(
    "actor,can_create,can_append",
    [
        (ROOT, True, True),
        ({"id": "editor"}, True, True),
        ({"id": "append"}, False, True),
        ({"id": "write-only"}, False, False),
        ({"id": "no-insert"}, False, False),
        (None, False, False),
    ],
)
async def test_menu_and_direct_url_permissions(ds, actor, can_create, can_append):
    homepage = await ds.client.get("/", actor=actor)
    assert homepage.status_code == 200
    assert ("Search open data" in homepage.text) == can_create
    for table, allowed in [(None, can_create), ("cities", can_append)]:
        page = await ds.client.get("/data/cities" if table else "/data", actor=actor)
        assert page.status_code == 200
        assert ("Search open data" in page.text) == allowed
        params = {"database": "data"}
        if table:
            params["table"] = table
        search = await ds.client.get(SEARCH, params=params, actor=actor)
        assert search.status_code == (200 if allowed else 403)


@pytest.mark.parametrize("table", [None, ODD_TABLE])
async def test_menu_links_preserve_destination(ds, table):
    ds.get_database("data").route = "public route"
    destination = ds.urls.table("data", table) if table else ds.urls.database("data")
    page = await ds.client.get(destination, actor=ROOT)
    assert page.status_code == 200
    link = re.search(
        r'<a href="([^"]+)"[^>]*>\s*Search open data\s*'
        r'<span class="dropdown-description">([^<]+)</span>',
        page.text,
    )
    assert link and link[2].strip()
    href = unescape(link[1])
    assert urlsplit(href).path == "/prefix/-/open-data"
    params = {"database": ["data"]}
    if table:
        params["table"] = [table]
    assert parse_qs(urlsplit(href).query) == params
    search = await ds.client.request("GET", href, avoid_path_rewrites=True, actor=ROOT)
    assert search.status_code == 200
    assert "no-store" in search.headers["cache-control"]
    assert f'data-destination="{destination}"' in search.text


async def test_default_destination(ds):
    ds.add_memory_database("extra", name="extra", route="second")
    search = await ds.client.get(SEARCH, actor={"id": "editor"})
    assert search.status_code == 200
    assert 'data-destination="/prefix/data"' in search.text
    assert 'id="ods-database"' not in search.text
    assert (await ds.client.get(SEARCH)).status_code == 403

    # Root can choose either writable database, but not the immutable one.
    search = await ds.client.get(SEARCH + "?database=extra", actor=ROOT)
    assert search.status_code == 200
    assert 'data-destination="/prefix/second"' in search.text
    assert set(re.findall(r'data-path="([^"]+)"', search.text)) == {
        "/prefix/data",
        "/prefix/second",
    }


@pytest.mark.parametrize(
    "params",
    [
        {"database": "archive"},
        {"database": "missing"},
        {"table": "cities"},
        {"database": "data", "table": "missing"},
        {"database": "data", "table": "city_view"},
    ],
)
async def test_unavailable_destination(ds, params):
    response = await ds.client.get(SEARCH, params=params, actor=ROOT)
    assert response.status_code == 403
    assert "data-destination=" not in response.text


async def test_search_get_only(ds):
    response = await ds.client.post(SEARCH + "?database=data", actor=ROOT)
    assert response.status_code == 405
    assert response.headers["allow"] == "GET"
