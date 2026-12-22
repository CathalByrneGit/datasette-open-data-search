// PxStat portals for open data search. search.js calls this for portals that
// are PxStat rather than Socrata.
//
// The best search comes from Datasette's own copy of a portal's catalog, with
// topics and frequencies. Downloading a catalog is a big request (about 25 MB
// for the CSO), so Datasette asks first. Until someone agrees, or if they
// decline, the browser uses PxStat's own search API directly: at most 100
// tables, loosely ranked, and no filters.
window.OdsPxStat = (ctx) => {
  const { root, message, results, template, pager, prev, next, status } = ctx;
  const api = root.dataset.pxstatApi;
  const panel = root.querySelector(".ods-pxstat");
  const subject = document.getElementById("ods-pxstat-subject");
  const frequency = document.getElementById("ods-pxstat-frequency");
  const names = document.getElementById("ods-pxstat-names");
  const namesOption = names.closest("label");
  const note = panel.querySelector(".ods-pxstat-note");
  const sort = document.getElementById("ods-pxstat-order");
  const socrataSort = document.getElementById("ods-order").closest(".ods-sort");
  const pxstatSort = sort.closest(".ods-sort");
  const storageKey = "datasette-open-data-search.pxstat";
  const declinedKey = "datasette-open-data-search.pxstat-declined";
  const consent = panel.querySelector(".ods-pxstat-consent");
  const filters = [subject.closest("label"), frequency.closest("label")];
  const pageSize = 10;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const featured = new Map(
    [...root.querySelectorAll("button[data-pxstat]")].map((b) => [b.dataset.domain, b.textContent])
  );
  const details = new Map();
  const searches = new Map();
  // Portals someone agreed to download in this page.
  const accepted = new Set();
  // Portal descriptions: featured ones from the page, others from Datasette.
  const portals = new Map(
    [...root.querySelectorAll("button[data-pxstat]")].map((b) => [b.dataset.domain, JSON.parse(b.dataset.portal)])
  );
  let current = null;
  let last = null;
  let subjectsFor = null;
  let subjectRetry;

  // Hosts found to be PxStat portals, so later visits skip the Socrata check.
  function readKnown() {
    try {
      const stored = JSON.parse(localStorage.getItem(storageKey));
      if (Array.isArray(stored)) return new Set(stored.filter(ctx.validDomain));
    } catch {
      // Storage can be disabled or contain invalid JSON.
    }
    return new Set();
  }

  const known = readKnown();
  const declined = readSet(declinedKey);

  function readSet(key) {
    try {
      const stored = JSON.parse(localStorage.getItem(key));
      if (Array.isArray(stored)) return new Set(stored.filter(ctx.validDomain));
    } catch {
      // Storage can be disabled or contain invalid JSON.
    }
    return new Set();
  }

  function saveSet(key, set) {
    try {
      localStorage.setItem(key, JSON.stringify([...set].slice(-20)));
    } catch {
      // Still works for this page if storage is unavailable.
    }
  }

  function saveKnown() {
    try {
      localStorage.setItem(storageKey, JSON.stringify([...known].slice(-20)));
    } catch {
      // Still works for this page if storage is unavailable.
    }
  }

  function handles(domain) {
    return !!domain && (featured.has(domain) || known.has(domain));
  }

  function label(domain) {
    return featured.get(domain) || domain;
  }

  function plural(count, word) {
    return count.toLocaleString() + " " + word + (count === 1 ? "" : "s");
  }

  async function getJSON(path, params, signal) {
    const response = await fetch(api + path + (params ? "?" + params : ""), { signal, credentials: "same-origin" });
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error("Unexpected response (HTTP " + response.status + "). Try again.");
    }
    if (!response.ok || !data.ok) {
      const error = new Error(data.error || "Request failed (HTTP " + response.status + ").");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  // Ask Datasette whether a host that Socrata doesn't know is a PxStat portal.
  // Datasette reads the API address from the portal's website.
  async function detect(domain, signal) {
    try {
      await portalStatus(domain, signal);
    } catch (error) {
      if (error.status === 404) return false;
      throw error;
    }
    known.add(domain);
    saveKnown();
    return true;
  }

  // The portal's description, and whether Datasette has its catalog.
  async function portalStatus(domain, signal) {
    const data = await getJSON("/portal.json", new URLSearchParams({ portal: domain }), signal);
    portals.set(domain, data.portal);
    return data.status;
  }

  function clearFilters() {
    subject.replaceChildren(new Option("All topics", ""));
    frequency.value = "";
  }

  function show(on) {
    panel.hidden = !on;
    pxstatSort.hidden = !on;
    socrataSort.hidden = on;
    root.classList.toggle("ods-pxstat-active", on);
    if (!on) {
      current = null;
      clearFilters();
    }
  }

  // Another module used the panel's filters, so reload topics next time.
  function forget() {
    clearTimeout(subjectRetry);
    consent.hidden = true;
    current = null;
    subjectsFor = null;
  }

  async function loadSubjects(domain) {
    clearTimeout(subjectRetry);
    if (subjectsFor === domain) return;
    try {
      const data = await getJSON("/subjects.json", new URLSearchParams({ portal: domain }));
      if (current !== domain) return;
      const chosen = subject.value;
      subject.replaceChildren(new Option("All topics", ""));
      for (const theme of data.themes) {
        const group = document.createElement("optgroup");
        group.label = theme.theme || "Other";
        for (const item of theme.subjects) {
          group.append(new Option(item.subject + " (" + item.count.toLocaleString() + ")", item.subject));
        }
        subject.append(group);
      }
      if (chosen && ![...subject.options].some((o) => o.value === chosen)) subject.append(new Option(chosen, chosen));
      subject.value = chosen;
      // Topics come from a slower PxStat API. Check again until they arrive.
      if (data.portals.some((p) => p.loading_topics)) subjectRetry = setTimeout(() => loadSubjects(domain), 30000);
      else subjectsFor = domain;
    } catch {
      // The topic filter is optional.
    }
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

  // Fetch each table's metadata as it scrolls into view, for the row count
  // and, for CSO tables, friendly column names. Importing never waits for it.
  async function loadDetails(node, signal) {
    const item = node._item;
    const key = item.portal + "/" + item.code;
    try {
      if (!details.has(key)) {
        const params = new URLSearchParams({ portal: item.portal });
        details.set(key, await getJSON("/tables/" + encodeURIComponent(item.code) + ".json", params, signal));
      }
      if (signal.aborted) return;
      const info = details.get(key);
      const meta = node.querySelector(".ods-meta");
      if (info.expected_rows != null && !meta.dataset.rows) {
        meta.dataset.rows = "1";
        meta.prepend(plural(info.expected_rows, "row") + (meta.textContent ? "  ·  " : ""));
      }
      node.querySelector(".ods-import").href = importHref(item);
    } catch {
      // Keep the catalog entry. Import still works without a row count.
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

  function showCatalog(portal) {
    if (!portal?.table_count) return;
    let text = "Datasette keeps a copy of the " + portal.name + " catalog: " + plural(portal.table_count, "table") + ".";
    if (portal.loading_topics) text += " Loading topics in the background…";
    note.textContent = text;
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
    if (current !== domain) {
      // Topics and frequencies differ between portals, so start afresh.
      if (last !== null && last !== domain && !restore) clearFilters();
      subjectsFor = null;
      current = last = domain;
    }
    namesOption.hidden = domain !== "data.cso.ie";
    message("Searching " + label(domain) + "…");
    let portal;
    try {
      portal = await portalStatus(domain, signal);
    } catch (error) {
      if (signal.aborted) return;
      message(error instanceof TypeError ? "Could not reach Datasette. Check your connection and try again." : error.message, true);
      return;
    }
    if (signal.aborted) return;
    const ready = portal.table_count > 0 || portal.refreshing;
    if (ready || accepted.has(domain)) {
      await catalogSearch(domain, page, { restore, signal, download: !ready });
    } else {
      await apiSearch(domain, page, { restore, signal });
    }
  }

  async function catalogSearch(domain, page, { restore, signal, download }) {
    consent.hidden = true;
    for (const filter of filters) filter.hidden = false;
    const term = ctx.query.value.trim();
    const params = new URLSearchParams({ portal: domain });
    if (term) params.set("q", term);
    if (subject.value) params.set("subject", subject.value);
    if (frequency.value) params.set("frequency", frequency.value);
    if (sort.value !== "relevance") params.set("order", sort.value);
    if (page > 1) params.set("page", page);
    writeUrl(params, restore);
    sort.options[0].textContent = term ? "Relevance" : "Relevance (recently updated)";
    if (download) {
      message("Downloading the " + label(domain) + " catalog. This takes a few seconds…");
      params.set("download", "1");
    }
    params.set("limit", pageSize);
    try {
      const data = await getJSON("/search.json", params, signal);
      if (signal.aborted) return;
      showCatalog(data.portals[0]);
      loadSubjects(domain);
      if (!data.results.length) {
        message(page > 1 ? "No more results." : "No tables found in " + label(domain) + ". Try fewer or different words.");
        return;
      }
      let text = plural(data.total, "table") + " in " + label(domain);
      if (data.match === "any") text += " matching any of your words";
      message(text);
      observeDetails(showPage(data.results, data.total, page), signal);
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof TypeError) {
        message("Could not reach Datasette. Check your connection and try again.", true);
        return;
      }
      // Without a catalog, fall back to PxStat's own search.
      accepted.delete(domain);
      await apiSearch(domain, page, { restore: true, signal, problem: error.status === 409 ? null : error.message });
    }
  }

  // PxStat's own search API, straight from the browser.
  const fetchOptions = { credentials: "omit", referrerPolicy: "no-referrer", redirect: "error" };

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

  // TLIST(M1) is "Monthly", as named in the frequency filter.
  function frequencyLabel(code) {
    const inner = /\((\w+)\)/.exec(code || "")?.[1];
    return [...frequency.options].find((o) => o.value && o.value === inner)?.textContent;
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

  function showConsent(domain) {
    const portal = portals.get(domain);
    consent.hidden = declined.has(domain);
    consent.querySelector("strong").textContent = "Search all of " + (portal?.name || domain) + "?";
    const size = { "data.cso.ie": "about 25 MB", "data.nisra.gov.uk": "about 2 MB" }[domain] || "the whole catalog";
    consent.querySelector(".ods-pxstat-size").textContent = size;
    note.replaceChildren("Using " + label(domain) + "’s own search: at most 100 tables, with no topic or frequency filters.");
    if (declined.has(domain)) {
      const again = document.createElement("button");
      again.type = "button";
      again.className = "ods-pxstat-again";
      again.textContent = "Download the full catalog";
      again.onclick = () => accept(domain);
      note.append(" ", again);
    }
  }

  async function apiSearch(domain, page, { restore, signal, problem = null }) {
    for (const filter of filters) filter.hidden = true;
    showConsent(domain);
    if (problem) note.prepend(problem + " ");
    const term = ctx.query.value.trim();
    const order = sort.value;
    const params = new URLSearchParams({ portal: domain });
    if (term) params.set("q", term);
    if (order !== "relevance") params.set("order", order);
    if (page > 1) params.set("page", page);
    writeUrl(params, restore);
    sort.options[0].textContent = "Relevance";
    if (!term) {
      message("Enter a search term. " + label(domain) + "’s own search needs keywords.");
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

  function accept(domain) {
    accepted.add(domain);
    declined.delete(domain);
    saveSet(declinedKey, declined);
    ctx.search();
  }

  consent.querySelector(".ods-pxstat-accept").onclick = () => accept(current);
  consent.querySelector(".ods-pxstat-decline").onclick = () => {
    declined.add(current);
    saveSet(declinedKey, declined);
    showConsent(current);
    status.focus();
  };

  // Restore the PxStat filters from the page URL.
  function restore(params) {
    const wanted = params.get("subject") || "";
    if (wanted && ![...subject.options].some((o) => o.value === wanted)) subject.append(new Option(wanted, wanted));
    subject.value = wanted;
    frequency.value = params.get("frequency") || "";
    if (frequency.selectedIndex < 0) frequency.value = "";
    sort.value = params.get("order") || "relevance";
    if (sort.selectedIndex < 0) sort.value = "relevance";
  }

  subject.onchange = frequency.onchange = sort.onchange = () => ctx.search();
  names.onchange = () => {
    for (const node of results.children) {
      if (node._item) node.querySelector(".ods-import").href = importHref(node._item);
    }
  };

  return { handles, detect, search, show, restore, forget };
};
