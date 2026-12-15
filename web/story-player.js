"use strict";
(() => {
  const el = id => document.getElementById(id);
  const stage = el("stage"), canvas = el("canvas"), panel = el("panel"), track = el("track");
  const spread = el("headline").closest?.(".spread");
  const capture = new URLSearchParams(location.search).has("render");
  const outgoing = document.createElement("canvas");
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const exportShell = document.documentElement.cloneNode(true);
  const themes = ["ice", "violet", "mint", "gold"];
  const visualKinds = ["stack", "split", "compare", "timeline", "branch", "network", "reveal"];
  const transitions = ["unfold", "route", "compress", "lock", "settle"];
  const stateKinds = {sequence: "timeline", compare: "compare", checkpoint: "reveal"};
  const palettes = {
    ice: ["#172e4b", "#255978", "#83e7d1", "#e1f4ff"],
    violet: ["#39294f", "#664186", "#ffb7a5", "#faedff"],
    mint: ["#12413d", "#276a5a", "#c0f5ab", "#e6fff1"],
    gold: ["#493625", "#865937", "#ffd38e", "#fff1d7"],
  };
  const clip = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
  const ease = v => { const p = clip(v); return p * p * (3 - 2 * p); };
  const mix = (a, b, p) => a + (b - a) * p;
  // Python validates Unicode code points. A partial sentence can reverse a
  // deployment claim, so never fall back to an abbreviated version.
  const string = (v, limit) => {
    if (typeof v !== "string") return "";
    const text = v.trim();
    if (Array.from(text).length > limit) throw Error("A story field exceeds the supported length.");
    return text;
  };
  const array = value => Array.isArray(value) ? value : [];
  const node = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  function safeUrl(raw) {
    try {
      if (typeof raw !== "string" || raw.length > 1800) return "";
      const u = new URL(raw);
      return u.protocol === "https:" && !u.username && !u.password ? u.href : "";
    } catch { return ""; }
  }
  function clean(raw) {
    const packet = raw?.result && typeof raw.result === "object" ? raw.result : null;
    if (!packet || (packet.presentation_format && packet.presentation_format !== "scroll-story")) {
      throw Error("A scroll story is unavailable for this campaign.");
    }
    const sources = array(packet.sources).slice(0, 64).flatMap(source => {
      const id = string(source?.id, 100), title = string(source?.title, 240), url = safeUrl(source?.url);
      return id && title && url ? [{id, title, url, status: string(source.status, 180)}] : [];
    });
    const slides = array(packet.slides).slice(0, 20).flatMap((scene, index) => {
      const headline = string(scene?.headline, 220), explanation = string(scene?.explanation, 1800);
      if (!headline || !explanation) return [];
      const rawVisual = scene.visual, rawInteraction = scene.interaction;
      const interactionKind = Object.hasOwn(stateKinds, rawInteraction?.kind) ? rawInteraction.kind : "";
      const kind = visualKinds.includes(rawVisual?.kind) ? rawVisual.kind :
        interactionKind ? stateKinds[interactionKind] : visualKinds[index % visualKinds.length];
      const transition = transitions.includes(rawVisual?.transition) ? rawVisual.transition : transitions[index % transitions.length];
      const visual = {kind, transition, hero: string(rawVisual?.hero, 80), left_label: string(rawVisual?.left_label, 48),
        right_label: string(rawVisual?.right_label, 48), left_value: string(rawVisual?.left_value, 42), right_value: string(rawVisual?.right_value, 42)};
      const states = array(rawInteraction?.states).slice(0, 4).flatMap(state => {
        const label = string(state?.label, 100), detail = string(state?.detail, 500);
        return label && detail ? [{label, detail}] : [];
      });
      const interaction = {kind: interactionKind, prompt: string(rawInteraction?.prompt, 180), states};
      const source_ids = [...new Set(array(scene.source_ids).filter(id => sources.some(s => s.id === id)))].slice(0, 12);
      return [{headline, explanation, visual, interaction, source_ids}];
    });
    if (!slides.length) throw Error("This story has no readable scenes.");
    return {mode: raw.mode === "demo" ? "demo" : "openai", result: {
      presentation_format: "scroll-story", title: string(packet.title, 245) || "Syscoin Studio story", sources, slides,
      caveats: array(packet.caveats).slice(0, 10).map(c => string(c, 420)).filter(Boolean),
    }};
  }

  function draw(scene, progress, index, state, surface = canvas) {
    const palette = palettes[themes[index % themes.length]];
    const [base, haze, light, cream] = palette;
    const bounds = canvas.getBoundingClientRect();
    if (bounds.width < 1 || bounds.height < 1) return;
    const ratio = Math.min(devicePixelRatio || 1, 2), width = Math.floor(bounds.width * ratio), height = Math.floor(bounds.height * ratio);
    if (surface.width !== width || surface.height !== height) { surface.width = width; surface.height = height; }
    const context = surface.getContext("2d", {alpha: false, willReadFrequently: true});
    if (!context) return;
    context.reset?.();
    const w = 780, h = 480;
    const scale = Math.min(width / w, height / h);
    const matrix = [(width - w * scale) / 2, (height - h * scale) / 2];
    const p = ease(motion.matches ? (state + 1) / Math.max(1, scene.interaction.states.length) : progress);
    const visual = scene.visual;
    const redirect = visual.transition === "route" ? ease(p * 1.55) : p;
    const fold = visual.transition === "unfold" ? ease(p * 1.25) : p;
    const short = visual.transition === "compress" ? ease(p * 1.48) : p;
    const lock = visual.transition === "lock" ? ease((p - .16) * 1.7) : p;
    const settle = visual.transition === "settle" ? ease((p - .1) * 1.4) : p;
    context.setTransform(1, 0, 0, 1, 0, 0);
    const back = context.createRadialGradient(width * (.39 + .1 * p), height * .28, 3, width * .51, height * .44, Math.max(width, height) * .75);
    back.addColorStop(0, haze); back.addColorStop(1, base);
    context.fillStyle = back; context.fillRect(0, 0, width, height);
    context.setTransform(scale, 0, 0, scale, ...matrix);
    context.lineJoin = "round"; context.lineCap = "round";
    function line(points, color, lineWidth = 2, alpha = 1) {
      context.save(); context.globalAlpha = alpha; context.strokeStyle = color; context.lineWidth = lineWidth;
      context.beginPath(); context.moveTo(...points[0]);
      for (const point of points.slice(1)) context.lineTo(...point);
      context.stroke(); context.restore();
    }
    function dot(x, y, r, color, alpha = 1) {
      context.save(); context.globalAlpha = alpha; context.fillStyle = color;
      context.beginPath(); context.arc(x, y, r, 0, Math.PI * 2); context.fill(); context.restore();
    }
    function tile(x, y, width, height, rotation, fill = haze, border = cream) {
      context.save(); context.translate(x, y); context.rotate(rotation);
      context.beginPath(); context.roundRect(-width / 2, -height / 2 + 7, width, height, 12);
      context.fillStyle = base; context.fill();
      context.beginPath(); context.roundRect(-width / 2, -height / 2, width, height, 12);
      context.fillStyle = fill; context.strokeStyle = border; context.lineWidth = 2;
      context.fill(); context.stroke();
      if (height > 43 && width > 38) {
        line([[-width * .33, -height * .12], [width * .25, -height * .12]], border, 2, .6);
        line([[-width * .33, height * .09], [width * .08, height * .09]], border, 2, .45);
      }
      context.restore();
    }
    function signal(points, fraction = redirect, active = light) {
      line(points, cream, 2, .35);
      const distances = points.slice(1).map(([x, y], i) => Math.hypot(x - points[i][0], y - points[i][1]));
      let distance = distances.reduce((sum, span) => sum + span, 0) * fraction;
      for (let i = 0; i < distances.length; i++) {
        const [a, b] = points.slice(i, i + 2), span = distances[i];
        const portion = span ? clip(distance / span) : 0;
        if (portion <= 0) return;
        const end = [mix(a[0], b[0], portion), mix(a[1], b[1], portion)];
        line([a, end], active, 4);
        if (portion < 1 || i === distances.length - 1) dot(...end, 7, active);
        distance -= span;
      }
    }
    for (let i = 0; i < 12; i++) {
      line([[390 + (i - 5.5) * 38, 163], [(i - 1) * 91 - 33 * p, 500]], cream, 1.1, .12);
    }
    for (let i = 0; i < 8; i++) {
      const y = 190 + (i / 7) ** 2 * 274 + 12 * p;
      line([[12, y], [768, y]], cream, 1.1, .1 + i * .006);
    }
    context.save(); context.translate(390, 227);
    if (visual.transition === "unfold") context.rotate(-.09 * (1 - fold));
    else if (visual.transition === "route") context.translate(-27 * (1 - redirect), 0);
    else if (visual.transition === "compress") context.scale(1 - .11 * short, 1 - .04 * short);
    else if (visual.transition === "lock") context.rotate(.045 * (1 - lock));
    else context.translate(0, -27 * (1 - settle));
    context.translate(-390, -227);
    const cy = 227;
    if (visual.kind === "stack" || visual.kind === "reveal") {
      for (let i = 5; i >= 0; i--) {
        const sign = i % 2 === 0 ? 1 : -1;
        const opening = fold * (i - 2.5);
        tile(390 + opening * 49 + i * 12, cy + i * 9 + sign * opening * 36, 248 - i * 8,
          124 - i * 6, -.17 + opening * .08, i === 0 ? light : haze, i === 0 ? base : cream);
      }
      if (visual.kind === "reveal") signal([[82, 364], [220, 364], [291, 280], [378, 260]], settle);
    } else if (visual.kind === "split") {
      signal([[392, cy], [305, cy], [244, 170], [143, 170]]);
      signal([[393, cy], [497, cy], [553, 302], [650, 302]]);
      for (let i = 0; i < 3; i++) {
        tile(mix(391, 141 + i * 14, fold), mix(cy - 15, 123 + i * 22, fold), 121, 57, -.1 + .13 * fold, haze);
        tile(mix(391, 623 + i * 22, redirect), mix(cy + 13, 311 + i * 10, redirect), mix(103, 54, short),
          mix(57, 26, short), .13 - .12 * redirect, light, base);
      }
    } else if (visual.kind === "compare") {
      const xLeft = mix(390, 218, fold), xRight = mix(390, 560, fold);
      for (let i = 0; i < 5; i++) tile(xLeft - 4 * i, 255 - i * 17, 172, 84, -.095 - .024 * i, haze);
      for (let i = 0; i < 5; i++) {
        const spacing = mix(17, 5, short);
        tile(xRight + 4 * i, 255 - i * spacing, mix(172, 104, short), mix(84, 43, short), .1 - .1 * short, light, base);
      }
      signal([[xLeft, 344], [390, 344], [xRight, 344]], redirect);
    } else if (visual.kind === "timeline") {
      const fork = [[118, 296], [252, 256], [390, 230], [528, 201], [665, 154]];
      signal(fork, redirect);
      fork.forEach(([x, y], i) => {
        const open = ease(p * 1.6 - i * .12);
        tile(x, y - open * (30 + (i % 2) * 27), 86, 50, -.12 + open * .12, open > .64 ? light : haze, open > .64 ? base : cream);
      });
    } else if (visual.kind === "branch") {
      const trunk = [[83, 282], [211, 265], [339, 239]];
      const top = [trunk[2], [450, mix(239, 178, fold)], [563, mix(239, 145, fold)], [687, mix(239, 130, fold)]];
      const below = [trunk[2], [450, mix(239, 294, fold)], [563, mix(239, 330, fold)], [685, mix(239, 345, fold)]];
      signal(trunk, Math.min(1, p * 2.7)); signal(top, redirect); line(below, cream, 3, .42 - .24 * lock);
      [trunk, top.slice(1), below.slice(1)].forEach((points, set) => points.forEach(([x, y]) => {
        dot(x, y, 10, set === 2 ? cream : light, set === 2 ? .43 - .23 * lock : .98);
      }));
      context.beginPath(); context.arc(top[2][0], top[2][1], 28, -.5 * Math.PI, (-.5 + 2 * lock) * Math.PI);
      context.strokeStyle = light; context.lineWidth = 5; context.stroke();
    } else if (visual.kind === "network") {
      const endpoints = [[118, 153], [172, 344], [361, 95], [618, 118], [678, 310], [481, 377]];
      endpoints.forEach(([x, y], i) => {
        const end = [mix(388, x, fold), mix(cy, y, fold)];
        signal([[388, cy], [mix(388, end[0], .58), cy], end], clip(redirect * 1.5 - i * .077));
        tile(...end, 68, 47, i % 2 ? -.09 : .09, haze);
      });
      tile(388, cy, 114, 80, -.08 + .08 * settle, light, base);
    }
    context.restore();
  }

  let packet, slides = [], current = -1, step = -1, position = 0, frame = 0, seeking = false;
  let trigger = null, savedCSS = "", savedJS = "";
  const interactive = value => value.interaction.states.length > 1;
  function notesFor(scene, index) {
    const statuses = scene.source_ids.map(id => packet.result.sources.find(s => s.id === id)?.status);
    return [...new Set(statuses.filter(Boolean)), ...(index === slides.length-1 ? packet.result.caveats : [])];
  }
  function sourceList(scene, container) {
    const values = scene.source_ids.map(id => packet.result.sources.find(source => source.id === id)).filter(Boolean);
    if (!values.length) return;
    const heading = node("h3", "Sources"), list = node("ul");
    for (const source of values) {
      const link = node("a", source.title), item = node("li");
      link.href = source.url; link.target = "_blank"; link.rel = "noopener noreferrer";
      item.append(link);
      if (source.status) item.append(document.createTextNode(" · " + source.status));
      list.append(item);
    }
    container.append(heading, list);
  }
  function showPanel(mode, opener) {
    trigger = opener;
    const box = el("panel-body"), scene = slides[current];
    box.replaceChildren();
    if (mode === "chapters") {
      el("panel-title").textContent = packet.result.title;
      if (packet.mode === "demo") box.append(node("p", "Local demo"));
      slides.forEach((entry, index) => {
        const button = node("button", entry.headline, "chapter");
        button.type = "button";
        if (index === current) button.setAttribute("aria-current", "step");
        button.onclick = () => { panel.close(); goChapter(index); };
        box.append(button);
      });
    } else {
      el("panel-title").textContent = scene.headline;
      box.append(node("p", scene.explanation));
      if (scene.interaction.states.length) {
        if (scene.interaction.prompt) box.append(node("h3", scene.interaction.prompt));
        const list = node("ul");
        for (const state of scene.interaction.states) {
          const item = node("li"); item.append(node("strong", state.label), document.createTextNode(". " + state.detail)); list.append(item);
        }
        box.append(list);
      }
      sourceList(scene, box);
      if (packet.result.caveats.length) {
        const list = node("ul");
        packet.result.caveats.forEach(c => list.append(node("li", c)));
        box.append(node("h3", "Story scope"), list);
      }
    }
    panel.showModal();
    panel.scrollTop = 0;
  }
  function setChapter(index) {
    current = index; step = -1;
    const scene = slides[index], visual = scene.visual;
    if (spread) spread.scrollTop = 0;
    stage.dataset.scene = String(index);
    stage.dataset.theme = themes[index % themes.length];
    stage.dataset.visual = visual.kind;
    el("headline").textContent = scene.headline;
    el("headline").classList.toggle("long", scene.headline.length > 78);
    el("summary").textContent = scene.explanation;
    el("visual-hero").textContent = visual.hero;
    el("visual-hero").hidden = !visual.hero;
    const facts = el("visual-facts"); facts.replaceChildren();
    for (const side of ["left", "right"]) {
      const label = visual[side + "_label"], value = visual[side + "_value"];
      if (label || value) {
        const fact = node("p", label); if (value) fact.append(node("strong", value)); facts.append(fact);
      }
    }
    const caption = el("diagram-caption"), plate = caption.parentElement;
    caption.hidden = !visual.hero && !facts.childElementCount;
    if (caption.hidden) {
      plate.removeAttribute("aria-labelledby");
      plate.setAttribute("aria-label", "Diagram for " + scene.headline);
    } else {
      plate.setAttribute("aria-labelledby", "diagram-caption");
      plate.removeAttribute("aria-label");
    }
    el("interaction").hidden = !interactive(scene);
    el("interaction-prompt").textContent = scene.interaction.prompt || "Explore the diagram";
    const controls = el("states"); controls.replaceChildren();
    scene.interaction.states.forEach((entry, stateIndex, options) => {
      const button = node("button", entry.label);
      button.type = "button"; button.setAttribute("aria-label", entry.label);
      if (capture) button.append(node("span", entry.detail));
      button.onclick = () => go(index + (stateIndex + .76) / options.length);
      controls.append(button);
    });
    if (capture && spread) {
      // A film has no evidence dialog. Show every outcome and the reviewed
      // scope in the scene itself, including text below the first viewport.
      spread.querySelector(".capture-notes")?.remove();
      const notes = notesFor(scene,index);
      if (notes.length) {
        const list = node("section", "", "capture-notes");
        list.append(node("h2", "Sources and scope"));
        notes.forEach(note => list.append(node("p", note)));
        spread.append(list);
      }
    }
    el("position").textContent = `${index === 0 ? "Scroll to explore · " : ""}Chapter ${index + 1} of ${slides.length}`;
    el("announcement").textContent = scene.headline;
    el("previous").disabled = index === 0;
    el("next").disabled = index === slides.length - 1;
  }
  function setPosition(value) {
    if (!slides.length) return;
    position = clip(value, 0, slides.length - .0001);
    const index = Math.floor(position), progress = position - index;
    if (index !== current) setChapter(index);
    const scene = slides[index], states = scene.interaction.states;
    const nextStep = Math.floor(progress * Math.max(1, states.length));
    if (nextStep !== step) {
      step = nextStep;
      stage.dataset.step = String(step);
      [...el("states").children].forEach((button, i) => button.setAttribute("aria-pressed", String(i === step)));
      el("state-detail").textContent = states[step]?.detail || "";
    }
    el("progress").value = Math.min(1, (position + .0001) / slides.length);
    if (capture && spread) spread.scrollTop = (spread.scrollHeight - spread.clientHeight) * clip((progress-.08)/.84);
    draw(scene, progress, index, step);
    if (!motion.matches && index > 0 && progress < .17) {
      const previous = slides[index - 1];
      draw(previous, 1, index - 1, previous.interaction.states.length - 1, outgoing);
      const context = canvas.getContext("2d");
      if (context && canvas.width && canvas.height) {
        context.save(); context.setTransform(1, 0, 0, 1, 0, 0);
        context.globalAlpha = 1 - ease(progress / .17); context.drawImage(outgoing, 0, 0);
        context.restore();
      }
    }
  }
  function limits() {
    const start = el("journey").getBoundingClientRect().top + scrollY;
    return [start, Math.max(1, track.getBoundingClientRect().height - stage.getBoundingClientRect().height)];
  }
  function readScroll() {
    if (seeking || frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const [start, length] = limits();
      setPosition((scrollY - start) / length * slides.length);
    });
  }
  function go(value) {
    if (!slides.length || seeking) return;
    const [start, length] = limits();
    window.scrollTo({top: start + clip(value / slides.length) * length, behavior: motion.matches ? "auto" : "smooth"});
  }
  function goChapter(index) { go(index === 0 ? 0 : index + .19); }
  function escapeHTMLData(value) {
    return JSON.stringify(value).replace(/[<>&\u2028\u2029]/g, char => "\\u" + char.charCodeAt(0).toString(16).padStart(4, "0"));
  }
  async function download() {
    const button = el("download"); button.disabled = true;
    try {
      if (!savedCSS || !savedJS) {
        [savedCSS, savedJS] = await Promise.all(["/story-player.css", "/story-player.js"].map(async path => {
          const response = await fetch(path, {cache: "no-store", credentials: "same-origin", redirect: "error"});
          if (!response.ok) throw Error("The story assets are unavailable.");
          return response.text();
        }));
      }
      const page = exportShell.cloneNode(true), head = page.querySelector("head");
      const csp = node("meta"); csp.httpEquiv = "Content-Security-Policy";
      csp.content = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'";
      head.prepend(csp);
      const stylesheet = node("style"); stylesheet.id = "story-styles"; stylesheet.textContent = savedCSS;
      head.querySelector("#story-styles").replaceWith(stylesheet);
      head.querySelector("title").textContent = packet.result.title + " · Syscoin Studio";
      head.querySelector("#story-packet").textContent = escapeHTMLData(packet);
      const runtime = head.querySelector("#story-code"); runtime.removeAttribute("src"); runtime.removeAttribute("defer");
      runtime.textContent = savedJS.replace(new RegExp("</" + "script", "gi"), "<\\/script");
      page.querySelector("body").append(runtime);
      const address = URL.createObjectURL(new Blob(["<!doctype html>\n", page.outerHTML], {type: "text/html;charset=utf-8"}));
      const link = node("a"); link.href = address;
      link.download = (packet.result.title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80) || "syscoin-story") + ".html";
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(address), 30000);
      el("announcement").textContent = "Story HTML downloaded.";
    } catch (error) {
      el("announcement").textContent = "Download failed. Try again when the local Studio is available.";
      button.textContent = "Retry download";
    } finally { button.disabled = false; }
  }
  async function open() {
    const embedded = JSON.parse(el("story-packet").textContent);
    let incoming = embedded;
    if (!incoming) {
      const run = /^\/runs\/([a-f0-9]{32})\/(?:story|episode)\/?$/.exec(location.pathname)?.[1];
      if (!run) throw Error("Open a completed story from its campaign page.");
      const response = await fetch("/api/runs/" + run + "/packet", {cache: "no-store", credentials: "same-origin", redirect: "error"});
      if (!response.ok) throw Error("This story is unavailable. Return to the campaign to check its status.");
      incoming = await response.json();
    }
    packet = clean(incoming); slides = packet.result.slides;
    document.title = packet.result.title + " · Syscoin Studio";
    el("story-title").textContent = packet.result.title + (packet.mode === "demo" ? " · Local demo" : "");
    el("journey").hidden = false; el("loading").hidden = true;
    el("download").hidden = Boolean(embedded);
    track.style.minHeight = (100 + 86 * slides.length) + "svh";
    if (capture) stage.dataset.capture = "true";
    setPosition(0);
    readScroll();
    const spans = slides.map((scene,i) => {
      if (!capture) return 10;
      const text = [scene.headline,scene.explanation,scene.interaction.prompt,
        ...scene.interaction.states.flatMap(state => [state.label,state.detail]),...notesFor(scene,i)];
      return Math.max(10,Math.ceil(Array.from(text.join(" ")).length/18));
    });
    window.readerDuration = spans.reduce((sum, seconds) => sum + seconds, 0);
    window.readerSeek = seconds => {
      seeking = true; cancelAnimationFrame(frame); frame = 0;
      let i = 0, offset = Math.max(0, Number(seconds) || 0);
      while (i < spans.length-1 && offset >= spans[i]) {
        offset -= spans[i];
        i++;
      }
      setPosition(i + offset/spans[i]);
    };
    window.addEventListener("scroll", readScroll, {passive: true});
    new ResizeObserver(() => { if (seeking) setPosition(position); else readScroll(); }).observe(canvas);
    motion.addEventListener?.("change", () => setPosition(position));
  }
  el("previous").onclick = () => goChapter(Math.max(0, current - 1));
  el("next").onclick = () => goChapter(Math.min(slides.length - 1, current + 1));
  el("chapters").onclick = e => showPanel("chapters", e.currentTarget);
  el("evidence").onclick = e => showPanel("evidence", e.currentTarget);
  el("close-panel").onclick = () => panel.close();
  el("download").onclick = download;
  panel.addEventListener("close", () => trigger?.focus());
  document.addEventListener("keydown", event => {
    if (panel.open || event.altKey || event.metaKey || event.ctrlKey || event.target.closest?.("button, a, input, textarea")) return;
    if (event.key === "ArrowRight" && current < slides.length - 1) { event.preventDefault(); goChapter(current + 1); }
    if (event.key === "ArrowLeft" && current > 0) { event.preventDefault(); goChapter(current - 1); }
  });
  open().catch(error => { el("loading").textContent = error.message || "This story could not open."; });
})();
