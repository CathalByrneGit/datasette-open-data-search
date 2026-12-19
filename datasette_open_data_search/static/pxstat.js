// PxStat portals for open data search. search.js calls this for portals that
// are PxStat rather than Socrata.
//
// Like Socrata's catalog, PxStat's APIs allow requests from any web page, so
// the browser searches them directly with PxStat's own search: at most 100
// tables, which the page ranks by how many of the words are in each title. As
// results come into view it reads each table's metadata for its row count and,
// for CSO tables, friendly column names. Datasette is only involved when you
// preview or import a table.
window.OdsPxStat = (ctx) => {
  const { root, message, results, template, pager, prev, next, status } = ctx;
  const panel = root.querySelector(".ods-pxstat");
  const names = document.getElementById("ods-pxstat-names");
  const namesOption = names.closest("label");
  const note = panel.querySelector(".ods-pxstat-note");
  const sort = document.getElementById("ods-pxstat-order");
  const socrataSort = document.getElementById("ods-order").closest(".ods-sort");
  const pxstatSort = sort.closest(".ods-sort");
  const storageKey = "datasette-open-data-search.pxstat";
  const pageSize = 10;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const fetchOptions = { credentials: "omit", referrerPolicy: "no-referrer", redirect: "error" };
  const details = new Map();
  const searches = new Map();
  // Featured portals come from the page. Portals found from a pasted API
  // address are remembered in this browser.
  const portals = new Map(
    [...root.querySelectorAll("button[data-pxstat]")].map((b) => [b.dataset.domain, JSON.parse(b.dataset.portal)])
  );
  const featured = new Set(portals.keys());
  // A featured portal's API address, such as ws.cso.ie, means that portal.
  const aliases = new Map([...portals.values()].map((p) => [new URL(p.api).host, p.host]));
  for (const host of readKnown()) portals.set(host, customPortal(host));

  function readKnown() {
    try {
      const stored = JSON.parse(localStorage.getItem(storageKey));
      if (Array.isArray(stored)) return stored.filter((h) => ctx.validDomain(h) && !featured.has(h));
    } catch {
      // Storage can be disabled or contain invalid JSON.
    }
    return [];
  }

  function saveKnown() {
    try {
      const custom = [...portals.keys()].filter((h) => !featured.has(h));
      localStorage.setItem(storageKey, JSON.stringify(custom.slice(-20)));
    } catch {
      // Still works for this page if storage is unavailable.
    }
  }

  // A portal pasted as its API address, such as ws.cso.ie.
  function customPortal(host) {
    return { host, name: host, api: "https://" + host, site: null, language: "en" };
  }

  function handles(domain) {
    return !!domain && (portals.has(domain) || aliases.has(domain));
  }

  function label(domain) {
    return portals.get(domain)?.name || domain;
  }

  function plural(count, word) {
    return count.toLocaleString() + " " + word + (count === 1 ? "" : "s");
  }

  // Check whether a host Socrata doesn't know answers like a PxStat API.
  // Browsers can't read a PxStat website's settings, so this needs the API
  // address (ws.cso.ie rather than data.cso.ie).
  async function detect(domain, signal) {
    try {
      const response = await fetch(
        "https://" + domain + "/public/api.restful/PxStat.Config.Config_API.Ping",
        { ...fetchOptions, signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]) }
      );
      if (!response.ok || !/success/i.test(await response.text())) return false;
    } catch {
      return false;
    }
    portals.set(domain, customPortal(domain));
    saveKnown();
    return true;
  }

  // After Socrata says no, offer to check the host for a PxStat API.
  function offerCheck(domain, found) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ods-pxstat-check";
    button.textContent = "Check for a PxStat API";
    button.onclick = async () => {
      button.disabled = true;
      message("Checking " + domain + " for a PxStat API…");
      if (await detect(domain, AbortSignal.timeout(15000))) {
        found();
      } else {
        message("No PxStat API found at " + domain + " either. For a PxStat portal, paste its API address, such as ws.cso.ie.", true);
      }
    };
    status.append(" ", button);
  }

  function show(on) {
    panel.hidden = !on;
    pxstatSort.hidden = !on;
    socrataSort.hidden = on;
    root.classList.toggle("ods-pxstat-active", on);
  }

  function importHref(item) {
    const params = new URLSearchParams(item.import);
    if (root.hasAttribute("data-existing")) params.delete("table_name");
    const info = details.get(item.portal + "/" + item.code);
    if (info?.expected_rows > 0) params.set("expected_rows", info.expected_rows);
    // Friendly names are predicted from metadata for CSO tables only.
    if (info?.suggested_names && names.checked) {
      for (const [column, name] of Object.entries(info.suggested_names)) params.set("name." + column, name);
    }
    return root.dataset.destination + "#import-from-url?" + params;
  }

  function resultItem(item) {
    const node = template.content.firstElementChild.cloneNode(true);
    node._item = item;
    const source = node.querySelector(".ods-source");
    if (item.page_url) source.href = item.page_url;
    source.textContent = item.title;
    const code = document.createElement("span");
    code.className = "ods-code";
    code.textContent = item.code;
    node.querySelector(".ods-info-line").prepend(code);
    const meta = [item.frequency];
    if (item.first_period) {
      meta.push(item.first_period === item.last_period ? item.first_period : item.first_period + " – " + item.last_period);
    }
    const updated = Date.parse(item.updated);
    if (Number.isFinite(updated)) meta.push("Updated " + dates.format(updated));
    node.querySelector(".ods-meta").textContent = meta.filter(Boolean).join("  ·  ");
    const about = [[item.subject, item.product].filter(Boolean).join(" › ")];
    if (item.dimensions.length) about.push("By " + item.dimensions.join(", "));
    node.querySelector(".ods-description").textContent = about.filter(Boolean).join(". ");
    const link = node.querySelector(".ods-import");
    link.href = importHref(item);
    link.setAttribute("aria-label", "Import " + item.code + " " + item.title);
    return node;
  }

  // Metadata gives the exact number of rows: one per combination of
  // dimension values.
  function slug(text) {
    return String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "column";
  }

  // CSO CSV exports have a code column named after each dimension's ID, then
  // a label column named after its label (with " Label" for the statistic),
  // then UNIT and VALUE. Other portals label columns slightly differently, so
  // only CSO tables get friendly names.
  function suggestedNames(dimensions) {
    const names = {};
    const used = new Set();
    const add = (column, name) => {
      if (column in names) return;
      let candidate = name;
      for (let n = 2; used.has(candidate); n++) candidate = name + "_" + n;
      used.add(candidate);
      names[column] = candidate;
    };
    for (const d of dimensions) {
      const base = d.role === "metric" ? "statistic" : slug(d.label);
      add(d.role === "metric" ? d.label + " Label" : d.label, base);
      add(d.id, base + "_code");
    }
    add("UNIT", "unit");
    add("VALUE", "value");
    return names;
  }

  async function metadata(item, signal) {
    const portal = portals.get(item.portal);
    const url = portal.api + "/public/api.restful/PxStat.Data.Cube_API.ReadMetadata/" +
      encodeURIComponent(item.code) + "/JSON-stat/2.0/" + (portal.language || "en");
    const response = await fetch(url, { ...fetchOptions, signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]) });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const data = await response.json();
    const ids = Array.isArray(data?.id) ? data.id : [];
    const sizes = Array.isArray(data?.size) ? data.size : [];
    if (!ids.length || sizes.length !== ids.length || !sizes.every((n) => Number.isSafeInteger(n) && n >= 0)) {
      throw new Error("Unexpected metadata");
    }
    const info = { expected_rows: sizes.reduce((a, b) => a * b, 1) };
    if (portal.column_names) {
      const metric = new Set(data.role?.metric || []);
      info.suggested_names = suggestedNames(ids.map((id) => ({
        id,
        label: typeof data.dimension?.[id]?.label === "string" ? data.dimension[id].label : id,
        role: metric.has(id) ? "metric" : "other",
      })));
    }
    return info;
  }

  async function loadDetails(node, signal) {
    const item = node._item;
    const key = item.portal + "/" + item.code;
    try {
      if (!details.has(key)) details.set(key, await metadata(item, signal));
      if (signal.aborted) return;
      const info = details.get(key);
      const meta = node.querySelector(".ods-meta");
      if (!meta.dataset.rows) {
        meta.dataset.rows = "1";
        meta.prepend(plural(info.expected_rows, "row") + (meta.textContent ? "  ·  " : ""));
      }
      node.querySelector(".ods-import").href = importHref(item);
    } catch {
      // Keep the search result. Import still works without a row count.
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
    for (const name of ["region", "portal", "q", "subject", "frequency", "order", "page"]) url.searchParams.delete(name);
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

  // PxStat's own search API, straight from the browser.
  function apiRow(item, portal, position) {
    const code = item?.MtrCode;
    if (typeof code !== "string" || !/^[A-Za-z0-9]{1,40}$/.test(code)) return null;
    const title = typeof item.MtrTitle === "string" ? item.MtrTitle : code;
    const periods = Array.isArray(item.period) ? item.period.filter((p) => typeof p === "string") : [];
    const text = (value) => (typeof value === "string" ? value : null);
    const pageUrl = portal.site ? portal.site + "/table/" + code : null;
    const params = {
      url: portal.api + "/public/api.restful/PxStat.Data.Cube_API.ReadDataset/" + code + "/CSV/1.0/" + (portal.language || "en"),
      format: "csv",
      "metadata.title": code + ": " + title,
      "metadata.source": (portal.source || portal.name) + " (PxStat)",
    };
    if (pageUrl) params["metadata.source_url"] = pageUrl;
    // Portals added by URL have no known license. Show their copyright holder.
    const license = portal.license || text(item.CprValue);
    if (license) params["metadata.license"] = license;
    if (portal.license && portal.license_url) params["metadata.license_url"] = portal.license_url;
    params.table_name = tableName(code, title);
    return {
      position,
      portal: portal.host,
      code,
      title,
      updated: text(item.RlsLiveDatetimeFrom)?.replace(/T(\d)(?=:)/, "T0$1") || null,
      frequency: frequencyLabel(text(item.FrqCode)) || text(item.FrqValue),
      first_period: periods[0] || null,
      last_period: periods[periods.length - 1] || null,
      period_count: periods.length,
      dimensions: (Array.isArray(item.classification) ? item.classification : [])
        .map((c) => text(c?.ClsValue)).filter(Boolean),
      subject: text(item.SbjValue),
      product: text(item.PrcValue),
      page_url: pageUrl,
      import: params,
    };
  }

  // TLIST(M1) is "Monthly".
  const FREQUENCIES = { A1: "Annual", H1: "Half-yearly", Q1: "Quarterly", M1: "Monthly", W1: "Weekly", D1: "Daily" };

  function frequencyLabel(code) {
    return FREQUENCIES[/\((\w+)\)/.exec(code || "")?.[1]];
  }

  function tableName(code, title) {
    let name = code.toLowerCase();
    for (const word of title.toLowerCase().replace(/[^a-z0-9]+/g, "_").split("_")) {
      if (!word) continue;
      if (name.length + 1 + word.length > 60) break;
      name += "_" + word;
    }
    return name;
  }

  async function apiResults(domain, term, signal) {
    const portal = portals.get(domain);
    const key = domain + "\n" + term;
    if (searches.has(key)) return searches.get(key);
    const response = await fetch(portal.api + "/public/api.jsonrpc", {
      ...fetchOptions,
      signal,
      method: "POST",
      // A plain-text body needs no CORS preflight, which some PxStat servers
      // (NISRA's) don't answer. PxStat reads the JSON-RPC body either way.
      headers: { "Content-Type": "text/plain;charset=UTF-8" },
      body: JSON.stringify({
        jsonrpc: "2.0",
        method: "PxStat.System.Navigation.Navigation_API.Search",
        params: { LngIsoCode: portal.language || "en", Search: term },
        id: 1,
      }),
    });
    if (!response.ok) throw new Error(label(domain) + " search failed (HTTP " + response.status + "). Try again.");
    const data = await response.json();
    if (!Array.isArray(data?.result)) throw new Error("Unexpected response from " + label(domain) + ". Try again.");
    const rows = data.result.map((item, i) => apiRow(item, portal, i)).filter(Boolean);
    searches.set(key, rows);
    return rows;
  }

  // PxStat ranks loosely, so tables whose titles have more of the words come first.
  function ordered(rows, term, order) {
    const words = (term.toLowerCase().match(/\w+/g) || []).filter((w) => w.length > 1);
    const score = (row) => words.filter((w) => row.title.toLowerCase().includes(w)).length;
    const by = {
      relevance: (a, b) => score(b) - score(a) || a.position - b.position,
      updated: (a, b) => (b.updated || "").localeCompare(a.updated || ""),
      oldest: (a, b) => (a.updated || "").localeCompare(b.updated || ""),
      periods: (a, b) => b.period_count - a.period_count,
      code: (a, b) => a.code.localeCompare(b.code),
      title: (a, b) => a.title.localeCompare(b.title),
    };
    return [...rows].sort(by[order] || by.relevance);
  }

  async function search(domain, page, { restore = false, signal }) {
    domain = aliases.get(domain) || domain;
    show(true);
    namesOption.hidden = !portals.get(domain)?.column_names;
    note.textContent = "Searching " + label(domain) + "’s catalog with PxStat’s own search, which finds at most 100 tables.";
    const term = ctx.query.value.trim();
    const order = sort.value;
    const params = new URLSearchParams({ portal: domain });
    if (term) params.set("q", term);
    if (order !== "relevance") params.set("order", order);
    if (page > 1) params.set("page", page);
    writeUrl(params, restore);
    if (!term) {
      message("Enter a search term. PxStat’s search needs keywords.");
      return;
    }
    message("Searching " + label(domain) + "…");
    try {
      const rows = ordered(await apiResults(domain, term, signal), term, order);
      if (signal.aborted) return;
      if (!rows.length) {
        message("No tables found in " + label(domain) + ". Try fewer or different words.");
        return;
      }
      const start = (page - 1) * pageSize;
      if (start >= rows.length) {
        message("No more results.");
        return;
      }
      message((rows.length >= 100 ? "100 or more tables" : plural(rows.length, "table")) + " in " + label(domain));
      observeDetails(showPage(rows.slice(start, start + pageSize), rows.length, page), signal);
    } catch (error) {
      if (signal.aborted) return;
      message(error instanceof TypeError || error instanceof SyntaxError
        ? "Could not reach " + label(domain) + ". Check your connection and try again."
        : error.message, true);
    }
  }

  // Restore the sort order from the page URL.
  function restore(params) {
    sort.value = params.get("order") || "relevance";
    if (sort.selectedIndex < 0) sort.value = "relevance";
  }

  sort.onchange = () => ctx.search();
  names.onchange = () => {
    for (const node of results.children) {
      if (node._item) node.querySelector(".ods-import").href = importHref(node._item);
    }
  };

  return { handles, offerCheck, search, show, restore };
};
