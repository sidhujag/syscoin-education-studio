"use strict";

(() => {
  const labels = new Map([
    ["preparing","Aster is preparing to join."],
    ["joining","Aster is joining Meet."],
    ["waiting","Aster is waiting for admission."],
    ["joined","Aster is in Meet."],
    ["leaving","Aster is leaving Meet."],
    ["ended","Aster left Meet."],
    ["error","Meet needs attention."]
  ]);
  const guestStates=new Map([
    ["joining","Requesting admission"],["waiting","Waiting for admission"],["joined","In Meet"],
    ["ended","Ended"],["error","Failed"],["uncertain","Exit unconfirmed · Check Meet"]
  ]);
  function el(tag,cls,...children) {
    const node=document.createElement(tag);
    node.className="om-"+cls;
    node.append(...children);
    return node;
  }
  function button(label,cls) {
    const node=el("button",cls,label);
    node.type="button";
    return node;
  }
  function checkbox() {
    const node=el("input","tick");
    node.type="checkbox";
    node.autocomplete="off";
    return node;
  }
  function text(node,value) {
    if (node.textContent!==value) node.textContent=value;
  }
  function mount({request}) {
    let state=null, fresh=false, destroyed=false, expiry, rejoinExpiry, pending=null;
    let rejoinDeadline=0;
    const toggle=button("Google Meet","toggle");
    const presence=el("span","presence"), memory=el("span","memory");
    const lookup=el("span","lookup"), guestStatus=el("span","guests");
    const status=el("span","status",presence,memory,lookup,guestStatus);
    status.setAttribute("role","status");
    let leave=button("Leave","leave");
    const bar=el("div","bar",toggle,status,leave);
    const permission=el("span","hint");
    let revoke=button("Revoke rejoin","revoke");
    const windowInfo=el("div","window",permission,revoke);
    const suggestion=el("p","suggestion");
    suggestion.setAttribute("role","status");
    const voice=el("p","voice");
    const others=el("p","others"), participants=el("ul","participants");
    participants.setAttribute("aria-label","Studio guests");
    const roster=el("div","roster",voice,others,participants);
    roster.setAttribute("role","status");
    let guestKey;
    const detail=el("p","hint");
    const memoryHelp=el("p","hint");
    const check=button("Check setup","check");
    const readiness=el("span","hint");
    const code=el("input","code");
    code.autocomplete="off";
    code.spellcheck=false;
    code.autocapitalize="none";
    code.placeholder="meet.google.com/abc-defg-hij";
    const invitation=button("Use recent invitation","invite");
    const follow=checkbox(), chat=checkbox(), notes=checkbox(), rejoin=checkbox(), consent=checkbox();
    follow.checked=true;
    const followHint=el("p","hint","Aster can speak up when useful without anyone saying her name. Each model decision uses a Studio turn, even if she stays quiet.");
    const memoryHint=el("p","hint","Aster remembers useful takeaways across Studio and Meet calls. She uses her judgment about what to share when she speaks.");
    const search=checkbox();
    const searchOption=el("label","option",search,"Allow public web searches");
    const searchHint=el("p","hint","Aster checks temperatures using NOAA station reports. For other searches, Bing receives only the public question and any clarifying words volunteered to complete it. Results go to Codex. Private history stays out.");
    const guests=checkbox();
    const guestOption=el("label","option",guests,"Allow Studio guest speakers");
    const guestHint=el("p","hint","Any participant can ask Aster to invite named Studio members. Each guest requests admission to Google Meet separately under their own name. Once admitted, they can speak from their own tile in a distinct AI voice. Permission ends when Aster leaves, even if she rejoins.");
    const consentText=el("span","consent");
    const noteLabel=el("span","count");
    const join=button("Join Meet","join");
    const nextStep=el("p","hint");
    nextStep.setAttribute("role","status");
    const setup=el("div","setup",
      el("div","fields",
        el("div","row",check,readiness),
        el("label","field","Meeting link or code",code),
        invitation,
        el("label","option",follow,"Follow the conversation"),
        followHint,
        el("label","option",chat,"Read shared chat"),
        el("p","hint","Only messages sent to everyone. Start with “Aster” for a spoken reply. You can follow up once within 45 seconds if yours is the next message."),
        el("label","option",notes,noteLabel),
        el("p","hint","In Memory, choose Find standup lessons to review Aster’s notes. For a new personal lesson, select Aster Venn and check Approve for standup."),
        guestOption,guestHint
      ),
      el("div","confirm",
        el("p","terms","Aster joins one Google Meet call for up to 30 minutes, even when the organization is stopped."),
        memoryHint,searchOption,searchHint,
        el("label","option",rejoin,"Let Aster choose to rejoin this meeting if I ask in private Standup within the original 30 minutes. Leave revokes this permission."),
        el("label","option",consent,consentText),
        join,nextStep
      )
    );
    const panel=el("div","panel",suggestion,memoryHelp,detail,setup);
    panel.id="meet-"+crypto.randomUUID();
    toggle.setAttribute("aria-controls",panel.id);
    followHint.id=panel.id+"-follow";
    follow.setAttribute("aria-describedby",followHint.id);
    searchHint.id=panel.id+"-search";
    search.setAttribute("aria-describedby",searchHint.id);
    guestHint.id=panel.id+"-guests";
    guests.setAttribute("aria-describedby",guestHint.id);
    nextStep.id=panel.id+"-next";
    join.setAttribute("aria-describedby",nextStep.id);
    const notice=el("p","notice");
    notice.setAttribute("role","status");
    const root=el("section","meet",bar,roster,windowInfo,notice,panel);
    root.hidden=leave.hidden=true;
    function expand(open) {
      toggle.setAttribute("aria-expanded",String(open));
      panel.hidden=!open;
      if (!open) {reset(); if (state) render();}
    }
    function reset() {
      code.value="";
      consent.checked=notes.checked=chat.checked=search.checked=guests.checked=rejoin.checked=false;
    }
    function showCall(joined) {
      text(voice,joined ? state.voice_timing || state.voice_hint || "" : "");
      const n=state.other_count;
      text(others,!joined || n===undefined ? "" : Number.isSafeInteger(n) && n>=0 ?
        n+(n===1?" attendee":" attendees")+" outside Studio." : "Count of attendees outside Studio unavailable.");
      // A guest's departure can still need verification after Aster has left.
      const rows=fresh && pending?.action!=="join" && Array.isArray(state.participants) ?
        state.participants.filter(p=>typeof p?.name==="string" && p.name.trim() &&
          (joined || ["ended","error","uncertain"].includes(p.state))) : [];
      const key=JSON.stringify(rows.map(p=>[p.id,p.name,p.state]));
      if (guestKey!==key) {
        guestKey=key;
        participants.replaceChildren(...rows.map(p=>{
          const row=el("li","participant",el("span","name",p.name),
            el("span","state",guestStates.get(p.state) || "Status unavailable"));
          if (guestStates.has(p.state)) row.dataset.state=p.state;
          return row;
        }));
      }
      roster.hidden=!voice.textContent && !others.textContent && !rows.length;
    }
    function render() {
      const active=state.active;
      const ready=fresh && state.configured && state.ready && state.remaining!==0;
      const busy=Boolean(pending);
      const count=state.approved_ids.length;
      const joined=fresh && active && state.state==="joined" && pending?.action!=="leave";
      const mode=joined && typeof state.follow_discussion==="boolean" ?
        (state.follow_discussion ? " Following the conversation." : " “Follow the conversation” is off.") : "";
      text(presence,!fresh ? "Meet status unavailable." :
        pending?.action==="join" ? "Requesting admission…" :
        pending?.action==="leave" ? "Requesting departure…" :
        state.remaining===0 && !active ? "No Studio turns left" :
        (labels.get(state.state) || (ready ? "Ready" : "Setup required"))+mode);
      status.classList.toggle("om-live",joined);
      // Show this call's grants, even when the connector supports more.
      const showGrants=fresh && active && state.state!=="leaving" && pending?.action!=="leave";
      const recall=state.use_memory===true;
      text(memory,showGrants ? (recall ? " Studio memory on." : " Studio memory off.") : "");
      text(lookup,showGrants && state.supports_public_lookup===true && state.allow_search===true ? " Web search on." : "");
      text(guestStatus,showGrants && state.supports_guests===true && state.allow_guests===true ? " Guest invitations allowed." : "");
      text(memoryHelp,showGrants && !recall ?
        "To let Aster recall Studio messages, choose Leave, reload Studio and rejoin with everyone’s consent to share memory." : "");
      showCall(joined);
      leave.hidden=!active;
      leave.disabled=busy || !state.session || (fresh && state.state==="leaving");
      windowInfo.hidden=!fresh || rejoinDeadline<=Date.now();
      revoke.hidden=active;
      revoke.disabled=busy || windowInfo.hidden || active;
      if (!windowInfo.hidden) {
        const until=new Date(state.rejoin_until*1000).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"});
        const label=state.remaining===0 ? "Rejoin permission expires at "+until+". No Studio turns left." :
          "Aster can rejoin on request until "+until+".";
        text(permission,label+(active ? " Leave revokes permission." : ""));
      }
      text(suggestion,fresh && !active && state.suggested ?
        (state.remaining===0 ? "Aster suggested Meet. Wait for the rolling allowance to reopen." :
          ready ? "Aster suggested Meet. Review the details and choose Join Meet when ready." :
          "Aster suggested Meet. Choose Check setup to get started.") : "");
      setup.hidden=active;
      text(detail,!fresh ? "Waiting for a fresh update." :
        !active && !ready && state.state==="idle" && state.checked_at && state.remaining!==0 ?
          "Run Check setup again before requesting admission." : state.detail ||
        (active ? "Aster can stay for up to 30 minutes. Choose Leave to end her participation." : ""));
      text(readiness,pending?.action==="check" ? "Checking…" : !fresh ? "Waiting for an update." :
        state.remaining===0 ? "Wait for the rolling allowance to reopen." :
        ready ? "Setup verified."+ (Number.isInteger(state.remaining) ? " "+state.remaining+" Studio turns left." : "") :
        "Check voice, Meet and Codex allowance. No model call.");
      text(noteLabel,"Include approved notes ("+count+")");
      check.disabled=active || busy || !fresh;
      code.disabled=follow.disabled=chat.disabled=rejoin.disabled=active || busy || !fresh;
      memoryHint.hidden=state.supports_room_recall!==true;
      searchOption.hidden=searchHint.hidden=state.supports_public_lookup!==true;
      search.disabled=code.disabled || searchOption.hidden;
      guestOption.hidden=guestHint.hidden=state.supports_guests!==true;
      guests.disabled=code.disabled || guestOption.hidden || !ready || !code.value.trim();
      text(consentText,"Everyone agrees to Aster’s AI voice and sending text to Codex, including "+
        (memoryHint.hidden ? "" : "Aster’s relevant memories from Studio and earlier Meet calls, plus ")+"any selected chat or notes."+
        " This consent covers local storage of captions and aggregate counts of voice outcomes, handoff times and feedback cues."+
        (search.checked ? " Everyone also agrees to public web searches using only the public question and words volunteered to clarify it." : "")+
        (guests.checked ? " Everyone agrees to separate admission requests from named Studio guests and their AI voices on individual Meet tiles." : ""));
      invitation.hidden=!fresh || !/^[a-z]{3}-[a-z]{4}-[a-z]{3}$/.test(state.invitation);
      invitation.disabled=code.disabled || invitation.hidden;
      notes.disabled=code.disabled || !count;
      consent.disabled=code.disabled || !ready || !code.value.trim();
      join.disabled=consent.disabled || !consent.checked;
      nextStep.hidden=!ready || active || busy || !join.disabled;
      text(nextStep,nextStep.hidden ? "" : !code.value.trim() ?
        "Enter the meeting link or code to enable the consent checkbox." :
        "Once everyone agrees, check the box above to enable Join Meet.");
    }
    function update(next) {
      if (destroyed || document.hidden) return;
      if (next===undefined) return hide(); // Standalone Studio has no connector.
      if (!next) {
        if (!state || root.hidden) return;
        fresh=false;
        reset();
        render();
        return;
      }
      // A room poll can cross a POST response. Compare revisions as integers
      // without narrowing the server's opaque decimal string to a JS Number.
      if (state && (BigInt(next.revision)<BigInt(state.revision) ||
          (next.revision===state.revision && next.now<state.now))) return;
      const changed=state && (state.revision!==next.revision || state.enabled!==next.enabled ||
        state.epoch!==next.epoch || state.session!==next.session || state.supports_room_recall!==next.supports_room_recall ||
        state.supports_public_lookup!==next.supports_public_lookup || state.supports_guests!==next.supports_guests);
      const changedNotes=state && state.approved_ids.join()!==next.approved_ids.join();
      if (changed || changedNotes || !next.ready || !next.configured || next.remaining===0) consent.checked=false;
      if (changedNotes) notes.checked=false;
      if (next.supports_public_lookup!==true) search.checked=false;
      if (changed || next.supports_guests!==true || !next.ready || !next.configured || next.remaining===0) guests.checked=false;
      if (changed) text(notice,"");
      if (next.suggested && (!state?.suggested || next.suggestion_id!==state.suggestion_id) && !next.active) expand(true);
      if (state?.revision!==next.revision) {
        const revision=next.revision;
        const replacement=button("Revoke rejoin","revoke");
        revoke.replaceWith(replacement);
        revoke=replacement;
        revoke.onclick=event=>{
          if (event.isTrusted && !revoke.disabled && state.revision===revision) send({action:"forget",revision});
        };
      }
      if (next.active) reset();
      if (state?.session!==next.session) {
        // Releasing Space on an old Leave button must never end a new call.
        const replacement=button("Leave","leave");
        leave.replaceWith(replacement);
        leave=replacement;
        const session=next.session;
        leave.onclick=event=>{
          if (event.isTrusted && !leave.disabled && state.active && state.session===session) send({action:"leave",session});
        };
      }
      if (pending && (pending.action!=="leave" && next.active ||
          pending.action==="leave" && (!next.active || next.state==="leaving" || state.session!==next.session))) {
        pending=null;
      }
      const remaining=Math.max(0,(next.rejoin_until || 0)-next.now)*1000;
      const previous=state?.rejoin_until===next.rejoin_until ? rejoinDeadline : Infinity;
      rejoinDeadline=Math.min(previous,Date.now()+remaining);
      state=next;
      root.hidden=false;
      fresh=true;
      clearTimeout(expiry);
      expiry=setTimeout(()=>update(null),30000);
      clearTimeout(rejoinExpiry);
      if (rejoinDeadline>Date.now()) rejoinExpiry=setTimeout(render,rejoinDeadline-Date.now());
      render();
    }
    async function send(payload) {
      if (pending || destroyed || root.hidden || document.hidden || !root.isConnected) return;
      const ticket=pending={action:payload.action,controller:new AbortController()};
      text(notice,"");
      if (payload.action==="join") reset();
      render();
      const timeout=setTimeout(()=>ticket.controller.abort(),30000);
      try {
        const result=await request("/organization/meet",payload,{signal:ticket.controller.signal});
        if (pending!==ticket) return;
        pending=null;
        render();
        update(result);
      } catch (error) {
        if (pending!==ticket) return;
        pending=null;
        text(notice,error.status ? error.message : "Couldn’t confirm the request. Check the next Meet status before trying again.");
        render();
      } finally { clearTimeout(timeout); }
    }
    toggle.onclick=()=>expand(panel.hidden);
    code.oninput=()=>{
      rejoin.checked=search.checked=guests.checked=consent.checked=false;
      render();
    };
    invitation.onclick=event=>{
      if (!event.isTrusted || invitation.disabled) return;
      code.value=state.invitation;
      code.oninput();
      code.focus();
    };
    follow.onchange=chat.onchange=notes.onchange=search.onchange=guests.onchange=rejoin.onchange=()=>{
      consent.checked=false;
      render();
    };
    consent.onchange=render;
    check.onclick=event=>{
      if (event.isTrusted && !check.disabled) send({action:"check"});
    };
    join.onkeydown=event=>{
      if (event.repeat && (event.key==="Enter" || event.key===" ")) event.preventDefault();
    };
    join.onclick=event=>{
      if (!event.isTrusted || panel.hidden || join.disabled || !consent.checked || !code.value.trim()) return;
      send({action:"join",code:code.value.trim(),consent:true,shared_chat:chat.checked,
        follow_discussion:follow.checked,allow_rejoin:rejoin.checked,
        ...(state.supports_room_recall===true ? {use_memory:true} : {}),
        ...(state.supports_public_lookup===true && search.checked ? {allow_search:true} : {}),
        ...(state.supports_guests===true && guests.checked && !guests.disabled ?
          {allow_guests:true,participant_mode:"separate"} : {}),
        include_notes:notes.checked,approved_ids:notes.checked ? state.approved_ids.slice() : [],
        request_id:crypto.randomUUID(),revision:state.revision,epoch:state.epoch,enabled:state.enabled});
    };
    function hide() {
      clearTimeout(expiry);
      clearTimeout(rejoinExpiry);
      pending?.controller.abort();
      pending=null;
      fresh=false;
      root.hidden=true;
      expand(false);
      text(notice,"");
    }
    function visibility() { if (document.hidden) hide(); }
    function destroy() {
      destroyed=true;
      hide();
      document.removeEventListener("visibilitychange",visibility);
      window.removeEventListener("pagehide",hide);
      root.remove();
      state=null;
    }
    document.addEventListener("visibilitychange",visibility);
    window.addEventListener("pagehide",hide);
    expand(false);
    return {root,update,hide,destroy};
  }
  window.StudioMeet=Object.freeze({mount});
})();
