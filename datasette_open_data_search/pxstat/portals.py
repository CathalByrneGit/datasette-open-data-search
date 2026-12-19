"""PxStat portals: the built-in ones, configured ones and ones added by URL."""

import re
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from . import net

HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
API_RE = re.compile(r"""C_APP_URL_API\s*=\s*["'](https://[^"'\s]+?)/?["']""")
LANGUAGES = ("en", "ga")


@dataclass(frozen=True)
class Portal:
    host: str  # Identifies the portal: its website's host name, e.g. data.cso.ie
    name: str
    api: str  # e.g. https://ws.cso.ie
    site: str | None = None  # e.g. https://data.cso.ie
    license: str | None = None
    license_url: str | None = None
    source: str | None = None
    language: str = "en"
    featured: bool = False
    configured: bool = True
    # Whether friendly column names can be predicted from metadata (CSO only)
    column_names: bool = False

    @property
    def jsonrpc_url(self):
        return self.api + "/public/api.jsonrpc"

    def csv_url(self, code):
        return f"{self.api}/public/api.restful/PxStat.Data.Cube_API.ReadDataset/{code}/CSV/1.0/{self.language}"

    def metadata_url(self, code):
        return f"{self.api}/public/api.restful/PxStat.Data.Cube_API.ReadMetadata/{code}/JSON-stat/2.0/{self.language}"

    def page_url(self, code):
        return f"{self.site}/table/{code}" if self.site else None

    def to_json(self):
        return {
            "host": self.host,
            "name": self.name,
            "site": self.site,
            "api": self.api,
            "source": self.source,
            "license": self.license,
            "license_url": self.license_url,
            "language": self.language,
            "featured": self.featured,
            "column_names": self.column_names,
        }


BUILT_IN = (
    Portal(
        host="data.cso.ie",
        name="Ireland (CSO)",
        api="https://ws.cso.ie",
        site="https://data.cso.ie",
        license="CC BY 4.0",
        license_url="https://creativecommons.org/licenses/by/4.0/",
        source="Central Statistics Office, Ireland",
        featured=True,
        column_names=True,
    ),
    Portal(
        host="data.nisra.gov.uk",
        name="Northern Ireland (NISRA)",
        api="https://ws-data.nisra.gov.uk",
        site="https://data.nisra.gov.uk",
        license="Open Government Licence v3.0",
        license_url="https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
        source="Northern Ireland Statistics and Research Agency",
        featured=True,
    ),
)
ALIASES = {"ws.cso.ie": "data.cso.ie", "ws-data.nisra.gov.uk": "data.nisra.gov.uk"}


class PortalError(Exception):
    pass


def host_for(value):
    """Return the portal host for a pasted portal URL or host, or None.

    The API host of a built-in portal identifies that portal.
    """
    host = bare_host(value)
    return ALIASES.get(host, host) if host else None


def bare_host(value):
    """Return the bare host name of a URL or host, or None."""
    value = (value or "").strip()
    if not value or len(value) > 2048:
        return None
    try:
        parts = urlsplit(value if "://" in value else "https://" + value)
        host = (parts.hostname or "").rstrip(".").lower()
        if parts.scheme not in ("http", "https") or parts.port or parts.username or parts.password:
            return None
    except ValueError:
        return None
    if not HOST_RE.match(host):
        return None
    return host


def origin(value):
    host = bare_host(value)
    return f"https://{host}" if host else None


def configured_portals(config):
    """Built-in portals plus those in the plugin configuration, keyed by host."""
    language = config.get("language", "en")
    if language not in LANGUAGES:
        language = "en"
    portals = {p.host: replace(p, language=language) for p in BUILT_IN}
    for entry in config.get("portals") or []:
        if isinstance(entry, str):
            entry = {"site": entry}
        if not isinstance(entry, dict):
            continue
        site = origin(entry.get("site") or entry.get("api") or "")
        api = origin(entry.get("api") or "") if entry.get("api") else None
        if not site:
            continue
        host = host_for(site)
        base = portals.get(host)
        values = {
            "host": host,
            "name": entry.get("name") or (base.name if base else host),
            # An empty API is discovered from the website on first use.
            "api": api or (base.api if base else ""),
            "site": site if entry.get("site") else (base.site if base else None),
            "license": entry.get("license", base.license if base else None),
            "license_url": entry.get("license_url", base.license_url if base else None),
            "source": entry.get("source", base.source if base else None),
            "language": entry.get("language", language) if entry.get("language", language) in LANGUAGES else "en",
            "featured": bool(entry.get("featured", True)),
            "configured": True,
            "column_names": base.column_names if base else False,
        }
        portals[host] = Portal(**values)
    hidden = set(config.get("hide") or [])
    return {host: p for host, p in portals.items() if host not in hidden}


async def discover(host, language="en"):
    """Find the API of a PxStat portal from its website or API host name.

    A PxStat website names its API in js/env/app.env.js. If the host has no
    such file, it may be the API itself.
    """
    if not HOST_RE.match(host or ""):
        raise PortalError("Enter a PxStat portal URL such as https://data.nisra.gov.uk.")
    site = f"https://{host}"
    try:
        status, body = await net.http_request(
            "GET", site + "/js/env/app.env.js", timeout=20.0, max_bytes=256 * 1024
        )
    except net.FetchError as ex:
        raise PortalError(f"Could not reach {host}: {ex}") from None
    if status == 200:
        match = API_RE.search(body.decode("utf-8", "replace"))
        if match and bare_host(match[1]):
            api = origin(match[1])
            return Portal(
                host=host, name=host, api=api, site=site, language=language, configured=False
            )
    # Perhaps this is the API host. Check that it answers like PxStat.
    try:
        status, body = await net.http_request(
            "GET",
            site + "/public/api.restful/PxStat.Config.Config_API.Ping",
            timeout=20.0,
            max_bytes=64 * 1024,
        )
    except net.FetchError:
        status = None
    if status == 200 and b"success" in body.lower():
        return Portal(host=host, name=host, api=site, site=None, language=language, configured=False)
    raise PortalError(f"No PxStat portal found at {host}.")
