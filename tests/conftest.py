import os

import pytest

from datasette_open_data_search.pxstat import net


@pytest.fixture(autouse=True)
def no_pxstat_network(request, monkeypatch):
    """Tests never reach real PxStat portals or ONS: tests/pxstat and tests/ons fake them.

    The exception is tests/pxstat/test_live.py, run with PXSTAT_LIVE=1.
    """
    if os.environ.get("PXSTAT_LIVE") and request.node.path.name == "test_live.py":
        return

    async def offline(method, url, payload=None, **kwargs):
        raise net.FetchError("Unable to connect.")

    async def no_redirect(url, **kwargs):
        raise net.FetchError("Unable to connect.")

    monkeypatch.setattr(net, "http_request", offline)
    monkeypatch.setattr(net, "redirect_location", no_redirect)
