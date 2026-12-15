"use strict";

(() => {
  const mounted = new WeakMap();
  const meetLabels = new Map([
    ["preparing","Aster is preparing to join Meet."],
    ["connecting","Aster is connecting to Meet."],
    ["joining","Aster is joining Meet."],
    ["waiting for admission","Aster is waiting to be admitted to Meet."],
    ["joined","Aster is in Meet."],
    ["ended","Aster left Meet."]
  ]);
  const sectors = ["engineering","marketing","community","developers"];
  const valid = id => Number.isSafeInteger(id) && id > 0;
  const fold = text => text.normalize("NFKD").replace(/\p{M}/gu,"").toLowerCase();
  const day = new Intl.DateTimeFormat("en-US",{weekday:"short",month:"short",day:"numeric",timeZone:"America/Vancouver"});
  const stamp = new Intl.DateTimeFormat(undefined,{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
  const named = person => person?.name || "Former member";

  function el(tag,cls,...children) {
    const node = document.createElement(tag);
    if (cls) node.className = "or-"+cls;
    node.append(...children);
    return node;
  }
  function text(node,value) {
    if (node.textContent !== value) node.textContent = value;
  }
  function button(label,run,cls="link") {
    const node = el("button",cls,label);
    node.type = "button";
    node.onclick = run;
    return node;
  }
  function status() {
    const node = el("p","notice");
    node.setAttribute("role","status");
    return node;
  }
  function portrait(id,size) {
    return el("span","portrait",StudioPortrait.create(id,size));
  }
  function mount(host,{request,act,select,onSpeaker}) {
    mounted.get(host)?.destroy();
    const drafts = new Map(), rows = new Map(), retries = new Map();
    let members = new Map(), room, current="", selectedId="", notice="";
    let hidden=true, destroyed=false, sequence=0, received=0, failed=false, busy=false, receipt=null, running=false;
    let submission=null;
    let recording=null, player=null, stage=null, presenting=null, selection=0, visible=5;
    let cancelling=0, cancellation=0, expected=null, primed=null, local=null;
    const root = el("div","room");
    const available = () => !destroyed && !hidden && root.isConnected && !document.hidden && !root.closest("[hidden]");
    const pending = () => room?.items.find(i=>i.status==="pending") || receipt;
    const stopped = () => !running || room?.enabled===false;
    const legacyHold = () => room?.can_ask===undefined && stopped();
    const enabled = () => !failed && (room?.can_ask===true ||
      (room?.can_ask===undefined && running && room?.enabled));
    const draft = id => drafts.get(id) || "";
    const currentMember = () => members.get(current);

    const schedule = el("span","schedule");
    const open = el("a","stage","Present an answer");
    open.href="/organization/stage/";
    open.setAttribute("aria-label","Present an answer");
    open.target="_blank";
    open.rel="noopener noreferrer";
    const clear = button("Clear speaker view",()=>clearStage(true));
    clear.hidden=true;
    const announced = status();
    const meetStatus=el("p","fine");
    let meetTimer;
    function showMeet(participant,expires=0,setup) {
      clearTimeout(meetTimer);
      // Standalone Studio has no setup panel. A local check or a calendar
      // invitation can help the owner prepare, but neither confirms admission.
      const details=[];
      if (setup?.local_check==="voice and local participant API verified") details.push("Local Meet check passed.");
      if (setup?.recent_invitation_seen===true) details.push("Calendar invite received.");
      const label=meetLabels.get(participant) ||
        (details.length ? details.join(" ")+" Aster’s attendance is unconfirmed." : "");
      const remaining=expires-Date.now();
      if (!label || remaining<=0) return text(meetStatus,"");
      text(meetStatus,label);
      meetTimer=setTimeout(()=>text(meetStatus,""),remaining);
    }
    const heading = el("div","heading",
      el("div","intro",el("h2",null,"Standup"),el("p","timing","Weekdays at 11 AM Pacific",schedule),meetStatus));
    const presentation=el("div","sharing",el("div","links",open,clear),
      el("p","fine","Opens a playback tab for screen sharing."),announced);

    // Search is confined to the active roster already held by the owner page.
    const search = el("input","search");
    search.type="search";
    search.placeholder="Find a member";
    search.setAttribute("aria-label","Find a member by name, role or region");
    search.autocomplete="off";
    search.maxLength=120;
    const speakers = el("div","speakers");
    speakers.setAttribute("role","group");
    speakers.setAttribute("aria-label","Choose a digital member");
    const panel = el("div","choices",search,speakers);
    const change = button("",()=>{
      const show = !panel.classList.contains("or-open");
      togglePicker(show);
      if (show) search.focus();
    },"change");
    const picker = el("aside","picker",el("h3","prompt","Choose a speaker"),change,panel);
    const summary = el("span","selected"), switchLabel = el("span","switch","Change");
    change.append(summary,switchLabel);
    let rosterKey="", selectedKey="";
    function togglePicker(show) {
      panel.classList.toggle("or-open",show);
      change.setAttribute("aria-expanded",String(show));
      switchLabel.textContent=show ? "Close" : "Change";
    }
    function team() {
      const all = [...members.values()];
      const coordinator = all.find(m=>m.rank==="coordinator");
      const list = coordinator ? [coordinator] : [];
      for (const sector of sectors) {
        const lead=all.find(m=>m.sector===sector && m.parent_id===coordinator?.id && m.rank==="manager");
        if (lead) list.push(lead);
      }
      if (currentMember() && !list.includes(currentMember())) list.push(currentMember());
      return list;
    }
    function state(member) {
      if (player?.member===member.id) return player.playing ? "Playing answer" : "Preparing audio";
      if (pending()?.member_id===member.id) return legacyHold() ? "On hold" : "Question queued";
      if (stopped()) return enabled() && !pending() ? "Available to ask" : "Stopped";
      if (failed || !room) return "Checking";
      if (member.working) return "Working";
      return "Ready";
    }
    function speaker(member) {
      const details = el("span","identity",el("strong",null,member.name),el("span","role",member.role));
      const line = el("span","badge",state(member));
      line.classList.toggle("or-live",player?.member===member.id || pending()?.member_id===member.id);
      details.append(line);
      return el("span","person",portrait(member.id,52),details);
    }
    function renderSpeakers() {
      const selected=currentMember();
      const selectedStamp=selected && JSON.stringify([selected.id,selected.name,selected.role,state(selected)]);
      if (selectedStamp!==selectedKey) {
        selectedKey=selectedStamp;
        summary.replaceChildren(selected ? speaker(selected) : "Choose a speaker");
      }
      const term=fold(search.value.trim());
      const list=term ? [...members.values()].filter(m=>fold([m.name,m.role,m.sector,m.region].join(" ")).includes(term)) : team();
      const shown=list.slice(0,10);
      const key=JSON.stringify([current,term,list.length,shown.map(m=>[m.id,m.name,m.role,state(m),draft(m.id)!==""])]);
      if (key===rosterKey) return;
      rosterKey=key;
      const focus=speakers.contains(document.activeElement) && document.activeElement.dataset.member;
      speakers.replaceChildren();
      for (const m of shown) {
        const item=button("",()=>choose(m.id),"member");
        item.dataset.member=m.id;
        item.setAttribute("aria-pressed",String(current===m.id));
        item.append(speaker(m));
        if (draft(m.id) && current!==m.id) item.append(el("span","draft","Draft"));
        speakers.append(item);
        if (focus===m.id) item.focus({preventScroll:true});
      }
      if (!list.length) speakers.append(el("p","fine","No member found. Try another name or role."));
      if (shown.length<list.length) speakers.append(el("p","fine","Showing 10 of "+list.length+". Type more to narrow the list."));
    }
    function choose(id) {
      if (!available() || !members.has(id)) return;
      stopListening();
      setSpeaker(id);
      if (onSpeaker) {
        selectedId=id;
        onSpeaker(id);
      }
      if (teamRoom?.active()) { teamRoom.update(); return; }
      question.focus({preventScroll:true});
      question.scrollIntoView({block:"nearest"});
    }
    function setSpeaker(id) {
      if (current!==id) {
        expected=null;
        disconnect();
      }
      current=id;
      notice="";
      question.value=draft(id);
      search.value="";
      togglePicker(false);
      refreshControls();
      renderSpeakers();
      syncListener();
    }
    search.oninput=renderSpeakers;
    search.onkeydown=event=>{
      if (event.key==="Escape") { search.value=""; renderSpeakers(); togglePicker(false); change.focus(); }
      if (event.key==="Enter" && !event.isComposing && speakers.querySelectorAll("button").length===1) {
        event.preventDefault();
        speakers.querySelector("button").click();
      }
    };

    const recipient = el("span","recipient");
    const profile = button("Profile",()=>{ if (currentMember()) select(current); });
    const question = el("textarea","question");
    question.placeholder="What changed since yesterday?";
    question.rows=3;
    question.required=true;
    question.maxLength=800;
    question.autocomplete="off";
    question.spellcheck=false;
    const ask = el("button","ask","Ask");
    ask.type="button";
    const counter = el("span","counter");
    const hint = el("p","fine");
    const speak = el("input");
    speak.type="checkbox";
    speak.autocomplete="off";
    speak.checked=false;
    speak.onchange=event=>{
      expected=null;
      if (!speak.checked) {
        if (player?.automatic) stopAudio();
        primed=null;
      } else if (event.isTrusted && available()) primeAudio();
    };
    const sound = el("label","sound",speak,"Speak replies here");
    sound.title="Only new questions you ask in this tab";
    const feedback = status(), speechInfo=status(), queue=status(), other=el("div","other");
    const names = new Map();
    let previousDrafts="";
    const speech = window.SpeechRecognition || window.webkitSpeechRecognition;
    const begin = button("Start dictation",startListening,"start");
    const cancel = button("Cancel",()=>{ stopListening(); dictate.focus(); });
    const consent = el("div","consent",
      el("p",null,"Your browser may send audio to its speech recognition provider. Review the text before you ask."),
      el("div","links",begin,cancel));
    consent.hidden=true;
    const dictate = button("Dictate",()=>{
      if (recording) {
        try { recording.stop(); } catch { stopListening(); }
      } else {
        consent.hidden=!consent.hidden;
        refreshControls();
        if (!consent.hidden) begin.focus();
      }
    },"dictate");
    dictate.hidden=true;
    const localHost=el("div","input");
    localHost.hidden=true;
    const composer = el("form","composer",
      el("div","line",recipient,profile),question,
      el("div","line",el("div","terms",sound,hint),el("div","actions",counter,dictate,ask)),
      localHost,consent,speechInfo,queue,feedback,other);
    // Invalidate callbacks before asking the capture component to stop. A late
    // transcript must never append to the next member's question.
    function disconnect() {
      const old=local;
      local=null;
      old?.view?.stop();
      old?.view?.destroy();
      localHost.replaceChildren();
      localHost.hidden=true;
    }
    function syncListener() {
      if (room?.can_listen!==undefined && (recording || !consent.hidden)) stopListening();
      if (teamRoom?.active() || !available() || failed || !currentMember() || !window.StudioListen || room?.can_listen!==true) {
        disconnect();
        return;
      }
      if (local) { local.view.update(); return; }
      const scope=local={id:current,active:false};
      const canListen=()=>local===scope && scope.id===current && !teamRoom?.active() && available() && !failed && !busy &&
        !recording && Boolean(currentMember()) && room?.can_listen===true;
      localHost.hidden=false;
      try {
        scope.view=window.StudioListen.mount(localHost,{
          request,canListen,
          call:{
            name:named(currentMember()).split(" ")[0],
            invite:teamRoom?.invite && ((body,signal,clarifying)=>teamRoom.invite(body,signal,clarifying,scope.id)),
            item:id=>room?.items.find(i=>i.id===id),
            ready:()=>canListen() && enabled() && !pending() && !cancelling && !presenting,
            reply:async (body,signal)=>{
              const live=()=>!signal.aborted && canListen() && scope.active && !presenting;
              if (!live() || !enabled() || pending() || cancelling || !body || body.length>800) throw Error();
              const latest=Math.max(0,...room.items.map(i=>i.id));
              let requestId;
              const result=await act({action:"ask",member_id:scope.id,body},{
                signal,onRequestId:value=>{
                  requestId=value;
                  if (live()) scope.voiceRequest=value;
                }
              });
              if (!live() || !requestId || !valid(result?.item_id) || result.item_id<=latest ||
                  result.replayed || result.recovered || result.error || result.ok===false) throw Error();
              // Only this call's exact receipt can authorize automatic playback.
              while (live()) {
                const item=room.items.find(i=>i.id===result.item_id);
                if (item) {
                  if (item.request_id!==requestId || item.member_id!==scope.id || item.question!==body) throw Error();
                  if (item.status==="answered" && item.answer?.trim()) return item;
                  if (item.status!=="pending") throw Error();
                }
                await new Promise(resolve=>setTimeout(resolve,700));
                if (live() && !room.items.some(i=>i.id===result.item_id && i.status!=="pending")) await read();
              }
              throw Error();
            }
          },
          begin(){
            if (!canListen() || scope.active) return false;
            expected=null;
            stopAudio();
            scope.active=true;
            scope.delivered=false;
            text(speechInfo,"");
            refreshControls();
            return true;
          },
          transcript(value){
            if (!canListen() || !scope.active || scope.delivered || typeof value!=="string" || !value.trim()) return false;
            scope.delivered=true;
            appendVoice(value.trim());
            updateDraft();
            text(speechInfo,question.value.length>800 ? "Shorten the question to 800 characters before asking." :
              "Review the question, then press Ask.");
            return true;
          },
          end(){
            if (local!==scope) return;
            scope.voiceRequest=null;
            scope.active=false;
            refreshControls();
          }
        });
      } catch {
        disconnect();
        text(speechInfo,"Voice input is unavailable. You can type your question.");
      }
    }
    function appendVoice(line) {
      question.value+=(question.value && !/\s$/.test(question.value) ? " " : "")+line;
    }
    function updateDraft() {
      if (!currentMember()) return;
      if (submission?.member===current) submission.edited=true;
      for (const sent of retries.values()) if (sent?.member===current) sent.edited=true;
      if (question.value) {
        drafts.set(current,question.value);
        names.set(current,currentMember().name);
      } else {
        drafts.delete(current);
        names.delete(current);
      }
      notice="";
      refreshControls();
    }
    function otherDrafts() {
      const ids=[...drafts.keys()].filter(id=>id!==current);
      const key=JSON.stringify(ids.map(id=>[id,members.has(id)]));
      if (previousDrafts===key) return;
      previousDrafts=key;
      other.replaceChildren();
      for (const id of ids) {
        if (members.has(id)) {
          other.append(button("Resume draft for "+named(members.get(id)),()=>choose(id)));
        } else {
          const saved=el("textarea");
          saved.readOnly=true;
          saved.value=draft(id);
          saved.setAttribute("aria-label","Unsent question for "+names.get(id));
          other.append(el("details","saved",el("summary",null,names.get(id)+" is no longer active. View unsent question"),
            saved,button("Discard draft",()=>{
              if (confirm("Discard this unsent question?")) { drafts.delete(id); names.delete(id); otherDrafts(); }
            })));
        }
      }
    }
    function refreshControls() {
      const member=currentMember(), item=pending(), length=question.value.length;
      const title=member ? "Question for "+member.name : "Choose a speaker";
      text(recipient,title);
      question.setAttribute("aria-label",title);
      question.disabled=!member;
      profile.hidden=!member;
      const tooLong=length>800;
      text(counter,length>=700 ? length+" / 800" : "");
      counter.classList.toggle("or-warning",tooLong);
      ask.disabled=!member || !enabled() || busy || Boolean(cancelling) || Boolean(item) || !question.value.trim() ||
        tooLong || Boolean(recording) || Boolean(local?.active) || !consent.hidden;
      text(ask,busy ? "Asking…" : "Ask");
      const allowance=room?.can_ask===true && stopped() ?
        "One Astra reply uses your Codex allowance. The rest of the team stays stopped." :
        "Replies use your Codex allowance on the next Astra turn.";
      text(hint,room?.can_listen===false ? "Voice input is unavailable. Type your question here. "+allowance : allowance);
      dictate.hidden=!room || !speech || room.can_listen!==undefined;
      dictate.disabled=!member || busy || Boolean(local?.active);
      text(dictate,recording ? "Stop listening" : "Dictate");
      dictate.setAttribute("aria-expanded",String(!consent.hidden));
      let wait="";
      if (room?.can_ask===false) {
        wait=room.reason || "Questions are on hold. You can draft here.";
      } else if (legacyHold()) {
        wait=item ? "Studio is stopped. Your question is on hold." : "Start the organization above to ask. You can draft here.";
      } else if (item) {
        wait="Waiting for "+named(members.get(item.member_id)||item)+". You can draft another question.";
      }
      text(queue,wait);
      text(feedback,notice);
      for (const row of rows.values()) {
        cancellationButton(row);
        playbackButtons(row);
      }
      otherDrafts();
    }
    function stopListening() {
      const active=recording;
      recording=null;
      consent.hidden=true;
      if (active) {
        active.onend=active.onerror=active.onresult=null;
        try { active.abort(); } catch { try { active.stop(); } catch {} }
      }
      text(speechInfo,"");
      if (!destroyed) refreshControls();
    }
    function startListening() {
      if (!available() || busy || !speech || !currentMember() || consent.hidden || recording || dictate.hidden ||
          room?.can_listen!==undefined) return;
      disconnect();
      expected=null;
      stopAudio();
      const id=current;
      consent.hidden=true;
      try {
        const input=recording=new speech();
        input.continuous=false;
        input.interimResults=false;
        input.maxAlternatives=1;
        const live=()=>recording===input && current===id && available();
        let received=false;
        input.onresult=event=>{
          if (!live()) return;
          for (let i=event.resultIndex || 0;i<event.results.length;i++) {
            const result=event.results[i];
            const line=result[0]?.transcript?.trim();
            if (result.isFinal===false || !line) continue;
            appendVoice(line);
            received=true;
          }
          updateDraft();
        };
        input.onerror=()=>{
          if (!live()) return;
          stopListening();
          text(speechInfo,"Dictation didn’t finish. You can type your question.");
        };
        input.onend=()=>{
          if (!live()) return;
          recording=null;
          text(speechInfo,received ? "Check the text, then ask when ready." : "No speech detected. You can type instead.");
          refreshControls();
        };
        text(speechInfo,"Listening…");
        refreshControls();
        input.start();
        dictate.focus();
      } catch {
        stopListening();
        text(speechInfo,"Dictation is unavailable. You can type your question.");
      }
    }
    question.oninput=()=>{
      if (!recording) text(speechInfo,"");
      updateDraft();
    };
    function clearSubmittedDraft(sent) {
      if (sent.edited || draft(sent.member)!==sent.raw) return;
      drafts.delete(sent.member);
      names.delete(sent.member);
      if (current===sent.member) question.value="";
    }
    // The poll can see an accepted question even if its POST response never
    // arrives. Stop waiting on that response without cancelling the question.
    function reconcileSubmission() {
      // A network error can reach the form before the refresh that confirms
      // it. For this later case, require an exact durable request ID.
      for (const [signature,prior] of retries) {
        if (!prior || !room.items.some(item=>item.member_id===prior.member && item.request_id===prior.requestId)) continue;
        retries.delete(signature);
        prior.release?.();
        clearSubmittedDraft(prior);
        if (notice===prior.warning) notice="";
      }
      const sent=submission;
      if (!sent || sent.matched) return;
      const found=room.items.find(item=>item.member_id===sent.member &&
        (item.request_id!==undefined ? Boolean(sent.requestId) && item.request_id===sent.requestId :
          item.id>sent.latest && item.question?.trim()===sent.body));
      if (!found) return;
      sent.matched=found.id;
      clearSubmittedDraft(sent);
      sent.controller.abort();
    }
    // The typed draft can only be submitted by activating Ask. A voice call
    // has its own explicit consent and never uses the contents of this form.
    composer.onsubmit=event=>event.preventDefault();
    ask.onkeydown=event=>{
      if (event.repeat && (event.key==="Enter" || event.key===" ")) event.preventDefault();
    };
    ask.onclick=async event=>{
      event.preventDefault();
      if (!event.isTrusted || teamRoom?.active() || !available() || busy || cancelling || ask.disabled || !currentMember() || pending() ||
          !enabled() || recording || local?.active) return;
      const id=current, raw=question.value, body=raw.trim(), previous=sequence;
      if (!body || raw.length>800) return;
      const signature=JSON.stringify([id,body]);
      const sent=submission={member:id,raw,body,latest:Math.max(0,...room.items.map(item=>item.id)),
        controller:new AbortController()};
      const timeout=setTimeout(()=>sent.controller.abort(),30000);
      // A repeated command can recover an old receipt. It must never speak as new.
      const ticket=expected=speak.checked && !retries.has(signature) ?
        {member:id,body,latest:sent.latest} : null;
      busy=true;
      local?.view.update();
      notice="";
      text(speechInfo,"");
      refreshControls();
      try {
        const result=await act({action:"ask",member_id:id,body},{
          signal:sent.controller.signal,
          onRequestId:(value,release)=>{ sent.requestId=value; sent.release=release; },
          confirmed:()=>sent.matched
        });
        if (destroyed) return;
        if (!valid(result?.item_id) || result?.ok===false || result?.error) {
          throw Error(result?.error || "Couldn’t confirm your question. Check the transcript before retrying.");
        }
        retries.delete(signature);
        if (ticket && expected===ticket) {
          if (result.item_id>ticket.latest && !result.replayed && !result.recovered && available() && !failed) ticket.id=result.item_id;
          else expected=null;
        }
        clearSubmittedDraft(sent);
        if (!room?.items.some(item=>item.id===result.item_id)) {
          receipt={id:result.item_id,member_id:id,name:named(members.get(id))};
        }
      } catch (error) {
        expected=null;
        if (!destroyed && !sent.matched) {
          notice=error?.message || "Couldn’t confirm your question. Check the transcript before retrying.";
          retries.set(signature,sent.requestId && !error?.status ?
            {member:id,raw,edited:sent.edited,requestId:sent.requestId,release:sent.release,warning:notice} : null);
        }
      } finally {
        clearTimeout(timeout);
        submission=null;
        busy=false;
        if (!destroyed) {
          local?.view.update();
          refreshControls();
          renderSpeakers();
          // The owner action normally refreshes the organization before it returns.
          if (!hidden && previous===sequence) read();
          else speakIfReady();
        }
      }
    };

    function cancellationButton(row) {
      const id=row.item.id;
      row.cancel.hidden=row.item.status!=="pending";
      row.cancel.disabled=busy || failed || Boolean(cancelling) || cancellation===id;
      text(row.cancel,cancelling===id ? "Cancelling…" : cancellation===id ? "Checking cancellation…" : "Cancel question");
    }
    async function cancelQuestion(row) {
      const id=row.item.id, previous=sequence;
      if (!available() || busy || cancelling || failed || cancellation===id || rows.get(id)!==row ||
          row.item.status!=="pending") return;
      expected=null;
      cancelling=id;
      // A completed answer can win the server race. The owner has already
      // withdrawn local playback and microphone consent for this voice call.
      if (local?.voiceRequest && local.voiceRequest===row.item.request_id) local.view.stop();
      notice="";
      refreshControls();
      try {
        const result=await act({action:"cancel_ask",item_id:id});
        if (destroyed) return;
        if (result?.error || result?.ok===false || result===false) throw Error(result?.error);
        cancellation=pending()?.id===id ? id : 0;
      } catch (error) {
        if (!destroyed) notice=error?.message || "Couldn’t confirm cancellation. Check the transcript.";
      } finally {
        cancelling=0;
        if (!destroyed) {
          local?.view.update();
          refreshControls();
          if (!hidden && previous===sequence) read();
        }
      }
    }

    function primeAudio() {
      try {
        const audio=primed=new Audio();
        audio.preload="none";
        // Some browsers grant playback per element. A single silent PCM sample
        // uses the checkbox gesture without requesting or playing any saved answer.
        if (navigator.getAutoplayPolicy?.(audio)==="disallowed" || window.webkitAudioContext) {
          audio.src="data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA==";
          audio.play()?.catch(()=>{});
        }
      } catch { primed=null; }
    }
    function speakIfReady() {
      if (!expected?.id || busy) return;
      const {id,member,body}=expected;
      const item=room.items.find(entry=>entry.id===id);
      if (!item || item.status==="pending") return;
      expected=null;
      const row=rows.get(id);
      if (speak.checked && !failed && !recording && !player && !presenting && !cancelling && !pending() &&
          available() && row && item.member_id===member && item.question?.trim()===body && completed(row)) {
        play(row,true);
      }
    }
    function audioControls(row) {
      const playing=player?.id===row.item.id;
      text(row.play,playing ? "Stop" : "Play answer");
      row.play.classList.toggle("or-stop",playing);
      text(row.audio,playing ? (player.playing ? "Playing" : "Preparing audio…") : row.error || "");
      row.audio.classList.toggle("or-warning",Boolean(row.error));
      row.node.classList.toggle("or-playing",playing);
    }
    function playbackButtons(row) {
      row.play.disabled=Boolean(local?.active || presenting);
      row.play.title=presenting ? "Clear speaker view to listen here." : "";
      row.present.disabled=!stage || Boolean(local?.active);
      row.present.title=stage ? "" : "Open speaker view to present an answer.";
    }
    function stopAudio() {
      const old=player;
      if (!old) return;
      player=null;
      old.audio.onplaying=old.audio.onended=old.audio.onerror=null;
      old.audio.pause();
      old.audio.removeAttribute("src");
      old.audio.load();
      if (destroyed) return;
      const row=rows.get(old.id);
      if (row) audioControls(row);
      renderSpeakers();
    }
    function completed(row) {
      return available() && !local?.active && rows.get(row.item.id)===row &&
        row.item.status==="answered" && row.item.answer?.trim();
    }
    function play(row,automatic=false) {
      if (presenting || !completed(row)) return;
      expected=null;
      const id=row.item.id;
      if (player?.id===id) return stopAudio();
      stopListening();
      stopAudio();
      const audio=(automatic && primed) || new Audio();
      audio.preload="none";
      const session=player={id,audio,member:row.item.member_id,automatic};
      row.error="";
      function unavailable() {
        if (player!==session) return;
        row.error=automatic ? "Playback was blocked. Press Play answer to listen." :
          "Audio unavailable. Read the answer here or try again.";
        stopAudio();
      }
      audio.onplaying=()=>{
        if (player!==session) return;
        if (!available()) return stopAudio();
        session.playing=true;
        audioControls(row);
        renderSpeakers();
      };
      audio.onerror=unavailable;
      audio.onended=()=>{ if (player===session) stopAudio(); };
      audioControls(row);
      renderSpeakers();
      try {
        audio.src="/api/private/organization/voice?item="+id;
        audio.play()?.catch(unavailable);
      } catch { unavailable(); }
    }

    // Each opening has its own discovery channel. The first responding tab
    // gets a dedicated channel that carries only commands and one selected ID.
    const bus="studio-speaker-view", stagePath="/organization/stage/";
    let discovery=null, opening=0;
    function closeChannel(channel) {
      if (!channel) return;
      channel.onmessage=null;
      channel.close();
    }
    function stopDiscovery() {
      clearTimeout(opening);
      closeChannel(discovery);
      discovery=null;
    }
    function releasePresentation(message="") {
      presenting=null;
      clear.hidden=true;
      text(announced,message);
      for (const row of rows.values()) {
        text(row.share,"");
        playbackButtons(row);
      }
    }
    function endStage(message="") {
      stopDiscovery();
      closeChannel(stage);
      stage=null;
      releasePresentation(message);
    }
    function clearStage(betweenReplies=false) {
      // Blank between replies, retaining the operator's sound choice. Only
      // ending this particular presentation also disarms its speaker tab.
      try { stage?.postMessage(betweenReplies ? {blank:true} : {clear:true}); }
      catch { return endStage("Open speaker view again to present an answer."); }
      if (betweenReplies) releasePresentation("Speaker view is clear.");
      else endStage();
    }
    function openStage(event) {
      if (!event.isTrusted || !available() || local?.active) return event.preventDefault();
      quiet();
      clearStage();
      try {
        const pair=crypto.randomUUID();
        const path=bus+":"+pair;
        const link=discovery=new BroadcastChannel(path);
        link.onmessage=({data})=>{
          if (destroyed || link!==discovery || data?.ready!==true ||
              !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(data.stage)) return;
          stopDiscovery();
          try {
            const channel=stage=new BroadcastChannel(path+":"+data.stage);
            channel.onmessage=({data})=>{
              if (destroyed || channel!==stage) return;
              if (data?.closed===true) return endStage("Speaker view disconnected.");
              // Clearing a previous selection can arrive just after this
              // same answer was chosen again. Only its own receipt counts.
              if (!valid(presenting) || data?.selection!==selection) return;
              if (data?.cleared===presenting) return releasePresentation("Speaker view is clear.");
              if (data?.presenting===presenting) {
                const row=rows.get(presenting);
                if (row) text(row.share,"In speaker view");
                text(announced,"The selected answer is on screen.");
              }
            };
            channel.postMessage({paired:true});
            releasePresentation("Speaker view is open. Enable sound in that tab.");
          } catch { endStage("Speaker view is unavailable in this browser."); }
        };
        opening=setTimeout(()=>{
          if (discovery===link) endStage("Couldn’t connect. Open speaker view again.");
        },12000);
        // The fragment never reaches the server. Navigation stays a normal
        // noopener link so a browser can open the tab without popup permissions.
        open.href=stagePath+"#"+pair;
        setTimeout(()=>{ open.href=stagePath; },0);
        text(announced,"Opening speaker view…");
      } catch {
        event.preventDefault();
        endStage("Speaker view is unavailable in this browser.");
      }
    }
    function present(row) {
      if (!stage || !completed(row)) return;
      expected=null;
      stopListening();
      stopAudio();
      try {
        stage.postMessage({item_id:row.item.id, selection:++selection});
        presenting=row.item.id;
        clear.hidden=false;
        text(announced,"Waiting for the speaker tab…");
        for (const entry of rows.values()) {
          text(entry.share,entry===row ? "Waiting for speaker view…" : "");
          playbackButtons(entry);
        }
      } catch {
        endStage("Open speaker view again to present an answer.");
      }
    }
    open.onclick=openStage;
    open.onauxclick=event=>{ if (event.button===1) openStage(event); };
    const log=el("div","log"), count=el("span","recent"), load=status(), replies=status();
    replies.classList.add("sr");
    const older=button("Show earlier questions",()=>{
      const first=visible;
      visible+=5;
      transcript();
      log.children[first]?.focus({preventScroll:true});
      log.children[first]?.scrollIntoView({block:"nearest"});
    });
    const transcriptPanel=el("section","transcript",
      el("div","line",el("h3",null,"Transcript"),count,presentation),replies,log,older);
    function entry(item) {
      const node=el("article","entry");
      node.tabIndex=-1;
      node.dataset.item=String(item.id);
      const author=el("strong","author"), role=el("span","role");
      const answer=el("p","answer"), audio=status(), share=status();
      const row={node,item,answer,author,role,audio,share};
      row.play=button("Play answer",()=>play(row),"play");
      row.present=button("Present this answer",()=>present(row));
      row.cancel=button("Cancel question",()=>cancelQuestion(row));
      row.actions=el("div","line",el("div","links",row.play,audio),el("div","links",row.present,share));
      const when=el("time","date");
      if (valid(item.at)) {
        const date=new Date(item.at*1000);
        when.dateTime=date.toISOString();
        when.textContent=stamp.format(date);
      }
      node.append(el("div","line",el("strong","you",item.question ? "You" : "Standup"),when));
      if (item.question) node.append(el("p","asked",item.question));
      node.append(el("div","response",portrait(item.member_id,42),
        el("div","copy",el("div","byline",author,role),answer,row.cancel,row.actions)));
      return row;
    }
    function transcript() {
      const items=(room?.items || []).filter(item=>!item.huddle_id);
      const shown=items.slice(0,visible);
      const keep=new Set(shown.map(item=>item.id));
      for (const [id,row] of rows) {
        if (keep.has(id)) continue;
        if (player?.id===id) stopAudio();
        row.node.remove();
        rows.delete(id);
      }
      text(count,items.length ? "Newest first" : "");
      older.hidden=shown.length===items.length;
      if (!shown.length) {
        text(log,room ? "Questions and answers will appear here." : "");
        return;
      }
      if (!log.childElementCount) log.replaceChildren();
      shown.forEach((item,index)=>{
        let row=rows.get(item.id);
        if (!row || row.item.member_id!==item.member_id || row.item.question!==item.question) {
          if (row) { row.node.remove(); if (player?.id===item.id) stopAudio(); }
          row=entry(item);
          rows.set(item.id,row);
        }
        if (player?.id===item.id && (item.status!=="answered" || row.item.answer!==item.answer)) stopAudio();
        row.item=item;
        const member=members.get(item.member_id);
        text(row.author,item.name || named(member));
        text(row.role,item.role || member?.role || "");
        row.node.dataset.status=item.status;
        const ready=item.status==="answered" && Boolean(item.answer?.trim());
        text(row.answer,ready ? item.answer : item.status==="cancelled" ? item.issue || "Question cancelled." :
          item.status==="pending" ? (legacyHold() ? "On hold while Studio is stopped." : "Waiting for an Astra turn…") :
          item.issue || "No answer was recorded.");
        row.actions.hidden=!ready;
        cancellationButton(row);
        playbackButtons(row);
        if (presenting===item.id && !row.share.textContent) text(row.share,"Check the speaker tab.");
        audioControls(row);
        if (log.children[index]!==row.node) log.insertBefore(row.node,log.children[index]||null);
      });
    }

    const privacy=el("p","private","Private Studio room · Talk to one AI team member here. Google Meet is separate.");
    const connector=window.StudioMeet?.mount({request});
    if (connector) heading.append(connector.root);
    const privatePane=el("div","private-pane",composer,transcriptPanel);
    const pane=el("div","pane",load,privatePane);
    const teamRoom=window.StudioHuddle?.mount({el,text,button,portrait,heading,pane,request,act,read,choose,
      stopPrivate:quietPrivate,
      get:()=>({room,current,members,failed,available:available(),pending:pending(),busy:busy||Boolean(cancelling)}),
      switchMode(group){
        quietPrivate();
        clearStage();
        privatePane.hidden=group;
        text(picker.querySelector(".or-prompt"),group ? "Invite or manage members" : "Choose a speaker");
        text(privacy,group ? "Team room · Everyone invited can see new messages and choose whether to reply." :
          "Private Studio room · Talk to one AI team member here. Google Meet is separate.");
        if (!group) syncListener();
      }});
    root.append(heading,privacy,el("div","workspace",picker,pane));
    host.replaceChildren(root);
    older.hidden=true;
    togglePicker(false);

    async function read() {
      if (hidden || destroyed) return;
      const serial=++sequence;
      const meetExpires=Date.now()+30000;
      if (!room) text(load,"Loading standup…");
      try {
        const result=await request("/organization/room");
        // A newer poll still in flight must not starve room or roster updates.
        // Drop a response only after a newer read has finished or we left.
        if (destroyed || hidden || serial<received) return;
        received=serial;
        if (!Array.isArray(result?.items) || typeof result.enabled!=="boolean") throw Error();
        const seen=new Set();
        for (const item of result.items) {
          if (!valid(item?.id) || seen.has(item.id) || !item.member_id ||
              !["answered","pending","cancelled","withheld"].includes(item.status)) throw Error();
          seen.add(item.id);
        }
        const prior=pending();
        room=result;
        connector?.update(room.connector);
        showMeet(connector && room.connector?.active ? "" : room.meet?.participant,meetExpires,
          connector && room.connector ? null : room.meet);
        failed=false;
        reconcileSubmission();
        if (receipt && room.items.some(item=>item.id>=receipt.id)) receipt=null;
        if (pending()?.id!==cancellation) cancellation=0;
        const finished=prior && room.items.find(item=>item.id===prior.id);
        if (finished?.status==="answered") text(replies,(finished.name || named(members.get(finished.member_id)))+
          " replied. Read or play the answer in the transcript.");
        else if (finished?.status==="cancelled") text(replies,"Question cancelled.");
        else if (pending()) text(replies,"");
        text(schedule,valid(room.next_at) ? "Next "+day.format(room.next_at*1000) : "");
        load.replaceChildren();
        transcript();
        speakIfReady();
      } catch {
        if (destroyed || hidden || serial<received) return;
        received=serial;
        failed=true;
        connector?.update(null);
        showMeet();
        expected=null;
        load.replaceChildren(room ? "Couldn’t refresh. The transcript may be out of date. " : "Couldn’t load standup. ",
          button("Retry",read));
      }
      teamRoom?.update();
      syncListener();
      refreshControls();
      renderSpeakers();
    }
    function update(data,selected) {
      if (destroyed) return;
      if (hidden) failed=true;
      hidden=false;
      members=new Map(data.members.map(member=>[member.id,member]));
      running=Boolean(data.config.enabled);
      if (!currentMember() || (selected!==selectedId && members.has(selected))) {
        stopListening();
        const first=members.get(selected) || members.get("coordinator") || members.values().next().value;
        setSpeaker(first?.id || "");
      }
      selectedId=selected;
      refreshControls();
      renderSpeakers();
      return read();
    }
    const lock=document.getElementById("lock-owner");
    function quietPrivate() { expected=null; disconnect(); stopListening(); stopAudio(); }
    function quiet() { quietPrivate(); teamRoom?.stop(); }
    function lockOwner() {
      quiet();
      clearStage();
      // A deliberate owner lock applies to every tab sharing the session.
      // Closing or reloading a tab ends only its own presentation.
      try {
        const all=new BroadcastChannel(bus);
        all.postMessage({clear:true});
        all.close();
      } catch {}
    }
    function visibility() { if (document.hidden) quiet(); else { syncListener(); teamRoom?.update(); } }
    function protect(event) {
      if (drafts.size || busy || teamRoom?.draft()) { event.preventDefault(); event.returnValue=""; }
    }
    function hide() {
      if (hidden) return;
      hidden=true;
      received=++sequence;
      connector?.hide();
      showMeet();
      quiet();
      togglePicker(false);
    }
    function destroy() {
      if (destroyed) return;
      destroyed=true;
      submission?.controller.abort();
      hide();
      connector?.destroy();
      clearStage();
      document.removeEventListener("visibilitychange",visibility);
      window.removeEventListener("pagehide",quiet);
      window.removeEventListener("beforeunload",protect);
      lock?.removeEventListener("click",lockOwner,true);
      for (const input of root.querySelectorAll("input,textarea")) input.value="";
      for (const block of [log,other,summary,speakers,load,feedback,recipient,queue,replies]) block.replaceChildren();
      rows.clear(); names.clear(); drafts.clear(); members.clear();
      retries.clear();
      primed=expected=null;
      speak.checked=false;
      room=receipt=null;
      root.replaceChildren();
      root.remove();
      mounted.delete(host);
    }
    document.addEventListener("visibilitychange",visibility);
    window.addEventListener("pagehide",quiet);
    window.addEventListener("beforeunload",protect);
    lock?.addEventListener("click",lockOwner,true);
    const api={update,hide,destroy};
    mounted.set(host,api);
    return api;
  }
  window.StudioRoom=Object.freeze({mount});
})();
