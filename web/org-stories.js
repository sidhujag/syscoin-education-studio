(() => {
  "use strict";
  const scenes = {conversation: "Conversation", workshop: "Workshop", outdoors: "Outdoors", studio: "Studio"};

  function el(tag, cls, ...children) {
    const node = document.createElement(tag);
    if (cls) node.className = "os-" + cls;
    node.append(...children);
    return node;
  }
  function draw(parent, tag, attrs) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (parent) parent.append(node);
    return node;
  }
  function shape(parent, path, fill) {
    return draw(parent, "path", {d: path, fill});
  }
  function line(parent, path, color, width = 3) {
    return draw(parent, "path", {d: path, fill: "none", stroke: color,
      "stroke-width": width, "stroke-linecap": "round", "stroke-linejoin": "round"});
  }
  function rect(parent, x, y, width, height, fill, rx = 0) {
    return draw(parent, "rect", {x, y, width, height, fill, rx});
  }
  function disc(parent, cx, cy, r, fill) {
    return draw(parent, "circle", {cx, cy, r, fill});
  }

  // Only the four built-in sets are drawn here. Frame text stays in the caption.
  function backdrop(scene) {
    const art = draw(null, "svg", {viewBox: "0 0 640 302", class: "os-art", "aria-hidden": "true"});
    const paper = "#fff0cb", gold = "#ffcb6e", poppy = "#d45f48", green = "#236259", ink = "#24344b";
    if (scene === "outdoors") {
      rect(art, 0, 0, 640, 302, "#85c7c4");
      disc(art, 494, 52, 46, gold);
      shape(art, "M55 54q20-16 37-7q28-32 63 0q16-6 31 7Z M360 80q18-16 27-9q17-24 47 9Z", paper);
      line(art, "M220 36q8-5 16 5q7-13 20-11M268 20q7-3 14 4q7-8 13-6", ink);
      shape(art, "M0 158Q120 70 243 142T520 125Q592 92 640 108V302H0Z", "#4c9680");
      shape(art, "M0 196Q130 149 240 176T459 190Q539 133 640 151V302H0Z", "#b6c774");
      shape(art, "M0 220Q140 177 263 237T527 232L640 191V302H0Z", green);
      shape(art, "M0 294Q96 213 240 260T524 258Q573 216 640 234V302H0Z", "#163f45");
      for (const x of [18, 52, 581, 615]) {
        const stem = draw(art, "g", {transform: "translate(" + x + " 302)"});
        line(stem, "M0 0L-7-55", "#6da380");
        shape(stem, "M-2-17Q-22-16-24-41Q-3-32-2-17M-3-29Q17-29 20-48Q-1-47-3-29", "#77af8b");
        disc(stem, -8, -55, 8, x % 2 ? poppy : gold);
      }
    } else if (scene === "workshop") {
      rect(art, 0, 0, 640, 302, "#32686d");
      for (let x = 0; x < 640; x += 28) line(art, "M" + x + " 0v245", "#497c74", 1);
      for (let y = 0; y < 245; y += 28) line(art, "M0 " + y + "h640", "#497c74", 1);
      for (let n = 0; n < 7; n++) {
        const note = draw(art, "g", {transform: "translate(" + (33 + n * 87) + " 13) rotate(" + (n % 2 ? 4 : -5) + ")"});
        rect(note, 0, 0, 50, 43, [gold, "#9ac5b0", "#f38f65"][n % 3], 2);
        disc(note, 25, 4, 4, ink);
        line(note, "M9 18h31M9 27h21", "#676249", 2);
      }
      rect(art, 0, 237, 640, 65, "#d39364");
      line(art, "M0 243h640M0 275h640", "#aa6749");
      const ruler = draw(art, "g", {transform: "translate(51 278) rotate(-6)"});
      rect(ruler, 0, 0, 190, 20, gold, 2);
      for (let x = 6; x < 190; x += 9) line(ruler, "M" + x + " 0v" + (x % 2 ? 10 : 5), ink, 2);
      shape(art, "M444 280l128-27 3 11-128 28-17-3Z", poppy);
      shape(art, "M444 280l3 12-17-3Z", paper);
      line(art, "M429 289l6-3", ink);
    } else if (scene === "studio") {
      rect(art, 0, 0, 640, 302, "#463c63");
      for (const x of [0, 570]) {
        rect(art, x, 0, 72, 302, "#312c4c");
        for (let n = 0; n < 3; n++) {
          const y = 62 + n * 87;
          rect(art, x, y, 72, 6, "#c27b69");
          rect(art, x + 13, y - 36, 12, 36, n % 2 ? gold : "#8eb4b1");
          rect(art, x + 27, y - 40, 8, 40, poppy);
          shape(art, "M" + (x + 39) + " " + y + "l14-31 10 4-14 27Z", paper);
        }
      }
      for (const x of [169, 471]) {
        const lamp = draw(art, "g", {transform: "translate(" + x + " 0)"});
        line(lamp, "M0 0v20", ink, 5);
        shape(lamp, "M-26 44H26L141 302H-135Z", "#715579");
        disc(lamp, 0, 40, 12, paper);
        shape(lamp, "M-34 42L-13 16H13L34 42Z", gold);
      }
      rect(art, 0, 257, 640, 45, "#211f3e");
      for (let n = 0; n < 22; n++) {
        const x = 35 + 27 * n;
        rect(art, x, 272, 16, 15, n % 4 ? "#6ab7ad" : "#e59177", 3);
      }
    } else {
      rect(art, 0, 0, 640, 302, "#f0aa77");
      shape(art, "M0 205V111Q0 94 28 94H609Q640 94 640 121V205Z", "#a85246");
      rect(art, 0, 204, 640, 98, "#81413e");
      rect(art, 31, 211, 578, 70, "#bf6247", 25);
      for (const x of [0, 586]) rect(art, x, 160, 54, 133, "#d97550", 20);
      for (const [x, color, direction] of [[15, paper, 1], [623, green, -1]]) {
        const bubble = draw(art, "g", {transform: "translate(" + x + " 16) scale(" + direction + " 1)"});
        rect(bubble, 0, 0, 112, 45, color, 21);
        shape(bubble, "M16 39L13 61L42 39Z", color);
        for (const cx of [34, 56, 78]) disc(bubble, cx, 22, 5, direction === 1 ? poppy : paper);
      }
      shape(art, "M185 302Q195 263 320 263T455 302Z", paper);
      line(art, "M201 293Q320 255 439 293", gold, 4);
    }
    return art;
  }

  function cast(art, actors) {
    const size = actors.length === 1 ? 164 : 137;
    actors.forEach((actor, index) => {
      const portrait = window.StudioPortrait?.create(actor.id, 76);
      if (!portrait) return;
      const offset = index - (actors.length - 1) / 2;
      const group = draw(art, "g", {transform: "translate(" + (320 + 185 * offset) + " 152) rotate(" + (4 * offset - 1) + ")"});
      const corner = -size / 2;
      rect(group, corner - 4, corner - 5, size + 18, size + 29, "#21213660", 5);
      rect(group, corner - 9, corner - 10, size + 18, size + 29, "#fff5dd", 4);
      const photo = draw(group, "g", {transform: "translate(" + corner + " " + corner + ") scale(" + size / 76 + ")"});
      photo.append(portrait);
      rect(group, -25, corner - 15, 50, 13, "#edcd8fe0", 1);
    });
  }
  function valid(frame) {
    return frame && typeof frame.caption === "string" && frame.caption.trim()
      && typeof frame.scene === "string" && Object.hasOwn(scenes, frame.scene)
      && Array.isArray(frame.member_ids) && frame.member_ids.length <= 3
      && frame.member_ids.every(id => typeof id === "string");
  }
  function render(host, item, members) {
    if (item?.kind !== "storyboard") { host.replaceChildren(); return; }
    const frames = item.story?.frames;
    if (!Array.isArray(frames) || frames.length < 2 || frames.length > 6 || !frames.every(valid)) {
      host.replaceChildren(el("p", "error", "Storyboard unavailable for this version."));
      return;
    }
    const panels = el("div", "panels");
    panels.setAttribute("aria-live", "polite");
    panels.setAttribute("aria-atomic", "true");
    const previous = el("button", "", "← Previous");
    const next = el("button", "", "Next →");
    const progress = el("span", "position");
    previous.type = next.type = "button";
    previous.setAttribute("aria-label", "Previous frame");
    next.setAttribute("aria-label", "Next frame");
    const controls = el("div", "controls", previous, progress, next);
    const viewer = el("section", "story", panels, controls);
    viewer.setAttribute("aria-label", "Fictional storyboard");
    let position = 0, roster = "";
    function show(index) {
      if (index < 0 || index >= frames.length) return;
      position = index;
      Array.from(panels.children).forEach((panel, i) => panel.classList.toggle("os-current", i === index));
      previous.disabled = index === 0;
      next.disabled = index === frames.length - 1;
      progress.textContent = (index + 1) + " / " + frames.length;
    }
    previous.addEventListener("click", () => show(position - 1));
    next.addEventListener("click", () => show(position + 1));
    function update(active) {
      const byId = new Map(active.filter(member => member.active !== false).map(member => [member.id, member]));
      const actors = frames.map(frame => [...new Set(frame.member_ids)].map(id => byId.get(id)).filter(Boolean));
      const key = JSON.stringify(actors.map(group => group.map(member => [member.id, member.name])));
      if (key === roster) return;
      roster = key;
      panels.replaceChildren(...frames.map((frame, i) => {
        const label = el("div", "label", el("strong", "", "Fictional storyboard"),
          el("span", "", scenes[frame.scene]));
        const art = backdrop(frame.scene);
        cast(art, actors[i]);
        const caption = el("figcaption", "", el("p", "", frame.caption));
        if (actors[i].length) {
          caption.append(el("p", "cast", "Digital cast · " + actors[i].map(person => person.name).join(" · ")));
        }
        const panel = el("figure", "frame", label, art, caption);
        panel.setAttribute("aria-label", "Frame " + (i + 1) + " of " + frames.length);
        return panel;
      }));
      show(position);
    }
    update(members);
    host.replaceChildren(viewer);
    return {update};
  }
  window.StudioStories = Object.freeze({render});
})();
