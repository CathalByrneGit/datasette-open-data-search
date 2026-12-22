(() => {
  const root = document.querySelector("main.ods");
  const form = root.querySelector("form");
  const portal = document.getElementById("ods-portal");
  const scope = document.getElementById("ods-scope");
  const featured = root.querySelector(".ods-portals");
  const recent = root.querySelector(".ods-recent");
  const [portalNote, regionNote] = root.querySelectorAll(".ods-note");
  const storageKey = "datasette-open-data-search.portals";
  const query = document.getElementById("ods-query");
  const database = document.getElementById("ods-database");
  const sort = document.getElementById("ods-order");
  const status = document.getElementById("ods-status");
  const results = document.getElementById("ods-results");
  const template = document.getElementById("ods-result");
  const pager = document.getElementById("ods-pagination");
  const prev = document.getElementById("ods-prev");
  const next = document.getElementById("ods-next");
  const presets = Array.from(root.querySelectorAll("button[data-domain]"));
  const pageSize = 10;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const fetchOptions = { credentials: "omit", referrerPolicy: "no-referrer", redirect: "error" };
  let pending;
  const pxstat = window.OdsPxStat({
    root, message, results, template, pager, prev, next, status, query, validDomain, search,
  });
  const ons = window.OdsOns({
    root, message, results, template, pager, prev, next, status, query, search,
    show: (on) => pxstat.show(on),
  });

  // Only the hostname is sent to the catalog. Never fetch the pasted URL.
  function domainFor(value) {
    value = value.trim();
    let url;
    try {
      url = new URL(value.includes("://") ? value : "https://" + value);
    } catch {
      return null;
    }
    const host = url.hostname.replace(/\.$/, "");
    if (!["https:", "http:"].includes(url.protocol) || url.port ||
        url.username || url.password || !/^(?:[a-z0-9-]+\.)+[a-z]{2,}$/.test(host)) {
      return null;
    }
    if (["data.sfgov.org", "datasf.org", "www.datasf.org"].includes(host)) return "data.sf.gov";
    if (host === "opendata.cityofnewyork.us") return "data.cityofnewyork.us";
    return host;
  }

  // Unlike pasted URLs, catalog and stored values must already be bare hosts.
  function validDomain(domain) {
    return typeof domain === "string" && domainFor(domain) === domain;
  }

  function customDomain(domain) {
    return validDomain(domain) && !presets.some((button) => button.dataset.domain === domain);
  }

  function readRecent() {
    try {
      const stored = JSON.parse(localStorage.getItem(storageKey));
      if (Array.isArray(stored)) return [...new Set(stored.filter(customDomain))];
    } catch {
      // Storage can be disabled or contain invalid JSON.
    }
    return [];
  }

  let recentDomains = readRecent();

  function renderRecent() {
    recent.replaceChildren("Recent portals");
    for (const domain of recentDomains) {
      const pair = document.createElement("span");
      const open = document.createElement("button");
      open.type = "button";
      open.dataset.domain = domain;
      open.textContent = domain;
      open.title = ons.handles(domain) ? "ONS" : pxstat.handles(domain) ? "PxStat" : "Socrata";
      open.onclick = () => choosePortal(domain);
      const forget = document.createElement("button");
      forget.type = "button";
      forget.textContent = "×";
      forget.setAttribute("aria-label", "Forget " + domain);
      forget.onclick = () => {
        saveRecent(recentDomains.filter((host) => host !== domain));
        portal.focus();
      };
      pair.append(open, forget);
      recent.append(pair);
    }
    recent.hidden = !recentDomains.length || scope.value !== "portal";
    highlightPortal();
  }

  function saveRecent(domains) {
    recentDomains = domains;
    try {
      localStorage.setItem(storageKey, JSON.stringify(domains));
    } catch {
      // Still offer recent portals on this page if storage is unavailable.
    }
    renderRecent();
  }

  function remember(domain) {
    if (!customDomain(domain) || recentDomains[0] === domain) return;
    saveRecent([domain, ...recentDomains.filter((host) => host !== domain)]);
  }

  function choosePortal(domain) {
    scope.value = "portal";
    portal.value = domain;
    search();
  }

  function highlightPortal() {
    const domain = domainFor(portal.value);
    for (const button of form.querySelectorAll("button[data-domain]")) {
      button.setAttribute("aria-pressed", String(button.dataset.domain === domain));
    }
  }

  async function catalog(domain, term, order, offset, signal) {
    const params = new URLSearchParams({ only: "datasets", limit: pageSize, offset });
    if (domain) {
      params.set("search_context", domain);
      params.set("domains", domain);
    }
    if (term) params.set("q", term);
    if (order) params.set("order", order);
    const url = "https://api.us.socrata.com/api/catalog/v1?" + params;
    const response = await fetch(url, { ...fetchOptions, signal });
    if (response.status === 404 && domain) {
      const error = new Error("No Socrata or PxStat portal found for " + domain + ". Check the URL or choose a portal above.");
      error.notFound = true;
      throw error;
    }
    if (response.status === 429) throw new Error("Too many searches. Try again in a minute.");
    if (!response.ok) throw new Error("Catalog search failed (HTTP " + response.status + "). Try again.");
    return response.json();
  }

  function tableName(name, id) {
    const slug = name.normalize("NFKD").toLowerCase().replace(/\p{M}/gu, "")
      .replace(/[^\p{L}\p{N}]+/gu, "_").slice(0, 100).replace(/^_+|_+$/g, "");
    if (!slug) return "dataset_" + id.replace("-", "_");
    return /^(?:\d|sqlite_)/.test(slug) ? "dataset_" + slug : slug;
  }

  // Only query a portal after the catalog has confirmed the domain and ID.
  // A count is optional, so a slow or unavailable API never blocks importing.
  async function showCount(item, domain, signal) {
    try {
      const url = "https://" + domain + "/resource/" + item.dataset.id + ".json?$select=count(*)";
      const response = await fetch(url, {
        ...fetchOptions,
        signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
      });
      if (!response.ok) return;
      const value = (await response.json())?.[0]?.count;
      if (typeof value !== "number" && typeof value !== "string") return;
      const count = Number(value);
      if (!/^\d+$/.test(value) || !Number.isSafeInteger(count)) return;
      const meta = item.querySelector(".ods-meta");
      const label = count.toLocaleString() + (count === 1 ? " row" : " rows");
      meta.prepend(label + (meta.textContent ? "  ·  " : ""));
      if (count > 0) item.querySelector(".ods-import").hash += "&expected_rows=" + count;
    } catch {
      // Keep the catalog metadata when a count fails or the search changes.
    }
  }

  function observeCounts(items, signal) {
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        showCount(entry.target, entry.target.dataset.domain, signal);
      }
    }, { rootMargin: "120px 0px" });
    signal.addEventListener("abort", () => observer.disconnect(), { once: true });
    for (const item of items) observer.observe(item);
  }

  function resultItem(item, selectedDomain, order) {
    const resource = item?.resource;
    const domain = item?.metadata?.domain;
    // Only construct links from validated catalog hosts and dataset IDs.
    if (resource?.type !== "dataset" || !validDomain(domain) ||
        (selectedDomain && domain !== selectedDomain) ||
        typeof resource.name !== "string" || typeof resource.id !== "string" ||
        !/^[a-z0-9]{4}-[a-z0-9]{4}$/.test(resource.id)) {
      return null;
    }
    const node = template.content.firstElementChild.cloneNode(true);
    node.dataset.id = resource.id;
    node.dataset.domain = domain;
    if (!selectedDomain) {
      const button = node.querySelector(".ods-domain");
      button.hidden = false;
      button.textContent = domain;
      button.title = "Search only " + domain;
      button.onclick = () => {
        remember(domain);
        choosePortal(domain);
        status.focus();
      };
    }
    const source = node.querySelector(".ods-source");
    const origin = "https://" + domain;
    source.href = origin + "/d/" + resource.id;
    source.textContent = resource.name;
    const meta = [];
    // Socrata includes computed regions (:@computed_region_…) in the catalog
    // but omits system columns from the CSV.
    const fields = resource.columns_field_name;
    const count = Array.isArray(fields)
      ? fields.filter((field) => typeof field === "string" && !field.startsWith(":")).length
      : resource.columns_name?.length;
    if (count) meta.push(count + (count === 1 ? " column" : " columns"));
    meta.push(item.classification?.domain_category);
    const created = order.startsWith("createdAt");
    const date = Date.parse(created ? resource.createdAt :
      order === "updatedAt" ? resource.updatedAt : resource.data_updated_at);
    if (Number.isFinite(date)) meta.push((created ? "Created " : "Updated ") + dates.format(date));
    if (order.startsWith("page_views_")) {
      const views = resource.page_views?.[order];
      if (Number.isSafeInteger(views) && views >= 0) {
        const period = { page_views_last_week: " last week", page_views_last_month: " last month" };
        meta.push(views.toLocaleString() + (views === 1 ? " view" : " views") + (period[order] || ""));
      }
    }
    node.querySelector(".ods-meta").textContent = meta.filter(Boolean).join("  ·  ");
    const description = String(resource.description || "").replace(/<[^>]*>/g, " ")
      .replace(/&nbsp;/gi, " ").replace(/&amp;/gi, "&").replace(/\s+/g, " ").trim();
    node.querySelector(".ods-description").textContent = description;
    // Use the full export. Socrata's /resource/{id}.csv defaults to 1,000 rows.
    const params = new URLSearchParams({
      url: origin + "/api/v3/views/" + resource.id + "/export.csv", format: "csv",
      "metadata.source_url": source.href,
      "metadata.source": resource.name,
    });
    if (!root.hasAttribute("data-existing")) params.set("table_name", tableName(resource.name, resource.id));
    const link = node.querySelector(".ods-import");
    link.href = root.dataset.destination + "#import-from-url?" + params;
    link.setAttribute("aria-label", "Import " + resource.name);
    source.onclick = link.onclick = () => remember(domain);
    return node;
  }

  function message(text, error = false) {
    status.textContent = text;
    status.classList.toggle("ods-error", error);
  }

  async function search(page = 1, { restore = false, save = false } = {}) {
    pending?.abort();
    pending = null;
    pager.hidden = true;
    results.replaceChildren();
    const region = scope.value === "portal" ? null : scope.value;
    const domain = region ? null : ons.canonical(domainFor(portal.value));
    form.classList.toggle("ods-regional", !!region);
    portal.disabled = portal.closest("label").hidden = !!region;
    featured.hidden = portalNote.hidden = !!region;
    regionNote.hidden = !region;
    recent.hidden = !!region || !recentDomains.length;
    if (!region && !domain) {
      message("Enter a Socrata portal URL such as https://data.sf.gov.", true);
      portal.focus();
      return;
    }
    if (domain) portal.value = "https://" + domain;
    highlightPortal();
    if (!region && ons.handles(domain)) {
      const controller = new AbortController();
      pending = controller;
      pxstat.forget();
      ons.search(domain, page, { restore, signal: controller.signal });
      return;
    }
    ons.show(false, restore);
    if (!region && pxstat.handles(domain)) {
      const controller = new AbortController();
      pending = controller;
      if (save) remember(domain);
      pxstat.search(domain, page, { restore, signal: controller.signal });
      return;
    }
    pxstat.show(false);
    const term = query.value.trim();
    const order = sort.value;
    // Socrata ranks a blank search by popularity. Keep the implicit default
    // so that entering a keyword automatically switches to relevance.
    sort.options[0].textContent = term ? "Relevance (default)" : "Most viewed (default)";
    sort.querySelector('[value="page_views_total"]').hidden = !term && order !== "page_views_total";
    const offset = (page - 1) * pageSize;
    if (!restore) {
      const url = new URL(location.href);
      url.searchParams.delete(region ? "portal" : "region");
      // Filters that only apply to PxStat portals.
      url.searchParams.delete("subject");
      url.searchParams.delete("frequency");
      url.searchParams.delete("type");
      url.searchParams.set(region ? "region" : "portal", region || domain);
      if (term) url.searchParams.set("q", term);
      else url.searchParams.delete("q");
      if (order) url.searchParams.set("order", order);
      else url.searchParams.delete("order");
      if (page > 1) url.searchParams.set("page", page);
      else url.searchParams.delete("page");
      if (url.href !== location.href) history.pushState(null, "", url);
    }
    const label = region ? "the US catalog"
      : presets.find((b) => b.dataset.domain === domain)?.textContent || domain;
    message("Searching " + label + "…");
    const controller = new AbortController();
    pending = controller;
    const timeout = setTimeout(() => controller.abort("timeout"), 20000);
    try {
      const data = await catalog(domain, term, order, offset, controller.signal);
      if (controller.signal.aborted) return;
      const total = data.resultSetSize;
      if (!Array.isArray(data.results) || !Number.isInteger(total)) {
        throw new Error("Unexpected response from the catalog. Try again.");
      }
      if (save && domain) remember(domain);
      const ranking = order || (term ? "relevance" : "page_views_total");
      const items = data.results.map((item) => resultItem(item, domain, ranking)).filter(Boolean);
      if (!items.length) {
        if (data.results.length) {
          message("No matching exports. Check that you entered the portal’s current domain.", true);
        } else if (page > 1) {
          message("No more results. Search again to return to the first page.");
        } else {
          message("No datasets found in " + label + ". Try a different search or clear the search box.");
        }
        return;
      }
      message(total.toLocaleString() + (total === 1 ? " dataset" : " datasets") + " in " + label);
      results.append(...items);
      observeCounts(items, controller.signal);
      const pages = Math.ceil(total / pageSize);
      pager.hidden = pages < 2;
      pager.querySelector("span").textContent = "Page " + page + " of " + pages.toLocaleString();
      prev.disabled = page <= 1;
      next.disabled = page >= pages;
      function changePage(number) {
        if (domain) portal.value = domain;
        query.value = term;
        search(number);
        status.focus();
      }
      prev.onclick = () => changePage(page - 1);
      next.onclick = () => changePage(page + 1);
    } catch (error) {
      if (controller !== pending) return;
      // Socrata doesn't know this host. Datasette checks whether it is PxStat.
      if (error.notFound && !controller.signal.aborted) {
        try {
          const found = await pxstat.detect(domain, controller.signal);
          if (controller !== pending) return;
          if (found) {
            remember(domain);
            search(page, { restore, save });
            return;
          }
        } catch (detectError) {
          if (controller !== pending) return;
          message(detectError.message, true);
          return;
        }
      }
      if (controller.signal.aborted) message("The catalog took too long to respond. Try again.", true);
      else if (error instanceof TypeError || error instanceof SyntaxError)
        message("Could not reach the Socrata catalog. Check your connection and try again.", true);
      else message(error.message, true);
    } finally {
      clearTimeout(timeout);
    }
  }

  function load() {
    const params = new URLSearchParams(location.search);
    scope.value = params.get("region") === "us" ? "us" : "portal";
    portal.value = params.get("portal") || presets[0].dataset.domain;
    query.value = params.get("q") || "";
    sort.value = params.get("order") || "";
    if (sort.selectedIndex < 0) sort.selectedIndex = 0;
    pxstat.restore(params);
    ons.restore(params);
    const page = Number(params.get("page"));
    search(Number.isSafeInteger(page) && page > 0 ? page : 1, { restore: true });
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    search(1, { save: true });
  });
  for (const button of presets) {
    button.onclick = () => choosePortal(button.dataset.domain);
  }
  scope.onchange = () => search();
  sort.onchange = () => search();
  portal.oninput = highlightPortal;
  if (database) {
    database.onchange = () => {
      const url = new URL(location.href);
      url.searchParams.set("database", database.value);
      location.assign(url);
    };
  }
  renderRecent();
  window.addEventListener("popstate", load);
  load();
})();
