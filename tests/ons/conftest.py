import json
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from datasette.app import Datasette

from datasette_open_data_search.pxstat import net

API = "https://api.beta.ons.gov.uk/v1"


def dataset(id, title, edition="time-series", version=67, **extra):
    return {
        "id": id,
        "title": title,
        "description": extra.pop("description", ""),
        "keywords": extra.pop("keywords", []),
        "links": {
            "latest_version": {"href": f"{API}/datasets/{id}/editions/{edition}/versions/{version}"},
            **extra.pop("links", {}),
        },
        **extra,
    }


DATASETS = [
    dataset(
        "cpih01",
        "Consumer Prices Index including owner occupiers' housing costs (CPIH)",
        description="CPIH is the most comprehensive measure of inflation.",
        release_frequency="Monthly",
        last_updated="2026-02-18T09:00:00.000Z",
        links={"taxonomy": {"href": f"{API}/economy/inflationandpriceindices"}},
    ),
    dataset(
        "TS079",
        "Sexual orientation (detailed)",
        edition="2021",
        version=5,
        type="cantabular_flexible_table",
        last_updated="2024-01-15T09:00:00.000Z",
    ),
    dataset(
        "wellbeing-quarterly",
        "Quarterly personal well-being estimates",
        release_frequency="Quarterly",
        last_updated="2023-12-13T09:00:00.000Z",
        links={"taxonomy": {"href": f"{API}/peoplepopulationandcommunity/wellbeing"}},
    ),
    # No CSV, or no version: not listed.
    dataset("static-thing", "A static page", type="static"),
    {"id": "no-version", "title": "No version", "links": {}},
]
VERSIONS = {
    "cpih01": {
        "downloads": {"csv": {"href": "https://download.ons.gov.uk/downloads/datasets/cpih01/editions/time-series/versions/67.csv", "size": "4702653"}},
        "dimensions": [{"name": "time", "label": "Time"}, {"name": "geography", "label": "Geography"}, {"name": "aggregate", "label": "Aggregate"}],
        "release_date": "2026-02-18T00:00:00.000Z",
    },
    "TS079": {
        "downloads": {"csv": {"href": "https://download.ons.gov.uk/downloads/datasets/TS079/editions/2021/versions/5.csv", "size": "126946"}},
        "dimensions": [{"name": "ltla"}, {"name": "sexual_orientation_9a"}],
        "release_date": "2024-01-15T00:00:00.000Z",
    },
    "wellbeing-quarterly": {"downloads": {}, "dimensions": []},
}
OPTIONS = {"time": 457, "geography": 1, "aggregate": 122, "ltla": 331, "sexual_orientation_9a": 9}
REDIRECTS = {
    "https://download.ons.gov.uk/downloads/datasets/cpih01/editions/time-series/versions/67.csv":
        "https://static.ons.gov.uk/datasets/cpih01-time-series-v67.csv",
}
SERIES = [
    {"cdid": "CHBF", "dataset_id": "MM23", "title": "RPI: Housing (Jan 1987=100)",
     "uri": "/economy/inflationandpriceindices/timeseries/chbf/mm23", "release_date": "2026-12-16T00:00:00.000Z", "summary": ""},
    {"cdid": "DOBP", "dataset_id": "MM23", "title": "RPI: housing: rent (Jan 1987=100)",
     "uri": "/economy/inflationandpriceindices/timeseries/dobp/mm23", "release_date": "2026-11-18T00:00:00.000Z", "summary": ""},
]


def observations(prefix, count):
    return [{"date": f"{prefix} {i}", "value": "100.0"} for i in range(count)]


SERIES_DATA = {
    "months": observations("1987", 479),
    "quarters": observations("Q", 159),
    "years": observations("Y", 39),
    "description": {
        "cdid": "CHBF",
        "title": "RPI: Housing (Jan 1987=100)",
        "datasetId": "MM23",
        "unit": "Index, base year = 100",
        "releaseDate": "2026-12-16T00:00:00.000Z",
    },
}


class FakeOns:
    def __init__(self):
        self.requests = []
        self.fail_list = False

    def reply(self, data):
        return 200, json.dumps(data).encode()

    async def __call__(self, method, url, payload=None, timeout=0, max_bytes=0):
        self.requests.append(url)
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        if parts.netloc == "api.beta.ons.gov.uk":
            path = parts.path.removeprefix("/v1").split("/")
            if path == ["", "datasets"]:
                if self.fail_list:
                    return 503, b""
                return self.reply({"items": DATASETS, "total_count": len(DATASETS)})
            if path == ["", "search"]:
                return self.reply({"count": 10932, "items": SERIES})
            if len(path) == 7 and path[1] == "datasets":
                return self.reply(VERSIONS[path[2]])
            if len(path) == 10 and path[7] == "dimensions":
                return self.reply({"total_count": OPTIONS[path[8]]})
        if parts.netloc == "www.ons.gov.uk" and parts.path == "/economy/inflationandpriceindices/timeseries/chbf/mm23/data":
            return self.reply(SERIES_DATA)
        if parts.netloc == "www.ons.gov.uk" and parts.path.endswith("/data"):
            return 404, b"Not found"
        raise net.FetchError("Unable to connect.")

    def count(self, fragment):
        return sum(fragment in url for url in self.requests)


@pytest.fixture
def ons(monkeypatch):
    fake = FakeOns()
    monkeypatch.setattr(net, "http_request", fake)

    async def redirect_location(url, timeout=0):
        return REDIRECTS.get(url)

    monkeypatch.setattr(net, "redirect_location", redirect_location)
    return fake


@pytest_asyncio.fixture
async def ds(tmp_path, ons):
    data = tmp_path / "data.db"
    with sqlite3.connect(data) as conn:
        conn.execute("create table cities (name text)")
    permissions = {
        "import-from-url": {"id": ["root"]},
        "create-table": {"id": ["root"]},
        "insert-row": {"id": ["root"]},
    }
    ds = Datasette([str(data)], config={"databases": {"data": {"permissions": permissions}}})
    ds.root_enabled = True
    await ds.invoke_startup()
    try:
        yield ds
    finally:
        await ds.invoke_shutdown()
