"use strict";

(() => {
  // Roster changes end consent. Only a new, deliberate Ask room or an
  // approved microphone turn can give an invited member the floor.
  function mount({el,text,button,portrait,heading,pane,act,request,read,choose,get,switchMode}) {
    let id=0, roster="", history="", selection="", operation=false, input=null;
    let voice=false, round=null, turn=0;
    const huddle=()=>get().room?.huddle;
    const live=()=>Boolean(id && get().available && !get().failed && huddle()?.id===id);
    const name=key=>get().members.get(key)?.name || "Former member";
    const notice=el("p","notice");
    notice.setAttribute("role","status");
    const entry=button("Open team room",()=>change("open_huddle"),"start");
    const leave=button("Private",()=>enter(0));
    const close=button("Close room",()=>change("close_huddle"));
    heading.append(el("div","links",entry,leave,close));
    const people=el("div","seats"), invitation=el("div","line"), feed=el("div","messages");
    feed.setAttribute("role","log");
    feed.setAttribute("aria-label","Team conversation");
    feed.tabIndex=0;
    const field=el("textarea","question");
    field.setAttribute("aria-label","Message to room");
    field.placeholder="What should we discuss?";
    field.rows=2;
    field.maxLength=800;
    field.autocomplete="off";
    field.oninput=controls;
    const announce=button("Post to room",()=>send(false));
    const ask=button("Ask room",event=>{ if (event.isTrusted) send(true); },"ask");
    ask.onkeydown=event=>{
      if (event.repeat && (event.key==="Enter" || event.key===" ")) event.preventDefault();
    };
    const cancel=button("End round",()=>{ stop(); text(notice,"Round stopped. A submitted turn may still finish."); update(); });
    const cancelQuestion=button("Cancel question",()=>change("cancel_ask"));
    const price=el("p","fine"), audio=el("div","input");
    const panel=el("section","huddle",people,invitation,feed,field,
      el("div","line",price,el("div","links",cancelQuestion,cancel,announce,ask)),audio);
    pane.prepend(notice,panel);
    const drafts=new Map();
    function stop() {
      round?.abort();
      round=null;
      input?.destroy();
      input=null;
      voice=false;
    }
    function enter(next) {
      stop();
      if (id && field.value) drafts.set(id,field.value);
      else drafts.delete(id);
      id=next;
      field.value=drafts.get(id)||"";
      roster=selection=history="";
      text(notice,"");
      switchMode(!!id);
      update();
    }
    async function change(action,extra={}) {
      if (operation || !get().available || get().failed || get().busy || round || voice) return;
      if (action==="open_huddle" && huddle()) return enter(huddle().id);
      if (action==="close_huddle" && field.value && !confirm("Close the room and discard the unsent room draft?")) return;
      operation=true;
      text(notice,"");
      controls();
      try {
        const payload=action==="cancel_ask" ? {action,item_id:get().pending.id} :
          {action,...(id ? {huddle_id:id} : {}),...extra};
        const result=await act(payload);
        if (result?.error || result?.ok===false) throw Error(result.error);
        if (action==="open_huddle" && result.huddle_id && get().available && huddle()?.id===result.huddle_id)
          enter(result.huddle_id);
      } catch (error) { text(notice,error.message||"Check the room and try again."); }
      finally { operation=false; update(); }
    }
    function controls() {
      const state=get();
      const busy=operation || !!round || voice || state.busy;
      const seats=huddle()?.members || [];
      const blocked=busy || !state.available || state.failed || !state.room;
      entry.hidden=!!id;
      text(entry,huddle() ? "Join team room" : "Open team room");
      entry.disabled=blocked;
      panel.hidden=leave.hidden=close.hidden=!id;
      leave.disabled=operation;
      if (!id) return;
      close.disabled=blocked || !live() || !!state.pending;
      for (const btn of invitation.querySelectorAll("button")) btn.disabled=blocked || !live() || !!state.pending;
      announce.disabled=blocked || !live() || !field.value.trim() || !!state.pending;
      ask.disabled=announce.disabled || !seats.length || !state.room?.can_ask;
      cancel.hidden=!round || voice;
      cancelQuestion.hidden=state.pending?.huddle_id!==id || !!round || voice;
      cancelQuestion.disabled=blocked;
      text(price,seats.length ? "Posting is free. Ask room uses up to "+seats.length+
        " Codex turn"+(seats.length===1?"":"s")+", including passes." : "Choose someone to invite. Posting is free.");
    }
    async function discuss(body,signal,play) {
      const roomId=id, list=huddle().members.slice(), members=roster;
      const fresh=()=>live() && !signal.aborted && roomId===id && members===roster;
      if (!fresh() || get().pending || !list.length) throw Error("Room unavailable.");
      const post=await act({action:"post_huddle",huddle_id:id,body},{signal});
      if (!fresh() || !post?.message_id || post.huddle_id!==id || post.replayed) throw Error("Check the room before retrying.");
      if (!play && field.value.trim()===body) field.value="";
      // Rotate who considers the question first. Each later reader sees the
      // actual replies so far, and can leave the floor to a better answer.
      const offset=turn++ % list.length;
      let responses=0;
      for (const seat of [...list.slice(offset),...list.slice(0,offset)]) {
        if (!fresh() || get().pending || !get().room.can_ask) throw Error("Round paused. Check the latest reply.");
        text(notice,"Waiting for "+name(seat.id)+"…");
        let ticket;
        const receipt=await act({action:"ask",huddle_id:id,member_id:seat.id,body,floor_id:post.message_id},
          {signal,onRequestId:value=>{ticket=value;}});
        if (!fresh() || !ticket || !receipt?.item_id || receipt.replayed || receipt.recovered) throw Error("Check the latest question.");
        for (;;) {
          if (!fresh()) throw Error();
          const item=get().room.items.find(i=>i.id===receipt.item_id);
          if (item && (item.request_id!==ticket || item.member_id!==seat.id || item.huddle_id!==id ||
              item.floor_id!==post.message_id || item.question!==body)) throw Error("The room changed.");
          if (item && item.status!=="pending") {
            if (item.status!=="answered") throw Error(item.issue||"Question interrupted.");
            if (item.passed) break;
            if (!item.answer?.trim()) throw Error("No answer received.");
            responses++;
            if (play && seat.mode==="voice") {
              text(notice,"");
              await play(item.id,name(seat.id));
            }
            break;
          }
          await new Promise(resolve=>setTimeout(resolve,850));
          if (fresh()) await read();
        }
      }
      if (fresh()) text(notice,responses ? "" : "Everyone passed this round.");
    }
    async function send(asQuestion) {
      const body=field.value.trim();
      if (!body || !live() || (asQuestion ? ask : announce).disabled) return;
      const controller=round=new AbortController();
      const timeout=setTimeout(()=>controller.abort(),600000);
      text(notice,"");
      controls();
      try {
        if (asQuestion) await discuss(body,controller.signal);
        else {
          const result=await act({action:"post_huddle",huddle_id:id,body},{signal:controller.signal});
          if (round===controller && result?.message_id && field.value.trim()===body) field.value="";
        }
      } catch (e) {
        if (round===controller) text(notice,e.message||"Check the room before retrying.");
      } finally {
        clearTimeout(timeout);
        if (round===controller) { round=null; update(); }
      }
    }
    function update() {
      if (id && !get().failed && huddle()?.id!==id) { enter(0); text(notice,"This team room has closed."); return; }
      if (!live()) { stop(); controls(); return; }
      const {members,messages}=huddle(), current=get().current;
      const signature=JSON.stringify(members.map(m=>[m.id,m.mode,name(m.id)]));
      if (signature!==roster) {
        if (voice || round) text(notice,"The group changed. Start a fresh round when ready.");
        stop();
        roster=signature;
        selection="";
        people.replaceChildren(el("span","fine","You"));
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
        if (!messages.length) feed.append(el("p","fine","Post a note or ask everyone. Each member can answer or pass."));
        if (bottom) feed.scrollTop=feed.scrollHeight;
      }
      const supported=get().room.can_listen && members.some(m=>m.mode==="voice") && window.StudioListen;
      if (!supported && input) stop();
      if (supported && !input) {
        const ready=()=>live() && !get().pending && get().room.can_ask && !round && !operation && !get().busy;
        input=window.StudioListen.mount(audio,{
          request,canListen:()=>live() && !round && !operation,
          call:{group:members.length,name:"the team",ready,reply:discuss},
          begin(){if (!ready()) return false; voice=true; controls(); return true;},
          end(){voice=false; text(notice,""); controls();}
        });
      }
      input?.update();
      controls();
    }
    update();
    return {active:()=>!!id,update,stop,draft:()=>!!field.value || !!drafts.size};
  }
  window.StudioHuddle={mount};
})();
