# datasette-open-data-search

[![PyPI](https://img.shields.io/pypi/v/datasette-open-data-search.svg)](https://pypi.org/project/datasette-open-data-search/)
[![Changelog](https://img.shields.io/github/v/release/datasette/datasette-open-data-search?include_prereleases&label=changelog)](https://github.com/datasette/datasette-open-data-search/releases)
[![Tests](https://github.com/datasette/datasette-open-data-search/actions/workflows/test.yml/badge.svg)](https://github.com/datasette/datasette-open-data-search/actions/workflows/test.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/datasette/datasette-open-data-search/blob/main/LICENSE)

Search public Socrata catalogs and [PxStat](https://github.com/CSOIreland/PxStat) statistics portals, and open a prefilled [Import from URL](https://github.com/datasette/datasette-import-from-url) dialog in Datasette.

## Installation

Requires Python 3.11 or later and Datasette 1.0a49 or later.

```bash
datasette install datasette-open-data-search
```

This also installs [datasette-import-from-url](https://pypi.org/project/datasette-import-from-url/).

## Try it

To try it locally, run this command and open the one-time sign-in link it prints.

```bash
datasette serve --create data.db --internal internal.db --root
```

Choose **Search open data** from the home page, a database page to create a new table, or a table page to import into that table. You can also visit `/-/open-data`.

1. Under **Search in**, choose **One portal** or **US catalog**. For one portal, pick a featured city or paste a Socrata portal URL such as `https://data.austintexas.gov/`.
2. Enter a search term or leave the field blank to browse. In the US catalog, click the portal name under a result to search just that portal. Click a dataset title to read about it on the portal.
3. Click **Import** to open the dialog with the full CSV export URL and a suggested name for a new table. Click **Preview rows**. The **Table metadata** section suggests the dataset name and its public page as the source. Review the settings and choose **Start import**.

**Recent portals** remembers custom portals you search successfully and portals you choose from results by clicking their name, opening a dataset or choosing **Import**. The list stores only hostnames in this browser’s localStorage. Choose **One portal** to use a recent portal or click the × next to its name to forget it.

With an empty search, Socrata lists the most viewed datasets first. With keywords, it ranks matches by relevance. **Sort by** changes the order across all pages. Choose a date, name, category or view count for the past week, past month or all time.

Searches are linkable. For example, `/-/open-data?database=data&portal=data.sf.gov&q=film` searches San Francisco's catalog for film datasets. Replace `portal=data.sf.gov` with `region=us` to search across the US catalog. Add `&order=updatedAt` for recently updated datasets or `&table=locations` for an existing table.

The browser sends search terms directly to Socrata’s US catalog using the [Discovery API](https://dev.socrata.com/docs/other/discovery). For a single portal, it also sends the hostname. As results come into view the browser asks the portal for each dataset's [row count](https://dev.socrata.com/docs/functions/count). When a positive count is available, the import link includes it as `expected_rows` so the dialog can show progress. You can also start an import without waiting for the count.

Datasette fetches the [CSV export](https://dev.socrata.com/docs/queries/index.html) when you request a preview or start an import. The same permissions apply as for Import from URL.

## PxStat statistics portals

PxStat is the statistics publishing system of Ireland's Central Statistics Office and of NISRA in Northern Ireland. Two portals are built in, alongside the city buttons. Hover over a portal button to see whether it is Socrata or PxStat:

- **Ireland (CSO)**: [data.cso.ie](https://data.cso.ie/), about 13,000 tables under CC BY 4.0
- **Northern Ireland (NISRA)**: [data.nisra.gov.uk](https://data.nisra.gov.uk/), about 1,300 tables under the Open Government Licence v3.0

As with Socrata, the browser searches PxStat directly. It uses PxStat's own search API, which needs keywords and returns at most 100 tables. PxStat ranks them loosely, so the page puts tables with more of your words in their titles first. **Sort by** reorders them by date, series length, code or title.

As results come into view the browser reads each table's metadata for the exact number of rows an import will create. **Import** opens the dialog with the full CSV export, a table name such as `hpm09_residential_property_price_index`, and the title, source link and licence as table metadata. For CSO tables, **Friendly column names** renames columns such as `TLIST(M1)` and `C02803V03373` to `month_code` and `type_of_residential_property_code`. Other portals label their columns slightly differently, so their tables keep PxStat's column names.

To use another PxStat portal, paste its API address, such as `ws.cso.ie`. Browsers can't read a PxStat website's settings to find its API. When Socrata's catalog doesn't know a pasted host, choose **Check for a PxStat API**: the browser contacts the host only then. Found portals join **Recent portals**.

Searches are linkable: `/-/open-data?database=data&portal=data.cso.ie&q=rent&order=updated`.

## Development

The local uv configuration uses a checkout of [datasette-import-from-url](https://github.com/datasette/datasette-import-from-url) in `../datasette-import-from-url`.

```bash
uv run datasette serve --create data.db --internal internal.db --root
```

Run the tests with `uv run pytest`. To include the browser tests, run the following commands.

```bash
uv run --with playwright playwright install chromium
uv run --with playwright python -m pytest
```
