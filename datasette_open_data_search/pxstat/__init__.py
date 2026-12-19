"""PxStat portals for open data search.

PxStat (https://github.com/CSOIreland/PxStat) is the statistics publishing
system of Ireland's Central Statistics Office and of NISRA in Northern Ireland.
Unlike Socrata it has no usable catalog search, so the server downloads each
portal's catalog once, indexes it in the internal database and searches that.
"""

from datasette import Response

from .catalog import FREQUENCIES, ORDERS, Catalogs, CatalogError, import_params
from .portals import PortalError, configured_portals, host_for

PLUGIN = "datasette-open-data-search"
PATH = "/-/open-data/pxstat"
MAX_SELECTED_PORTALS = 5


class BadRequest(Exception):
    pass


def config(datasette):
    return (datasette.plugin_config(PLUGIN) or {}).get("pxstat") or {}


def get_catalogs(datasette):
    catalogs = getattr(datasette, "_ods_pxstat", None)
    if catalogs is None:
        settings = config(datasette)
        try:
            max_age = max(float(settings.get("max_age_hours", 24)), 0.0) * 3600
        except (TypeError, ValueError):
            max_age = 24 * 3600
        catalogs = Catalogs(datasette, configured_portals(settings), max_age=max_age)
        datasette._ods_pxstat = catalogs
    return catalogs


async def can_import_somewhere(datasette, actor):
    from .. import can_import

    for database in datasette.databases:
        if await can_import(datasette, actor, database):
            return True
    return False


async def can_add_portals(datasette, actor):
    """Portals added by URL make the server fetch from new hosts.

    Allow that only for actors who may already make the server fetch URLs.
    """
    from .. import can_import

    if not config(datasette).get("custom_portals", True):
        return False
    for database in datasette.databases:
        if await can_import(datasette, actor, database):
            return True
    return False


async def startup(datasette):
    catalogs = get_catalogs(datasette)
    await catalogs.ensure_schema()
    prefetch = config(datasette).get("prefetch")
    if prefetch:
        hosts = catalogs.portals if prefetch is True else prefetch
        for host in hosts:
            portal = catalogs.known(host)
            if portal and portal.api and not await catalogs.state(portal):
                catalogs.refresh_in_background(portal)


def routes():
    return [
        (f"^{PATH}/search\\.json$", search_json),
        (f"^{PATH}/subjects\\.json$", subjects_json),
        (f"^{PATH}/portal\\.json$", portal_json),
        (f"^{PATH}/tables/(?P<code>[A-Za-z0-9]{{1,40}})\\.json$", table_json),
    ]


async def resolve_portals(datasette, actor, values, default="first"):
    """Turn portal parameters into a list of Portals, without duplicates.

    values is a host or URL, or a list of them. With none, use the first
    featured portal (default="first") or every featured portal
    (default="featured", for finding which portal holds a table code).
    """
    catalogs = get_catalogs(datasette)
    if isinstance(values, str):
        values = [values]
    values = [v for v in (values or []) if v and v.strip()]
    if not values:
        featured = catalogs.featured()
        if not featured:
            raise BadRequest("No PxStat portal is configured. Pass a portal URL.")
        return featured if default == "featured" else featured[:1]
    if len(values) > MAX_SELECTED_PORTALS:
        raise BadRequest(f"Search at most {MAX_SELECTED_PORTALS} portals at once.")
    portals = []
    for value in values:
        host = host_for(value)
        if host is None:
            raise BadRequest("Enter a PxStat portal URL such as https://data.nisra.gov.uk.")
        allow_custom = host in catalogs.portals or await can_add_portals(datasette, actor)
        if not allow_custom and not catalogs.known(host):
            raise BadRequest(
                "You need permission to import from a URL to search other PxStat portals."
            )
        try:
            portal = await catalogs.portal(host, allow_custom=allow_custom)
        except PortalError as ex:
            raise BadRequest(str(ex)) from None
        if portal not in portals:
            portals.append(portal)
    return portals


def get_only(request):
    if request.method != "GET":
        return Response.text("GET required", status=405, headers={"Allow": "GET"})
    return None


async def check_view(datasette, request):
    if not await datasette.allowed(action="view-instance", actor=request.actor):
        raise Forbidden("view-instance")


def error(message, status=400):
    return Response.json({"ok": False, "error": message}, status=status)


async def search_json(datasette, request):
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    args = request.args
    order = args.get("order") or "relevance"
    if order not in ORDERS:
        return error("Unknown order.")
    try:
        limit = max(1, min(int(args.get("limit") or 20), 50))
        page = max(1, int(args.get("page") or 1))
    except ValueError:
        return error("limit and page must be integers.")
    catalogs = get_catalogs(datasette)
    try:
        portals = await resolve_portals(datasette, request.actor, args.getlist("portal"))
        # Downloading a catalog is a big request to the portal and a lot of
        # data to keep, so Datasette does it only once someone has agreed.
        missing = [p for p in portals if not await catalogs.has_catalog(p)]
        if missing:
            if args.get("download") != "1":
                return Response.json(
                    {
                        "ok": False,
                        "needs_download": [p.host for p in missing],
                        "error": "Datasette has not downloaded the catalog of "
                        + " or ".join(p.name for p in missing)
                        + ". Pass download=1 to download it.",
                    },
                    status=409,
                )
            if not await can_import_somewhere(datasette, request.actor):
                return error("You need permission to import from a URL to download a catalog.", 403)
        data = await catalogs.search(
            portals,
            args.get("q", ""),
            frequency=args.get("frequency") or None,
            subject=args.get("subject") or None,
            updated_since=args.get("updated_since") or None,
            order=order,
            limit=limit,
            offset=(page - 1) * limit,
        )
    except BadRequest as ex:
        return error(str(ex))
    except CatalogError as ex:
        return error(str(ex), status=502)
    by_host = {p.host: p for p in portals}
    copyrights = {p.host: await catalogs.copyright(p) for p in portals}
    for result in data["results"]:
        portal = by_host[result["portal"]]
        result["import"] = import_params(result, portal, copyright=copyrights[portal.host])
    data["page"] = page
    data["portals"] = await catalogs.status(portals)
    data["ok"] = True
    return Response.json(data, headers={"Cache-Control": "no-store"})


async def subjects_json(datasette, request):
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    catalogs = get_catalogs(datasette)
    try:
        portals = await resolve_portals(datasette, request.actor, request.args.getlist("portal"))
        themes = await catalogs.subjects(portals)
    except BadRequest as ex:
        return error(str(ex))
    except CatalogError as ex:
        return error(str(ex), status=502)
    return Response.json(
        {"ok": True, "themes": themes, "portals": await catalogs.status(portals)},
        headers={"Cache-Control": "no-store"},
    )


async def portal_json(datasette, request):
    """Check that a host is a PxStat portal, finding its API if needed.

    The page asks this when a pasted URL is not a Socrata portal.
    """
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    catalogs = get_catalogs(datasette)
    if not request.args.get("portal"):
        return error("Pass portal.")
    try:
        portals = await resolve_portals(datasette, request.actor, [request.args["portal"]])
    except BadRequest as ex:
        message = str(ex)
        if "permission" in message:
            return error(message, status=403)
        # Unreachable or not PxStat: either way there is no portal here.
        return error(message, status=400 if "Enter a PxStat" in message else 404)
    portal = portals[0]
    return Response.json(
        {"ok": True, "portal": portal.to_json(), "status": (await catalogs.status(portals))[0]},
        headers={"Cache-Control": "no-store"},
    )


async def table_json(datasette, request):
    if response := get_only(request):
        return response
    await check_view(datasette, request)
    catalogs = get_catalogs(datasette)
    code = request.url_vars["code"]
    try:
        portals = await resolve_portals(
            datasette, request.actor, request.args.getlist("portal"), default="featured"
        )
        if len(portals) > 1:
            found = await catalogs.find(portals, code)
            if not found:
                return error(f"No table {code.upper()} in this site's PxStat portals.", 404)
            portals = [catalogs.known(found[0]["portal"])]
        details = await catalogs.details(portals[0], code)
    except BadRequest as ex:
        return error(str(ex))
    except CatalogError as ex:
        return error(str(ex), status=404 if "has no table" in str(ex) else 502)
    return Response.json(dict(ok=True, **details))
