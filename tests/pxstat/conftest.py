import json
import sqlite3

import pytest
import pytest_asyncio
from datasette.app import Datasette

from datasette_open_data_search.pxstat import net

ROOT = {"id": "root"}


def dimension(label, index=None, labels=None):
    category = {}
    if index is not None:
        category = {"index": index, "label": labels or {i: i for i in index}}
    return {"label": label, "category": category}


def item(code, title, time_id, periods, dimensions, updated, period_labels=None, copyright=None):
    dims = {"STATISTIC": dimension("STATISTIC")}
    dims[time_id] = dimension(dimensions.pop(0), periods, period_labels)
    for key, label in dimensions:
        dims[key] = dimension(label)
    return {
        "dimension": dims,
        "extension": {
            "matrix": code,
            "exceptional": code == "XYZ01",
            "copyright": copyright or {"name": "Central Statistics Office, Ireland", "href": "https://www.cso.ie/"},
        },
        "id": list(dims),
        "label": title,
        "role": {"metric": ["STATISTIC"], "time": [time_id]},
        "updated": updated,
    }


COLLECTION = {
    "result": {
        "link": {
            "item": [
                item(
                    "HPM09",
                    "Residential Property Price Index",
                    "TLIST(M1)",
                    ["200501", "200502", "202610"],
                    ["Month", ("C02803V03373", "Type of Residential Property")],
                    "2026-12-16T11:00:00Z",
                    {"200501": "2005 January", "200502": "2005 February", "202610": "2026 October"},
                ),
                item(
                    "HSA06",
                    "Average Price of Houses",
                    "TLIST(A1)",
                    ["1975", "2016"],
                    ["Year", ("C01", "Area")],
                    "2020-01-01T11:00:00Z",
                ),
                item(
                    "RIA02",
                    "RTB Average Monthly Rent Report",
                    "TLIST(A1)",
                    ["2008", "2025"],
                    ["Year", ("C02", "Number of Bedrooms"), ("C03", "Property Type"), ("C04", "Location")],
                    "2026-06-01T11:00:00Z",
                ),
                item(
                    "MUM01",
                    "Seasonally Adjusted Monthly Unemployment",
                    "TLIST(M1)",
                    ["199801", "202611"],
                    ["Month", ("C05", "Age Group"), ("C06", "Sex")],
                    "2026-12-02T11:00:00Z",
                ),
                item(
                    "XYZ01",
                    "Dublin Bus Passengers",
                    "TLIST(Q1)",
                    ["20201", "20204"],
                    ["Quarter", ("C07", "Route")],
                    "2025-03-01T11:00:00Z",
                    {"20201": "2020Q1", "20204": "2020Q4"},
                ),
                {"extension": {"matrix": "../bad"}, "label": "Ignored"},
            ]
        }
    }
}

NAVIGATION = {"result": [{"ThmCode": 7, "ThmValue": "Economy"}, {"ThmCode": 9, "ThmValue": "Other"}]}
THEMES = {
    7: {
        "result": [
            {"MtrCode": "HPM09", "ThmValue": "Economy", "SbjValue": "Prices", "PrcValue": "House Prices"},
            {"MtrCode": "HSA06", "ThmValue": "Economy", "SbjValue": "Housing", "PrcValue": "Housing Statistics"},
        ]
    },
    9: {
        "result": [
            {"MtrCode": "HPM09", "ThmValue": "Other", "SbjValue": "Duplicate", "PrcValue": "Ignored"},
            {"MtrCode": "MUM01", "ThmValue": "Labour", "SbjValue": "Unemployment", "PrcValue": "Monthly Unemployment"},
        ]
    },
}

METADATA = {
    "class": "dataset",
    "id": ["STATISTIC", "TLIST(M1)", "C02803V03373"],
    "size": [2, 3, 2],
    "label": "Residential Property Price Index",
    "updated": "2026-12-16T11:00:00.000Z",
    "role": {"metric": ["STATISTIC"], "time": ["TLIST(M1)"]},
    "note": ["", "See the [url=https://www.cso.ie/rppi]release page[/url] for [b]more[/b]."],
    "extension": {
        "matrix": "HPM09",
        "subject": {"code": 28, "value": "Prices"},
        "product": {"code": "RPPI", "value": "House Prices"},
        "official": True,
        "experimental": False,
        "archive": False,
        "reasons": ["Planned Routine Revision"],
        "contact": {"name": "Someone", "email": "someone@example.org"},
    },
    "dimension": {
        "STATISTIC": {
            "label": "Statistic",
            "category": {
                "index": ["HPM09C01", "HPM09C02"],
                "label": {"HPM09C01": "Residential Property Price Index", "HPM09C02": "Percentage Change over 1 month"},
                "unit": {"HPM09C01": {"label": "Base 2015=100"}, "HPM09C02": {"label": "%"}},
            },
        },
        "TLIST(M1)": {
            "label": "Month",
            "category": {
                "index": ["200501", "200502", "202610"],
                "label": {"200501": "2005 January", "200502": "2005 February", "202610": "2026 October"},
            },
        },
        "C02803V03373": {
            "label": "Type of Residential Property",
            "category": {"index": ["-", "01"], "label": {"-": "National - all", "01": "National - houses"}},
        },
    },
}


CROWN = {"name": "Crown Copyright", "href": "https://www.nisra.gov.uk/crown-copyright"}
NISRA_COLLECTION = {
    "result": {
        "link": {
            "item": [
                item(
                    "MYE01T01",
                    "Mid-year population estimates - Northern Ireland",
                    "TLIST(A1)",
                    ["2001", "2024"],
                    ["Year", ("SEX", "Sex"), ("AGE", "Age")],
                    "2026-06-26T09:30:00Z",
                    copyright=CROWN,
                ),
                item(
                    "DUP01",
                    "Private rents in Northern Ireland",
                    "TLIST(Q1)",
                    ["20231", "20244"],
                    ["Quarter", ("LGD", "Local Government District")],
                    "2026-10-01T09:30:00Z",
                    copyright=CROWN,
                ),
            ]
        }
    }
}
EXAMPLE_COLLECTION = {
    "result": {
        "link": {
            "item": [
                item(
                    "EX01",
                    "Example fish catch",
                    "TLIST(A1)",
                    ["2020"],
                    ["Year", ("SPECIES", "Species")],
                    "2026-01-01T00:00:00Z",
                    copyright={"name": "Example Copyright", "href": "https://example.org/copyright"},
                )
            ]
        }
    }
}
# CSO also has a DUP01, so a code alone is ambiguous across portals.
COLLECTION["result"]["link"]["item"].append(
    item("DUP01", "Duplicate code at the CSO", "TLIST(A1)", ["2020"], ["Year"], "2020-01-01T00:00:00Z")
)
APIS = {
    "https://ws.cso.ie": {"collection": COLLECTION, "navigation": NAVIGATION, "themes": THEMES},
    "https://ws-data.nisra.gov.uk": {"collection": NISRA_COLLECTION, "navigation": {"result": []}, "themes": {}},
    "https://ws.example.org": {"collection": EXAMPLE_COLLECTION, "navigation": {"result": []}, "themes": {}},
    "https://api.example.net": {"collection": EXAMPLE_COLLECTION, "navigation": {"result": []}, "themes": {}},
}
ENV_JS = b"""const C_APP_URL_API = "https://ws.example.org/";\nconst OTHER = "x";"""
# The header of the CSO's CSV export of HPM09, which metadata should predict.
HPM09_COLUMNS = [
    "STATISTIC", "Statistic Label", "TLIST(M1)", "Month",
    "C02803V03373", "Type of Residential Property", "UNIT", "VALUE",
]


def search_results(collection, term):
    """PxStat's search API: tables whose titles contain any of the words."""
    words = term.lower().split()
    out = []
    for entry in collection["result"]["link"]["item"]:
        if not any(word in entry["label"].lower() for word in words):
            continue
        time_id = entry["role"]["time"][0]
        category = entry["dimension"][time_id]["category"]
        out.append(
            {
                "MtrCode": entry["extension"]["matrix"],
                "MtrTitle": entry["label"],
                "FrqCode": time_id,
                "FrqValue": entry["dimension"][time_id]["label"],
                "period": [category.get("label", {}).get(i, i) for i in category.get("index", [])],
                "classification": [
                    {"ClsCode": key, "ClsValue": dim["label"]}
                    for key, dim in entry["dimension"].items()
                    if key not in ("STATISTIC", time_id)
                ],
                "SbjValue": "Prices",
                "PrcValue": "House Prices",
                "RlsLiveDatetimeFrom": entry["updated"].rstrip("Z"),
                "CprValue": entry["extension"]["copyright"]["name"],
            }
        )
    return {"jsonrpc": "2.0", "result": out}


class FakePxStat:
    def __init__(self):
        self.requests = []
        self.fail_collection = False
        self.fail_topics = False

    def api_for(self, url):
        for base, data in APIS.items():
            if url.startswith(base + "/"):
                return base, data
        return None, None

    async def __call__(self, method, url, payload=None, timeout=0, max_bytes=0):
        self.requests.append((method, url, payload))
        if url == "https://data.example.org/js/env/app.env.js":
            return 200, ENV_JS
        if url == "https://api.example.net/public/api.restful/PxStat.Config.Config_API.Ping":
            return 200, b"success"
        if url.endswith("/Config_API.Ping") or url.endswith("/app.env.js"):
            return 404, b"Not found"
        base, data = self.api_for(url)
        if base is None:
            raise net.FetchError("Unable to connect.")
        if method == "GET":
            if base == "https://ws.cso.ie" and "ReadMetadata/HPM09/" in url:
                return 200, json.dumps(METADATA).encode()
            if base == "https://ws-data.nisra.gov.uk" and "ReadMetadata/MYE01T01/" in url:
                return 200, json.dumps(MYE_METADATA).encode()
            return 404, b"NotFound"
        name = payload["method"]
        if name.endswith("ReadCollection"):
            if self.fail_collection:
                return 503, b""
            return 200, json.dumps(data["collection"]).encode()
        if name.endswith("Navigation_API.Search") and "Search" in payload["params"]:
            return 200, json.dumps(search_results(data["collection"], payload["params"]["Search"])).encode()
        if self.fail_topics:
            raise net.FetchError("network down")
        if name.endswith("Navigation_API.Read"):
            return 200, json.dumps(data["navigation"]).encode()
        return 200, json.dumps(data["themes"][payload["params"]["ThmCode"]]).encode()

    def count(self, method_suffix, base="https://ws.cso.ie"):
        return sum(
            1
            for r in self.requests
            if r[2] and r[2]["method"].endswith(method_suffix) and r[1].startswith(base)
        )


MYE_METADATA = {
    "id": ["STATISTIC", "TLIST(A1)", "SEX", "AGE"],
    "size": [1, 24, 3, 2],
    "label": "Mid-year population estimates - Northern Ireland",
    "role": {"metric": ["STATISTIC"], "time": ["TLIST(A1)"]},
    "extension": {"subject": {"value": "Population"}, "product": {"value": "Mid-year estimates"}},
    "dimension": {
        "STATISTIC": {"label": "Statistic", "category": {"index": ["MYE"], "label": {"MYE": "Population"}}},
        "TLIST(A1)": {"label": "Year", "category": {"index": ["2001", "2024"]}},
        "SEX": {"label": "Sex", "category": {"index": ["1", "2", "All"]}},
        "AGE": {"label": "Age", "category": {"index": ["0", "1"]}},
    },
}


@pytest.fixture
def pxstat(monkeypatch):
    fake = FakePxStat()
    monkeypatch.setattr(net, "http_request", fake)
    return fake


@pytest_asyncio.fixture
async def ds(tmp_path, pxstat):
    data = tmp_path / "data.db"
    archive = tmp_path / "archive.db"
    archive.touch()
    with sqlite3.connect(data) as conn:
        conn.execute("create table cities (name text)")
        conn.execute("create view city_view as select * from cities")
    permissions = {
        "import-from-url": {"id": ["root", "editor", "append", "no-insert"]},
        "create-table": {"id": ["root", "editor", "write-only", "no-insert"]},
        "insert-row": {"id": ["root", "editor", "append", "write-only"]},
    }
    ds = Datasette(
        [str(data)],
        immutables=[str(archive)],
        config={"databases": {"data": {"permissions": permissions}}},
    )
    ds.root_enabled = True
    await ds.invoke_startup()
    try:
        yield ds
    finally:
        catalogs = getattr(ds, "_ods_pxstat", None)
        for state in catalogs._states.values() if catalogs else ():
            for task in (state.refreshing, state.enriching):
                if task and not task.done():
                    task.cancel()
        await ds.invoke_shutdown()


async def wait_for_topics(ds):
    for state in list(ds._ods_pxstat._states.values()):
        if state.enriching:
            await state.enriching


def pytest_configure(config):
    config.addinivalue_line("markers", "no_catalog: run without downloading the featured catalogs")
