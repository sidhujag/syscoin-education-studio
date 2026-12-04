(() => {
  "use strict";
  const docs = "https://docs.syscoin.org/docs/";
  const pin = "https://github.com/syscoin/sys-docs/blob/534a636764829659892690ddad6eb98e10ef9d0d/docs/";
  const receipt =
    "https://explorer-zk.tanenbaum.io/tx/0xa018d61db50752eeda10c6d52b51fd1741cc8eb41db46d9b972677539d5fef0b";
  const trace = docs + "reference/zksys#trace-a-public-testnet-transaction";
  const references = {
    receipt: ["Genesis transaction and transfer logs", receipt],
    trace: ["Reproduce the three-chain trace", trace],
    edge: ["zkSYS and Edgechains, pinned architecture", pin + "architecture/zksys.mdx"],
    data: ["PoDA and byte counts, pinned architecture", pin + "architecture/data-availability.mdx"],
    core: ["Core, AuxPoW and NEVM", docs + "architecture/core"],
    status: ["Public network and release status", docs + "intro/status"],
    pq: ["Post-quantum ChainLocks, pinned design", pin + "architecture/post-quantum.mdx"],
    gw: [
      "Gateway execution event",
      "https://explorer-gw.tanenbaum.io/api/v2/transactions/0x321f5184dea2ff8026bc84b01df304c8936b139e64b25774ffd326853b2391d9/logs",
    ],
    nevm: [
      "Tanenbaum NEVM execution event",
      "https://explorer.tanenbaum.io/api/v2/transactions/0x6498e1f4bd29000890343b377d9790b2a63db10e03d3d25fcd5ea1f9ed4f29e6/logs",
    ],
    aux: [
      "AuxPoW validation in Syscoin Core",
      "https://github.com/syscoin/syscoin/blob/v5.1.2/src/auxpow.cpp",
    ],
  };
  const scenes = [
    {
      chapter: "Opening",
      kicker: "Inside the Syscoin stack",
      title: ["What happens after ", "Send?", ""],
      body: "Follow one public transaction from the app that ran it to the record that settled its batch.",
      theme: "ink",
      duration: 8,
      alt: "An engraved paper receipt emerges from a field of electronic traces. The line marked Genesis leads into the receipt.",
      note: "The worked example comes from Genesis on November 18, 2026. Genesis, Gateway and Tanenbaum NEVM are test networks. Later scenes distinguish mainnet infrastructure and a regtest proposal.",
      refs: ["receipt", "trace", "status"],
    },
    {
      chapter: "Genesis",
      kicker: "Genesis Edgechain · Public testnet",
      title: ["An app ran this ", "transaction.", ""],
      body: "Genesis is a zkSYS Edgechain, where apps execute. Its receipt shows a successful call and token transfers in block 10,968.",
      theme: "paper",
      duration: 10,
      alt: "The signed transaction receipt opens. Its abbreviated hash, success status and Genesis block 10,968 are visible.",
      note: "The explorer lists ZKSYS and WTSYS transfers. The displayed transaction hash is abbreviated in the illustration. Open the full receipt to inspect the call and logs.",
      refs: ["receipt", "trace"],
    },
    {
      chapter: "Batch",
      kicker: "Genesis · From a block to a batch",
      title: ["The block joins a ", "batch.", ""],
      body: "The sequencer orders transactions into blocks. Genesis groups block 10,968 into Edge batch 10,436. That batch is the unit Gateway follows.",
      theme: "night",
      duration: 9,
      alt: "A single highlighted transaction sits inside Edge block 10,968, which slides into a larger enclosing frame labelled Edge batch 10,436.",
      note: "A block number and a batch number refer to different records. Use the Genesis batch RPC in the public trace to check the relationship and find the Gateway execution block.",
      refs: ["trace", "edge"],
    },
    {
      chapter: "Publication",
      kicker: "Syscoin Core · Data availability",
      title: ["Publish the bytes. Keep their ", "IDs.", ""],
      body: "The batcher sends full blobs to Core, Syscoin’s base chain. Gateway gets their BLAKE2s digests in order. A reader can fetch the bytes and hash them again.",
      theme: "blue",
      duration: 11,
      alt: "Two labelled routes separate full blob data going to Syscoin Core from compact identifiers going to Gateway.",
      note: "Core’s UTXO chain validates recent blob publications and their digests. Gateway admission can look up blob metadata. Canonical publication and the configured confirmations or ChainLock are checked separately before commit.",
      refs: ["data", "edge", "status"],
    },
    {
      chapter: "Encoding",
      kicker: "Wire format · v0.24.4 worked example",
      title: ["How much crosses the ", "Gateway?", ""],
      body: "Take a 5 MiB application payload. Core gets three blobs. The Edge commit carries 96 bytes of identifiers. With its batch context, Gateway’s relay is 288 bytes.",
      theme: "paper",
      duration: 12,
      alt: "A scale compares the number of complete Core blobs and the byte count of the ordered digest list, with the complete Gateway relay size beneath.",
      note: "This is an encoder example independent of the traced transaction. Each blob can hold 2 MiB. The batch encoder adds a 31-byte length prefix. Wire counts exclude the surrounding transaction, proof and other state changes.",
      refs: ["data"],
      controls: "size",
    },
    {
      chapter: "Mining",
      kicker: "Syscoin Core · Mainnet mechanism",
      title: ["Where ", "Bitcoin", " enters."],
      body: "A pool commits to a Syscoin candidate in its Bitcoin-compatible mining job. Core checks the commitment and measures the parent header’s work against the Syscoin target.",
      theme: "ink",
      duration: 11,
      alt: "A pool’s work branches toward the Syscoin candidate and a separate Bitcoin active-chain lookup. Each branch ends at its own check.",
      note: "AuxPoW connects the Syscoin candidate through the parent coinbase and its Merkle paths to the parent header. A Bitcoin node applies its own target and rules. To establish Bitcoin inclusion, independently match that header to Bitcoin’s active chain.",
      refs: ["core", "aux"],
    },
    {
      chapter: "Finality",
      kicker: "Core history · Mainnet ChainLocks",
      title: ["Sentries sign one ", "history.", ""],
      body: "A Sentry quorum signs a Core block. Core nodes verify its BLS ChainLock and enforce the locked history. This gives a batch publisher a specific block whose finality it can check.",
      theme: "warm",
      duration: 10,
      alt: "A branching sequence of Core blocks converges on the certified branch. A ring of Sentry signatures closes around the named block.",
      note: "Mining proposes and orders candidate blocks. ChainLocks apply a separate quorum finality rule. An application must still check that its publication appears in the relevant block and satisfies the configured policy.",
      refs: ["core", "data", "status"],
    },
    {
      chapter: "Gateway",
      kicker: "Gateway · Public testnet",
      title: ["Find the ", "same", " batch."],
      body: "Gateway is the shared settlement chain. Its block 31,362 records execution of Edge batch 10,436. The event commitments match Genesis.",
      theme: "night",
      duration: 10,
      alt: "Matching labels for Edge batch 10,436 bridge the Genesis record and the execution event in Gateway block 31,362.",
      note: "The Gateway execution event carries the Edge state and batch commitments. In the real-proof path a batch proof binds the state transition to the agreed data commitment. The active verifier determines the guarantee for a particular deployment.",
      refs: ["gw", "trace", "edge"],
    },
    {
      chapter: "Settlement",
      kicker: "Tanenbaum NEVM · Public testnet",
      title: ["What did NEVM actually ", "accept?", ""],
      body: "NEVM runs Ethereum-compatible contracts in Core’s block order. On Tanenbaum, NEVM settled the enclosing Gateway batch, 9,448, using the V8 testnet mock proof.",
      theme: "blue",
      duration: 13,
      alt: "The Gateway range ends at the traced block 31,362. The NEVM record for batch 9,448 bears an unmistakable testnet mock label.",
      note: "NEVM is Syscoin’s Ethereum-compatible execution layer and follows Core’s block order. Mainnet NEVM is chain 57. The historical example uses Tanenbaum chain 5700. A production validity claim requires the matching real proof and verifier configuration.",
      refs: ["trace", "nevm", "core", "status"],
    },
    {
      chapter: "Replay",
      kicker: "Independent reader · After the serving window",
      title: ["Could you read it ", "tomorrow?", ""],
      body: "A retained copy lets you recompute the blob digest. Once Core’s serving window closes, a reader needs a source that still has the bytes.",
      theme: "paper",
      duration: 11,
      alt: "A reader asks an archive for bytes and matches the recomputed digest, or reaches an empty route if the archive has no copy.",
      note: "A digest identifies bytes under the hash assumptions. Storage and retrieval require a functioning source. Re-executing an entire block also requires prior state, transactions, protocol version and block context.",
      refs: ["data", "edge"],
      controls: "archive",
    },
    {
      chapter: "Post-quantum",
      kicker: "Post-quantum ChainLocks · Regtest design",
      title: ["Change the keys that ", "finalize.", ""],
      body: "The proposal gives a Sentry an SLH-DSA identity and assigns a WOTS+ one-time key to each scheduled vote. Public activation is unset. Mainnet uses BLS ChainLocks today.",
      theme: "night",
      duration: 11,
      alt: "A long-lived identity anchors a root. One scheduled leaf is selected to sign one distinct block statement. Mainnet and regtest roles are separately identified.",
      note: "A durable signing journal protects one-time WOTS+ leaves. The proposal addresses Core quorum finality. Wallet authorization and the cryptographic assumptions of the settlement proof each require their own analysis.",
      refs: ["pq", "status"],
    },
    {
      chapter: "Read the records",
      kicker: "Public evidence · November 18, 2026",
      title: ["Start with ", "one", " receipt."],
      body: "Read the Genesis transaction. Match its Edge batch on Gateway. Find the Gateway batch and proof mode on NEVM. Each record answers a different question.",
      theme: "ink",
      duration: 10,
      alt: "Three connected record tabs show Genesis block 10,968, Gateway block 31,362 and NEVM settlement of batch 9,448.",
      note: "Start with the transaction and the official trace. The data-availability design and the regtest post-quantum work have separate sources. The trace supplies a public example and identifies its mock proof.",
      refs: ["receipt", "trace", "gw", "nevm", "data", "pq", "status"],
      controls: "read",
    },
  ];
  const sizes = [
    {
      name: "1 KiB",
      blobs: 1,
      ids: 32,
      relay: 224,
      body: "For a 1 KiB payload, Core gets one blob. Its 32-byte digest goes into the Edge commit. Gateway’s relay is 224 bytes with the batch context.",
    },
    { name: "5 MiB", blobs: 3, ids: 96, relay: 288, body: scenes[4].body },
    {
      name: "64 MiB − 31 B",
      blobs: 32,
      ids: 1024,
      relay: 1216,
      body: "At the encoder limit, Core gets 32 blobs. Their ordered digests occupy 1,024 bytes. Gateway’s relay message occupies 1,216 bytes.",
    },
  ];
  const element = (id) => document.getElementById(id),
    node = (tag, txt) => {
      const el = document.createElement(tag);
      el.textContent = txt;
      return el;
    };
  const panel = element("panel"),
    reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const rendering = new URLSearchParams(location.search).has("render");
  const opts = { size: 1, archive: 0 };
  let current = -1,
    start = 0,
    frame = 0,
    tick = 0,
    lastPaint = -1,
    panelTrigger = null;
  const startTimes = [];
  let duration = 0;
  for (const s of scenes) {
    startTimes.push(duration);
    duration += s.duration;
  }
  const bars = scenes.map(() => {
    const b = document.createElement("i");
    element("progress").append(b);
    return b;
  });
  function addLink(parent, label, url, cls) {
    const a = node("a", label);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    if (cls) a.className = cls;
    parent.append(a);
  }
  function showOptions(scene) {
    const wrap = element("choices");
    wrap.replaceChildren();
    element("bodycopy").textContent = scene.body;
    const group = scene.controls;
    if (group === "read") {
      addLink(wrap, "Open Genesis receipt ↗", receipt, "record");
      addLink(wrap, "Trace the batch ↗", trace, "record");
      return;
    }
    if (group !== "size" && group !== "archive") return;
    const labels =
      group === "size" ? sizes.map((s) => s.name) : ["Archive has a copy", "Archive has no copy"];
    labels.forEach((label, index) => {
      const button = node("button", label);
      button.type = "button";
      button.className = "choice";
      button.setAttribute("aria-pressed", String(opts[group] === index));
      button.onclick = () => {
        opts[group] = index;
        syncChoice();
        restartInk();
      };
      wrap.append(button);
    });
    syncChoice();
    function syncChoice() {
      Array.from(wrap.children).forEach((btn, index) =>
        btn.setAttribute("aria-pressed", String(opts[group] === index))
      );
      element("bodycopy").textContent =
        group === "size"
          ? sizes[opts.size].body
          : opts.archive === 0
          ? scene.body
          : "This archive has no copy. The digest still identifies the missing bytes. To check them, the reader must find another source that retained the blob.";
    }
  }
  function draw(time) {
    window.drawStackAtlas(
      element("atlas"),
      current,
      time,
      { size: sizes[opts.size], archive: opts.archive === 0 },
      reduced.matches && !rendering
    );
  }
  function restartInk() {
    start = performance.now();
    lastPaint = -1;
    tick = 0;
    draw(reduced.matches ? 3 : 0);
    if (!rendering) animate();
  }
  function animate() {
    cancelAnimationFrame(frame);
    if (rendering || reduced.matches || document.hidden || panel.open) return;
    const step = (now) => {
      const t = (now - start) / 1000;
      if (now - lastPaint >= 29) {
        draw(t);
        tick = t;
        lastPaint = now;
      }
      if (t < 8.5) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  }
  function titleParts(title) {
    const h = element("title");
    h.replaceChildren();
    title.forEach((piece, index) => {
      if (index === 1) {
        const span = node("em", piece);
        h.append(span);
      } else h.append(document.createTextNode(piece));
    });
  }
  function set(index, writeHash = false, animateEntry = true) {
    index = Math.min(Math.max(index, 0), scenes.length - 1);
    if (index === current) return;
    current = index;
    const scene = scenes[index];
    document.body.dataset.theme = scene.theme;
    document.body.dataset.scene = index;
    element("section").textContent = scene.kicker;
    titleParts(scene.title);
    showOptions(scene);
    document.querySelector("figure").setAttribute("aria-label", scene.alt);
    element("counter").textContent = String(index + 1).padStart(2, "0") + " / " + scenes.length;
    element("chapter").textContent = scene.chapter;
    bars.forEach((bar, i) => (bar.className = i < index ? "past" : i === index ? "now" : ""));
    element("prev").disabled = index === 0;
    const next = element("next");
    next.replaceChildren(
      document.createTextNode(index === 0 ? "Start" : index === scenes.length - 1 ? "Restart" : "Next"),
      node("b", index === scenes.length - 1 ? "↺" : "→")
    );
    const c = document.querySelector(".copy");
    c.classList.remove("enter");
    if (animateEntry && !rendering && !reduced.matches) {
      void c.offsetWidth;
      c.classList.add("enter");
    }
    if (writeHash && !rendering) history.replaceState(null, "", "#" + (index + 1));
    element("announcement").textContent = "Scene " + (index + 1) + ". " + element("title").textContent;
    restartInk();
  }
  function change(by) {
    set(by > 0 && current === scenes.length - 1 ? 0 : current + by, true);
  }
  function showDialog(kind, trigger) {
    const host = element("panel-body"),
      s = scenes[current];
    panelTrigger = trigger;
    host.replaceChildren();
    element("dialog-label").textContent = kind === "contents" ? "Choose a scene" : "Sources for this scene";
    if (kind === "contents") {
      scenes.forEach((scene, index) => {
        const b = node("button", "");
        b.className = "jump";
        if (index === current) b.setAttribute("aria-current", "step");
        b.append(
          node("span", String(index + 1).padStart(2, "0")),
          document.createTextNode(scene.title.join(""))
        );
        b.onclick = () => {
          panel.close();
          set(index, true);
        };
        host.append(b);
      });
    } else {
      host.append(node("h2", element("title").textContent), node("p", s.note));
      const list = node("ul", "");
      for (const key of s.refs) {
        const li = node("li", "");
        addLink(li, ...references[key]);
        list.append(li);
      }
      host.append(list);
    }
    cancelAnimationFrame(frame);
    panel.showModal();
    element("close").focus();
  }
  function fullscreen() {
    if (!document.fullscreenElement) {
      if (document.documentElement.requestFullscreen)
        document.documentElement.requestFullscreen().catch(() => {});
    } else document.exitFullscreen().catch(() => {});
  }
  element("screen").onclick = fullscreen;
  if (!document.fullscreenEnabled) element("screen").hidden = true;
  document.addEventListener("fullscreenchange", () =>
    element("screen").setAttribute(
      "aria-label",
      document.fullscreenElement ? "Exit full screen" : "Enter full screen"
    )
  );
  element("prev").onclick = () => change(-1);
  element("next").onclick = () => change(1);
  element("contents").onclick = (e) => showDialog("contents", e.currentTarget);
  element("sources").onclick = (e) => showDialog("notes", e.currentTarget);
  element("close").onclick = () => panel.close();
  panel.addEventListener("close", () => {
    panelTrigger?.focus();
    start = performance.now() - tick * 1000;
    animate();
  });
  panel.addEventListener("click", (e) => {
    if (e.target === panel) {
      const b = panel.getBoundingClientRect();
      if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom)
        panel.close();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (panel.open || e.metaKey || e.altKey || e.ctrlKey || e.shiftKey) return;
    if (
      e.key === "ArrowRight" ||
      e.key === "PageDown" ||
      (e.key === " " && !e.target.closest("button,a"))
    ) {
      e.preventDefault();
      change(1);
    }
    if (e.key === "ArrowLeft" || e.key === "PageUp") {
      e.preventDefault();
      change(-1);
    }
    if (e.key === "Home") set(0, true);
    if (e.key === "End") set(scenes.length - 1, true);
    if (e.key.toLowerCase() === "f") fullscreen();
  });
  let touch = null;
  const page = element("page");
  page.addEventListener(
    "touchstart",
    (e) => {
      if (e.touches.length === 1 && !e.target.closest("button,a"))
        touch = [e.touches[0].clientX, e.touches[0].clientY];
    },
    { passive: true }
  );
  page.addEventListener(
    "touchend",
    (e) => {
      if (touch) {
        const dx = e.changedTouches[0].clientX - touch[0],
          dy = e.changedTouches[0].clientY - touch[1];
        if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.5) change(dx < 0 ? 1 : -1);
      }
      touch = null;
    },
    { passive: true }
  );
  new ResizeObserver(() => {
    if (current >= 0) draw(tick);
  }).observe(element("atlas"));
  reduced.addEventListener?.("change", restartInk);
  window.readerDuration = duration;
  window.readerSeek = (seconds) => {
    const t = Math.max(0, Math.min(duration, Number(seconds) || 0));
    let i = startTimes.findIndex((v, j) => j + 1 === startTimes.length || t < startTimes[j + 1]);
    set(i, false, false);
    cancelAnimationFrame(frame);
    tick = t - startTimes[i];
    draw(tick);
  };
  document.body.classList.toggle("rendering", rendering);
  set(rendering ? 0 : (Number(location.hash.slice(1)) || 1) - 1, false, false);
})();
