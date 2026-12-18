# datasette-open-data-search

Search public Socrata catalogs and open a prefilled [Import from URL](https://github.com/datasette/datasette-import-from-url) dialog in Datasette.

## Try it

Choose **Search open data** from the home page, a database page to create a new table, or a table page to import into that table. You can also visit `/-/open-data`.

1. Under **Search in**, choose **One portal** or **US catalog**. For one portal, pick a featured city or paste a Socrata portal URL such as `https://data.austintexas.gov/`.
2. Enter a search term or leave the field blank to browse. In the US catalog, click the portal name under a result to search just that portal. Click a dataset title to read about it on the portal.
3. Click **Import** to open the dialog with the full CSV export URL and a suggested name for a new table. Click **Preview rows**. The **Table metadata** section suggests the dataset name and its public page as the source. Review the settings and choose **Start import**.

**Recent portals** remembers custom portals you search successfully and portals you choose from results by clicking their name, opening a dataset or choosing **Import**. The list stores only hostnames in this browser’s localStorage. Choose **One portal** to use a recent portal or click the × next to its name to forget it.

With an empty search, Socrata lists the most viewed datasets first. With keywords, it ranks matches by relevance. **Sort by** changes the order across all pages. Choose a date, name, category or view count for the past week, past month or all time.

Searches are linkable. For example, `/-/open-data?database=data&portal=data.sf.gov&q=film` searches San Francisco's catalog for film datasets. Replace `portal=data.sf.gov` with `region=us` to search across the US catalog. Add `&order=updatedAt` for recently updated datasets or `&table=locations` for an existing table.

The browser sends search terms directly to Socrata’s US catalog using the [Discovery API](https://dev.socrata.com/docs/other/discovery). For a single portal, it also sends the hostname. As results come into view the browser asks the portal for each dataset's [row count](https://dev.socrata.com/docs/functions/count). When a positive count is available, the import link includes it as `expected_rows` so the dialog can show progress. You can also start an import without waiting for the count.

Datasette fetches the [CSV export](https://dev.socrata.com/docs/queries/index.html) when you request a preview or start an import. The same permissions apply as for Import from URL.

## Development

Requires Python 3.11 or later and Datasette 1.0a49 or later. The import dialog needs the `#import-from-url` feature, which is missing from `datasette-import-from-url` 0.1a0 on PyPI. For now, put the import plugin checkout with fragment support in `../datasette-import-from-url`. The local uv configuration uses that checkout.

```bash
uv run datasette serve --create data.db --internal internal.db --root
```

Run the tests with `uv run pytest`. To include the browser tests, run the following commands.

```bash
uv run --with playwright playwright install chromium
uv run --with playwright python -m pytest
```
