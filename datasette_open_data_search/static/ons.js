// The UK Office for National Statistics (ONS) for open data search. search.js
// calls this for the ONS button or a pasted ons.gov.uk address.
//
// Datasette keeps ONS's table list and searches it, with topic and frequency
// filters, or searches ONS's time series. It also reads each result's details:
// a table's size, exact rows and CSV address, or a series' frequency and
// observations. The browser talks only to Datasette here.
window.OdsOns = (ctx) => {
  const { root, message, results, template, pager, prev, next, status } = ctx;
  const button = root.querySelector("button[data-ons]");
  if (!button) return { handles: () => false, canonical: (domain) => domain, show() {}, restore() {} };
  const portal = JSON.parse(button.dataset.portal);
  const aliases = new Set([portal.host, ...(portal.aliases || [])]);
  const api = root.dataset.onsApi;
  const panel = root.querySelector(".ods-pxstat");
  const note = panel.querySelector(".ods-pxstat-note");
  const type = document.getElementById("ods-ons-type");
  const typeOption = type.closest("label");
  const subject = document.getElementById("ods-pxstat-subject");
  const frequency = document.getElementById("ods-pxstat-frequency");
  const filters = [subject.closest("label"), frequency.closest("label")];
  const namesOption = document.getElementById("ods-pxstat-names")?.closest("label");
  const sort = document.getElementById("ods-pxstat-order");
  const longest = sort.querySelector('[value="periods"]');
  const pageSize = 10;
  const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
  const details = new Map();
  let active = false;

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

  async function getJSON(path, params, signal) {
    const response = await fetch(api + path + (params ? "?" + params : ""), { signal, credentials: "same-origin" });
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error("Unexpected response (HTTP " + response.status + "). Try again.");
    }
    if (!response.ok || !data.ok) throw new Error(data.error || "Request failed (HTTP " + response.status + ").");
    return data;
  }

  function clearFilters() {
    subject.replaceChildren(new Option("All topics", ""));
    frequency.value = "";
  }

  function resetFrequencies() {
    for (const option of frequency.options) {
      option.hidden = false;
      option.textContent = option.textContent.replace(/ \(\d[\d,]*\)$/, "");
    }
  }

  // On going back to a page, the filters it restored are kept.
  function show(on, restore = false) {
    typeOption.hidden = !on;
    root.classList.toggle("ods-ons-active", on);
    // "Longest series" means nothing for ONS.
    longest.hidden = on;
    if (on) {
      ctx.show(true);
      if (namesOption) namesOption.hidden = true;
      if (sort.value === "periods") sort.value = "relevance";
    } else if (active) {
      // ONS topics and counts mean nothing to other portals.
      if (!restore) clearFilters();
      resetFrequencies();
      for (const label of filters) label.hidden = false;
    }
    active = on;
  }

  // Topic and frequency choices from the latest search, with counts.
  function showFilters(data) {
    const chosen = subject.value;
    subject.replaceChildren(new Option("All topics", ""));
    for (const { topic, count } of data.topics) subject.append(new Option(topic + " (" + count.toLocaleString() + ")", topic));
    if (chosen && ![...subject.options].some((o) => o.value === chosen)) subject.append(new Option(chosen, chosen));
    subject.value = chosen;
    const counts = new Map(data.frequencies.map((f) => [f.code, f.count]));
    for (const option of frequency.options) {
      if (!option.value) continue;
      option.hidden = !counts.has(option.value) && option.value !== frequency.value;
      option.textContent = option.textContent.replace(/ \(\d[\d,]*\)$/, "") +
        (counts.has(option.value) ? " (" + counts.get(option.value).toLocaleString() + ")" : "");
    }
  }

  function importHref(item) {
    const info = details.get(item.kind + "/" + item.code + "/" + (item.uri || ""));
    const params = new URLSearchParams(info?.import || item.import);
    if (root.hasAttribute("data-existing")) {
      params.delete("table_name");
      for (const key of [...params.keys()]) if (key.startsWith("type.")) params.delete(key);
    }
    if (info?.url) params.set("url", info.url);
    if (info?.expected_rows > 0) params.set("expected_rows", info.expected_rows);
    return root.dataset.destination + "#import-from-url?" + params;
  }

  function metaText(item, info) {
    const meta = [];
    if (info?.expected_rows > 0) meta.push(plural(info.expected_rows, "row"));
    if (item.kind === "table") {
      const edition = item.topic === "Census 2021" ? null : item.edition !== "time-series" && "Edition " + item.edition;
      meta.push(megabytes(info?.bytes), item.frequency, edition);
    } else {
      if (info) meta.push(info.frequency + (info.also.length ? " (also " + info.also.join(", ").toLowerCase() + ")" : ""));
      if (info?.first) meta.push(info.first === info.last ? info.first : info.first + " – " + info.last);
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
    const about = item.kind === "table" ? [item.topic !== "Other" && item.topic, item.description] : [item.description];
    node.querySelector(".ods-description").textContent = about.filter(Boolean).join(". ");
    const link = node.querySelector(".ods-import");
    link.href = importHref(item);
    link.setAttribute("aria-label", "Import " + item.code + " " + item.title);
    return node;
  }

  async function loadDetails(node, signal) {
    const item = node._item;
    const key = item.kind + "/" + item.code + "/" + (item.uri || "");
    try {
      if (!details.has(key)) {
        details.set(key, item.kind === "table"
          ? await getJSON("/tables/" + encodeURIComponent(item.code) + ".json", null, signal)
          : await getJSON("/series.json", new URLSearchParams({ uri: item.uri }), signal));
      }
      if (signal.aborted) return;
      const info = details.get(key);
      node.querySelector(".ods-meta").textContent = metaText(item, info);
      const description = node.querySelector(".ods-description");
      if (info.unit && !description.textContent) description.textContent = info.unit;
      node.querySelector(".ods-import").href = importHref(item);
    } catch {
      // Keep the result. Import still works without the details.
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

  async function search(domain, page, { restore = false, signal }) {
    if (!active && !restore) clearFilters();
    show(true);
    const series = type.value === "series";
    for (const label of filters) label.hidden = series;
    const term = ctx.query.value.trim();
    const params = new URLSearchParams({ portal: portal.host });
    if (term) params.set("q", term);
    if (series) params.set("type", "series");
    if (!series && subject.value) params.set("subject", subject.value);
    if (!series && frequency.value) params.set("frequency", frequency.value);
    if (sort.value !== "relevance") params.set("order", sort.value);
    if (page > 1) params.set("page", page);
    if (!restore) {
      const url = new URL(location.href);
      for (const name of ["region", "portal", "q", "subject", "frequency", "type", "order", "page"]) url.searchParams.delete(name);
      for (const [name, value] of params) url.searchParams.set(name, value);
      if (url.href !== location.href) history.pushState(null, "", url);
    }
    sort.options[0].textContent = term || series ? "Relevance" : "Relevance (recently updated)";
    note.textContent = series
      ? "Datasette searches ONS’s time series with ONS’s own search, which finds at most 100. Each imports as one row per month, quarter or year."
      : "Datasette keeps ONS’s list of tables, each with a CSV download. Search with no words to browse them.";
    if (series && !term) {
      message("Enter a search term. ONS’s time series search needs keywords.");
      return;
    }
    message("Searching " + portal.name + "…");
    params.delete("portal");
    params.set("limit", pageSize);
    try {
      const data = await getJSON("/search.json", params, signal);
      if (signal.aborted) return;
      if (!series) {
        showFilters(data);
        note.textContent = "Datasette keeps ONS’s list of " + plural(data.table_count, "table") +
          ", each with a CSV download. Search with no words to browse them.";
      }
      if (!data.results.length) {
        message(page > 1 ? "No more results." : "No " + (series ? "time series" : "tables") + " found in " + portal.name + ". Try fewer or different words.");
        return;
      }
      let text = series
        ? (data.more ? "100 or more time series" : plural(data.total, "time series", "time series"))
        : plural(data.total, "table");
      text += " in " + portal.name;
      if (data.match === "any") text += " matching any of your words";
      message(text);
      const items = data.results.map(resultItem);
      results.append(...items);
      observeDetails(items, signal);
      const pages = Math.ceil(data.total / pageSize);
      pager.hidden = pages < 2;
      pager.querySelector("span").textContent = "Page " + page + " of " + pages.toLocaleString();
      prev.disabled = page <= 1;
      next.disabled = page >= pages;
      prev.onclick = () => { ctx.search(page - 1); status.focus(); };
      next.onclick = () => { ctx.search(page + 1); status.focus(); };
    } catch (error) {
      if (signal.aborted) return;
      message(error instanceof TypeError ? "Could not reach Datasette. Check your connection and try again." : error.message, true);
    }
  }

  // Restore what to show from the page URL. pxstat.js restores the filters
  // and sort, which ONS shares.
  function restore(params) {
    type.value = params.get("type") === "series" ? "series" : "tables";
  }

  type.onchange = () => ctx.search();

  return { handles, canonical, show, search, restore };
};
