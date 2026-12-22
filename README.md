# datasette-open-data-search

[![PyPI](https://img.shields.io/pypi/v/datasette-open-data-search.svg)](https://pypi.org/project/datasette-open-data-search/)
[![Changelog](https://img.shields.io/github/v/release/datasette/datasette-open-data-search?include_prereleases&label=changelog)](https://github.com/datasette/datasette-open-data-search/releases)
[![Tests](https://github.com/datasette/datasette-open-data-search/actions/workflows/test.yml/badge.svg)](https://github.com/datasette/datasette-open-data-search/actions/workflows/test.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/datasette/datasette-open-data-search/blob/main/LICENSE)

Search public Socrata catalogs, [PxStat](https://github.com/CSOIreland/PxStat) statistics portals and the UK's Office for National Statistics, and open a prefilled [Import from URL](https://github.com/datasette/datasette-import-from-url) dialog in Datasette.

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

To use another PxStat portal, paste its website URL under **Portal URL**. If Socrata's catalog doesn't know the host, Datasette checks whether it is PxStat. It reads the portal's API address from the website's `js/env/app.env.js`, as PxStat's own client does, or checks that the host answers like a PxStat API. Found portals join **Recent portals**. Checking a new host makes the Datasette server contact it, so only actors with `import-from-url` permission on a database can add portals. Requests go through Import from URL's network checks.

PxStat's own search returns at most 100 tables and ranks them loosely. For a better search, Datasette can download a portal's whole catalog (about 25 MB for the CSO, a few seconds) and keep a copy with a full-text index in its internal database. That is a big request to the portal, so the page asks first:

- Until someone agrees, the browser uses PxStat's own search API directly, as it does with Socrata's catalog. It ranks titles with more of your words first. You need to enter keywords, and there are no topic or frequency filters.
- **Download the catalog** makes Datasette download it. From then on everyone using this Datasette searches its copy, with no further questions. Use `--internal internal.db` to keep it across restarts. Catalogs are refreshed in the background once a day.
- **No, use PxStat's search** is remembered in this browser. **Download the full catalog** under the search box changes your mind.
- If a download fails, the page falls back to PxStat's own search and says why.

Downloading needs the same permission as Import from URL. An administrator can also download catalogs at startup with `prefetch`, which counts as agreeing for everyone.

A slower PxStat API maps tables to topics. It loads in the background after the catalog, taking about five minutes for the CSO, and the **Topic** filter fills in as topics arrive. Until then, searches match only titles, codes and dimension names.

With a PxStat portal selected and its catalog downloaded:

- Search words are stemmed and matched against table codes, titles, dimension names and topics. Leave the search blank to browse.
- Filter by **Topic** or **Frequency**, and sort by relevance, date, series length, code or title.
- As results come into view, Datasette reads each table's metadata to show the exact number of rows an import will create.
- **Import** opens the dialog with the full CSV export, a table name such as `hpm09_residential_property_price_index`, and the title, source link and licence as table metadata.
- For CSO tables, **Friendly column names** renames columns such as `TLIST(M1)` and `C02803V03373` to `month_code` and `type_of_residential_property_code`. Other portals label their columns slightly differently, so their tables keep PxStat's column names.

Searches are linkable: `/-/open-data?database=data&portal=data.cso.ie&q=rent&frequency=Q1&subject=Housing`.

Configuration, all optional:

```yaml
plugins:
  datasette-open-data-search:
    pxstat:
      language: en          # or "ga" for Irish titles and labels where a portal has them
      max_age_hours: 24     # refresh cached catalogs after this long
      prefetch: false       # true, or a list of hosts, to download catalogs at startup
      custom_portals: true  # let users with import-from-url add PxStat portals by URL
      hide: []              # built-in portals to remove, e.g. [data.nisra.gov.uk]
      portals:              # more portals, or changes to the built-in ones
      - site: https://data.example.org
        name: Example Statistics
        license: CC BY 4.0
```

### Datasette Agent

With [datasette-agent](https://github.com/datasette/datasette-agent) installed, an agent gets four tools for PxStat portals: `pxstat_docs`, `search_pxstat`, `pxstat_table_details` and `show_pxstat_import_form`. The last opens the prefilled import dialog for you to review: the agent itself imports nothing. Without a downloaded catalog, `search_pxstat` uses PxStat's own search and tells the agent to ask you before passing `download_catalog: true`.

## The UK's Office for National Statistics

**United Kingdom (ONS)** searches the [Office for National Statistics](https://www.ons.gov.uk/), whose data is under the Open Government Licence v3.0. Pasting `ons.gov.uk` chooses it too. ONS has its own APIs, so hovering over its button shows **ONS**. Unlike a PxStat catalog, ONS's table list is small (about 35 KB compressed), so Datasette keeps it without asking. **Show** switches between two kinds of data:

- **Tables**: about 340 tables from [ONS's dataset API](https://developer.ons.gov.uk/), about 290 of them from Census 2021, each with a tidy CSV download. ONS's search doesn't cover them, so Datasette keeps the list in memory, refreshes it daily and searches it. **Topic** filters by ONS theme, with Census 2021 as its own topic, and **Frequency** by how often a table is released. Leave the search box empty to browse, newest first. As results come into view Datasette reads each table's latest version for its file size, the exact number of rows and the address of the CSV file itself, which ONS's download links redirect to.
- **Time series**: single series such as `CHBF`, RPI: Housing, found with ONS's own search. It needs keywords and returns at most 100. Each series imports from its JSON as one row per month, or per quarter or year if it has no months, with the date, a numeric value and the year, month and quarter.

Searches are linkable: `/-/open-data?database=data&portal=www.ons.gov.uk&subject=Census+2021` or `&type=series&q=rpi+housing`.

Set `ons: false` under the plugin's configuration to remove ONS, or `ons: {max_age_hours: 6}` to refresh the table list more often. With datasette-agent, an agent also gets `search_ons`, `ons_details` and `show_ons_import_form`.

> [!IMPORTANT]
> ONS refuses downloads that carry no `User-Agent` header, and Import from URL 0.1a1 sends none, so ONS imports fail with HTTP 403. Search works; importing needs a version of Import from URL that sends a User-Agent. Datasette's own requests to ONS, for searching and details, send one.

## Development

The local uv configuration uses a checkout of [datasette-import-from-url](https://github.com/datasette/datasette-import-from-url) in `../datasette-import-from-url`.

```bash
uv run datasette serve --create data.db --internal internal.db --root
```

Run the tests with `uv run pytest`. Tests use fake PxStat APIs. To check the PxStat assumptions against the real CSO and NISRA portals, run `PXSTAT_LIVE=1 uv run pytest tests/pxstat/test_live.py`. To include the browser tests, run the following commands.

```bash
uv run --with playwright playwright install chromium
uv run --with playwright python -m pytest
```
