/* The shared tab receives only deliberate selections. No owner session UI,
   transcript, persistent storage or connection to the conferencing service. */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const audio = new Audio();
  const caption = $("caption");
  const bus = "studio-speaker-view";
  let channel, locks, handshake, current, clip, sound = false;
  audio.preload = "none";

  function button(id, text) {
    $(id).querySelector("span").textContent = text;
    $(id).setAttribute("aria-label", text);
  }

  // Fit complete words and preferably whole sentences to the actual caption
  // box. A long unbroken token can still be read one page at a time.
  function paginate() {
    const item = current;
    if (!item?.data || !caption.clientWidth) return;
    const chars = Array.from(item.data.answer);
    const pages = [];
    caption.setAttribute("aria-busy", "true");
    for (let start = 0; start < chars.length;) {
      let low = start + 1, high = chars.length;
      while (low < high) {
        const mid = Math.ceil((low + high) / 2);
        caption.textContent = chars.slice(start, mid).join("");
        if (caption.scrollHeight > caption.clientHeight) high = mid - 1;
        else low = mid;
      }
      let end = low;
      if (end < chars.length) {
        let word = false;
        for (let i = low; i > start + (low - start) * .55; i--) {
          if (/\s/u.test(chars[i - 1])) {
            if (!word) end = i;
            word = true;
            if (/[.!?…]/u.test(chars[i - 2])) { end = i; break; }
          }
        }
      }
      pages.push({start, text:chars.slice(start, end).join("")});
      start = end;
    }
    item.pages = pages;
    item.length = chars.length;
    item.page = -1;
    $("captions").classList.toggle("paged", pages.length > 1);
    showPage(item.manual ?? position());
    caption.removeAttribute("aria-busy");
  }

  function position() {
    return current?.length && clip?.item && audio.duration > 0 ?
      current.length * audio.currentTime / audio.duration : 0;
  }
  function showPage(offset) {
    const item = current;
    if (!item?.pages) return;
    const pages = item.pages;
    let page = 0;
    while (page + 1 < pages.length && pages[page + 1].start <= offset) page++;
    $("follow").hidden = item.manual == null || !clip?.url || !clip.item;
    if (item.page === page) return;
    item.page = page;
    caption.textContent = pages[page].text;
    $("pages").hidden = pages.length < 2;
    $("position").textContent = (page + 1) + " / " + pages.length;
    $("previous").disabled = !page;
    $("next").disabled = page === pages.length - 1;
  }
  function turn(amount) {
    const target = current?.pages?.[current.page + amount];
    if (target) showPage(current.manual = target.start);
  }
  $("previous").onclick = () => turn(-1);
  $("next").onclick = () => turn(1);
  $("follow").onclick = () => {
    if (!current) return;
    current.manual = null;
    showPage(position());
  };
  $("toggle").onclick = () => {
    const visible = $("captions").hidden;
    $("captions").hidden = !visible;
    $("toggle").setAttribute("aria-pressed", String(visible));
    if (visible) paginate();
  };
  new ResizeObserver(paginate).observe(caption);

  // Keep one playback element, unlocked in a user gesture with a short
  // silent PCM file. No private audio is requested until a line is selected.
  function silence() {
    const wav = new ArrayBuffer(44 + 320);
    const view = new DataView(wav);
    view.setUint32(0, 0x52494646); // RIFF
    view.setUint32(4, wav.byteLength - 8, true);
    view.setUint32(8, 0x57415645); // WAVE
    view.setUint32(12, 0x666d7420); // fmt
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, 8000, true);
    view.setUint32(28, 16000, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    view.setUint32(36, 0x64617461); // data
    view.setUint32(40, wav.byteLength - 44, true);
    return new Blob([wav], {type:"audio/wav"});
  }
  function controls(mode) {
    document.body.classList.toggle("playing", mode === "playing");
    $("playback").hidden = !mode;
    $("status").textContent = {loading:"Preparing voice…", playing:"Speaking", paused:"Paused",
      ended:"Finished", failed:"Voice unavailable"}[mode] || "";
    const action = {playing:"Pause", paused:"Resume", ended:"Replay", failed:"Retry audio"}[mode];
    $("play").hidden = !action;
    if (action) {
      button("play", action);
      $("play").querySelector("path").setAttribute("d", mode === "playing" ? "M8 5v14m8-14v14" : "M7 4v16l12-8Z");
    }
  }
  function arm(value) {
    sound = value;
    $("sound").disabled = !channel;
    $("sound").setAttribute("aria-pressed", String(value));
    button("sound", value ? "Sound on" : "Enable sound");
  }
  function stop() {
    const old = clip;
    clip = null;
    old?.controller.abort();
    audio.onended = audio.ontimeupdate = audio.onerror = audio.onpause = audio.onplaying = null;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    if (old?.url) URL.revokeObjectURL(old.url);
    $("time").textContent = "";
    $("progress").value = 0;
    $("follow").hidden = true;
    controls("");
  }
  function minutes(seconds) {
    return Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");
  }
  function progress() {
    if (!(audio.duration > 0 && Number.isFinite(audio.duration))) return;
    $("progress").value = audio.currentTime / audio.duration;
    $("time").textContent = minutes(audio.currentTime) + " / " + minutes(audio.duration);
    if (current?.manual == null) showPage(position());
  }
  function failed(task) {
    if (task !== clip) return;
    stop();
    controls("failed");
    if ($("captions").hidden) $("toggle").click();
  }
  async function play(task) {
    try {
      await audio.play();
      if (task === clip && !audio.paused) controls("playing");
    } catch { failed(task); }
  }
  async function speak() {
    if (!current?.data || !sound) return;
    stop();
    const task = clip = {item:current, controller:new AbortController()};
    controls("loading");
    try {
      const wav = await get(task.item, "voice", task.controller);
      if (task !== clip) return;
      audio.src = task.url = URL.createObjectURL(wav);
      audio.ontimeupdate = progress;
      audio.onplaying = () => { if (task === clip && !audio.paused) controls("playing"); };
      audio.onpause = () => { if (task === clip && audio.paused && !audio.ended) controls("paused"); };
      audio.onended = () => { if (task === clip && audio.ended) { progress(); controls("ended"); } };
      audio.onerror = () => failed(task);
      showPage(task.item.manual ?? 0);
      await play(task);
    } catch { failed(task); }
  }
  $("play").onclick = () => {
    if (!clip) return speak();
    if (!audio.paused) return audio.pause();
    if (audio.ended) {
      current.manual = null;
      audio.currentTime = 0;
      progress();
    }
    play(clip);
  };
  $("sound").onclick = async () => {
    $("notice").textContent = "";
    stop();
    if (sound) return arm(false);
    const prime = clip = {controller:new AbortController(), url:URL.createObjectURL(silence())};
    $("sound").disabled = true;
    try {
      audio.src = prime.url;
      await audio.play();
      if (prime !== clip) return;
      stop();
      arm(true);
      speak();
    } catch {
      if (prime !== clip) return;
      stop();
      arm(false);
      $("notice").textContent = "Sound is unavailable. Check tab audio and try again.";
    }
  };

  function reset(message = "", keepSound = false) {
    clearTimeout(current?.timer);
    current?.read?.abort();
    current = null;
    if (!keepSound || !clip || clip.item) stop();
    if (!keepSound) arm(false);
    document.body.classList.remove("present");
    $("scene").hidden = $("clear").hidden = $("toggle").hidden = $("pages").hidden = true;
    $("waiting").hidden = false;
    if (!keepSound) {
      $("captions").hidden = false;
      $("toggle").setAttribute("aria-pressed", "true");
    }
    $("name").classList.remove("long");
    $("captions").classList.remove("paged");
    for (const id of ["face","name","role","caption","position"]) $(id).replaceChildren();
    $("notice").textContent = message;
  }
  function release(message = "", keepSound = false) {
    const previous = current;
    reset(message, keepSound);
    if (previous) channel?.postMessage({cleared:previous.id, selection:previous.selection});
  }
  $("clear").onclick = () => release("", true);

  async function get(item, endpoint, controller) {
    const limit = setTimeout(() => controller.abort(), endpoint === "voice" ? 35000 : 6500);
    try {
      const response = await fetch("/api/private/organization/" + endpoint + "?item=" + item.id, {
        credentials:"same-origin", cache:"no-store", redirect:"error", referrerPolicy:"no-referrer",
        signal:controller.signal,
      });
      if (!response.ok) {
        if (current === item && [401,403].includes(response.status)) disconnect();
        throw Error();
      }
      if (endpoint === "stage") return await response.json();
      const blob = await response.blob();
      if (blob.type.split(";")[0] !== "audio/wav" || !blob.size) throw Error();
      return blob;
    } finally { clearTimeout(limit); }
  }
  function display(item) {
    const {name, member_id, role} = item.data;
    $("face").replaceChildren(StudioPortrait.create(member_id, 360));
    $("name").textContent = name;
    $("name").classList.toggle("long", name.length > 22);
    $("role").textContent = role;
    $("waiting").hidden = true;
    $("notice").textContent = "";
    $("scene").hidden = $("toggle").hidden = false;
    document.body.classList.add("present");
    paginate();
    channel.postMessage({presenting:item.id, selection:item.selection});
    speak();
  }

  // Poll the exact displayed item, including while another tab is active.
  // A missing session, changed record or failed check takes it off screen.
  async function check(item) {
    if (current !== item || item.read) return;
    clearTimeout(item.timer);
    item.read = new AbortController();
    try {
      const data = await get(item, "stage", item.read);
      if (current !== item) return;
      const fields = ["member_id", "name", "role", "answer"];
      if (data?.id !== item.id || fields.some(key => typeof data[key] !== "string" || !data[key].trim())
          || Array.from(data.answer).length > 800) throw Error();
      if (item.data) {
        if (fields.some(key => data[key] !== item.data[key])) throw Error();
      } else {
        item.data = {member_id:data.member_id, name:data.name, role:data.role, answer:data.answer};
        display(item);
      }
      item.timer = setTimeout(() => check(item), 15000);
    } catch {
      if (current === item) release("Answer unavailable. Choose an answer again in Standup.");
    } finally { item.read = null; }
  }
  function disconnect() {
    clearTimeout(handshake);
    if (channel) {
      channel.onmessage = null;
      channel.postMessage({closed:true});
      channel.close();
    }
    locks?.close();
    channel = locks = null;
    reset();
    $("instructions").textContent = "Open a new speaker view from Standup to present an answer.";
  }

  // A fresh owner link identifies this opening, and a separate random ID
  // identifies this particular tab. A duplicated link cannot share its audio.
  function connect() {
    const pair = location.hash.slice(1);
    if (location.hash || location.search) history.replaceState(null, "", location.pathname);
    if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(pair)) return disconnect();
    try {
      const stage = crypto.randomUUID();
      const link = bus + ":" + pair;
      locks = new BroadcastChannel(bus);
      locks.onmessage = ({data}) => { if (data?.clear === true) disconnect(); };
      channel = new BroadcastChannel(link + ":" + stage);
      let paired = false, latest = 0;
      channel.onmessage = ({data}) => {
        if (data?.clear === true) return disconnect();
        if (!paired) {
          if (data?.paired === true) {
            paired = true;
            clearTimeout(handshake);
            arm(false);
          }
          return;
        }
        if (data?.blank === true) return reset("", true);
        const id = data?.item_id, selection = data?.selection;
        if (!Number.isSafeInteger(id) || id < 1 || !Number.isSafeInteger(selection)
            || selection <= latest || Object.keys(data).length !== 2) return;
        latest = selection;
        if (id === current?.id) {
          current.selection = selection;
          if (current.data) channel.postMessage({presenting:id, selection});
          return;
        }
        reset("Loading answer…", true);
        $("clear").hidden = false;
        current = {id, selection};
        check(current);
      };
      handshake = setTimeout(disconnect, 8000);
      const discovery = new BroadcastChannel(link);
      discovery.postMessage({ready:true, stage});
      discovery.close();
    } catch {
      disconnect();
      $("notice").textContent = "Speaker view is unavailable in this browser.";
    }
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && current?.data) check(current);
  });
  window.addEventListener("pagehide", disconnect);
  connect();
})();
