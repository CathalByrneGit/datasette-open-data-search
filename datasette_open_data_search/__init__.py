"""Find public datasets and hand the selected export to Import from URL."""

from urllib.parse import urlencode

from datasette import Forbidden, Response, hookimpl
from datasette_import_from_url.errors import ImportProblem
from datasette_import_from_url.permissions import authorized

from . import ons, pxstat

PATH = "/-/open-data"
PORTALS = {
    "data.sf.gov": "San Francisco",
    "data.cityofnewyork.us": "New York City",
    "data.cityofchicago.org": "Chicago",
    "data.seattle.gov": "Seattle",
    "data.lacity.org": "Los Angeles",
}


async def can_import(ds, actor, database, table=None):
    try:
        await authorized(ds, actor, database, table, use=False)
    except ImportProblem:
        return False
    return True


def action(ds, **params):
    return {
        "label": "Search open data",
        "description": "Find a dataset on a Socrata portal to import into this table."
        if "table" in params
        else "Find a dataset on a Socrata portal to import as a new table.",
        "href": ds.urls.path(PATH) + ("?" + urlencode(params) if params else ""),
    }


@hookimpl
def homepage_actions(datasette, actor):
    async def actions():
        for database in datasette.databases:
            if await can_import(datasette, actor, database):
                return [action(datasette)]
        return []

    return actions


@hookimpl
def database_actions(datasette, actor, database):
    async def actions():
        if await can_import(datasette, actor, database):
            return [action(datasette, database=database)]
        return []

    return actions


@hookimpl
def table_actions(datasette, actor, database, table):
    async def actions():
        if await can_import(datasette, actor, database, table):
            return [action(datasette, database=database, table=table)]
        return []

    return actions


@hookimpl
def register_routes():
    return [(f"^{PATH}$", search)] + pxstat.routes() + ons.routes()


@hookimpl
def startup(datasette):
    async def inner():
        await pxstat.startup(datasette)

    return inner


@hookimpl
def register_agent_tools(datasette):
    # This hook is defined by the optional datasette-agent plugin.
    from .ons.agent_tools import get_agent_tools as ons_tools
    from .pxstat.agent_tools import get_agent_tools

    return get_agent_tools() + (ons_tools() if ons.enabled(datasette) else [])


async def search(datasette, request):
    if request.method != "GET":
        return Response.text("GET required", status=405, headers={"Allow": "GET"})
    database = request.args.get("database")
    table = request.args.get("table")
    if table is not None:
        if not database or not await can_import(
            datasette, request.actor, database, table
        ):
            raise Forbidden("You cannot import into this table.")
        destinations = {database: datasette.urls.table(database, table)}
    else:
        destinations = {
            name: datasette.urls.database(name)
            for name in datasette.databases
            if await can_import(datasette, request.actor, name)
        }
        if database is None:
            database = next(iter(destinations), None)
        if database not in destinations:
            raise Forbidden(
                "You need a writable database and permission to import from a URL."
            )
    html = await datasette.render_template(
        "open_data_search.html",
        {
            "database": database,
            "table": table,
            "destinations": destinations,
            "portals": PORTALS,
            "pxstat_portals": pxstat.get_catalogs(datasette).featured(),
            "pxstat_custom": await pxstat.can_add_portals(datasette, request.actor),
            "pxstat_api": datasette.urls.path(pxstat.PATH),
            "pxstat_frequencies": pxstat.FREQUENCIES,
            "ons_portal": ons.PORTAL if ons.enabled(datasette) else None,
            "ons_api": datasette.urls.path(ons.PATH),
        },
        request=request,
        view_name="open-data-search",
    )
    return Response.html(html, headers={"Cache-Control": "no-store"})
