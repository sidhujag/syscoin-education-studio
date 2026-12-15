"use strict";

(() => {
  const fold=value=>value.normalize("NFKD").replace(/\p{M}/gu,"").toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu," ").trim();
  // The server resolves names and intent. Avoid an extra owner request on
  // ordinary turns, including conversation about an invitation.
  function mayInvite(body) {
    const words=fold(body).replace(/^(?:(?:hey|hi|hello|okay|ok|hola|oye) )?aster (?:venn )?/,"")
      .replace(/^(?:please |por favor )?(?:(?:can you|could you|will you|would you|puedes|puede|podrias|podria) )?(?:please |por favor )?/,"");
    if (/^(?:bring up|add (?:a|an|these|those|this|that))\b/.test(words)) return false;
    return /^(?:invite|add|bring|invita|invitar|agrega|agregar|anade|anadir|trae|traer|incluye|incluir|suma|sumar|incorpora|incorporar) /.test(words) ||
      /^(?:get|pull) .+\b(?:in|call|meeting|room|huddle|standup|meet|join)\b/.test(words) ||
      /^(?:ask|have|pidele|pedirle) .+\b(?:join|una|unan)\b/.test(words);
  }
  // Only a deliberate spoken invitation may carry a muted call across a
  // change of audience. Other roster changes always stop capture.
  function mount({el,text,button,portrait,heading,pane,act,request,read,choose,get,switchMode,stopPrivate}) {
    let id=0, roster="", draftRoster="", history="", selection="", operation=false, input=null;
    let voice=false, canCall=false, round=null, turn=0, inviting=false;
    const huddle=()=>get().room?.huddle;
    // The organization overview can be a poll ahead of the visible room.
    const audience=()=>({huddle_id:id,version:huddle().version});
    const live=()=>Boolean(id && get().available && !get().failed && huddle()?.id===id);
    const name=key=>get().members.get(key)?.name || "Former member";
    const signature=seats=>JSON.stringify(seats.map(m=>[m.id,m.mode,name(m.id)]));
    // The overview can receive our new seats before the invitation receipt.
    // End call releases the microphone immediately, never the stale composer.
    const rendered=()=>live() && !inviting && roster===signature(huddle().members);
    const notice=el("p","notice");
    notice.setAttribute("role","status");
    const entry=button("Open team room",()=>change("open_huddle"),"start");
    const leave=button("Private",()=>enter(0));
    const close=button("Close room",()=>change("close_huddle"));
    leave.title="Return to a private conversation and keep the team room open";
    close.title="End this standup for everyone";
    heading.append(el("div","links",entry,leave,close));
    const people=el("div","seats"), invitation=el("div","line"), feed=el("div","messages");
    people.setAttribute("role","group");
    people.setAttribute("aria-label","In the room");
    const empty=el("p","fine");
    feed.setAttribute("role","log");
    feed.setAttribute("aria-label","Team conversation");
    feed.tabIndex=0;
    const field=el("textarea","question");
    field.setAttribute("aria-label","Message to room");
    field.placeholder="What should we discuss?";
    field.rows=2;
    field.maxLength=800;
    field.autocomplete="off";
    field.oninput=()=>{
      draftRoster=field.value.trim() ? draftRoster || roster : "";
      controls();
    };
    const announce=button("Post to room",()=>send(false));
    const ask=button("Ask room",event=>{ if (event.isTrusted) send(true); },"ask");
    ask.onkeydown=event=>{
      if (event.repeat && (event.key==="Enter" || event.key===" ")) event.preventDefault();
    };
    const cancel=button("End round",()=>{ stop(); text(notice,"Round stopped. A submitted turn may still finish."); update(); });
    const cancelQuestion=button("Cancel question",()=>change("cancel_ask"));
    const price=el("p","fine"), audio=el("div","input");
    const actions=el("div","line",price,el("div","links",cancelQuestion,cancel,announce,ask));
    const panel=el("section","huddle",people,invitation,feed,audio,field,actions);
    pane.prepend(notice,panel);
    const drafts=new Map();
    function stop() {
      round?.abort();
      round=null;
      input?.destroy();
      input=null;
      canCall=false;
      voice=false;
    }
    function enter(next) {
      stop();
      // An explicitly closed room has no way to reopen a discarded draft.
      if (id && field.value && huddle()?.id===id) drafts.set(id,{body:field.value,roster:draftRoster});
      id=next;
      field.value=drafts.get(id)?.body || "";
      draftRoster=drafts.get(id)?.roster || "";
      drafts.delete(id);
      roster=selection=history="";
      text(notice,"");
      switchMode(!!id);
      update();
    }
    async function change(action,extra={}) {
      if (operation || inviting || !get().available || get().failed || get().busy || round || voice) return;
      if (action==="open_huddle" && huddle()) return enter(huddle().id);
      if (action==="close_huddle" && field.value && !confirm("Close the room and discard the unsent room draft?")) return;
      operation=true;
      if (action==="open_huddle") stopPrivate();
      text(notice,"");
      controls();
      try {
        const payload=action==="cancel_ask" ? {action,item_id:get().pending.id} :
          {action,...(id ? audience() : {}),...extra};
        const result=await act(payload);
        if (result?.error || result?.ok===false) throw Error(result.error);
        if ((action==="invite_huddle" || action==="remove_huddle") && live() &&
            Number.isInteger(result.version) && huddle().version<result.version) {
          // The overview refresh can finish before the room poll. Wait for
          // the audience from this edit before accepting a new draft.
          await read();
        }
        if (action==="open_huddle" && result.huddle_id && get().available) {
          // The organization refresh starts a separate room read. Only enter
          // the room created by this click, even if that read is still pending.
          if (huddle()?.id!==result.huddle_id) await read();
          if (get().available && !get().failed && huddle()?.id===result.huddle_id) enter(result.huddle_id);
        }
      } catch (error) { text(notice,error.message||"Check the room and try again."); }
      finally { operation=false; update(); }
    }
    function controls() {
      const state=get();
      const busy=operation || inviting || !!round || voice || state.busy;
      const seats=huddle()?.members || [];
      const blocked=busy || !state.available || state.failed || !state.room;
      entry.hidden=!!id;
      text(entry,huddle() ? "Join team room" : "Open team room");
      entry.disabled=blocked;
      panel.hidden=leave.hidden=close.hidden=!id;
      leave.disabled=operation;
      if (!id) return;
      // Keep the live mic state and End call in view on short screens.
      // Preserve an unsent typed draft until the owner returns to chat.
      field.hidden=actions.hidden=voice;
      field.disabled=operation || !rendered();
      close.disabled=blocked || !live() || !!state.pending;
      for (const btn of invitation.querySelectorAll("button")) btn.disabled=blocked || !live() || !!state.pending;
      announce.disabled=blocked || !rendered() || !field.value.trim() || !!state.pending;
      ask.disabled=announce.disabled || !seats.length || !state.room?.can_ask;
      cancel.hidden=!round || voice;
      cancelQuestion.hidden=state.pending?.huddle_id!==id || !!round || voice;
      cancelQuestion.disabled=blocked;
      let help="Invite a member, then choose another name to add more people.";
      if (seats.length) {
        if (voice) help="Start with a name for one reply. Otherwise everyone can answer or pass.";
        else if (!state.room?.can_listen) help="Ask room for text replies. Voice input is unavailable on this Studio.";
        else if (!seats.some(p=>p.mode==="voice")) help="Switch a member to voice to start a group call.";
        else if (canCall) help="Voice members speak during calls. Chat members reply in text.";
        else help="Ask room for text replies. Check microphone access to use voice.";
      }
      text(empty,help);
      if (inviting) {
        text(price,"Checking who is in the room…");
      } else if (state.pending && !round) {
        text(price,state.pending.huddle_id===id ? "Waiting for "+name(state.pending.member_id)+"…" :
          "A private question is pending. Return to Private to check it.");
      } else if (!state.room?.can_ask && !round && state.room?.reason) {
        text(price,state.room.reason);
      } else {
        text(price,seats.length ? "Post a note for free. Ask room gives everyone a turn, up to "+
          seats.length+" Codex call"+(seats.length===1?"":"s")+" including passes." :
          "You can post a note without requesting a reply.");
      }
    }
    async function invite(body,signal,clarifying,privateMember) {
      if (clarifying && [...get().members.values()].some(m=>fold(m.name)===fold(body))) {
        return {message:"Say “Invite” followed by the full name to add someone."};
      }
      if (!mayInvite(body)) return;
      if (signal.aborted || inviting || operation || get().pending ||
          (privateMember ? id || privateMember!==get().current : !live() || !voice)) throw Error();
      const original=id;
      const scope=privateMember ? {member_id:privateMember,huddle_id:0} : audience();
      const expected=new Map(privateMember ? [[privateMember,"voice"]] :
        huddle().members.map(m=>[m.id,m.mode]));
      let transferring=false;
      inviting=true;
      controls();
      try {
        const receipt=await act({action:"voice_invite",...scope,body},{signal});
        if (signal.aborted || id!==original || !get().available || get().failed ||
            receipt?.ok===false || receipt?.error || receipt?.replayed || receipt?.recovered) throw Error();
        if (receipt?.handled===false) {
          if (original && huddle()?.version!==scope.version) throw Error();
          return;
        }
        if (receipt?.handled!==true || !Array.isArray(receipt.members)) throw Error();
        const message=receipt.message;
        if (receipt.huddle_id===0 && !receipt.members.length) {
          return {message:message || "Please say the full name of the person to invite."};
        }
        const key=receipt.huddle_id;
        if (!Number.isSafeInteger(key) || key<=0 || (original && key!==original) ||
            !receipt.members.length || !Array.isArray(receipt.roster)) throw Error();
        for (const guest of receipt.members) expected.set(guest.id,"voice");
        // act refreshes the overview but the room poll can still lag it.
        await read();
        const matches=()=>{
          const room=huddle();
          return !signal.aborted && id===original && get().available && !get().failed &&
            !get().pending && get().room?.can_ask && get().room.can_listen && room?.id===key &&
            Number.isSafeInteger(room.version) && room.version===receipt.version &&
            expected.size===room.members.length && new Set(receipt.roster).size===expected.size &&
            receipt.roster.length===room.members.length &&
            room.members.every((m,i)=>m.id===receipt.roster[i] && m.mode===expected.get(m.id) &&
              get().members.has(m.id)) && receipt.members.every(m=>name(m.id)===m.name);
        };
        if (!matches()) throw Error();
        transferring=true;
        return {message,connect(){
          if (!matches()) throw Error();
          if (original) { stop(); update(); }
          else enter(key);
          return input;
        }};
      } finally {
        inviting=false;
        if (!transferring) update();
      }
    }
    function addressed(body,list) {
      const words=fold(body).replace(/^(?:hey|hi|hello|hola|oye) /,"");
      // Resolve against the active directory first. A known person who is
      // absent, or an ambiguous first name, must never open the floor.
      const labels=[...get().members.values()].flatMap(person=>{
        const full=fold(person.name);
        return [...new Set([full,full.split(" ")[0]])].map(label=>({label,id:person.id}));
      });
      const candidates=labels.filter(({label})=>words===label || words.startsWith(label+" "))
        .sort((a,b)=>b.label.length-a.label.length);
      if (!candidates.length) return;
      const {label,id:key}=candidates[0];
      const tail=words.slice(label.length).trim();
      // Spoken names do not need punctuation or a particular next verb.
      // Keep a request for multiple participants on the open floor.
      if (/^(?:and|or|y|o|s)\b/.test(tail) ||
          /(?:^| )(?:everyone|everybody|you all|you both|all of you|todos|todas|ambos|ambas)$/.test(tail) ||
          labels.some(m=>m.id!==key && list.some(seat=>seat.id===m.id) &&
            (tail===m.label || tail.startsWith(m.label+" ")))) return;
      const matching=new Set(candidates.filter(m=>m.label===label).map(m=>m.id));
      const present=list.filter(seat=>matching.has(seat.id));
      if (!present.length) return {clarification:"That person is not in this room. Invite them before asking."};
      if (present.length>1) return {clarification:"Several people here match. Start your question with their full name."};
      if (!tail) return {clarification:"Say the name and question together."};
      return present[0];
    }
    async function discuss(body,signal,play) {
      const roomId=id, list=huddle().members.slice(), members=roster, scope=audience();
      const fresh=()=>rendered() && !signal.aborted && roomId===id && members===roster;
      if (!fresh() || get().pending || !list.length) throw Error("Room unavailable.");
      const target=play && addressed(body,list);
      if (target?.clarification) return target;
      const post=target ? null : await act({action:"post_huddle",...scope,body},{signal});
      if (!fresh() || (!target && (!post?.message_id || post.huddle_id!==id || post.replayed)))
        throw Error("Check the room before retrying.");
      if (!play && field.value.trim()===body) field.value=draftRoster="";
      // Rotate who considers the question first. Each later reader sees the
      // actual replies so far, and can leave the floor to a better answer.
      const offset=target ? 0 : turn++ % list.length;
      let responses=0;
      const order=target ? [target] : [...list.slice(offset),...list.slice(0,offset)];
      for (const [index,seat] of order.entries()) {
        if (!fresh() || get().pending || !get().room.can_ask) throw Error("Round paused. Check the latest reply.");
        text(notice,"Waiting for "+name(seat.id)+" · "+(index+1)+" of "+order.length);
        let ticket;
        const receipt=await act({action:"ask",...scope,member_id:seat.id,body,...(target ? {} : {floor_id:post.message_id})},
          {signal,onRequestId:value=>{ticket=value;}});
        if (!fresh() || !ticket || !receipt?.item_id || receipt.replayed || receipt.recovered) throw Error("Check the latest question.");
        for (;;) {
          if (!fresh()) throw Error();
          const item=get().room.items.find(i=>i.id===receipt.item_id);
          if (item && (item.request_id!==ticket || item.member_id!==seat.id || item.huddle_id!==id ||
              (item.floor_id??null)!==(post?.message_id??null) || item.question!==body)) throw Error("The room changed.");
          if (item && item.status!=="pending") {
            if (item.status!=="answered") throw Error(item.issue||"Question interrupted.");
            if (item.passed) break;
            if (!item.answer?.trim()) throw Error("No answer received.");
            responses++;
            if (play && seat.mode==="voice") {
              text(notice,"");
              await play(item,name(seat.id));
            }
            break;
          }
          await new Promise(resolve=>setTimeout(resolve,850));
          if (fresh()) await read();
        }
      }
      if (fresh()) text(notice,responses===order.length ? "" : responses ?
        responses+" replied · "+(order.length-responses)+" passed" : "Everyone passed this round.");
    }
    async function send(asQuestion) {
      const body=field.value.trim();
      if (!body || !rendered() || (asQuestion ? ask : announce).disabled) return;
      if (draftRoster && draftRoster!==roster) {
        const people=huddle().members.map(m=>name(m.id)+" ("+m.mode+")").join(", ") || "Only you";
        if (!confirm("The room changed while you were writing.\n"+people+"\n\n"+
          (asQuestion ? "Ask everyone listed for a reply?" : "Post this note to the current room?"))) return;
        draftRoster=roster;
      }
      const controller=round=new AbortController();
      const timeout=setTimeout(()=>controller.abort(),600000);
      text(notice,"");
      controls();
      try {
        if (asQuestion) await discuss(body,controller.signal);
        else {
          const result=await act({action:"post_huddle",...audience(),body},{signal:controller.signal});
          if (round===controller && result?.message_id && field.value.trim()===body) field.value=draftRoster="";
        }
      } catch (e) {
        if (round===controller) text(notice,e.message||"Check the room before retrying.");
      } finally {
        clearTimeout(timeout);
        if (round===controller) { round=null; update(); }
      }
    }
    function update() {
      for (const key of drafts.keys()) if (key!==huddle()?.id && !get().failed) drafts.delete(key);
      if (id && !get().failed && huddle()?.id!==id) { enter(0); text(notice,"This team room has closed."); return; }
      if (!live()) { stop(); controls(); return; }
      // The stream is muted and detached while we verify our own edit.
      if (inviting && voice && get().room.can_listen) return;
      const {members,messages}=huddle(), current=get().current;
      const nextRoster=signature(members);
      if (nextRoster!==roster) {
        const interrupted=voice || round;
        stop();
        if (interrupted) text(notice,"The group changed. Start a fresh round when ready.");
        roster=nextRoster;
        selection="";
        people.replaceChildren(el("span","fine",members.length ? "In the room · You" : "Only you are here"));
        for (const person of members) {
          const seat=button("",()=>choose(person.id),"seat");
          seat.append(portrait(person.id,30),el("span",null,name(person.id),el("small","role",person.mode)));
          people.append(seat);
        }
      }
      if (selection!==current) {
        selection=current;
        const seat=members.find(m=>m.id===current);
        const invite=mode=>change("invite_huddle",{member_id:current,mode});
        const actions=seat ? [
          button(seat.mode==="voice" ? "Switch to chat" : "Switch to voice",()=>invite(seat.mode==="voice" ? "chat":"voice")),
          button("Remove",()=>change("remove_huddle",{member_id:current}))
        ] : [button("Invite to voice",()=>invite("voice")),button("Invite to chat",()=>invite("chat"))];
        invitation.replaceChildren(el("strong",null,name(current)),el("div","links",...actions));
      }
      const latest=JSON.stringify(messages);
      if (history!==latest) {
        const bottom=!history || feed.scrollHeight-feed.scrollTop-feed.clientHeight<48;
        history=latest;
        feed.replaceChildren(...messages.map(m=>el("div","message",
          el("strong",null,m.member_id==="owner" ? "You" : name(m.member_id)),el("p",null,m.body))));
        if (!messages.length) feed.append(empty);
        if (bottom) feed.scrollTop=feed.scrollHeight;
      }
      const supported=get().room.can_listen && members.some(m=>m.mode==="voice") && window.StudioListen;
      if (!supported && input) stop();
      if (supported && !input) {
        const ready=()=>rendered() && !get().pending && get().room.can_ask && !round && !operation && !get().busy;
        input=window.StudioListen.mount(audio,{
          request,canListen:()=>live() && !round && !operation,
          call:{group:members.length,name:"the team",ready,invite,reply:discuss,
            item:key=>get().room?.items.find(i=>i.id===key)},
          begin(){if (!ready()) return false; voice=true; controls(); return true;},
          end(){voice=false; text(notice,""); controls();}
        });
        canCall=!!audio.querySelector(".ol-call");
      }
      input?.update();
      controls();
    }
    update();
    return {active:()=>!!id,update,stop,invite,draft:()=>!!field.value || !!drafts.size};
  }
  window.StudioHuddle={mount};
})();
