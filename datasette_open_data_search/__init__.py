"""Find public datasets and hand the selected export to Import from URL."""

from urllib.parse import urlencode

from datasette import Forbidden, Response, hookimpl
from datasette_import_from_url.errors import ImportProblem
from datasette_import_from_url.permissions import authorized

PATH = "/-/open-data"
PORTALS = {
    "data.sf.gov": "San Francisco",
    "data.cityofnewyork.us": "New York City",
    "data.cityofchicago.org": "Chicago",
    "data.seattle.gov": "Seattle",
    "data.lacity.org": "Los Angeles",
}

# PxStat statistics portals. The browser searches their APIs directly.
PXSTAT_PORTALS = [
    {
        "host": "data.cso.ie",
        "name": "Ireland (CSO)",
        "api": "https://ws.cso.ie",
        "site": "https://data.cso.ie",
        "source": "Central Statistics Office, Ireland",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "language": "en",
    },
    {
        "host": "data.nisra.gov.uk",
        "name": "Northern Ireland (NISRA)",
        "api": "https://ws-data.nisra.gov.uk",
        "site": "https://data.nisra.gov.uk",
        "source": "Northern Ireland Statistics and Research Agency",
        "license": "Open Government Licence v3.0",
        "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
        "language": "en",
    },
]

# The UK Office for National Statistics. The browser searches its APIs directly.
ONS_PORTAL = {
    "host": "www.ons.gov.uk",
    "aliases": ["ons.gov.uk", "api.beta.ons.gov.uk"],
    "name": "United Kingdom (ONS)",
    "api": "https://api.beta.ons.gov.uk",
    "site": "https://www.ons.gov.uk",
    "source": "Office for National Statistics",
    "license": "Open Government Licence v3.0",
    "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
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
    return [(f"^{PATH}$", search)]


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
            "pxstat_portals": PXSTAT_PORTALS,
            "ons_portal": ONS_PORTAL,
        },
        request=request,
        view_name="open-data-search",
    )
    return Response.html(html, headers={"Cache-Control": "no-store"})
