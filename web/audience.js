"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const number = new Intl.NumberFormat("en-US");
  const change = new Intl.NumberFormat("en-US", { signDisplay: "exceptZero" });
  const date = new Intl.DateTimeFormat("en-US", { month:"short", day:"numeric", year:"numeric", timeZone:"UTC" });
  const columns = ["Metric", "Reported", "Prior week", "Change"];
  const count = value => Number.isSafeInteger(value) && value >= 0;
  const text = value => typeof value === "string" && value.trim().length > 0;
  function element(tag, content, className) {
    const node = document.createElement(tag);
    if (content !== undefined) node.textContent = content;
    if (className) node.className = className;
    return node;
  }

  function period(day) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new Error("Invalid report date");
    const stamp = new Date(day + "T00:00:00Z");
    if (stamp.toISOString().slice(0,10) !== day) throw new Error("Invalid report date");
    return stamp;
  }

  function metricRow(metric) {
    const { key, label, total, previous, delta } = metric;
    if (!text(key) || !text(label) || !count(total) ||
        (previous == null ? delta != null : !count(previous) || delta !== total - previous)) {
      throw new Error("Invalid measurement");
    }
    const row = element("tr");
    const title = element("th", label);
    title.scope = "row";
    row.append(title);
    [number.format(total), previous == null ? null : number.format(previous),
      delta == null ? null : change.format(delta)].forEach((content, index) => {
      const cell = element("td", content ?? "—");
      cell.dataset.column = columns[index + 1];
      if (content == null) cell.setAttribute("aria-label", "Unavailable");
      if (index === 2 && delta) cell.className = delta > 0 ? "up" : "down";
      row.append(cell);
    });
    return row;
  }

  function report(channel) {
    const { label, account, source, metrics } = channel;
    const start = period(channel.from), end = period(channel.to);
    if (!text(label) || !count(account) || !account || !text(source) || end - start !== 6 * 86400000 ||
        !Array.isArray(metrics) || !metrics.length) throw new Error("Invalid account report");

    const section = element("section", undefined, "report");
    const heading = element("div", undefined, "identity");
    const name = label + " · Account " + account;
    const range = date.formatRange(start, end);
    heading.append(element("p", source, "overline"), element("h2", name), element("p", range, "dates"));
    if (!metrics.some(metric => metric.key === "unique_readers")) {
      heading.append(element("p", "Unique readers unavailable", "missing"));
    }
    const table = element("table");
    table.setAttribute("aria-label", [name, source, range].join(", "));
    const header = table.createTHead().insertRow();
    for (const column of columns) {
      const th = element("th", column);
      th.scope = "col";
      header.append(th);
    }
    const body = table.createTBody();
    for (const metric of metrics) body.append(metricRow(metric));
    if (metrics.some(m => m.total >= 1e6 || m.previous >= 1e6)) table.className = "large-counts";
    section.append(heading, table);
    return section;
  }

  function render(data) {
    if (!Array.isArray(data?.channels)) throw new Error("Missing reports");
    const reports = data.channels.map(report);
    $("reports").replaceChildren(...reports);
    $("empty").hidden = Boolean(reports.length);
    $("scope").textContent = text(data.note) ? data.note :
      "An account can include several authors. Views can include repeat visits, and readers can overlap across accounts.";
    if ($("results").hidden) $("import").open = !reports.length;
    $("results").hidden = false;
  }

  async function load() {
    $("reload").disabled = true;
    $("error").hidden = true;
    $("loading").hidden = false;
    try {
      const response = await fetch("/api/audience", { cache:"no-store", signal:AbortSignal.timeout(12000) });
      if (!response.ok) throw new Error("Report request failed");
      render(await response.json());
    } catch {
      $("error").textContent = $("results").hidden ? "Couldn’t load saved reports. Try Refresh." :
        "Refresh failed. Showing the last reports loaded in this tab.";
      $("error").hidden = false;
    } finally {
      $("loading").hidden = true;
      $("reload").disabled = false;
    }
  }
  $("reload").addEventListener("click", load);
  load();
})();
