"""HTTP requests to PxStat portals and ONS over the public Internet only.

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
# Some hosts, such as every ONS host, refuse requests with no User-Agent.
USER_AGENT = "datasette-open-data-search"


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
    headers = {
        "Host": checked.netloc,
        "Accept-Encoding": "identity",
        "Accept": "*/*",
        "User-Agent": USER_AGENT,
    }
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


async def redirect_location(url, timeout=30.0):
    """Return where a URL redirects to, or None if it doesn't. Tests replace this."""
    try:
        checked = checked_url(url)
    except ImportProblem as ex:
        raise FetchError(str(ex)) from None
    headers = {"Host": checked.netloc, "User-Agent": USER_AGENT}
    try:
        async with httpcore2.AsyncConnectionPool(
            http2=True, network_backend=PublicNetwork(), max_keepalive_connections=0
        ) as pool:
            async with pool.stream(
                "HEAD",
                _target(checked),
                headers=headers,
                extensions={"timeout": dict(TIMEOUTS, read=timeout)},
            ) as response:
                if response.status not in (301, 302, 303, 307, 308):
                    return None
                for name, value in response.headers:
                    if name.lower() == b"location":
                        return value.decode("ascii", "replace")
                return None
    except ImportProblem as ex:
        raise FetchError(str(ex)) from None
    except (TimeoutError, httpcore2.TimeoutException):
        raise FetchError("The request timed out.") from None
    except (socket.gaierror, UnicodeError, httpcore2.NetworkError, httpcore2.ProtocolError):
        raise FetchError("Unable to connect.") from None
