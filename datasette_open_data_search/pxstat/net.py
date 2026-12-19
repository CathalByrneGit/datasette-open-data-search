"""HTTP requests to PxStat portals over the public Internet only.

Portals can be added by URL, so every request goes through Import from URL's
checks: public addresses only, checked after DNS resolution, default ports,
no credentials and no redirects.
"""

import json
import socket

import httpcore2
from datasette_import_from_url.errors import ImportProblem
from datasette_import_from_url.network import PublicNetwork, checked_url

TIMEOUTS = {"connect": 15, "read": 120, "write": 15, "pool": 15}
MAX_BYTES = 200 * 1024 * 1024


class FetchError(Exception):
    pass


def _target(url):
    return httpcore2.URL(scheme=url.raw_scheme, host=url.raw_host, target=url.raw_path)


async def http_request(method, url, payload=None, timeout=120.0, max_bytes=MAX_BYTES):
    """Return (status, body bytes). Tests replace this function."""
    try:
        checked = checked_url(url)
    except ImportProblem as ex:
        raise FetchError(str(ex)) from None
    headers = {"Host": checked.netloc, "Accept-Encoding": "identity", "Accept": "*/*"}
    content = None
    if payload is not None:
        content = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    timeouts = dict(TIMEOUTS, read=timeout)
    try:
        async with httpcore2.AsyncConnectionPool(
            http2=True, network_backend=PublicNetwork(), max_keepalive_connections=0
        ) as pool:
            async with pool.stream(
                method,
                _target(checked),
                headers=headers,
                content=content,
                extensions={"timeout": timeouts},
            ) as response:
                body = bytearray()
                async for chunk in response.aiter_stream():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise FetchError("The response was too large.")
                return response.status, bytes(body)
    except ImportProblem as ex:
        raise FetchError(str(ex)) from None
    except (TimeoutError, httpcore2.TimeoutException):
        raise FetchError("The request timed out.") from None
    except (socket.gaierror, UnicodeError, httpcore2.NetworkError, httpcore2.ProtocolError):
        raise FetchError("Unable to connect.") from None
