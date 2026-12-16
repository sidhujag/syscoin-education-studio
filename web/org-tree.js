/* Local reporting chart. The shell owns selection, data refresh and the inspector. */
(() => {
  "use strict";
  const ns = "http://www.w3.org/2000/svg";
  const sectors = { engineering: "Engineering", marketing: "Marketing", community: "Community", developers: "Developers" };
  const icons = {
    owner: "M15.5 7.5A3.5 3.5 0 1 1 8.5 7.5a3.5 3.5 0 1 1 7 0ZM5 20v-1.5a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6V20",
    studio: "M12 2 3 7v10l9 5 9-5V7ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5v5l-4.5 2.6-4.5-2.6v-5l9-5",
    engineering: "m12 2 3 7-3 3-3-3 3-7ZM10 11 4 21m10-10 6 10M4 12a8.5 8.5 0 0 0 16 0M12 2v2",
    marketing: "m4 9 12-5v16L4 15a3 3 0 0 1 0-6ZM6 16l1.5 5h3l-1-3.5M19 9a4 4 0 0 1 0 6M5 9v6",
    community: "M3 12a7.5 7.5 0 1 1 3 3l-4 1 1-4ZM10 17a6.5 6.5 0 0 0 8 3l4 1-1-4a6.5 6.5 0 0 0-2-8M7 9h.3M11 9h.3",
    developers: "m7 6-5 6 5 6m10-12 5 6-5 6m-3-15-4 18",
    down: "m6 9 6 6 6-6", right: "m9 6 6 6-6 6", up: "M12 20V4m-7 7 7-7 7 7",
    all: "M8 3h8v5H8zM2 16h7v5H2zM15 16h7v5h-7zM12 8v4M5.5 16v-4h13v4",
    fold: "m6 3 6 6 6-6M6 21l6-6 6 6", unfold: "m6 9 6-6 6 6M6 15l6 6 6-6",
    plus: "M4 12h16M12 4v16", minus: "M4 12h16",
    clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2",
    team: "M9 6a3 3 0 1 0 6 0 3 3 0 1 0-6 0ZM2 20v-2a4 4 0 0 1 4-4h12a4 4 0 0 1 4 4v2M12 9v11",
    activity: "M2 12h5l3-8 4 16 3-8h5",
    voice: "M4 10v4M8 6v12M12 3v18M16 8v8M20 10v4",
    alert: "M12 2 2 20h20L12 2ZM12 9v4m0 3v.3",
    queue: "M4 6h16M4 12h12M4 18h8",
  };
  const levels = [80, 90, 100, 115, 135, 160];
  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = "st-" + cls;
    if (text != null) el.textContent = text;
    return el;
  }
  function vector(tag, attrs) {
    const el = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    return el;
  }
  function icon(name) {
    const svg = vector("svg", {class: "st-icon", viewBox: "0 0 24 24", "aria-hidden": true});
    svg.append(vector("path", {d: icons[name]}));
    return svg;
  }
  function elapsed(stamp, now) {
    if (!Number.isFinite(stamp) || !(stamp > 0 && stamp <= now)) return "";
    const age = now - stamp;
    if (age < 60) return "<1m";
    if (age < 3600) return Math.floor(age / 60) + "m";
    if (age < 86400) return Math.floor(age / 3600) + "h";
    return Math.floor(age / 86400) + "d";
  }
  function spoken(ago) {
    if (ago === "<1m") return "less than a minute ago";
    const amount = ago.slice(0, -1), unit = {m:"minute", h:"hour", d:"day"}[ago.at(-1)];
    return amount + " " + unit + (amount === "1" ? "" : "s") + " ago";
  }

  // Measure the visible HTML buttons only. Connectors share the exact zoom
  // and scroll coordinate system with the cards, including long text.
  function connect(stage, mode, parentVisible) {
    const base = stage.getBoundingClientRect(), scale = base.width / stage.offsetWidth;
    if (!scale) return;
    const svg = vector("svg", {class: "st-wires", "aria-hidden": true});
    const box = el => {
      const b = el.getBoundingClientRect();
      const l = (b.left - base.left)/scale, t = (b.top - base.top)/scale;
      return {l, t, x:l + b.width/scale/2, y:t + b.height/scale/2, r:l+b.width/scale, b:t+b.height/scale,
        sector:el.dataset.sector, heat:Number(el.dataset.heat || 0)};
    };
    const line = (d, sector = "studio", heat = 0, trunk = false) => {
      svg.append(vector("path", {d, "data-sector":sector, "data-heat":heat, class:heat===3 && !trunk ? "st-live" : ""}));
      if (heat===3) svg.append(vector("path",{d, class:"st-flow", "data-sector":sector}));
    };
    // A shared rail is lit only as far as the last contributing branch.
    function rail(start, points, bend, sector) {
      line(start + " V" + (points.at(-1).y-bend),sector);
      for (let heat=1; heat<=3; heat++) {
        const last=points.findLast(point=>point.heat===heat);
        if (last) line(start+" V"+(last.y-bend),sector,heat,true);
      }
    }
    const hub = box(stage.querySelector(".st-hub"));
    const branches = [...stage.querySelectorAll(".st-branch")];
    const heads = branches.map(branch => box(branch.firstElementChild));
    if (parentVisible) line("M" + hub.x + " 0 V" + hub.t);
    if (heads.length && mode === "fan") {
      const split = (hub.b + heads[0].t) / 2;
      line("M" + hub.x + " " + hub.b + " V" + split,"studio",Math.max(...heads.map(h=>h.heat)),true);
      // Paint the active route last where paths share the horizontal rail.
      for (const h of [...heads].sort((a,b) => a.heat-b.heat)) {
        const turn = Math.sign(h.x - hub.x) * Math.min(10, Math.abs(h.x - hub.x));
        line("M" + hub.x + " " + split + " H" + (h.x-turn) + " Q" + h.x + " " + split + " " + h.x + " " + (split+10) + " V" + h.t, h.sector, h.heat);
      }
    } else if (heads.length) {
      const x = mode === "pairs" ? hub.x : heads[0].l - 14;
      let trunk = "M" + hub.x + " " + hub.b;
      if (x !== hub.x) trunk += " v4 q0 9 -9 9 H" + (x+9) + " q-9 0 -9 9";
      rail(trunk,heads,8);
      for (const h of heads) {
        const right = h.x > x;
        line("M" + x + " " + (h.y-8) + " q0 8 " + (right ? 8 : -8) + " 8 H" + (right ? h.l : h.r),h.sector,h.heat);
      }
    }
    branches.forEach((branch, i) => {
      const children = [...branch.querySelectorAll(".st-leaves > *")].map(box);
      if (!children.length) return;
      const x = heads[i].l + 11, sector = branch.dataset.sector;
      rail("M" + x + " " + heads[i].b,children,7,sector);
      for (const c of children) line("M" + x + " " + (c.y-7) + " q0 7 7 7 H" + c.l, sector,c.heat);
    });
    stage.prepend(svg);
  }

  function mount(host, onSelectId) {
    const root = node("section", "tree"), tools = node("div", "tools");
    const lens = node("div", "lens"), foot = node("div", "foot");
    root.setAttribute("aria-label", "Studio reporting structure");
    const liveBar = node("div","now");
    liveBar.setAttribute("role","group");
    liveBar.setAttribute("aria-label","Working now across Studio");
    root.append(liveBar,tools,lens,foot);
    host.replaceChildren(root);
    const keys = new Map(), overrides = new Map(), members = new Map(), reports = new Map(), teams = new Map();
    let coordinator, selected, focus, now, zoom = 100, width = 0, mode, lastView, dead = false;
    let pendingReveal = false;
    const workers=[], voice=new Set();
    const children = member => reports.get(member.id) || [];
    const isOpen = member => overrides.get(member.id) ?? mode === "fan";

    // Summarize descendants once, bottom up, even for closed branches. Input order
    // need not match reporting order. No recursion or per-member walks to the root.
    function summarize() {
      const order = new Set([coordinator]);
      for (const member of order) {
        for (const child of children(member)) order.add(child);
      }
      for (const m of [...order].reverse()) {
        let count = 0, worker = null, latest = null;
        for (const child of children(m)) {
          const team = teams.get(child.id);
          count += (child.working ? 1 : 0) + (team?.count || 0);
          worker ||= child.working ? child : team?.worker;
          if (Number.isFinite(child.last_at) && child.last_at <= now && child.last_at > (latest?.last_at || 0))
            latest = child;
          if (team?.latest?.last_at > (latest?.last_at || 0)) latest = team.latest;
        }
        if (count || latest) teams.set(m.id, {count, worker, latest});
      }
    }
    function teamTime(m) {
      const latest = teams.get(m.id)?.latest;
      return latest && (!elapsed(m.last_at, now) || latest.last_at > m.last_at) ? latest : null;
    }
    // Recent work is a static trace. Only a current working turn animates.
    function heat(m) {
      if (m.working || teams.get(m.id)?.count) return 3;
      const stamp=teamTime(m)?.last_at || m.last_at;
      if (!elapsed(stamp,now)) return 0;
      return now-stamp<900 ? 2 : now-stamp<3600 ? 1 : 0;
    }

    function action(key, cls, title, run) {
      const b = node("button", cls);
      b.type = "button";
      b.dataset.stKey = key;
      b.title = title;
      b.setAttribute("aria-label", title);
      b.addEventListener("click", run);
      keys.set(key, b);
      return b;
    }
    function select(m) { return () => onSelectId(m.id); }
    function changeZoom(next) {
      if (!levels.includes(next) || zoom === next) return;
      zoom = next;
      render(true);
    }
    function zoomBy(step) { changeZoom(levels[levels.indexOf(zoom) + step]); }

    function memberNode(member, kind) {
      const count = children(member).length, sector = member.sector;
      const card = node("div", "card");
      card.dataset.heat=heat(member);
      card.classList.add("st-" + kind);
      card.dataset.sector = sector;
      const top = member.parent_id === coordinator.id && member.sector !== "studio";
      const area = member.region && member.region !== "Global" ? member.region : "";
      const caption = area && member.rank === "manager" && kind !== "hub" ? area : member.role;
      const ago = elapsed(member.last_at, now);
      const team = teams.get(member.id);
      const latest = teamTime(member);
      const teamAgo = elapsed(latest?.last_at, now);
      const status = [];
      if (member.working) status.push(voice.has(member.id) ? "Answering in standup" : "Working");
      if (ago) status.push("Last work " + spoken(ago));
      if (member.working || team?.count) card.classList.add("st-live");
      if (team?.count) {
        const others = team.count - 1;
        status.push(team.worker.name + (others ?
          " and " + others + (others === 1 ? " other" : " others") + " are" : " is") + " working on this team");
      }
      if (teamAgo) status.push("Last team contribution by " + latest.name + " " + spoken(teamAgo));
      if (member.pending) status.push(member.pending + " pending");
      if (member.attention) status.push(member.attention + (member.attention === 1 ? " needs attention" : " need attention"));
      const report = count === 1 ? "report" : "reports";
      const title = [member.name, member.role, area, ...status, count && count + " direct " + report].filter(Boolean).join(" · ");
      const button = action("member/" + member.id, "pick", title, select(member));
      button.dataset.member = member.id;
      if (selected.id === member.id) {
        card.classList.add("st-picked");
        button.setAttribute("aria-current", "true");
      }
      if (kind !== "leaf") {
        const mark = node("span", "mark");
        if (top || member === coordinator) mark.append(icon(sector));
        else {
          mark.classList.add("st-monogram");
          const names = member.name.trim().split(/\s+/);
          mark.textContent = [names[0], names.length > 1 ? names.at(-1) : ""]
            .map(name => [...name][0] || "").join("").toUpperCase();
        }
        button.append(mark);
      }
      const copy = node("span", "copy");
      if (top && kind !== "leaf") copy.append(node("span", "sector", sectors[sector]));
      copy.append(node("span", "name", member.name));
      if (!top || kind === "leaf") {
        const short = kind === "leaf" ? caption.replace(/ (?:team leader|manager)$/i, "") : caption;
        copy.append(node("span", "role", short));
      }
      const meta = node("span", "meta");
      if (member.working) {
        const work = node("span", "work");
        const speaking=voice.has(member.id);
        work.append(speaking ? icon("voice") : node("span", "dot"));
        if (kind !== "leaf") work.append(speaking ? "Standup" : "Working");
        meta.append(work);
      }
      if (teamAgo || ago) {
        const last = node("span", teamAgo ? "team-time" : "time", teamAgo || ago);
        if (teamAgo || kind !== "leaf") last.prepend(icon(teamAgo ? "team" : "clock"));
        if (now - (teamAgo ? latest : member).last_at < 3600) last.classList.add("st-recent");
        meta.append(last);
      }
      for (const [key, glyph] of [["attention", "alert"], ["pending", "queue"]]) {
        if (!member[key]) continue;
        const tag = node("span", glyph, member[key] > 99 ? "99+" : member[key]);
        tag.prepend(icon(glyph));
        meta.append(tag);
      }
      let live;
      if (team?.count) {
        live = node("span", "team-work");
        live.append(icon("activity"), team.count > 1 ? team.count + " working" : kind === "hub" ? "Working" : "Team working");
        if (kind === "hub" && workers.length===1 && !voice.size) live.append(node("span", "worker", team.worker.name));
        if (kind === "head" && mode === "fan") meta.append(live);
      }
      button.append(copy);
      if (meta.childNodes.length) button.append(meta);
      if (kind === "leaf" && count) button.append(icon("right"));
      if (live && !live.parentNode) button.append(live);
      card.append(button);
      if (kind === "head" && count) {
        const open = isOpen(member);
        const toggle = action("toggle/" + member.id, "toggle",
          (open ? "Hide " : "Show ") + count + " " + report + " for " + member.name, () => {
            overrides.set(member.id, !open);
            render(false);
          });
        toggle.setAttribute("aria-expanded", String(open));
        toggle.append(String(count), icon(open ? "down" : "right"));
        card.append(toggle);
      }
      return card;
    }

    function toolbar(parent, expandable) {
      liveBar.replaceChildren();
      if (workers.length>1 || voice.size) {
        for (const person of workers) {
          const speaking=voice.has(person.id);
          const label=person.name+(speaking ? " · Answering in standup" : " · Working");
          const jump=action("working/"+person.id,"jump",label,select(person));
          jump.dataset.sector=person.sector;
          jump.append(icon(speaking ? "voice" : "activity"),node("span","link",person.name));
          liveBar.append(jump);
        }
      }
      const left = node("div", "start"), zooms = node("div", "zooms");
      const parentVisible = width >= 540;
      if (parent) {
        const home = action("home", "home", "All teams", select(coordinator));
        home.append(icon("all"), node("span", "link", "All teams"));
        left.append(home);
      } else if (expandable.length) {
        const hide = expandable.every(isOpen);
        const toggle = action("fold", "fold", hide ? "Collapse teams" : "Expand teams", () => {
          expandable.forEach(m => overrides.set(m.id, !hide));
          render(false);
        });
        toggle.append(icon(hide ? "fold" : "unfold"), hide ? "Collapse" : "Expand");
        left.append(toggle);
      }
      const center = node("div", "above");
      if (parent) {
        const up = action("up", "up", "Up to " + parent.name, select(parent));
        up.append(icon("up"), node("span", "link", parent.name));
        if (parentVisible || parent !== coordinator) (parentVisible ? center : left).append(up);
      } else if (parentVisible) center.append(icon("owner"), "Owner");
      const out = action("out", "minus", "Zoom out", () => zoomBy(-1));
      const reset = action("reset", "reset", "Reset zoom", () => changeZoom(100));
      const plus = action("in", "plus", "Zoom in", () => zoomBy(1));
      out.append(icon("minus")); plus.append(icon("plus")); reset.textContent = zoom + "%";
      out.disabled = zoom === levels[0]; plus.disabled = zoom === levels.at(-1);
      zooms.append(out, reset, plus);
      tools.replaceChildren(left, center, zooms);
      return parentVisible;
    }

    // A refresh elsewhere in a large roster should not replace the visible
    // buttons, restart an activity pulse, or interrupt a keyboard interaction.
    function viewKey(parent, heads) {
      const info = m => {
        const team = teams.get(m.id), latest = teamTime(m);
        return [m.id, m.name, m.role, m.region, m.sector, children(m).length,heat(m),
          m.rank, m.working, m.pending, m.attention, elapsed(m.last_at, now),
          team?.count, team?.worker?.id, team?.worker?.name, latest?.id, latest?.name,
          elapsed(latest?.last_at, now)];
      };
      return JSON.stringify([width, zoom, parent?.id, parent?.name, selected.id, info(focus),
        workers.map(m=>[m.id,m.name,m.sector,voice.has(m.id)]),
        heads.map(m => [info(m), isOpen(m) && children(m).slice(0,4).map(info)])]);
    }

    function render(center, selectionChanged = false) {
      if (dead || !coordinator) return;
      if (!root.clientWidth) {
        width = 0;
        lastView = null;
        // Hide and show in one event can leave the observed size unchanged.
        // Check the final selection once, then rely on ResizeObserver.
        if (!pendingReveal) {
          pendingReveal = true;
          queueMicrotask(() => {
            pendingReveal = false;
            if (!dead && !width && root.clientWidth) render(true);
          });
        }
        return;
      }
      const active = document.activeElement;
      const key = root.contains(active) && active.dataset.stKey;
      const resized = width !== root.clientWidth;
      width = root.clientWidth;
      const heads = children(focus);
      const parent = members.get(focus.parent_id);
      const fan = !parent && heads.length <= 4 && heads.every(m => m.sector !== "studio");
      mode = fan && width >= 740 ? "fan" : width >= 490 ? "pairs" : "stack";
      if (resized && key) {
        const focused = members.get(active.dataset.member);
        if (focused && heads.some(m => m.id === focused.parent_id)) overrides.set(focused.parent_id, true);
      }
      const nextView = viewKey(parent, heads);
      if (lastView === nextView) return;
      lastView = nextView;
      keys.clear();
      root.dataset.layout = mode;
      const expandable = heads.filter(m => children(m).length);
      const parentVisible = toolbar(parent, expandable);
      const stage = node("div", "stage"), grid = node("div", "branches");
      stage.style.zoom = zoom / 100;
      stage.style.width = Math.floor(width * 100 / Math.min(zoom, 100)) + "px";
      stage.append(memberNode(focus, "hub"));
      for (const m of heads) {
        const branch = node("div", "branch"), kids = children(m);
        branch.dataset.sector = m.sector;
        branch.append(memberNode(m, "head"));
        if (kids.length && isOpen(m)) {
          const leaves = node("div", "leaves");
          for (const child of kids.slice(0, 4)) leaves.append(memberNode(child, "leaf"));
          if (kids.length > 4) {
            const more = action("more/" + m.id, "more", "View all " + kids.length + " reports to " + m.name, select(m));
            const hidden=kids.slice(4).reduce((max,child)=>Math.max(max,heat(child)),0);
            more.dataset.heat=hidden;
            if (hidden===3) more.classList.add("st-live");
            more.append("All " + kids.length + " reports", icon("right"));
            leaves.append(more);
          }
          branch.append(leaves);
        }
        grid.append(branch);
      }
      if (heads.length) {
        grid.style.setProperty("--st-cols", Math.min(heads.length, 4));
        stage.append(grid);
      }
      lens.replaceChildren(stage);
      connect(stage, mode, parentVisible);
      const legend = node("div", "legend");
      for (const [glyph, meaning] of [["time", "Last work"], ["team-time", "Last team work"],
        ["work", "Working"], ["alert", "Attention"], ["queue", "Pending"]]) {
        if (!stage.querySelector(".st-" + glyph)) continue;
        const note = node("span", "hint");
        note.dataset.key = glyph;
        note.append(glyph === "work" ? node("span", "dot") :
          icon(glyph === "time" ? "clock" : glyph === "team-time" ? "team" : glyph), meaning);
        legend.append(note);
      }
      if (!legend.childNodes.length && !stage.querySelector(".st-team-work"))
        legend.append(node("span", "hint", "No work recorded in this view."));
      foot.replaceChildren(...(legend.childNodes.length ? [legend] : []));
      const chosen = keys.get("member/" + selected.id);
      if (key) {
        const restore = selectionChanged ? chosen : keys.get(key);
        (restore?.isConnected && !restore.disabled ? restore : chosen)?.focus({preventScroll:true});
      }
      if (center) {
        lens.scrollTop = 0;
        lens.scrollLeft = (lens.scrollWidth - lens.clientWidth) / 2;
      }
      const target = lens.contains(document.activeElement) ? document.activeElement : center && chosen;
      if (target) {
        const v = lens.getBoundingClientRect(), t = target.getBoundingClientRect();
        if (t.top < v.top || t.bottom > v.bottom) lens.scrollTop += t.top - v.top - (v.height-t.height)/2;
        if (t.left < v.left || t.right > v.right) lens.scrollLeft += t.left - v.left - (v.width-t.width)/2;
      }
    }

    function keyboard(event) {
      if (!coordinator || event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key;
      if (key === "+" || key === "=") zoomBy(1);
      else if (key === "-") zoomBy(-1);
      else if (key === "0") changeZoom(100);
      else if (key === "Escape" && selected.parent_id) onSelectId(selected.parent_id);
      else if (event.target.dataset.member && ["ArrowRight","ArrowLeft","ArrowDown","ArrowUp","Home","End"].includes(key)) {
        const list = [...lens.querySelectorAll(".st-pick")];
        let next = key === "Home" ? list[0] : key === "End" ? list.at(-1) : null;
        if (!next) {
          const start = event.target.getBoundingClientRect(), horizontal = /Left|Right/.test(key);
          let best = Infinity;
          for (const el of list) {
            const r = el.getBoundingClientRect();
            const dx = (r.left+r.right-start.left-start.right)/2, dy = (r.top+r.bottom-start.top-start.bottom)/2;
            const forward = (horizontal ? dx : dy) * (/Left|Up/.test(key) ? -1 : 1);
            const offset = Math.abs(horizontal ? dy : dx);
            const distance = forward + offset * 1.6;
            if (forward > Math.max(3, offset / 2) && distance < best) { next = el; best = distance; }
          }
        }
        next?.focus();
      } else return;
      event.preventDefault();
    }
    root.addEventListener("keydown", keyboard);
    const observer = new ResizeObserver(() => { if (width !== root.clientWidth) render(true); });
    observer.observe(root);
    return {
      update(list, selectedId, stamp, state={}) {
        if (dead) return;
        members.clear(); reports.clear(); teams.clear();
        workers.length=0;
        voice.clear();
        const replies=new Set((state.active_turns || []).filter(t=>t.lane==="voice" && t.status==="working").map(t=>t.member_id));
        for (const row of list) {
          const m=row.working && state.enabled===false && !replies.has(row.id) ? {...row,working:false} : row;
          if (m.working) {
            workers.push(m);
            if (replies.has(m.id)) voice.add(m.id);
          }
          members.set(m.id, m);
          if (!reports.has(m.parent_id)) reports.set(m.parent_id, []);
          reports.get(m.parent_id).push(m);
        }
        for (const id of overrides.keys()) if (!members.has(id)) overrides.delete(id);
        coordinator = members.get(list.find(m => m.rank === "coordinator")?.id);
        if (!coordinator) {
          lastView = selected = focus = null;
          keys.clear(); liveBar.replaceChildren(); tools.replaceChildren(); foot.replaceChildren();
          lens.replaceChildren(node("div", "empty", "No active coordinator."));
          return;
        }
        const before = selected?.id, branch = focus?.id;
        selected = members.get(selectedId) || coordinator;
        focus = children(selected).length ? selected : members.get(selected.parent_id) || coordinator;
        now = stamp > 1e11 ? stamp / 1000 : stamp;
        summarize();
        render(before !== selected.id || branch !== focus.id, before !== selected.id);
      },
      destroy() {
        dead = true;
        observer.disconnect();
        root.removeEventListener("keydown", keyboard);
        keys.clear(); members.clear(); reports.clear(); overrides.clear(); teams.clear();
        workers.length=0; voice.clear(); liveBar.replaceChildren();
        lastView = selected = focus = coordinator = null;
        tools.replaceChildren(); lens.replaceChildren(); foot.replaceChildren();
        root.remove();
      },
    };
  }
  window.StudioTree = {mount};
})();
