"""Checks against real PxStat portals. Run with PXSTAT_LIVE=1 python -m pytest tests/test_live.py."""

import csv
import io
import json
import os

import pytest

from datasette_open_data_search.pxstat import catalog, net, portals

pytestmark = pytest.mark.skipif(not os.environ.get("PXSTAT_LIVE"), reason="Set PXSTAT_LIVE=1")
CSO, NISRA = portals.BUILT_IN


async def fetch(portal, code):
    status, body = await net.http_request("GET", portal.metadata_url(code))
    assert status == 200
    details = catalog.parse_metadata(portal, code, json.loads(body))
    status, body = await net.http_request("GET", portal.csv_url(code))
    assert status == 200
    return details, list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))


@pytest.mark.parametrize(
    "portal,code",
    [(CSO, "HPM09"), (CSO, "LRW10"), (CSO, "HTQ02"), (CSO, "B0101"), (NISRA, "TRUSTINST"), (NISRA, "MYE01T01")],
)
@pytest.mark.asyncio
async def test_metadata_gives_row_count(portal, code):
    details, rows = await fetch(portal, code)
    assert len(rows) - 1 == details["expected_rows"]


@pytest.mark.parametrize("code", ["HPM09", "LRW10", "HTQ02", "B0101"])
@pytest.mark.asyncio
async def test_cso_columns_predicted_from_metadata(code):
    details, rows = await fetch(CSO, code)
    assert rows[0] == details["csv_columns"]
    names = details["suggested_names"]
    assert set(names) == set(rows[0])
    assert not any(name.startswith(("c0", "tlist")) for name in names.values())


@pytest.mark.parametrize("host,api", [("data.nisra.gov.uk", "https://ws-data.nisra.gov.uk"), ("data.cso.ie", "https://ws.cso.ie")])
@pytest.mark.asyncio
async def test_discover_api_from_website(host, api):
    portal = await portals.discover(host)
    assert portal.api == api
    assert portal.site == f"https://{host}"


@pytest.mark.asyncio
async def test_discover_api_host():
    portal = await portals.discover("ws.cso.ie")
    assert portal.api == "https://ws.cso.ie"
