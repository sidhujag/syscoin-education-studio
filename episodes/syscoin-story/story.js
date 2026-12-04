(() => {
  "use strict";
  const docs = "https://docs.syscoin.org/docs/",
    pin =
      "https://github.com/syscoin/sys-docs/blob/534a636764829659892690ddad6eb98e10ef9d0d/docs/architecture/";
  const sources = {
    status: ["Deployments and release status", docs + "intro/status"],
    core: ["Core and NEVM architecture", docs + "architecture/core"],
    edge: ["Edgechains and Gateway", pin + "zksys.mdx"],
    data: ["Blob publication, serving and exact wire counts", pin + "data-availability.mdx"],
    compare: ["One MiB through the two pinned encoders", pin + "comparison.mdx"],
    trace: [
      "Reproduce the testnet settlement trace",
      docs + "reference/zksys#trace-a-public-testnet-transaction",
    ],
    receipt: [
      "The original Genesis transaction",
      "https://explorer-zk.tanenbaum.io/tx/0xa018d61db50752eeda10c6d52b51fd1741cc8eb41db46d9b972677539d5fef0b",
    ],
    gw: [
      "Gateway execution event",
      "https://explorer-gw.tanenbaum.io/api/v2/transactions/0x321f5184dea2ff8026bc84b01df304c8936b139e64b25774ffd326853b2391d9/logs",
    ],
    nevm: [
      "Tanenbaum NEVM execution event",
      "https://explorer.tanenbaum.io/api/v2/transactions/0x6498e1f4bd29000890343b377d9790b2a63db10e03d3d25fcd5ea1f9ed4f29e6/logs",
    ],
    aux: [
      "Core implementation of auxiliary proof of work",
      "https://github.com/syscoin/syscoin/blob/v5.1.2/src/auxpow.cpp",
    ],
    pq: ["Post-quantum finality design", pin + "post-quantum.mdx"],
  };
  const chapters = [
    {
      name: "The choice",
      label: "An architecture you can inspect",
      title: ["Why build on ", "Syscoin?"],
      body: "An Ethereum-compatible app on Syscoin can give users evidence they can check themselves. Follow one transaction to its published bytes, the history that finalized them, and its settlement record.",
      notes:
        "The physical instrument in this story represents four responsibilities: application execution, data publication, Core history and settlement. It is a schematic. Core and NEVM operate on mainnet. The public zkSYS transaction traced here is on testnet.",
      refs: ["core", "status", "edge"],
    },
    {
      name: "Execution",
      label: "Genesis Edgechain · Testnet record",
      title: ["A receipt is only ", "the beginning."],
      body: "On November 18, 2026, a Genesis transaction succeeded and logged token transfers. Its block, 10,968, belongs to Edge batch 10,436. The next question is where someone else can get the batch data.",
      notes:
        "Genesis is an Ethereum-compatible Edgechain. The publicly indexed transaction logs show ZKSYS and WTSYS transfers. The geometry follows the record, then opens the enclosing batch. The numbers refer to different records on the same test network.",
      refs: ["receipt", "trace", "edge"],
    },
    {
      name: "Publication",
      label: "Syscoin Core · 5 MiB publication example",
      title: ["Let anyone check ", "the bytes."],
      body: "Full blobs go to Syscoin Core. Gateway receives their ordered BLAKE2s digests. A reader with the blobs can hash them and check the same identifiers independently.",
      side: "right",
      notes:
        "The illustrated 5 MiB encoder example is separate from the Genesis transaction. Core receives three blobs containing 5,242,911 total bytes with the length prefix. The Edge commit carries 96 bytes of digests, and the complete Gateway relay is 288 bytes. In the earlier full-data design that relay was 5,243,040 bytes.",
      refs: ["data", "edge"],
    },
    {
      name: "The comparison",
      label: "Same 1 MiB of application data",
      title: ["One blob ", "or nine?"],
      body: "zkSYS fits this payload into one blob. The pinned upstream ZKsync OS encoder needs nine Ethereum EIP-4844 blobs. Syscoin’s advantage here is fewer identifiers. The reader pays for it by hashing the whole blob.",
      notes:
        "The Syscoin v0.24.4 and upstream ZKsync OS v0.4.0 encoders each add 31 bytes to one MiB of input. The comparison yields 32 versus 288 identifier bytes. Ethereum’s KZG commitment supports authenticating pieces independently. Other Ethereum encodings can differ. End-to-end fees, storage and proof security are separate comparisons.",
      refs: ["compare", "data"],
    },
    {
      name: "Ordering",
      label: "Core mainnet · Bitcoin merge-mining",
      title: ["Reuse the ", "mining work."],
      body: "A pool commits to a Syscoin candidate in its Bitcoin-compatible mining job. Core checks that commitment and the parent header’s work. Proving the header also reached Bitcoin calls for a separate Bitcoin-chain lookup.",
      notes:
        "Two Merkle paths connect the Syscoin candidate to the parent header through the parent coinbase. Core tests the parent header hash against the Syscoin target. Each chain independently validates its candidate and determines its active history.",
      refs: ["core", "aux"],
    },
    {
      name: "Finality",
      label: "Core mainnet · Sentry ChainLocks",
      title: ["Which history ", "became final?"],
      body: "A Sentry quorum signs a Core block. Core nodes verify its BLS ChainLock and enforce that history. A publisher can identify the block containing its data and check the required confirmations or ChainLock.",
      side: "right",
      notes:
        "The branching illustration depicts possible histories. A ChainLock covers the signed block and its ancestry. The tip can advance above the last lock, and no lock over a more recent tip should be assumed. Gateway checks its configured publication policy separately from availability lookup.",
      refs: ["core", "data", "status"],
    },
    {
      name: "Settlement",
      label: "Gateway and NEVM · Tanenbaum testnet",
      title: ["Follow the ", "actual verifier."],
      body: "Gateway block 31,362 records execution of Edge batch 10,436. Its enclosing batch, 9,448, settled on Tanenbaum NEVM with a V8 testnet mock proof. A production validity claim requires its real verifier and proof.",
      notes:
        "Match the Edge event to Genesis, then locate Gateway block 31,362 in the range 31,360–31,362 for batch 9,448. Tanenbaum recorded its commit, verification and execution. NEVM runs Ethereum-compatible contracts in Core block order. The production proof system has its own assumptions.",
      refs: ["gw", "nevm", "trace", "core"],
    },
    {
      name: "The cost",
      label: "Long-term replay · Operational tradeoff",
      title: ["A digest can’t ", "keep a copy."],
      body: "After Core’s serving window closes, a reader needs a source that retained the blob. To replay the original block, the reader also needs its prior state and execution context. Plan who will archive them.",
      side: "right",
      notes:
        "Whole-blob integrity, availability, finalized publication and execution validity answer different questions. The sequencer and proving path must stay live. A compact Gateway relay moves less data through settlement while Core still receives the payload.",
      refs: ["data", "edge", "compare"],
    },
    {
      name: "Quantum roadmap",
      label: "Regtest design · Public activation unset",
      title: ["Change who can ", "sign a lock."],
      body: "The proposed upgrade uses SLH-DSA to authenticate Sentries and assigns a WOTS+ one-time key to each scheduled vote. Mainnet ChainLocks still use BLS. Wallet signatures and settlement proofs follow their own migration paths.",
      notes:
        "The regtest design requires durable signing state to preserve the one-message-per-leaf rule. It addresses finality signatures. Deployments, account authorization and proof assumptions are distinct.",
      refs: ["pq", "status"],
    },
    {
      name: "Your decision",
      label: "The case for Syscoin",
      title: ["Choose the checks ", "your app needs."],
      body: "Choose Syscoin when you want Ethereum-compatible execution, full data published on Core, and a finality record your users can verify. Check the deployment and verifier first. Budget for the copies you need to retain.",
      notes:
        "The observed Genesis transaction is a publicly checkable testnet example. Begin with its receipt, match the public batch events, and check the network’s verifier mode before drawing a production conclusion.",
      refs: ["receipt", "trace", "status", "compare"],
      links: ["receipt", "trace"],
    },
  ];
  const byId = (id) => document.getElementById(id),
    el = (tag, text, cls) => {
      const n = document.createElement(tag);
      if (text !== undefined) n.textContent = text;
      if (cls) n.className = cls;
      return n;
    };
  const addLink = (host, key) => {
    const [label, url] = sources[key],
      a = el("a", label + " ↗");
    a.href = url;
    a.rel = "noopener noreferrer";
    a.target = "_blank";
    host.append(a);
  };
  const stage = byId("stage"),
    track = byId("journey"),
    canvas = byId("world"),
    drawer = byId("drawer"),
    reduce = matchMedia("(prefers-reduced-motion: reduce)"),
    render = new URLSearchParams(location.search).has("render");
  const views = chapters.map((ch, i) => {
    const section = el("section", undefined, "passage" + (i === 0 ? " hero" : i === 9 ? " last" : ""));
    section.dataset.side = ch.side || "left";
    section.append(el("p", ch.label, "eyebrow"));
    const h = el(i ? "h2" : "h1");
    h.append(document.createTextNode(ch.title[0]), el("em", ch.title[1]));
    section.append(h, el("p", ch.body, "bodycopy"));
    if (ch.links) {
      const links = el("div", undefined, "evidence");
      ch.links.forEach((key) => addLink(links, key));
      section.append(links);
    }
    byId("passages").append(section);
    return section;
  });
  let coordinate = 0,
    active = -1,
    frame = 0,
    lastTrigger = null;
  const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x)),
    smooth = (x) => x * x * (3 - 2 * x);
  const max = 9.999999,
    duration = 120;
  document.body.classList.toggle("render", render);
  function renderAt(value) {
    coordinate = clamp(value, 0, max);
    const idx = Math.floor(coordinate),
      part = coordinate - idx,
      mobile = matchMedia("(max-width:1000px) and (max-aspect-ratio:11/10)").matches,
      motion = reduce.matches && !render;
    const exit = idx === 9 || motion ? 0 : smooth(clamp((part - 0.75) / 0.25, 0, 1));
    for (let j = 0; j < views.length; j++) {
      const v = views[j];
      const alpha = j === idx ? 1 - exit : j === idx + 1 ? exit : 0;
      v.style.visibility = alpha > 0.001 ? "visible" : "hidden";
      v.style.opacity = alpha;
      const offset = (j === idx ? -exit : 1 - exit) * 16;
      v.style.transform = mobile
        ? "translateY(" + offset + "px)"
        : "translateY(calc(-50% + " + offset + "px))";
      v.classList.toggle("active", j === idx);
      v.inert = j !== idx;
      v.setAttribute("aria-hidden", String(j !== idx));
    }
    window.syscoinWorld(canvas, motion ? Math.min(idx + 0.53, max) : coordinate, mobile);
    byId("strip").firstElementChild.style.width = (coordinate / max) * 100 + "%";
    if (idx !== active) {
      active = idx;
      byId("number").textContent = String(idx + 1).padStart(2, "0") + " / 10";
      byId("place").textContent = chapters[idx].name;
      byId("back").disabled = idx === 0;
      byId("advance-word").textContent =
        idx === 0 ? "Scroll to open" : idx === 9 ? "Back to start" : "Continue";
      byId("forward").setAttribute("aria-label", idx === 9 ? "Return to opening" : "Next chapter");
      byId("notice").textContent = "Chapter " + (idx + 1) + ". " + chapters[idx].title.join("");
    }
  }
  function distance() {
    return Math.max(1, track.offsetHeight - stage.offsetHeight);
  }
  function read() {
    frame = 0;
    if (!render) renderAt(((scrollY < 6 ? 0 : scrollY) / distance()) * max);
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(read);
  }
  function jump(i) {
    i = clamp(i, 0, 9);
    const dest = i === 0 ? 0 : i + 0.035;
    if (render) {
      renderAt(dest);
      return;
    }
    const top = Math.ceil((distance() * dest) / max);
    window.scrollTo({ top, behavior: reduce.matches ? "instant" : "smooth" });
    if (reduce.matches)
      requestAnimationFrame(() => {
        window.scrollTo({ top, behavior: "instant" });
        read();
      });
  }
  const previous = () => jump(Math.max(0, active - 1)),
    next = () => jump(active === 9 ? 0 : active + 1);
  byId("back").onclick = previous;
  byId("forward").onclick = next;
  function show(kind, trigger) {
    lastTrigger = trigger;
    const container = byId("drawer-content");
    container.replaceChildren();
    byId("drawer-label").textContent = kind === "chapters" ? "Navigation" : "Evidence and qualifications";
    const heading = el("h2", kind === "chapters" ? "Explore the story" : chapters[active].title.join(""));
    heading.id = "drawer-title";
    container.append(heading);
    if (kind === "chapters") {
      chapters.forEach((ch, i) => {
        const b = el("button", undefined, "toc-item");
        b.append(el("span", String(i + 1).padStart(2, "0")), document.createTextNode(ch.name));
        if (i === active) b.setAttribute("aria-current", "step");
        b.onclick = () => {
          drawer.close();
          jump(i);
        };
        container.append(b);
      });
    } else {
      const ch = chapters[active];
      container.append(el("p", ch.notes));
      const list = el("ul");
      ch.refs.forEach((key) => {
        const li = el("li");
        addLink(li, key);
        list.append(li);
      });
      container.append(list);
    }
    drawer.showModal();
    byId("close").focus();
  }
  byId("sources").onclick = (e) => show("sources", e.currentTarget);
  byId("contents").onclick = (e) => show("chapters", e.currentTarget);
  byId("close").onclick = () => drawer.close();
  drawer.onclose = () => lastTrigger?.focus({ preventScroll: true });
  drawer.addEventListener("click", (e) => {
    if (e.target !== drawer) return;
    const b = drawer.getBoundingClientRect();
    if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom)
      drawer.close();
  });
  const full = () =>
    document.fullscreenElement
      ? document.exitFullscreen().catch(() => {})
      : document.documentElement.requestFullscreen?.().catch(() => {});
  byId("expand").onclick = full;
  if (!document.fullscreenEnabled) byId("expand").hidden = true;
  document.addEventListener("keydown", (e) => {
    if (drawer.open || e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
    if (["ArrowRight", "PageDown"].includes(e.key) || (e.key === " " && !e.target.closest("button,a"))) {
      e.preventDefault();
      next();
    }
    if (["ArrowLeft", "PageUp"].includes(e.key)) {
      e.preventDefault();
      previous();
    }
    if (e.key === "Home") {
      e.preventDefault();
      jump(0);
    }
    if (e.key === "End") {
      e.preventDefault();
      jump(9);
    }
    if (e.key.toLowerCase() === "f") full();
  });
  window.storyProgress = () => coordinate / max;
  window.readerDuration = duration;
  window.readerSeek = (seconds) => renderAt((clamp(Number(seconds) || 0, 0, duration) / duration) * 10);
  window.addEventListener("scroll", schedule, { passive: true });
  new ResizeObserver(() => (render ? renderAt(coordinate) : schedule())).observe(stage);
  reduce.addEventListener?.("change", () => renderAt(coordinate));
  renderAt(0);
  if (!render) schedule();
})();
