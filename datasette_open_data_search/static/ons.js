// The UK Office for National Statistics (ONS) for open data search. search.js
// calls this for the ONS button or a pasted ons.gov.uk address.
//
// ONS's APIs allow requests from any web page, so the browser does the work:
//
// - Tables: ONS's dataset API lists about 340 tables, each with a tidy CSV
//   download. The list is small (about 35 KB compressed), so the browser
//   fetches it once and searches it in the page. As results come into view
//   it reads each table's latest version for its CSV size and the exact
//   number of rows: one per combination of dimension options.
// - Time series: ONS's own search finds single series such as RPI: Housing.
//   Each series has clean JSON, so the import takes just its monthly,
//   quarterly or yearly observations.
//
// Datasette is only involved when you preview or import a table.
window.OdsOns = (ctx) => {
  const { root, message, results, template, pager, prev, next, status } = ctx;
  const button = root.querySelector("button[data-ons]");
  if (!button) return { handles: () => false, canonical: (domain) => domain, show() {}, restore() {} };
  const portal = JSON.parse(button.dataset.portal);
  const aliases = new Set([portal.host, ...(portal.aliases || [])]);
  const panel = root.querySelector(".ods-pxstat");
  const note = panel.querySelector(".ods-pxstat-note");
  const type = document.getElementById("ods-ons-type");
  const typeOption = type.closest("label");
  const sort = document.getElementById("ods-pxstat-order");
  const longest = sort.querySelector('[value="periods"]');
  const pageSize = 10;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const fetchOptions = { credentials: "omit", referrerPolicy: "no-referrer", redirect: "error" };
  const details = new Map();
  const searches = new Map();
  let tableList = null;

  function handles(domain) {
    return !!domain && aliases.has(domain);
  }

  // ons.gov.uk and api.beta.ons.gov.uk mean the ONS button.
  function canonical(domain) {
    return handles(domain) ? portal.host : domain;
  }

  function plural(count, word, many = word + "s") {
    return count.toLocaleString() + " " + (count === 1 ? word : many);
  }

  function megabytes(bytes) {
    if (!(bytes > 0)) return null;
    if (bytes < 1e6) return Math.max(1, Math.round(bytes / 1e3)) + " KB";
    return (bytes < 1e7 ? (bytes / 1e6).toFixed(1) : Math.round(bytes / 1e6)) + " MB";
  }

  function text(value) {
    return typeof value === "string" && value.trim() ? value.trim() : null;
  }

  // Only follow links to ONS's own hosts.
  function onsUrl(value) {
    try {
      const url = new URL(value);
      if (url.protocol === "https:" && (url.hostname === "ons.gov.uk" || url.hostname.endsWith(".ons.gov.uk"))) return url.href;
    } catch {
      // Not a URL.
    }
    return null;
  }

  function show(on) {
    typeOption.hidden = !on;
    // "Longest series" means nothing for ONS tables.
    longest.hidden = on;
    if (on) {
      ctx.show(true);
      if (sort.value === "periods") sort.value = "relevance";
    }
  }

  function tableName(code, title) {
    let name = code.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
    for (const word of title.toLowerCase().replace(/[^a-z0-9]+/g, "_").split("_")) {
      if (!word) continue;
      if (name.length + 1 + word.length > 60) break;
      name += "_" + word;
    }
    return name;
  }

  function licence(params) {
    params["metadata.source"] = portal.source;
    params["metadata.license"] = portal.license;
    params["metadata.license_url"] = portal.license_url;
    return params;
  }

  // One table from ONS's dataset list.
  function tableRow(item) {
    const code = text(item?.id);
    const title = text(item?.title) || code;
    if (!code || !/^[A-Za-z0-9_.-]{1,100}$/.test(code) || item.type === "static") return null;
    const version = onsUrl(item.links?.latest_version?.href);
    const parts = version && /\/datasets\/[^/]+\/editions\/([^/]+)\/versions\/(\d+)$/.exec(new URL(version).pathname);
    if (!parts) return null;
    const pageUrl = portal.site + "/datasets/" + encodeURIComponent(code);
    const keywords = Array.isArray(item.keywords) ? item.keywords.filter((k) => typeof k === "string") : [];
    const frequency = text(item.release_frequency);
    return {
      kind: "table",
      code,
      title,
      version,
      edition: decodeURIComponent(parts[1]),
      description: text(item.description) || "",
      keywords,
      census: /^cantabular/.test(item.type || ""),
      frequency: frequency && !/^(to be announced|tbc)$/i.test(frequency) ? frequency : null,
      updated: text(item.last_updated),
      page_url: pageUrl,
      import: licence({
        // The latest version's CSV, which ONS redirects to the file.
        url: "https://download.ons.gov.uk/downloads/datasets/" + encodeURIComponent(code) +
          "/editions/" + parts[1] + "/versions/" + parts[2] + ".csv",
        format: "csv",
        "metadata.title": code + ": " + title,
        "metadata.source_url": pageUrl,
        table_name: tableName(code, title),
      }),
    };
  }

  function loadTables() {
    tableList ??= (async () => {
      const items = [];
      for (let offset = 0; offset < 20000; offset += 1000) {
        const response = await fetch(portal.api + "/v1/datasets?limit=1000&offset=" + offset, {
          ...fetchOptions, signal: AbortSignal.timeout(30000),
        });
        if (!response.ok) throw new Error("The ONS table list failed to load (HTTP " + response.status + "). Try again.");
        const data = await response.json();
        if (!Array.isArray(data?.items)) throw new Error("Unexpected response from ONS. Try again.");
        items.push(...data.items);
        if (!data.items.length || items.length >= (data.total_count || 0)) break;
      }
      return items.map(tableRow).filter(Boolean);
    })().catch((error) => {
      tableList = null;
      throw error;
    });
    return tableList;
  }

  function words(term) {
    return (term.toLowerCase().match(/[\p{L}\p{N}]+/gu) || []).filter((w) => w.length > 1);
  }

  // Tables with every word, scored by how many are in the title. If no
  // table has them all, tables with any of them.
  function matchTables(rows, term) {
    const wanted = words(term);
    if (!wanted.length) return rows.map((row) => ({ ...row, score: 0 }));
    const scored = rows.map((row) => {
      const title = row.title.toLowerCase();
      const other = [row.code, row.description, ...row.keywords, row.census ? "census 2021" : ""].join(" ").toLowerCase();
      const inTitle = wanted.filter((w) => title.includes(w)).length;
      const found = wanted.filter((w) => title.includes(w) || other.includes(w)).length;
      return { ...row, score: inTitle * 2 + found, all: found === wanted.length };
    });
    const all = scored.filter((row) => row.all);
    return all.length ? all : scored.filter((row) => row.score > 0);
  }

  // One series from ONS's search.
  function seriesRow(item, position) {
    const cdid = text(item?.cdid);
    const uri = text(item?.uri);
    if (!cdid || !/^[A-Za-z0-9]{1,12}$/.test(cdid) || !uri || !/^\/[a-z0-9/_-]+$/i.test(uri)) return null;
    const title = text(item.title) || cdid;
    const dataset = text(item.dataset_id);
    const pageUrl = portal.site + uri;
    return {
      kind: "series",
      position,
      code: cdid,
      title,
      dataset,
      description: text(item.summary) || "",
      updated: text(item.release_date),
      page_url: pageUrl,
      import: licence({
        url: pageUrl + "/data",
        format: "json",
        // The most detailed observations the series has. Months until the
        // series is read.
        json_key: "months",
        // ONS's JSON gives numbers as strings, and label repeats date.
        "type.value": "float",
        "type.year": "integer",
        skip: "label",
        "metadata.title": cdid + ": " + title,
        "metadata.source_url": pageUrl,
        table_name: tableName(cdid, title),
      }),
    };
  }

  async function searchSeries(term, signal) {
    if (searches.has(term)) return searches.get(term);
    const params = new URLSearchParams({ q: term, content_type: "timeseries", limit: 100 });
    const response = await fetch(portal.api + "/v1/search?" + params, { ...fetchOptions, signal });
    if (!response.ok) throw new Error("ONS search failed (HTTP " + response.status + "). Try again.");
    const data = await response.json();
    if (!Array.isArray(data?.items)) throw new Error("Unexpected response from ONS. Try again.");
    const rows = data.items.map(seriesRow).filter(Boolean);
    searches.set(term, rows);
    return rows;
  }

  function ordered(rows, order, term) {
    const updated = (a, b) => (b.updated || "").localeCompare(a.updated || "");
    const by = {
      relevance: (a, b) => a.kind === "series" ? a.position - b.position
        : (b.score - a.score) || updated(a, b),
      updated,
      oldest: (a, b) => (a.updated || "").localeCompare(b.updated || ""),
      code: (a, b) => a.code.localeCompare(b.code),
      title: (a, b) => a.title.localeCompare(b.title),
    };
    // With no words, the newest tables come first.
    const sorter = order === "relevance" && !words(term).length ? updated : by[order] || by.relevance;
    return [...rows].sort(sorter);
  }

  function importHref(item) {
    const params = new URLSearchParams(item.import);
    if (root.hasAttribute("data-existing")) params.delete("table_name");
    const info = details.get(item.kind + "/" + item.code + "/" + (item.dataset || ""));
    if (info?.url) params.set("url", info.url);
    if (info?.json_key) params.set("json_key", info.json_key);
    if (info?.rows > 0) params.set("expected_rows", info.rows);
    return root.dataset.destination + "#import-from-url?" + params;
  }

  function metaText(item, info) {
    const meta = [];
    if (info?.rows > 0) meta.push(plural(info.rows, "row"));
    if (item.kind === "table") {
      const edition = item.census ? "Census 2021" : item.edition !== "time-series" && "Edition " + item.edition;
      meta.push(megabytes(info?.bytes), item.frequency, edition);
    } else {
      meta.push(info?.frequency, info?.first && (info.first === info.last ? info.first : info.first + " – " + info.last));
      if (item.dataset) meta.push("Dataset " + item.dataset);
    }
    const updated = Date.parse(info?.released || item.updated);
    if (Number.isFinite(updated)) meta.push((item.kind === "series" ? "Released " : "Updated ") + dates.format(updated));
    return meta.filter(Boolean).join("  ·  ");
  }

  function resultItem(item) {
    const node = template.content.firstElementChild.cloneNode(true);
    node._item = item;
    const source = node.querySelector(".ods-source");
    source.href = item.page_url;
    source.textContent = item.title;
    const code = document.createElement("span");
    code.className = "ods-code";
    code.textContent = item.code;
    node.querySelector(".ods-info-line").prepend(code);
    node.querySelector(".ods-meta").textContent = metaText(item);
    node.querySelector(".ods-description").textContent = item.description;
    const link = node.querySelector(".ods-import");
    link.href = importHref(item);
    link.setAttribute("aria-label", "Import " + item.code + " " + item.title);
    return node;
  }

  async function json(url, signal) {
    const response = await fetch(url, { ...fetchOptions, signal });
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  // The CSV address, size and row count of a table's latest version.
  async function tableDetails(item, signal) {
    const version = await json(item.version, signal);
    const csv = version?.downloads?.csv;
    const download = onsUrl(csv?.href);
    if (!download) return { missing: true };
    const dimensions = Array.isArray(version.dimensions) ? version.dimensions : [];
    const counts = await Promise.all(dimensions.map((d) =>
      json(item.version + "/dimensions/" + encodeURIComponent(d?.name) + "/options?limit=1", signal)
        .then((options) => options?.total_count)
    ));
    const exact = counts.length && counts.every((n) => Number.isSafeInteger(n) && n >= 0);
    return {
      // This address redirects to the file, and Datasette follows it when
      // it imports. The file's own host doesn't always allow browser
      // requests, so the browser doesn't look for it.
      url: download,
      rows: exact ? counts.reduce((a, b) => a * b, 1) : null,
      bytes: Number(csv.size) || null,
      released: text(version.release_date),
    };
  }

  const FREQUENCIES = [["months", "Monthly"], ["quarters", "Quarterly"], ["years", "Annual"]];

  // A series' observations: use the most detailed it has.
  async function seriesDetails(item, signal) {
    const data = await json(item.import.url, signal);
    for (const [key, frequency] of FREQUENCIES) {
      const rows = Array.isArray(data?.[key]) ? data[key] : [];
      if (!rows.length) continue;
      const label = (row) => text(row?.date) || text(row?.label);
      const others = FREQUENCIES.filter(([k]) => k !== key && Array.isArray(data[k]) && data[k].length)
        .map(([, f]) => f.toLowerCase());
      return {
        json_key: key,
        rows: rows.length,
        frequency: frequency + (others.length ? " (also " + others.join(", ") + ")" : ""),
        first: label(rows[0]),
        last: label(rows[rows.length - 1]),
        released: text(data.description?.releaseDate),
        unit: text(data.description?.unit),
      };
    }
    return { missing: true };
  }

  async function loadDetails(node, signal) {
    const item = node._item;
    const key = item.kind + "/" + item.code + "/" + (item.dataset || "");
    const timeout = AbortSignal.any([signal, AbortSignal.timeout(20000)]);
    try {
      if (!details.has(key)) {
        details.set(key, await (item.kind === "table" ? tableDetails(item, timeout) : seriesDetails(item, timeout)));
      }
      if (signal.aborted) return;
      const info = details.get(key);
      const link = node.querySelector(".ods-import");
      if (info.missing) {
        link.removeAttribute("href");
        link.setAttribute("aria-disabled", "true");
        link.textContent = item.kind === "table" ? "No CSV download" : "No data";
        return;
      }
      node.querySelector(".ods-meta").textContent = metaText(item, info);
      if (info.unit && !item.description) node.querySelector(".ods-description").textContent = info.unit;
      link.href = importHref(item);
    } catch {
      // Keep the search result. Import still works without the details.
    }
  }

  function observeDetails(items, signal) {
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        loadDetails(entry.target, signal);
      }
    }, { rootMargin: "120px 0px" });
    signal.addEventListener("abort", () => observer.disconnect(), { once: true });
    for (const item of items) observer.observe(item);
  }

  function writeUrl(params, restore) {
    if (restore) return;
    const url = new URL(location.href);
    for (const name of ["region", "portal", "q", "subject", "frequency", "type", "order", "page"]) url.searchParams.delete(name);
    for (const [name, value] of params) url.searchParams.set(name, value);
    if (url.href !== location.href) history.pushState(null, "", url);
  }

  function showPage(rows, total, page) {
    const items = rows.map(resultItem);
    results.append(...items);
    const pages = Math.ceil(total / pageSize);
    pager.hidden = pages < 2;
    pager.querySelector("span").textContent = "Page " + page + " of " + pages.toLocaleString();
    prev.disabled = page <= 1;
    next.disabled = page >= pages;
    prev.onclick = () => { ctx.search(page - 1); status.focus(); };
    next.onclick = () => { ctx.search(page + 1); status.focus(); };
    return items;
  }

  async function search(domain, page, { restore = false, signal }) {
    show(true);
    const series = type.value === "series";
    const term = ctx.query.value.trim();
    const order = sort.value;
    const params = new URLSearchParams({ portal: portal.host });
    if (term) params.set("q", term);
    if (series) params.set("type", "series");
    if (order !== "relevance") params.set("order", order);
    if (page > 1) params.set("page", page);
    writeUrl(params, restore);
    note.textContent = series
      ? "Searching ONS time series with ONS’s own search, which finds at most 100. Each imports as one row per month, quarter or year."
      : "Your browser searches ONS’s list of tables, each with a CSV download. Search with no words to browse them.";
    if (series && !term) {
      message("Enter a search term. ONS’s time series search needs keywords.");
      return;
    }
    message("Searching " + portal.name + "…");
    try {
      const found = series ? await searchSeries(term, signal) : matchTables(await loadTables(), term);
      if (signal.aborted) return;
      const rows = ordered(found, order, term);
      if (!rows.length) {
        message("No " + (series ? "time series" : "tables") + " found in " + portal.name + ". Try fewer or different words.");
        return;
      }
      const start = (page - 1) * pageSize;
      if (start >= rows.length) {
        message("No more results.");
        return;
      }
      const count = series
        ? (rows.length >= 100 ? "100 or more time series" : plural(rows.length, "time series", "time series"))
        : plural(rows.length, "table");
      message(count + " in " + portal.name);
      observeDetails(showPage(rows.slice(start, start + pageSize), rows.length, page), signal);
    } catch (error) {
      if (signal.aborted) return;
      message(error instanceof TypeError || error instanceof SyntaxError
        ? "Could not reach " + portal.name + ". Check your connection and try again."
        : error.message, true);
    }
  }

  // Restore what to show from the page URL. search.js restores the sort.
  function restore(params) {
    type.value = params.get("type") === "series" ? "series" : "tables";
  }

  type.onchange = () => ctx.search();

  return { handles, canonical, show, search, restore };
};
