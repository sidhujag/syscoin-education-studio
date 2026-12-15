"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const note = $("note"), picker = $("contributor");
  const studio = { id: "", name: "Syscoin Studio" };
  const validId = value => typeof value === "string" && /^[0-9a-f]{32}$/.test(value);
  const ids = new URLSearchParams(location.search).getAll("contributor");
  // An invalid or ambiguous bookmark must never silently give the text another byline.
  let selected = !ids.length ? "" : ids.length === 1 && validId(ids[0]) ? ids[0] : null;
  let roster = new Map(), accepted = null, offline = false, busy = false;
  let copied = "", revision = 0;
  const profile = () => selected === "" ? studio : roster.get(selected);
  const changed = () => selected && accepted && profile() && (
    accepted.name !== profile().name || accepted.version !== profile().version
  );
  function credit() {
    if (!profile() || changed() || (offline && selected)) return "";
    const normalized = name => name.normalize("NFKC").trim().toLowerCase().replace(/\s+/g, " ");
    return selected && normalized(profile().name) !== normalized(studio.name)
      ? profile().name + " · " + studio.name : studio.name;
  }
  function output() {
    const body = note.value.trim(), byline = credit();
    return body && byline ? body + "\n\n" + byline : "";
  }
  function message(text = "", warning = false) {
    $("status").textContent = text;
    $("status").classList.toggle("warning", warning);
    $("manual").hidden = true;
    $("manual").value = "";
  }
  function render() {
    const words = (note.value.match(/\S+/g) || []).length;
    $("count").textContent = words + (words === 1 ? " word" : " words");
    $("preview-note").textContent = note.value.trim();
    $("empty").hidden = words > 0;
    $("credit").textContent = credit();
    $("credit").hidden = !credit();
    $("clear").disabled = busy || !note.value;
    $("copy").disabled = busy || !output();
    $("review").hidden = busy || !words || !!credit();
    picker.disabled = $("reload").disabled = $("accept").disabled = busy;
  }
  function showProfiles() {
    const author = profile();
    if (!accepted && author && selected) accepted = author;
    const choices = [new Option(studio.name, "")];
    for (const person of roster.values()) choices.push(new Option(person.name, person.id));
    if (!author) {
      const missing = new Option("Choose a byline", "missing");
      missing.disabled = true;
      choices.unshift(missing);
    }
    picker.options.length = 0;
    for (const choice of choices) picker.add(choice);
    picker.value = author ? selected : "missing";
    $("series").textContent = author && author.series || "";
    $("intro").textContent = author && author.intro || "";
    $("profile").hidden = !author || (!author.series && !author.intro);
    $("accept").hidden = offline || !changed();
    let warning = "";
    if (offline) {
      warning = selected === "" ? "Couldn’t load contributors. You can still write as Syscoin Studio." :
        "Couldn’t verify this contributor. Refresh the list before copying.";
    } else if (!author) {
      warning = "This contributor is unavailable. Choose a byline to copy your draft.";
    } else if (changed()) {
      warning = accepted.name === author.name ? "This profile changed. Review the updated details before copying." :
        "The byline changed from “" + accepted.name + "” to “" + author.name + "”. Review it before copying.";
    }
    $("profile-status").textContent = warning;
    render();
  }

  async function fetchProfiles() {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    let timer;
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => {
        if (controller) controller.abort();
        reject(Error("Profile check timed out."));
      }, 10000);
    });
    try {
      const request = fetch("/api/profiles", {
        method: "GET", credentials: "same-origin", cache: "no-store", redirect: "error",
        referrerPolicy: "no-referrer", signal: controller ? controller.signal : undefined,
      }).then(response => {
        if (!response.ok) throw Error();
        return response.json();
      });
      const data = await Promise.race([request, timeout]);
      // Earlier Profiles responses contain feeds only. A feed cannot be a named writer.
      const authors = data.contributors === undefined && Array.isArray(data.profiles) ? [] : data.contributors;
      if (data.error || !Array.isArray(authors)) throw Error();
      const people = new Map();
      for (const p of authors) {
        if (!p || !validId(p.id) || people.has(p.id) || !Number.isSafeInteger(p.version) || p.version < 1 ||
            typeof p.name !== "string" || !p.name.trim() || /[\r\n]/.test(p.name) ||
            (p.series !== undefined && typeof p.series !== "string") ||
            (p.intro !== undefined && typeof p.intro !== "string")) throw Error();
        people.set(p.id, { id: p.id, version: p.version, name: p.name, series: p.series, intro: p.intro });
      }
      return people;
    } finally { clearTimeout(timer); }
  }
  async function run(copy) {
    const text = output(), original = revision;
    if (busy || (copy && !text)) return;
    busy = true;
    message(copy && selected ? "Checking the byline…" : "");
    render();
    try {
      if (!copy || selected) {
        try { roster = await fetchProfiles(); offline = false; }
        catch { offline = true; }
        showProfiles();
      }
      if (!copy) return;
      if (!credit()) {
        message("Check the byline before copying.", true);
        return;
      }
      // Keep the editor writable during the local check. Only copy the reviewed text.
      if (revision !== original || text !== output()) {
        message("Your note changed during the check. Review it and copy again.", true);
        return;
      }
      try {
        await navigator.clipboard.writeText(text);
        copied = text;
        if (text === output()) message("Copied with credit.");
        else message("Copied the earlier draft. Copy again to include your latest edits.", true);
      } catch {
        if (text !== output()) return;
        message("Select Copy on your device to copy the highlighted text.");
        $("manual").hidden = false;
        $("manual").value = text;
        $("manual").focus();
        $("manual").select();
      }
    } finally {
      busy = false;
      render();
    }
  }
  picker.onchange = () => {
    if (busy || (picker.value && !roster.has(picker.value))) return;
    selected = picker.value;
    accepted = profile();
    history.replaceState(null, "", location.pathname + (selected ? "?contributor=" + selected : ""));
    message();
    showProfiles();
  };
  $("accept").onclick = () => {
    if (busy || offline || !changed()) return;
    accepted = profile();
    message("Updated byline selected. Review your preview before copying.");
    showProfiles();
  };
  $("reload").onclick = () => run(false);
  $("review").onclick = () => {
    picker.scrollIntoView({block: "center"});
    picker.focus();
  };
  $("copy").onclick = () => run(true);
  note.oninput = () => { revision++; message(); render(); };
  $("clear").onclick = () => {
    if (busy || !confirm("Clear this draft? Only copies you made will remain.")) return;
    note.value = copied = "";
    note.oninput();
    note.focus();
  };
  window.addEventListener("beforeunload", event => {
    if (!note.value.trim() || (output() && output() === copied)) return;
    event.preventDefault();
    event.returnValue = "";
  });

  const ideas = [
    "What makes a neighbourhood spot feel like a place to gather?",
    "Which book would you lend to a friend this week, and why?",
    "What makes it easier for someone new to join a pickup game?",
    "How does a familiar walk change with the seasons?",
    "What’s one skill you’d enjoy learning from a neighbour?",
    "Which song belongs on a rainy-day playlist?",
  ];
  let index = 0;
  $("idea").textContent = ideas[index];
  $("next").onclick = () => {
    index = (index + 1) % ideas.length;
    $("idea").textContent = ideas[index];
  };
  note.disabled = false;
  run(false);
})();
