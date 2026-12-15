(() => {
  "use strict";

  const mounted = new WeakMap();
  const teams = {
    engineering: "Engineering", developers: "Developers", marketing: "Marketing",
    community: "Community", studio: "Studio", all: "All teams"
  };
  const kinds = {chart: "Chart", program: "Program", brief: "Brief", funding: "Funding plan", proposal: "PR proposal", design: "Design", storyboard: "Storyboard"};
  const readers = {
    rpc: "RPC samples", upstream: "Upstream activity", developers: "Developer references",
    media: "Media references", community: "Community references", settlement: "Settlement comparison",
    activity: "Internal workload", library: "Studio library", zksys: "zkSYS testnet", tanenbaum: "Tanenbaum testnet"
  };
  const paths = {
    storyboard: "M2 4h20v16H2zM11 4v16M11 12h11",
    chart: "M3 3v18h18M7 16l4-5 4 2 6-8",
    funding: "M4 6h14a2 2 0 0 1 2 2v11H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h12v2M20 10h-5a2.5 2.5 0 0 0 0 5h5",
    program: "M7 6l-5 6 5 6m10-12 5 6-5 6M14 3l-4 18",
    brief: "M5 2h10l5 5v15H5zM14 2v6h6M9 12h7M9 16h5",
    proposal: "M6 8a3 3 0 1 0 0-6 3 3 0 1 0 0 6v8m0 6a3 3 0 1 0 0-6 3 3 0 1 0 0 6M18 16V9q0-4-4-4h-2m3-3-3 3 3 3m3 14a3 3 0 1 0 0-6 3 3 0 1 0 0 6",
    design: "M3 7l9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5",
    next: "M3 12h17m-7-7 7 7-7 7", back: "M21 12H4m7 7-7-7 7-7",
    search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zM15 15l6 6",
    refresh: "M21 4v6h-6M3 20v-6h6M21 10a9 9 0 0 0-17-2M3 14a9 9 0 0 0 17 2",
    copy: "M9 9h12v12H9zM15 6V3H3v12h3"
  };

  function el(tag, cls, ...children) {
    const node = document.createElement(tag);
    if (cls) node.className = "ow-" + cls;
    node.append(...children);
    return node;
  }
  function svg(tag, attrs) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    return node;
  }
  function icon(name) {
    const node = svg("svg", {viewBox: "0 0 24 24", class: "ow-icon", "aria-hidden": "true"});
    node.append(svg("path", {d: paths[name]}));
    return node;
  }
  function button(cls, click, ...children) {
    const node = el("button", cls, ...children);
    node.type = "button";
    node.addEventListener("click", click);
    return node;
  }
  function selectBox(label, options, change) {
    const node = el("select");
    node.setAttribute("aria-label", label);
    for (const [id, text] of Object.entries(options)) node.add(new Option(text, id));
    node.addEventListener("change", () => change(node.value));
    return node;
  }
  function fold(summary, ...children) {
    return el("details", "fold", el("summary", "", summary), ...children);
  }
  function validId(id) { return Number.isSafeInteger(id) && id > 0; }
  function nextCursor(result, before) {
    const cursor = result.next_before;
    if (cursor == null) return null;
    if (!validId(cursor) || (before && cursor >= before)) throw Error("Invalid work cursor");
    return cursor;
  }
  function kindOf(item) { return Object.hasOwn(kinds, item.kind) ? item.kind : "brief"; }
  function text(value) { return typeof value === "string" ? value : ""; }
  function inputOrigin(item) {
    if (item.reader === "") return "Example data";
    return Object.hasOwn(readers, item.reader) ? readers[item.reader] : "Supplied data";
  }

  // The work API supplies the vetted source list. Never turn URLs in prose or code into links.
  function publicSources(item) {
    const entries = [];
    for (const ref of Array.isArray(item.sources) ? item.sources : []) {
      if (!ref || ref.private || ref.verified === false || !/^https:\/\/[^\s\\<>]+$/i.test(text(ref.url))) continue;
      let url;
      try { url = new URL(ref.url); } catch { continue; }
      if (url.username || url.password || url.port || url.hostname === location.hostname
          || !/^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}$/i.test(url.hostname)
          || /\.(local|localhost|internal|localdomain|lan|home|test|invalid|arpa|onion)$/i.test(url.hostname)) continue;
      entries.push({title: text(ref.title).trim() || url.hostname, url});
    }
    return entries;
  }
  function sourceList(item) {
    const list = el("ul", "sources");
    for (const {title, url} of publicSources(item)) {
      const link = el("a", "", title, el("small", "", url.hostname + " ↗"));
      link.href = url.href;
      link.rel = "noopener noreferrer";
      link.target = "_blank";
      list.append(el("li", "", link));
    }
    return list;
  }
  function sourcesFor(item) {
    const list = sourceList(item);
    return list.childElementCount ? fold("Sources (" + list.childElementCount + ")", list) : null;
  }

  // Keep authored content literal even if it includes Markdown fences, image syntax or raw tags.
  function literal(value) {
    const longest = (value.match(/~+/g) || []).reduce((max, run) => Math.max(max, run.length), 2);
    const fence = "~".repeat(longest + 1);
    return fence + "text\n" + value + "\n" + fence;
  }
  function privateDetails(value) {
    return /[^\s@]+@[^\s@]+\.[^\s@]+|file:\/|\/(?:Users|home|private|tmp)\/|[a-z]:\\Users\\|(?:api[_ -]?key|password|access[_ -]?token)\s*[:=]/i.test(value)
      || /https?:\/\/(?:[^/\s]+@|localhost\b|\[|[0-9.]+[:/]|[^/\s]+\.(?:local|internal)\b)|[\u202a-\u202e\u2066-\u2069]/i.test(value)
      || /[?#&](?:token|auth|session|signature|key)=/i.test(value);
  }
  function reviewCopy(item) {
    if (item.sector !== "engineering" || !["brief", "proposal"].includes(item.kind)
        || item.simulated || item.private || !validId(item.version)) return null;
    if ([item.name, item.body, item.title].some(field => !text(field).trim() || privateDetails(field))) {
      return el("p", "note", "This version needs a complete title, author and body free of contact or local details before export.");
    }
    const refs = [];
    for (const {title, url} of publicSources(item)) {
      // A signed or account-specific URL must not be moved into the review copy.
      if (url.search || privateDetails(title)) continue;
      try { if (privateDetails(decodeURIComponent(url.href))) continue; } catch { continue; }
      refs.push(literal(title) + "\n\n<" + url.href + ">");
    }
    const omitted = refs.length < (item.sources?.length || 0);
    const status = el("span", "note", "Local review copy · Internal proposal" +
      (omitted ? ". Some source links are excluded for privacy." : ""));
    status.setAttribute("role", "status");
    const save = button("button", () => {
      if (!save.isConnected) return;
      // Deliberate allowlist. Keep messages, inputs, source code, IDs and run logs in Studio.
      const markdown = ["# Syscoin Studio · Engineering " + item.kind, "Review status — Internal proposal for review.",
        "## Title", literal(item.title), "## Author", literal(item.name), "## Revision", "Version " + item.version,
        "## Body", literal(item.body), "## Public sources", ...(refs.length ? refs : ["No public sources included."]),
        ...(omitted ? ["Some sources were excluded from this copy."] : [])
      ].join("\n\n") + "\n";
      const link = el("a");
      let address;
      try {
        address = URL.createObjectURL(new Blob([markdown], {type: "text/markdown;charset=utf-8"}));
        link.href = address;
        link.download = "studio-engineering-" + item.kind + "-v" + item.version + ".md";
        link.hidden = true;
        document.body.append(link);
        link.click();
      } catch {
        status.textContent = "Couldn’t prepare the local download.";
      } finally {
        link.remove();
        if (address) setTimeout(() => URL.revokeObjectURL(address), 1000);
      }
    }, "Download Markdown");
    return el("div", "tools", save, status);
  }

  const compact = new Intl.NumberFormat("en", {notation: "compact", maximumSignificantDigits: 3});
  function tick(n) {
    return n && (Math.abs(n) < 0.001 || Math.abs(n) >= 1e15) ? n.toExponential(1) : compact.format(n);
  }
  function chartFor(item, detailed, replay = false) {
    const {type, unit, labels, values} = item.chart || {};
    if (!["bars", "line"].includes(type) || !Array.isArray(values) || !values.length || values.length > 36
        || !values.every(Number.isFinite) || !Array.isArray(labels) || labels.length !== values.length
        || !labels.every(label => typeof label === "string")) return el("p", "warning", "Chart unavailable.");
    const bars = type === "bars", count = values.length;
    const hi = Math.max(...values), lo = Math.min(...values);
    const top = bars ? Math.max(0, hi) : hi, bottom = bars ? Math.min(0, lo) : lo;
    // Normalize before subtracting, so opposite large finite values cannot overflow the SVG coordinates.
    const scale = Math.max(Math.abs(top), Math.abs(bottom)) || 1;
    const y = n => top === bottom ? 54 : 5 + 98 * (top / scale - n / scale) / (top / scale - bottom / scale);
    const step = 276 / (bars ? count : Math.max(count - 1, 1));
    const x = i => count === 1 ? 142 : 4 + step * (i + (bars ? 0.5 : 0));
    const plot = svg("svg", {viewBox: "0 0 284 108", class: "ow-plot", role: "img",
      "aria-label": (bars ? "Bar" : "Line") + " chart, " + count + " values" + (unit ? " in " + text(unit) : "")});
    for (const row of [5, 29.5, 54, 78.5, 103]) {
      plot.append(svg("line", {x1: 0, x2: 284, y1: row, y2: row, class: "ow-gridline"}));
    }
    if (bottom <= 0 && top >= 0) plot.append(svg("line", {x1: 0, x2: 284, y1: y(0), y2: y(0), class: "ow-zero"}));
    if (!bars && count > 1) {
      const points = values.map((n, i) => x(i) + "," + y(n)).join(" ");
      plot.append(svg("polygon", {points: "4,103 " + points + " 280,103", class: "ow-area"}),
        svg("polyline", {points, class: "ow-trend"}));
    }
    const width = Math.min(52, step * 0.63);
    values.forEach((n, i) => {
      const dot = bars
        ? svg("rect", {x: x(i) - width / 2, y: Math.min(y(0), y(n)), width, height: Math.abs(y(0) - y(n)), rx: 1.7})
        : svg("circle", {cx: x(i), cy: y(n), r: count > 18 ? 1.8 : 3});
      const title = svg("title", {});
      title.textContent = labels[i] + " · " + n + " " + text(unit);
      dot.append(title);
      plot.append(dot);
    });
    const axis = el("div", "axis", el("span", "", tick(top)));
    if (top !== bottom) axis.append(el("span", "", tick(bottom)));
    const ends = el("div", "ends", el("span", "", labels[0]));
    if (count > 1) ends.append(el("span", "", labels.at(-1)));
    const origin = replay ? "Recalculated · " : detailed ? "Saved · " : "";
    const caption = el("figcaption", "", origin + inputOrigin(item), el("span", "", text(unit)));
    const figure = el("figure", "chart", caption, el("div", "graph", axis, plot, ends));
    if (detailed) {
      const rows = el("tbody");
      values.forEach((n, i) => {
        const label = el("th", "", labels[i]);
        label.scope = "row";
        rows.append(el("tr", "", label, el("td", "", String(n))));
      });
      const head = el("thead", "", el("tr", "", el("th", "", "Label"), el("th", "", text(unit) || "Value")));
      const table = el("table", "", head, rows);
      table.setAttribute("aria-label", replay ? "Recalculated chart data" : "Saved chart data");
      figure.append(el("p", "note", "Staff-authored chart. No independent verification."), fold("Data table (" + count + ")", table));
    }
    return figure;
  }

  function testStatus(item) {
    const result = item.ok === true ? "passed" : item.ok === false ? "failed" : "untested";
    const node = el("span", "test", result === "untested" ? "No local test" : "Local test " + result);
    node.dataset.test = result;
    return node;
  }
  function utc(date) { return date.toISOString().slice(0, 19).replace("T", " ") + " UTC"; }
  function timeFor(seconds) {
    if (!Number.isSafeInteger(seconds) || seconds <= 0) return null;
    const date = new Date(seconds * 1000);
    if (!Number.isFinite(date.getTime())) return null;
    const time = el("time", "", utc(date));
    time.dateTime = date.toISOString();
    return time;
  }
  function replayResult(result, item) {
    const run = timeFor(result.observed_at);
    if (result.work_id !== item.id || result.version !== item.version || typeof result.ok !== "boolean" || !run) {
      throw Error("No matching recalculation");
    }
    const panel = el("div", "replay-result");
    const reading = timeFor(result.reading_at);
    panel.append(el("div", "timestamps", el("p", "", result.ok ? "Calculated " : "Checked ", run),
      reading ? el("p", "", item.reader === "rpc" ? "Oldest of the latest public checks " : "Reading ", reading)
        : el("p", "warning", "Saved reading unavailable. Freshness is unknown.")));
    if (reading && item.reader === "rpc") {
      panel.append(el("p", "note", "The program can also use older points from the saved history."));
    }
    if (result.ok && item.kind === "chart") {
      panel.append(chartFor({chart: result.chart, reader: item.reader}, true, true));
    }
    if (text(result.output)) {
      const output = el("pre", "", result.output);
      panel.append(result.ok && item.kind === "chart" ? fold("Recalculated output", output) : output);
    }
    const evidence = fold("Latest evidence", el("strong", "", text(result.title) || inputOrigin(item)));
    if (text(result.body)) evidence.append(el("p", "body", result.body));
    const links = sourceList(result);
    if (links.childElementCount) evidence.append(links);
    panel.append(evidence);
    return panel;
  }
  function programFor(item) {
    const panel = el("div", "program");
    if (item.kind === "program" || item.kind === "chart") {
      const message = item.ok === true
        ? "One local run used restricted Python with the supplied JSON. Review the result for accuracy."
        : item.ok === false ? "The local check failed. Review the input, code and output below."
          : "There is no local test result for this version.";
      panel.append(testStatus(item), el("p", "note", message));
    }
    const code = text(item.source_code);
    if (code) {
      const status = el("span", "note");
      status.setAttribute("role", "status");
      const copy = button("button", async () => {
        copy.disabled = true;
        try {
          await navigator.clipboard.writeText(code);
          status.textContent = "Copied as text.";
        } catch { status.textContent = "Select the code below to copy it manually."; }
        copy.disabled = false;
      }, icon("copy"), "Copy program");
      panel.append(fold("Source code", el("div", "tools", copy, status), el("pre", "", el("code", "", code))));
    }
    if (text(item.input_data)) panel.append(fold("Input JSON · " + inputOrigin(item), el("pre", "", item.input_data)));
    if (text(item.output)) panel.append(fold("Output", el("pre", "", item.output)));
    return panel;
  }

  function mount(host, {request, select, act}) {
    mounted.get(host)?.destroy();
    let members = new Map(), rosterKey, selected, clock, sector = "engineering";
    let items = [], revisions = [], current = null, origin = null, storyboard = null;
    let listBefore = null, historyBefore = null, linkedId = null, browsingOlder = false, moreLoaded = false;
    let loaded = false, failed = false, fetching = false, closed = false;
    let listRead = 0, historyRead = 0, lastRead = 0, shown = 6;
    let headRead = 0, checkingHead = false, headConfirmed = true, authorActive = true;
    const sessions = new Map();
    let syncFeedback = null;
    const root = el("section");
    root.className = "org-work";
    root.setAttribute("aria-label", "Staff work");
    const tabs = el("div", "tabs");
    tabs.setAttribute("role", "group");
    tabs.setAttribute("aria-label", "Team");
    const teamBox = selectBox("Team", teams, chooseTeam);
    for (const [id, label] of Object.entries(teams)) {
      const tab = button("tab", () => chooseTeam(id), label);
      tab.dataset.team = id;
      tabs.append(tab);
    }
    const heading = el("h2");
    const refreshLabel = el("span", "", "Refresh");
    const refresh = button("button", () => reload(), icon("refresh"), refreshLabel);
    const search = el("input");
    search.type = "search";
    search.placeholder = "Find work";
    search.setAttribute("aria-label", "Find work");
    search.addEventListener("input", refine);
    const author = selectBox("Author", {"": "All authors"}, refine);
    const type = selectBox("Work type", {"": "All types", ...kinds}, reloadKind);
    const reset = button("link", clearFilters, "Clear filters");
    const jump = button("link", () => { if (listBefore && !fetching) reload(listBefore); }, "Jump to older work");
    const count = el("span");
    count.setAttribute("role", "status");
    const notice = el("div", "warning");
    notice.setAttribute("role", "status");
    const grid = el("div", "grid");
    const more = button("button", () => {
      if (!moreLoaded) {
        if (listBefore && !fetching) reload(listBefore);
        return;
      }
      const first = shown;
      shown += 6;
      renderList();
      grid.children[first]?.querySelector(".ow-inspect")?.focus();
    }, "Show more");
    const gallery = el("div", "gallery",
      el("div", "row", heading, refresh), tabs,
      el("div", "filters", teamBox, el("label", "search", icon("search"), search), author, type),
      el("div", "summary", count, reset, jump), notice, grid, more);
    const back = button("link", closeHistory, icon("back"), "Back to work");
    const version = selectBox("Version", {}, value => inspect(Number(value)));
    const older = button("link", loadVersions, "Load older versions");
    const historyStatus = el("div", "note");
    historyStatus.setAttribute("role", "status");
    const detail = el("div", "detail");
    const reader = el("div", "reader", el("div", "row", back, el("div", "versions", version, older)), historyStatus, detail);
    reader.hidden = true;
    root.append(gallery, reader);
    host.replaceChildren(root);
    labelTeam();
    renderList();

    function labelTeam() {
      root.dataset.team = sector;
      heading.textContent = sector === "all" ? "All staff work" : teams[sector] + " portal";
      teamBox.value = sector;
      for (const tab of tabs.children) tab.setAttribute("aria-pressed", String(tab.dataset.team === sector));
    }
    function chooseTeam(id) {
      if (closed || sector === id || !Object.hasOwn(teams, id)) return;
      sector = id;
      search.value = author.value = type.value = "";
      labelTeam();
      reloadKind();
    }
    function clearFilters() {
      search.value = author.value = "";
      if (!type.value) return refine();
      type.value = "";
      reloadKind();
    }
    function reloadKind() {
      // Filter before pagination so an older plan survives a busy feed.
      items = [];
      listBefore = null;
      browsingOlder = false;
      loaded = failed = false;
      listAuthors();
      refine();
      reload();
    }
    function refine() { shown = 6; renderList(); }
    function listAuthors() {
      const previous = author.value;
      const names = new Map();
      for (const item of items) names.set(String(item.member_id), text(item.name) || "Former member");
      for (const member of members.values()) {
        if (sector === "all" || member.sector === sector || names.has(String(member.id))) {
          names.set(String(member.id), member.name);
        }
      }
      if (previous && !names.has(previous)) names.set(previous, author.selectedOptions[0].text);
      const sorted = Array.from(names).sort((a, b) => a[1].localeCompare(b[1]));
      author.replaceChildren(new Option("All authors", ""));
      for (const [id, name] of sorted) {
        if (id === selected) author.add(new Option(name + " · Selected", id), 1);
        else author.add(new Option(name, id));
      }
      author.value = previous;
    }
    function authorFor(item) {
      const member = members.get(String(item.member_id));
      const name = text(item.name) || member?.name || "Former member";
      const initials = name.trim().split(/\s+/).slice(0, 2).map(part => Array.from(part)[0]).join("");
      const badge = el("span", "badge", initials);
      badge.setAttribute("aria-hidden", "true");
      const byline = el("span", "byline", el("strong", "", name));
      if (member?.role) byline.append(el("small", "", member.role));
      if (!member) return el("div", "author", badge, byline);
      const link = button("author", () => {
        if (!closed && members.has(String(item.member_id))) select(member.id);
      }, badge, byline);
      link.setAttribute("aria-label", "View " + name);
      link.title = name + (member.role ? " · " + member.role : "");
      return link;
    }
    function meta(item, detailed = false) {
      const kind = kindOf(item);
      const date = new Date(Number(item.created_at) * 1000);
      const stamp = el("time");
      if (Number.isFinite(date.getTime())) {
        stamp.dateTime = date.toISOString();
        stamp.title = date.toLocaleString();
        const age = Math.floor((clock - date.getTime() / 1000) / 60);
        stamp.textContent = detailed ? "Saved " + utc(date) : age >= 0 && age < 1440
          ? (age < 1 ? "Just now" : age < 60 ? age + "m ago" : Math.floor(age / 60) + "h ago")
          : date.toLocaleDateString("en", {month: "short", day: "numeric"});
      }
      const team = (sector === "all" || detailed) && Object.hasOwn(teams, item.sector) ? " · " + teams[item.sector] : "";
      const label = kind === "storyboard" ? "Fictional storyboard" :
        (item.simulated ? "Simulation · " : "") + kinds[kind];
      return el("div", "meta", el("span", "kind", icon(kind), label + team),
        el("span", "", "v" + item.version + "  ·  ", stamp));
    }
    function card(item) {
      const title = text(item.title) || "Untitled work";
      const node = el("article", "card", meta(item), el("h3", "", title));
      if (Object.hasOwn(teams, item.sector)) node.dataset.team = item.sector;
      if (item.chart || kindOf(item) === "chart") node.append(chartFor(item, false));
      if (text(item.body)) node.append(el("p", "excerpt", item.body));
      if (item.kind === "program" || item.kind === "chart") {
        const test = testStatus(item);
        if (item.kind === "program") test.append(" · " + inputOrigin(item));
        node.append(test);
      }
      const inspectButton = button("inspect", () => {
        origin = item.id;
        open(item.id);
      }, "Inspect", icon("next"));
      inspectButton.setAttribute("aria-label", "Inspect " + title);
      node.dataset.work = item.id;
      node.append(el("div", "foot", authorFor(item), inspectButton));
      return node;
    }
    function matches() {
      const query = search.value.trim().toLocaleLowerCase();
      return items.filter(item =>
        (!author.value || String(item.member_id) === author.value)
        && (!type.value || kindOf(item) === type.value)
        && (!query || [item.title, item.body, item.name].some(s => text(s).toLocaleLowerCase().includes(query))));
    }
    function renderList() {
      const filtered = !!(search.value.trim() || author.value || type.value);
      const results = matches();
      const suffix = listBefore ? " loaded" : "";
      count.textContent = !loaded ? failed ? "Work unavailable" : "Loading work…"
        : filtered ? results.length + " of " + items.length + suffix + " match"
        : results.length + (results.length === 1 ? " item" : " items") + suffix + " · Newest first";
      refreshLabel.textContent = browsingOlder ? "Latest work" : "Refresh";
      refresh.title = browsingOlder ? "Return to latest work" : "Refresh work";
      refresh.setAttribute("aria-label", refresh.title);
      reset.hidden = !filtered;
      notice.hidden = !failed;
      notice.textContent = failed === "older" ? "Couldn’t load older work. Your current results are still here."
        : loaded ? "Couldn’t refresh. Showing the last loaded work." : "Couldn’t load this team’s work. Try Refresh.";
      moreLoaded = results.length > shown;
      jump.hidden = !listBefore || !moreLoaded;
      jump.disabled = fetching;
      more.hidden = !moreLoaded && !listBefore;
      more.disabled = fetching;
      more.textContent = moreLoaded ? "Show more" : "Load older work";
      grid.replaceChildren(...results.slice(0, shown).map(card));
      if (loaded && !results.length) {
        grid.append(el("div", "empty",
          el("h3", "", filtered ? "No matching work" + suffix : "No saved work yet"),
          el("p", "", listBefore ? "Load older work or adjust your filters." : filtered
            ? "Try another author, search or type." : "Briefs, charts, designs, programs and proposals will appear here.")));
      }
    }
    async function reload(before = null) {
      if (closed) return;
      const ticket = ++listRead;
      const filters = [search.value, author.value, type.value];
      lastRead = clock;
      refresh.disabled = more.disabled = jump.disabled = fetching = true;
      if (before) (moreLoaded ? jump : more).textContent = "Loading older work…";
      grid.setAttribute("aria-busy", "true");
      let firstNew = null;
      try {
        const result = await request("/organization/work?sector=" + sector +
          (type.value ? "&kind=" + encodeURIComponent(type.value) : "") + (before ? "&before=" + before : ""));
        if (closed || ticket !== listRead) return;
        if (!Array.isArray(result?.items)) throw Error();
        const cursor = nextCursor(result, before);
        const next = result.items.filter(item => validId(item?.id) && (!before || item.id < before)
          && (sector === "all" || item.sector === sector));
        if (before) {
          firstNew = matches().length;
          const roots = new Set(items.map(item => item.root || item.id));
          items.push(...next.filter(item => !roots.has(item.root || item.id)));
          if (filters[0] === search.value && filters[1] === author.value && filters[2] === type.value) {
            shown = firstNew + 6;
          } else firstNew = null;
        } else {
          items = next;
          if (browsingOlder) shown = 6;
        }
        listBefore = cursor;
        browsingOlder = !!before;
        loaded = true;
        failed = false;
        listAuthors();
      } catch {
        if (closed || ticket !== listRead) return;
        failed = before ? "older" : "latest";
      }
      refresh.disabled = fetching = false;
      jump.textContent = "Jump to older work";
      grid.setAttribute("aria-busy", "false");
      const focus = grid.contains(document.activeElement) && document.activeElement;
      const prev = focus && focus.closest("[data-work]")?.dataset.work;
      renderList();
      if (prev) grid.querySelector('[data-work="' + prev + '"] .' + focus.className)?.focus({preventScroll: true});
      if (firstNew !== null && !gallery.closest("[hidden]") && [document.body, more, jump].includes(document.activeElement)) {
        const first = grid.children[firstNew];
        first?.querySelector(".ow-inspect")?.focus({preventScroll: true});
        first?.scrollIntoView({block: "start"});
      }
    }

    function feedback(item) {
      syncFeedback = null;
      const member = members.get(String(item.member_id));
      const panel = el("div", "feedback", el("h3", "", "Internal feedback"));
      if (!member) {
        panel.append(el("p", "note", "This author is no longer active. Feedback is unavailable."));
        return panel;
      }
      const prefix = "Work #" + item.id + "\n\n";
      const state = sessions.get(item.id) || {pending: false, message: "", draft: ""};
      sessions.set(item.id, state);
      const field = el("textarea");
      field.rows = 4;
      field.maxLength = 1200 - prefix.length;
      field.value = state.draft;
      field.placeholder = "What should change in the next version?";
      const label = el("label", "", "To " + member.name + " · Work #" + item.id, field);
      const status = el("p", "note");
      status.setAttribute("role", "status");
      const send = el("button", "send", "Send feedback");
      send.type = "submit";
      const remaining = el("small");
      const form = el("form", "", label, el("div", "row", send, remaining), status);
      panel.append(form);
      function sync() {
        field.disabled = state.pending;
        send.disabled = state.pending || !field.value.trim() || field.value.length > field.maxLength;
        send.textContent = state.pending ? "Sending…" : "Send feedback";
        remaining.textContent = (field.maxLength - field.value.length) + " left";
        status.textContent = state.message;
        status.hidden = !state.message;
      }
      // Returning to this version while a message is pending attaches the new form to the same receipt.
      syncFeedback = () => { field.value = state.draft; sync(); };
      field.addEventListener("input", () => {
        if (state.pending) return;
        state.draft = field.value;
        state.message = "";
        sync();
      });
      form.addEventListener("submit", async event => {
        event.preventDefault();
        if (closed || !root.contains(form) || current?.id !== item.id || state.pending
            || !members.has(String(item.member_id)) || !field.value.trim() || field.value.length > field.maxLength) return;
        state.pending = true;
        state.message = "";
        sync();
        try {
          const result = await act({action: "message", member_id: member.id, body: prefix + field.value.trim()});
          if (closed) return;
          if (result === false || result?.ok === false || result?.error) throw Error();
          state.draft = "";
          state.message = "Feedback sent to " + member.name + ".";
        } catch {
          if (closed) return;
          state.message = "Delivery unconfirmed. Check your messages before retrying.";
        }
        state.pending = false;
        if (current?.id === item.id) syncFeedback?.();
      });
      sync();
      return panel;
    }
    function replayEligible(item) {
      const member = members.get(String(item.member_id));
      return member && member.sector === "engineering" && item.sector === "engineering"
        && authorActive && item.active !== false && !item.simulated && item.ok === true
        && ["program", "chart"].includes(item.kind) && ["rpc", "activity"].includes(item.reader);
    }
    function syncReplay() {
      const previous = detail.querySelector(".ow-replay");
      const item = current;
      const latest = revisions[0];
      if (!replayEligible(item)) { previous?.remove(); return; }
      // Keep the conflict visible in place. Deliberately selecting an old version needs no replay panel.
      if (!previous && item.id !== latest.id) return;
      const state = headConfirmed ? String(latest.id) : checkingHead ? "checking" : "unknown";
      if (previous?.dataset.head === state) return;
      previous?.remove();
      const status = el("p", "note", "Uses readings already saved in Studio. The original stays unchanged.");
      status.setAttribute("role", "status");
      const result = el("div");
      const run = button("button", calculate, "Run on latest readings");
      const panel = el("section", "replay", el("div", "row",
        el("h3", "", "Recalculate version " + item.version), run), status, result);
      panel.dataset.head = state;
      detail.querySelector(".ow-article").append(panel);
      if (!headConfirmed) {
        run.disabled = true;
        status.textContent = checkingHead ? "Checking for a newer revision…" : "Couldn’t confirm the latest revision. Original unchanged.";
        if (!checkingHead) result.append(button("button", () => refreshHead(true), "Check versions"));
      } else if (latest.id !== item.id) {
        run.disabled = true;
        status.textContent = "Version " + item.version + " has been superseded. Your draft stays with this version.";
        result.append(button("button", () => {
          if (!detail.contains(panel) || closed) return;
          inspect(latest.id);
          version.focus();
        }, "Open version " + latest.version));
      }
      // A fresh view of the same ID must not inherit a result requested by a detached view.
      function visible() {
        return !closed && current === item && detail.contains(panel) && replayEligible(item)
          && headConfirmed && revisions[0]?.id === item.id;
      }
      async function calculate() {
        if (!visible() || run.disabled) return;
        run.disabled = true;
        result.replaceChildren();
        status.textContent = "Recalculating locally…";
        try {
          const data = await request("/organization/replay?work_id=" + item.id);
          if (!visible()) return;
          result.replaceChildren(replayResult(data, item));
          status.textContent = data.ok ? "Recalculated from saved readings. Original unchanged."
            : "Local recalculation failed. Original unchanged.";
        } catch (error) {
          if (!visible()) return;
          if (error?.status === 409) {
            await refreshHead(true);
            if (!closed && current === item && headConfirmed && revisions[0]?.id === item.id) {
              const note = detail.querySelector(".ow-replay > .ow-note");
              if (note) note.textContent = "Calculation interrupted. This is still the latest version. Try again.";
            }
            return;
          }
          status.textContent = "Recalculation unavailable. Try again or reopen the latest version. Original unchanged.";
        }
        run.disabled = false;
      }
    }
    function inspect(id) {
      const item = revisions.find(entry => entry.id === id);
      if (!item || closed) return;
      current = item;
      version.value = String(id);
      if (Object.hasOwn(teams, item.sector)) root.dataset.team = item.sector;
      const article = el("article", "article", meta(item, true), el("h2", "", text(item.title) || "Untitled work"), authorFor(item));
      storyboard = null;
      if (item.kind === "storyboard") {
        const slot = el("div", "story", el("p", "warning", "Storyboard unavailable for this version."));
        storyboard = window.StudioStories?.render(slot, item, Array.from(members.values()));
        article.append(slot);
      }
      if (item.kind === "funding") article.append(el("p", "note", "Proposed use of earnings. This plan records no payment and grants no spending authority."));
      if (item.kind === "proposal") article.append(el("p", "note", "Internal proposal. This view does not submit a pull request."));
      if (text(item.body)) article.append(el("p", "body", item.body));
      if (item.chart || item.kind === "chart") article.append(chartFor(item, true));
      if (item.kind === "program" || item.kind === "chart" || item.source_code || item.input_data || item.output) {
        article.append(programFor(item));
      }
      const sources = sourcesFor(item);
      if (sources) article.append(sources);
      const download = reviewCopy(item);
      if (download) article.append(download);
      detail.replaceChildren(article, feedback(item));
      syncReplay();
    }
    function showVersions(selectedItem) {
      version.replaceChildren(...revisions.map((item, i) => new Option(
        "Version " + item.version + (i === 0 && headConfirmed ? " · Latest" : ""), String(item.id))));
      version.value = String(selectedItem.id);
      version.hidden = false;
      older.hidden = !historyBefore;
    }
    function mergeVersions(result, selectedItem, before = null) {
      const cursor = nextCursor(result, before);
      const known = new Map(revisions.map(item => [item.id, item]));
      let overlaps = false;
      for (const item of result.items) {
        if (!validId(item?.id) || !validId(item.version) || item.member_id !== selectedItem.member_id
            || (before && item.id >= before) || (selectedItem.root && item.root !== selectedItem.root)) continue;
        if (item.id !== linkedId && known.has(item.id)) overlaps = true;
        if (!known.has(item.id)) known.set(item.id, item);
      }
      if (!known.has(selectedItem.id)) throw Error("Missing requested version");
      // A deep link may reserve a slot ahead of the newest revision. Only sort the selector.
      revisions = Array.from(known.values()).sort((a, b) => b.version - a.version || b.id - a.id);
      // Refreshing the head must not move an older page's cursor back to previously loaded rows.
      if (before || !overlaps || !cursor) historyBefore = cursor;
      if (!before) headConfirmed = true;
      showVersions(selectedItem);
    }
    async function refreshHead(conflict = false) {
      if (closed || !current || (checkingHead && !conflict)) return;
      const ticket = ++headRead, view = historyRead;
      const live = () => !closed && view === historyRead && ticket === headRead;
      checkingHead = true;
      if (conflict) {
        // A 409 could mean either newer work or a busy interpreter. Never rerun automatically.
        headConfirmed = false;
        showVersions(current);
        syncReplay();
      }
      try {
        const result = await request("/organization/work?history=" + linkedId);
        if (!live()) return;
        const rows = result?.items;
        if (!Array.isArray(rows) || !rows.some(item => item?.id === linkedId)
            || rows.some(item => !validId(item?.id) || !validId(item.version)
              || item.member_id !== current.member_id || (current.root && item.root !== current.root))) throw Error();
        authorActive = rows.every(item => item.active !== false);
        const previous = revisions[0];
        const changed = rows.some(entry => entry.version > previous.version);
        if (!changed && !rows.some(entry => entry.id === previous.id)) throw Error();
        if (!headConfirmed || changed) {
          mergeVersions(result, current);
          const latest = revisions[0];
          if (latest.id !== previous.id) {
            const old = items.findIndex(item => revisions.some(entry => entry.id === item.id));
            if (old >= 0) {
              if (origin === items[old].id) origin = latest.id;
              items[old] = latest;
              renderList();
            }
          }
        }
      } catch {
        if (!live()) return;
        // Leave the current view and drafts intact. An unresolved conflict keeps Run disabled.
      }
      checkingHead = false;
      syncReplay();
    }
    async function loadVersions() {
      if (closed || !current || !historyBefore || older.disabled) return;
      const ticket = historyRead;
      const before = historyBefore;
      older.disabled = true;
      historyStatus.textContent = "Loading older versions…";
      try {
        const result = await request("/organization/work?history=" + linkedId + "&before=" + before);
        if (closed || ticket !== historyRead) return;
        if (!Array.isArray(result?.items)) throw Error();
        // Keep the visible revision, feedback and frame intact, even if changed during this request.
        mergeVersions(result, current, before);
        historyStatus.textContent = revisions.length + " versions loaded. Choose a version to view it.";
        if (document.activeElement === document.body) version.focus({preventScroll: true});
      } catch {
        if (closed || ticket !== historyRead) return;
        historyStatus.textContent = "Couldn’t load older versions. Try again.";
      }
      older.disabled = false;
    }
    async function open(rawId) {
      if (closed) return;
      const id = typeof rawId === "string" && /^\d+$/.test(rawId) ? Number(rawId) : rawId;
      const ticket = ++historyRead;
      checkingHead = false;
      headConfirmed = authorActive = true;
      current = null;
      storyboard = null;
      syncFeedback = null;
      revisions = [];
      historyStatus.textContent = "";
      historyBefore = null;
      linkedId = id;
      older.disabled = false;
      older.hidden = version.hidden = gallery.hidden = true;
      reader.hidden = false;
      back.focus();
      detail.replaceChildren(el("p", "note", "Loading version history…"));
      try {
        if (!validId(id)) throw Error();
        const result = await request("/organization/work?history=" + id);
        if (closed || ticket !== historyRead) return;
        if (!Array.isArray(result?.items)) throw Error();
        const exact = result.items.find(item => item?.id === id);
        if (!exact) throw Error();
        mergeVersions(result, exact);
        inspect(id);
      } catch {
        if (closed || ticket !== historyRead) return;
        const error = el("div", "empty", el("p", "", "Couldn’t load this version."));
        if (validId(id)) error.append(button("button", () => open(id), "Try again"));
        detail.replaceChildren(error);
      }
    }
    function closeHistory() {
      historyRead++;
      reader.hidden = true;
      gallery.hidden = false;
      current = null;
      storyboard = null;
      syncFeedback = null;
      linkedId = historyBefore = null;
      revisions = [];
      detail.replaceChildren();
      labelTeam();
      const target = origin && grid.querySelector('[data-work="' + origin + '"] .ow-inspect');
      (target || search).focus();
      origin = null;
      if (!fetching && !browsingOlder && (!loaded || clock - lastRead >= 45)) reload();
    }
    function update(next, selectedId, now) {
      if (closed) return;
      clock = Number(now) || Date.now() / 1000;
      const active = next.filter(person => person.active !== false).map(({id, name, role, sector}) => ({id, name, role, sector}));
      const key = JSON.stringify(active);
      const changed = key !== rosterKey;
      const selection = selectedId == null ? "" : String(selectedId);
      if (changed || selection !== selected) {
        selected = selection;
        rosterKey = key;
        if (changed) members = new Map(active.map(person => [String(person.id), person]));
        listAuthors();
        if (loaded && changed) renderList();
        if (current && changed) {
          syncReplay();
          storyboard?.update(active);
          const byline = detail.querySelector(".ow-author");
          const wasActive = byline.tagName === "BUTTON";
          byline.replaceWith(authorFor(current));
          if (wasActive !== members.has(String(current.member_id))) detail.querySelector(".ow-feedback").replaceWith(feedback(current));
        }
      }
      if (current && detail.querySelector(".ow-replay") && !checkingHead && !older.disabled) return refreshHead();
      if (!fetching && !browsingOlder && !gallery.hidden && (!listRead || clock - lastRead >= 45)) return reload();
    }
    function destroy() {
      closed = true;
      storyboard = null;
      syncFeedback = null;
      sessions.clear();
      root.remove();
      if (mounted.get(host) === api) mounted.delete(host);
    }
    const api = {update, open, destroy};
    mounted.set(host, api);
    return api;
  }

  window.StudioWork = Object.freeze({mount});
})();
