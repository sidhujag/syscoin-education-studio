/* Owner-only coordination. Viewing the desk never starts a job. */
(() => {
  "use strict";
  function el(tag, cls, ...children) {
    const node = document.createElement(tag);
    node.className = cls;
    node.append(...children);
    return node;
  }
  function button(text, fn, cls="") {
    const node = el("button", cls, text);
    node.type = "button";
    node.onclick = fn;
    return node;
  }
  function link(label, url) {
    const a = el("a", "", label);
    a.href = url;
    return a;
  }
  function label(text, field) {
    field.setAttribute("aria-label",text);
    return el("label", "ad-field", el("span","",text), field);
  }
  function message(cls="") {
    const p = el("p", cls);
    p.setAttribute("role","status");
    return p;
  }
  const count = (n,one,many=one+"s") => Number.isInteger(n) ? n+" "+(n===1?one:many) : "Unavailable";
  const when = at => new Date(at*1000).toLocaleString(undefined,
      {month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
  const citation = row => when(row.at)+" · "+row.id.slice(0,4)+"…"+row.id.slice(-5);
  const stages = {
    plan:"With Aster", engineering:"Engineering", check_engineering:"Engineering review",
    marketing:"Marketing", check_marketing:"Draft review", owner:"Your review",
    accepted:"Accepted locally", archived:"Closed"
  };
  function acceptedByAster(item) {
    const receipt=item.local_review;
    return item.local_accepted===true && item.phase==="owner" && item.status==="done" && !item.issue &&
      item.last_author==="coordinator" && receipt?.revision===item.revision &&
      ["engineering","marketing"].every(team=>{
        const work=item.work[team];
        return (work?.id??null)===receipt[team+"_work"] &&
          ((item.track!==team && item.track!=="joint") || !!work?.current);
      });
  }
  const network = {
    pending:"Waiting for samples", off:"Monitor off", stale:"Readings expired",
    check_progress:"Check block progress", check_services:"Check RPC and explorers",
    check_routes:"Check route flags", observed:"Public checks received", unavailable:"No current readings"
  };

  function mount(host, {request,act,select,openWork,navigate,message:openMessage}) {
    let disposed=false, visible=false, epoch=0, loading=false, modal=0;
    let checkDialog, state, peers, previous, cursors=[], history=false, reviews=false, initial=true;
    const fingerprints=new WeakMap();
    const downloads=new Map();
    const header=el("div","ad-top");
    const empty=el("p","muted"), cards=el("div","ad-list"), pages=el("div","ad-pages");
    const feedback=message("ad-notice"), error=message("ad-error");
    const side=el("aside","ad-side");
    const active=button("Open",()=>browse(false)), previousWork=button("History",()=>browse(true));
    const primary=button("Brief Aster",()=>composer(),"primary");
    const tools=el("div","ad-tools",el("div","ad-toggle",active,previousWork),primary);
    if (openMessage) tools.insertBefore(button("Message Aster",()=>openMessage("coordinator")),primary);
    const main=el("div","ad-main",tools,feedback,empty,cards,pages);
    const dialog=el("dialog","ad-dialog");
    dialog.setAttribute("aria-labelledby","ad-modal-title");
    dialog.addEventListener("close",()=>{ if (!dialog.open) { checkDialog=null; modal++; dialog.replaceChildren(); } });
    const caseHost=el("div","ad-cases"), weekly=window.StudioWeekly?.mount({act,request});
    host.replaceChildren(header,error,caseHost,...(weekly?[weekly.root]:[]),el("div","ad-columns",main,side),dialog);
    const cases=window.StudioCases?.mount(caseHost,{request,act,select,openWork,navigate,message:openMessage});

    function face(id, size) {
      const who=peers.get(id);
      const node=button(who?.name || "View team",()=>select(id),"ad-person");
      if (window.StudioPortrait && who) node.prepend(StudioPortrait.create(id,size));
      return node;
    }
    function actionLine(signals,waiting) {
      if (waiting) return count(waiting,"brief")+" for your review";
      if (signals.media?.delivery_attention)
        return count(signals.media.delivery_attention,"delivery","deliveries")+" to check";
      if (signals.outreach?.review) return count(signals.outreach.review,"draft set")+" awaiting review";
      if (signals.inbox?.open) return count(signals.inbox.open,"open inbox item");
      return "Work across teams";
    }
    function drawHeader(data) {
      const {signals:s,counts}=data;
      const identity=face("coordinator",58);
      const headline=el("div","",el("p","eyebrow","Coordinator"),identity);
      const summary=el("div","ad-summary",el("h2","",actionLine(s,counts.owner)),
        el("p","muted",counts.owner ? "Check the evidence and see what the team has prepared." :
          s.media?.delivery_attention ? "Check the affected channel in Postmill before retrying." :
          "Give Aster an outcome. Choose a technical finding, a draft or both."));
      if (counts.local) summary.append(el("p","muted",count(counts.local,"brief")+" accepted by Aster for private use."));
      if (reviews) summary.append(button("Show all open briefs",()=>browse(false),"jump"));
      else if (counts.owner && (history || counts.owner>1 || !data.items.some(x=>x.phase==="owner"&&!acceptedByAster(x))))
        summary.append(button("Show my reviews",()=>browse(false,[],true),"jump"));
      header.replaceChildren(headline,summary);
    }
    function drawSignals({signals:s,heads,at}) {
      const eng=el("div","ad-signal",el("h3","","Engineering"));
      const comms=el("div","ad-signal",el("h3","","Marketing"));
      const inbox=el("div","ad-signal",el("h3","","Inbox"));
      if (heads.engineering) eng.append(face(heads.engineering,28));
      if (heads.marketing) comms.append(face(heads.marketing,28));
      const status=s.testnet?.status || "unavailable";
      const summary=el("summary","",network[status]||network.unavailable);
      const details=el("details","ad-readings",summary);
      if (status.startsWith("check_")||status==="stale") summary.classList.add("ad-warn");
      details.append(el("p","",s.testnet?.summary || "There is no fresh public testnet snapshot."));
      const op=s.operator;
      const coverage=op && [op.reported && op.reported+" current",op.missing && op.missing+" missing",
        op.old && op.old+" expired",op.unknown?.length && op.unknown.length+" unknown"].filter(Boolean);
      const detail=coverage?.length ? "Private reports · "+coverage.join(" · ") : "Private coverage unknown";
      const privateFeed=el("details","ad-operator",el("summary","",detail));
      if (op?.observed_at) {
        const services={sequencer:"Sequencer",bridge:"Bridge",validators:"Validators",servers:"Servers"};
        for (const [id,time] of Object.entries(op.observed_at)) {
          privateFeed.append(el("p","",(services[id] || id)+" · "+(time?when(time)+(op.unknown?.includes(id)?" · Unknown":""):"No report")));
        }
      }
      privateFeed.append(el("p","","Public RPCs cannot confirm private service health. An operator can check a local report with "),
        el("code","","python3 -m studio.operator_feed"));
      eng.append(details,privateFeed,link("View network and research","/#pulse"));
      comms.append(el("p","",s.outreach ?
        count(s.outreach.review,"draft set")+" in review · "+s.outreach.active+" in progress" : "Draft queue unavailable"));
      if (s.outreach?.failed) comms.append(el("p","ad-warn",count(s.outreach.failed,"set")+" needs attention"));
      if (s.holds?.outreach) comms.append(el("p","ad-warn",count(s.holds.outreach,"set")+" on hold"));
      comms.append(link(s.outreach?.review ? "Review drafts" : "Open Outreach","/outreach/"));
      inbox.append(el("p","",s.inbox ? s.inbox.open+" open · "+s.inbox.unread+" unread" : "Inbox unavailable"));
      if (s.inbox?.activity) inbox.append(el("p","muted",count(s.inbox.activity,"review command")+" in activity"));
      inbox.append(link("Open inbox","/attention/"));
      const jobs=el("details","ad-jobs",el("summary","","Studio activity"));
      const j=s.jobs;
      if (j) {
        jobs.append(el("p","",j.running+" running · "+j.queued+" queued"));
        if (j.investigations) jobs.append(el("p","muted","Includes "+count(j.investigations,"investigation")));
        if (j.commissions) jobs.append(el("p","",count(j.commissions,"commission")+" awaiting dispatch"));
        if (j.editorial) jobs.append(el("p","",count(j.editorial,"editorial round")+" pending"));
      } else jobs.append(el("p","muted","Work queue unavailable"));
      if (s.desks) jobs.append(el("p","",s.desks.enabled+" scheduled desks · "+s.desks.standby+" on standby · "+s.desks.paused+" paused"));
      if (s.research) jobs.append(el("p","",s.research.fresh+" of "+s.research.total+" research feeds current"));
      jobs.append(el("p","muted","Live desks run on their own schedules. Organization controls only affect the team."),
          link("Open Manager","/manager/"));
      const inner=[eng,comms,inbox,jobs];
      if (s.media?.delivery_attention) {
        const warning=count(s.media.delivery_attention,"delivery","deliveries")+" to verify";
        inner.unshift(el("div","ad-signal",el("h3","","Postmill"),el("p","ad-warn",warning),
          el("p","","Check the channel’s drafts and published posts in Postmill before retrying. Outreach only shows local drafts.")));
      }
      for (const panel of inner) {
        for (const section of panel.matches("details")?[panel]:panel.querySelectorAll("details")) {
          section.open=!!side.querySelector("."+section.className)?.open;
        }
      }
      side.replaceChildren(...inner,el("p","muted ad-time","Read "+when(at)));
    }

    function artifact(item, team) {
      const piece=item.work[team];
      if (!piece) return null;
      const title=el("span","",piece.title);
      const by=el("span","muted",piece.name+" · v"+piece.version+(piece.current?"":" · Superseded"));
      const view=button(el("span","",title,by),()=>openWork(piece.id),"ad-artifact");
      view.append(el("span","", "View →"));
      return view;
    }
    // Reuse a pending request across polls that redraw the same accepted evidence.
    function cancelDownloads(all=false) {
      for (const [id,job] of downloads) {
        if (!all && job.save.isConnected) continue;
        downloads.delete(id);
        job.controller.abort();
        job.save.disabled=false;
        job.result.textContent="";
        if (!all) feedback.textContent="Handoff #"+id+" changed or left this page. Check its evidence before saving again.";
      }
    }
    function saveHandoff(item, actions) {
      const id=item.project_id, pending=downloads.get(id);
      const evidence=JSON.stringify([item.revision,item.source?.id,item.source?.version,
        ...["engineering","marketing"].map(team=>item.work[team]?.id)]);
      if (pending && pending.evidence===evidence) {
        actions.append(pending.save,pending.result);
        return;
      }
      const result=message("muted");
      const save=button("Save handoff",async()=>{
        if (save.disabled || disposed || !visible || !save.isConnected || downloads.has(id)) return;
        save.disabled=true;
        result.textContent="Checking the accepted revision…";
        const controller=new AbortController();
        const job={save,result,controller,evidence};
        downloads.set(id,job);
        const here=()=>downloads.get(id)===job && !disposed && visible && save.isConnected;
        const params=new URLSearchParams({project_id:item.project_id,revision:item.revision});
        try {
          const data=await request("/organization/handoff?"+params,undefined,{signal:controller.signal});
          if (!here()) return;
          if (data.project_id!==item.project_id || data.revision!==item.revision ||
              !data.review || !data.work || !data.scope) throw Error();
          const blob=new Blob([JSON.stringify(data,null,2)+"\n"],{type:"application/json"});
          const url=URL.createObjectURL(blob);
          try {
            const copy=link("Download",url);
            copy.download="studio-brief-"+item.project_id+"-review-"+item.revision+".json";
            document.body.append(copy);
            try { copy.click(); } finally { copy.remove(); }
            result.textContent="Local JSON copy requested. Check the source again before reuse.";
          } finally { setTimeout(()=>URL.revokeObjectURL(url),1000); }
        } catch {
          if (here()) result.textContent="Couldn’t save this revision. Refresh and check its evidence.";
        } finally {
          if (downloads.get(id)===job) {
            downloads.delete(id);
            save.disabled=false;
          }
        }
      },actions.childElementCount?"":"primary");
      actions.append(save,result);
    }
    function card(item) {
      const key=item.project_id, phase=item.phase, local=acceptedByAster(item);
      const held=["blocked","paused"].includes(item.status) && phase!=="archived";
      const status=held ? (item.status==="blocked"?"Blocked":"Paused") :
        local ? "Aster accepted privately" : stages[phase];
      const point=el("span","ad-phase",status);
      if (held||item.issue) point.classList.add("ad-warn");
      const id=el("span","ad-id","#"+key);
      const title=el("strong","",item.title);
      const summary=el("summary","",id,title,point);
      const body=el("div","ad-content");
      const rail=el("ol","ad-rail");
      const route=["plan",...(item.track==="marketing"?[]:["engineering"]),
                  ...(item.track==="engineering"?[]:["marketing"]),"owner"];
      const spot=phase==="accepted"?"owner":phase.replace("check_","");
      for (const step of route) {
        const name={plan:"Aster",engineering:"Engineering",marketing:"Marketing",owner:local?"Private use":"You"}[step];
        const mark=el("li",route.indexOf(step)<route.indexOf(spot)?"passed":"",name);
        if (step===spot) mark.setAttribute("aria-current","step");
        rail.append(mark);
      }
      if (phase!=="archived") body.append(rail);
      body.append(el("p","ad-copy",item.body));
      const sourceId=item.source?.id;
      const checked=typeof sourceId==="string" && /^[a-f0-9]{32}$/.test(sourceId);
      if (checked) body.append(link("Source · "+item.source.title,"/?run="+sourceId));
      const closed=["accepted","archived"].includes(phase);
      if (item.issue==="source") body.append(el("p","ad-warn",closed ?
        "The investigation changed or is unavailable. This is a historical record." :
        "The investigation changed or is unavailable. Check its review status in Studio before using this work."));
      if (item.issue==="revision") body.append(el("p","ad-warn",closed ?
        "A newer version exists. This record covers only the work shown here." :
        "Newer work exists. Return this brief to Aster for a fresh review."));
      if (item.update_text!==item.body) {
        const author=peers.get(item.last_author)?.name || (item.last_author?"Studio":"Owner");
        body.append(el("p","ad-last",author+" · "+when(item.updated_at)),el("p","ad-copy",item.update_text));
      }
      for (const team of ["engineering","marketing"]) {
        const view=artifact(item,team);
        if (view) body.append(view);
      }
      if (local) body.append(el("p","muted","Aster accepted this version for private use on "+when(item.local_review.accepted_at)+
        ". No further action is needed. Your separate sign-off enables a local export."+
        (checked && item.work.marketing?" A public edition needs its own review.":"")));
      const actions=el("div","ad-actions");
      if (phase==="accepted" && !item.issue) {
        if (checked && ["marketing","joint"].includes(item.track) && item.work.marketing?.current)
          actions.append(button("Draft from accepted revision",()=>edition(item),"primary"));
        saveHandoff(item,actions);
      }
      if (!closed) {
        if (phase==="owner" && !item.issue) actions.append(
          button(local?"Add owner sign-off":"Review outcome",()=>review(item,"accept"),local?"":"primary"));
        if (item.issue!=="source") actions.append(button("Request changes",()=>review(item,"return")));
        actions.append(button("Close brief",()=>review(item,"archive"),"jump"));
      }
      actions.append(button("History",()=>timeline(item),"jump"));
      body.append(actions);
      if (phase==="accepted" && !item.issue && checked) {
        body.append(el("p","muted",link("Open source in Outreach","/outreach/?run="+sourceId+"&set=new"),
          " to use just the checked investigation. The handoff stays private. Generating drafts uses model calls."));
      }
      const panel=el("details","ad-card",summary,body);
      panel.dataset.brief=key;
      return panel;
    }

    function browse(archive, stack=[], onlyReviews=false) {
      if (history!==archive || reviews!==onlyReviews || cursors.at(-1)!==stack.at(-1)) cancelDownloads(true);
      history=archive;
      reviews=onlyReviews;
      cursors=stack;
      previous=null;
      refresh(true);
    }
    async function refresh(force=false) {
      if (!visible || disposed || (loading&&!force)) return;
      const seq=++epoch;
      loading=true;
      const params=new URLSearchParams();
      if (history) params.set("history","1");
      if (reviews) params.set("reviews","1");
      if (cursors.length) params.set("before",cursors[cursors.length-1]);
      try {
        const data=await request("/organization/studio"+(params.size?"?"+params:""));
        if (disposed||seq!==epoch) return;
        error.textContent="";
        checkDialog?.(data);
        cases?.update(data);
        weekly?.update(data);
        active.setAttribute("aria-pressed",!history&&!reviews);
        previousWork.setAttribute("aria-pressed",history);
        const open=Object.entries(data.counts).reduce((a,[k,v])=>["accepted","archived"].includes(k)?a:a+v,0);
        active.textContent="Open"+(open?" · "+open:"");
        previousWork.textContent="History";
        const signature=JSON.stringify([data.items,data.next_before,history,reviews,cursors]);
        // The moving weekly window updates its own panel. Keep open source details intact.
        const metrics=JSON.stringify([data.counts,{...data.signals,weekly:undefined},data.heads,state.config.enabled]);
        if (previous?.metrics!==metrics) {
          drawHeader(data);
          drawSignals(data);
        }
        side.querySelector(".ad-time").textContent="Read "+when(data.at);
        if (previous?.signature!==signature) {
          const old=new Map([...cards.children].map(c=>[c.dataset.brief,c]));
          let index=0;
          const visible=new Set(data.items.map(item=>String(item.project_id)));
          for (const [id,node] of old) if (!visible.has(id)) node.remove();
          for (const item of data.items) {
            const id=String(item.project_id), prior=old.get(id), fingerprint=JSON.stringify(item);
            let panel=prior;
            if (!panel || fingerprints.get(panel)!==fingerprint) {
              panel=card(item);
              panel.open=prior?.open ?? (index===0 && !history);
              fingerprints.set(panel,fingerprint);
              const focused=prior?.contains(document.activeElement);
              prior?.replaceWith(panel);
              if (focused) panel.querySelector("summary").focus({preventScroll:true});
            }
            if (cards.children[index]!==panel) cards.insertBefore(panel,cards.children[index]||null);
            index++;
          }
          cancelDownloads();
          empty.hidden=!!index;
          empty.textContent=reviews ? "No more owner reviews on this page." : history ? "Closed and accepted briefs will appear here."
            : "No open briefs. Give Aster an outcome, or start with an investigation the Studio has checked.";
          const controls=[];
          if (cursors.length) controls.push(button("Newer",()=>browse(history,cursors.slice(0,-1),reviews)));
          if (data.next_before) controls.push(button("Older",()=>browse(history,[...cursors,data.next_before],reviews)));
          pages.replaceChildren(...controls);
        }
        previous={signature,metrics};
        if (initial) {
          initial=false;
          const source=new URLSearchParams(location.search).get("source");
          if (source!==null) {
            const url=new URL(location.href);
            url.searchParams.delete("source");
            window.history.replaceState(null,"",url);
            composer(source);
          }
        }
      } catch (e) {
        if (seq===epoch&&!disposed) error.textContent="Couldn’t refresh the desk. Check again before acting.";
      } finally {
        if (seq===epoch) loading=false;
      }
    }

    function sheet(title, item=null, preview=false) {
      let verify=0;
      const ticket=++modal;
      const close=button("Close",()=>dialog.close(),"jump");
      const top=el("div","ad-modal-head",el("h2","",title),close);
      top.firstChild.id="ad-modal-title";
      const body=el("div","ad-modal-body"), hint=message("ad-error"), actions=el("div","ad-actions");
      const changed=message("ad-error");
      const guard=el("div","ad-guard",changed);
      guard.hidden=true;
      dialog.replaceChildren(top,guard,body,hint,actions);
      if (!dialog.open) dialog.showModal();
      const current=()=>!disposed&&dialog.open&&modal===ticket;
      let version=state.config.version, changedItem=false, sending=false, retry=null, retryFields, save;
      const allowance=()=>state.config.enabled ? "The team is running. Work can use its current allowance." :
        "The team is stopped. Work will wait.";
      const confirm=button("Use current settings",()=>{
        version=state.config.version;
        checkDialog?.();
      });
      guard.append(confirm);
      const note=el("p","muted",allowance());
      checkDialog=data=>{
        if (!current() || retry || sending) return;
        if (item && data && !changedItem) {
          const attempt=++verify;
          const fresh=data.items.find(i=>i.project_id===item.project_id);
          if (fresh) changedItem=fresh.revision!==item.revision || fresh.issue!==item.issue ||
            acceptedByAster(fresh)!==acceptedByAster(item) ||
            (preview && (fresh.phase!=="accepted" || !fresh.work.marketing?.current ||
             fresh.work.marketing.id!==item.work.marketing.id || fresh.work.marketing.version!==item.work.marketing.version ||
             fresh.source?.id!==item.source.id || fresh.source.version!==item.source.version));
          else {
            // Incoming briefs can move this card off the current page. Only
            // the exact revision, never the page position, invalidates it.
            request("/organization/studio?project_id="+item.project_id).then(reply=>{
              if (!current() || verify!==attempt) return;
              if (reply.items.some(i=>i.project_id===item.project_id)) checkDialog(reply);
              else { changedItem=true; checkDialog(); }
            }).catch(()=>{
              if (!current() || verify!==attempt) return;
              hint.textContent="Could not refresh this brief. Check it again before saving.";
            });
          }
        }
        const changedPlan=!preview && state.config.version!==version;
        if (changedItem || changedPlan) {
          guard.hidden=false;
          confirm.hidden=changedItem;
          changed.textContent=changedItem ? "This brief has changed. Close it and review the latest handoff." :
            "Organization settings changed. "+allowance()+" Review these settings before saving.";
          note.hidden=true;
          if (preview) { body.replaceChildren(); actions.replaceChildren(); hint.textContent=""; }
          if (save) save.disabled=true;
        } else if (!guard.hidden) {
          guard.hidden=true;
          note.hidden=false;
          note.textContent=allowance();
          if (save) save.disabled=!ready;
        }
      };
      let ready=true;
      function enabled(value) {
        ready=value;
        save.disabled=!ready || !guard.hidden;
      }
      function submit(text, payload, reply) {
        save=button(text,async()=>{
          if (!current() || sending || (!retry && !guard.hidden)) return;
          const value=retry || payload();
          if (!value) return;
          const data=retry || {...value,version};
          sending=true;
          const fields=retryFields || [...dialog.querySelectorAll("button, input, textarea, select")].filter(n=>!n.disabled);
          for (const field of fields) field.disabled=true;
          dialog.oncancel=e=>e.preventDefault();
          hint.textContent="Saving…";
          try {
            const result=await act(data);
            if (!current()) return;
            feedback.textContent=reply(result);
            dialog.close();
            browse(false);
          } catch (e) {
            if (current()) {
              if (e.status===409 && item && version===state.config.version) changedItem=true;
              hint.textContent=e.status===409 && (changedItem || version!==state.config.version) ? "" : e.message;
              retry=e.status ? null : data;
              retryFields=retry ? fields : null;
            }
          } finally {
            if (modal===ticket) {
              sending=false;
              dialog.oncancel=null;
              for (const field of fields) field.disabled=!!retry && field!==close && field!==save;
              checkDialog?.();
            }
          }
        },"primary");
        actions.append(save);
        return save;
      }
      function finish(text) {
        // A final receipt remains visible even if polling has already reported the hold.
        verify++;
        checkDialog=null;
        guard.hidden=true;
        body.replaceChildren();
        actions.replaceChildren();
        hint.textContent=text;
      }
      return {body,hint,actions,submit,current,note,enabled,finish,valid:()=>current() && guard.hidden};
    }

    function edition(item) {
      const {body,hint,actions,valid,current,finish}=sheet("Review for Outreach",item,true);
      const path="/organization/edition";
      const target={project_id:item.project_id,revision:item.revision};
      let busy=false;
      function show(result) {
        const {work,edition_id:id,approved_at:at,author,version}=result;
        if (result.project_id!==item.project_id || result.revision!==item.revision ||
            result.run_id!==item.source.id || work?.version!==item.work.marketing.version ||
            !work.title || !work.body || !author || !version || typeof id!=="string" ||
            (id && (!/^[0-9a-f]{32}$/.test(id) || !Number.isSafeInteger(at) || at<=0))) throw Error();
        // Private context stays outside the preview. Only render fields included in the public edition.
        const preview=el("div","ad-proof ad-edition",el("p","eyebrow","Public material · "+work.kind),
          el("strong","",work.title),el("p","ad-copy",work.body));
        for (const [i,frame] of (work.story?.frames||[]).entries())
          preview.append(el("p","muted","Frame "+(i+1)+" · "+frame.scene),el("p","ad-copy",frame.caption));
        for (const source of work.sources||[])
          preview.append(el("p","ad-copy",source.title,el("br",""),source.url));
        const research=link("Checked research ","/?run="+result.run_id);
        research.className="ad-edition-source";
        research.append(el("code","",result.run_id));
        body.replaceChildren(el("p","muted","Private credit · "+author+" · v"+work.version+" · Review #"+item.revision),
          research,preview);
        hint.textContent="";
        actions.replaceChildren();
        const action=id?"withdraw":"approve";
        const change=timing=>load({action,...target,version,...timing,request_id:crypto.randomUUID()});
        if (id) {
          body.prepend(el("p","ad-notice","Approved for Outreach · "+when(at)));
          body.append(el("p","muted","Edition "+id+". Generating drafts uses model calls. Each draft still needs approval."));
          if (result.publish_after) body.append(el("p","muted","Review reminder · "+new Date(result.publish_after*1000).toLocaleString()));
          const open=link("Open edition in Outreach","/outreach/?run="+result.run_id+"&set=new&edition="+id);
          const withdraw=button("Withdraw approval",()=>{
            actions.replaceChildren(button("Keep approval",()=>show(result),"jump"),
              button("Confirm withdrawal",()=>change()));
            hint.textContent="This will put drafts from this edition on hold. Copies already exported stay outside Studio.";
          },"jump");
          actions.append(withdraw,open);
        } else {
          const consent=el("input","");
          consent.type="checkbox";
          consent.autocomplete="off";
          const reminder=el("input","");
          reminder.type="datetime-local";
          const approve=button("Approve for Outreach",()=>{
            if (!consent.checked || !reminder.reportValidity()) return;
            const at=reminder.value ? new Date(reminder.value).getTime()/1000 : 0;
            if (reminder.value && (!Number.isInteger(at) || at<=0 || at>4102444800)) {
              hint.textContent="Choose a valid review time before 2100.";
              return;
            }
            change({publish_after:at});
          },"primary");
          approve.disabled=true;
          consent.onchange=()=>{approve.disabled=!consent.checked;};
          body.append(el("p","muted","Only the public material in the box and the checked research go to Outreach. Approval uses no model calls and posts nothing."),
            label("Review reminder · optional, local time",reminder),
            el("label","ad-consent",consent,"I reviewed this material and cleared it for public use."));
          actions.append(approve);
        }
      }
      async function load(command) {
        if (busy || !valid()) return;
        busy=true;
        actions.replaceChildren();
        for (const input of body.querySelectorAll("input")) input.disabled=true;
        hint.textContent=command?"Saving your decision…":"Checking the accepted revision…";
        const controller=new AbortController();
        const timeout=setTimeout(()=>controller.abort(),15000);
        try {
          const result=await request(command?path:path+"?"+new URLSearchParams(target),command,{signal:controller.signal});
          if (!current()) return;
          if (result.unavailable) {
            if (command?.action!=="withdraw" || result.edition_id!=="" || result.project_id!==target.project_id ||
                result.revision!==target.revision || result.run_id!==item.source.id) throw Error();
            finish("Approval withdrawn. Source unavailable.");
            refresh(true);
            return;
          }
          if (!valid()) return;
          if (command && Boolean(result.edition_id)!==(command.action==="approve")) throw Error();
          show(result);
          if (command?.action==="withdraw") hint.textContent="Approval withdrawn.";
        } catch (e) {
          if (!valid()) return;
          body.replaceChildren();
          const retry=command && (!e.status || e.status>=500);
          hint.textContent=retry ? "Couldn’t confirm your decision. Retry the same request or reopen this review." :
            e.status===409 ? "This revision changed. Check the current preview before continuing." :
            e.status ? e.message : "Couldn’t verify this revision. Check the preview again.";
          actions.replaceChildren(button(retry?"Retry decision":"Reload preview",()=>load(retry?command:undefined)));
        } finally {
          clearTimeout(timeout);
          busy=false;
        }
      }
      load();
    }

    function composer(wanted=null) {
      const {body,submit,current,note,enabled}=sheet("Brief Aster");
      const title=el("textarea","ad-title"), goal=el("textarea","");
      title.rows=2;
      title.required=goal.required=true;
      title.maxLength=125;
      title.placeholder="Name this brief";
      goal.maxLength=1200;
      goal.rows=4;
      goal.placeholder="What should the team bring back? Include what would convince you.";
      const track=el("select","");
      for (const [key,text] of [["engineering","Engineering"],["joint","Engineering, then Marketing"],["marketing","Marketing"]]) {
        const option=el("option","",text);
        option.value=key;
        track.append(option);
      }
      const route=el("p","muted");
      const directions={
        joint:"Aster checks the evidence before Marketing drafts a public explanation.",
        engineering:"Aster reviews the finding, experiment or proposed change.",
        marketing:"Aster reviews a draft for the audience you specify."
      };
      track.onchange=()=>{route.textContent=directions[track.value];};
      track.onchange();
      const sourceBox=el("div","ad-picker");
      body.append(label("Title",title),label("Outcome",goal),label("Team",track),route,sourceBox,note);
      let selected=null, blocked=false, fetchID=0, autoTitle=null;
      title.oninput=()=>{autoTitle=null;};
      submit("Save brief",()=>{
        if (blocked || !title.reportValidity() || !goal.reportValidity()) return;
        const data={action:"brief",title:title.value.trim(),body:goal.value.trim(),track:track.value};
        if (selected) Object.assign(data,{source_id:selected.id,source_version:selected.version});
        return data;
      },result=>"Saved brief #"+result.project_id+" for Aster.");
      function reset() {
        fetchID++;
        selected=null;
        if (title.value===autoTitle) title.value="";
        autoTitle=null;
        blocked=false;
        enabled(true);
        sourceBox.replaceChildren(button("Attach a checked investigation",()=>load(),"jump"));
      }
      function choose(row) {
        if (!current()) return;
        fetchID++;
        selected=row;
        blocked=false;
        enabled(true);
        if (!title.value && row.title.length<=title.maxLength) title.value=autoTitle=row.title;
        sourceBox.replaceChildren(el("p","eyebrow","Checked source"),el("strong","",row.title),
          el("div","muted",citation(row)),button("Remove source",reset,"jump"));
      }
      async function load(id=null, stack=[]) {
        const token=++fetchID;
        blocked=true;
        enabled(false);
        sourceBox.replaceChildren(el("p","muted","Checking investigation availability…"));
        const params=new URLSearchParams();
        if (id!==null) params.set("run_id",id);
        else if (stack.length) params.set("before",stack[stack.length-1]);
        try {
          const data=await request("/organization/sources"+(params.size?"?"+params:""));
          if (!current() || token!==fetchID) return;
          if (id!==null && data.items.length===1 && data.items[0].id===id) return choose(data.items[0]);
          sourceBox.replaceChildren();
          if (id!==null) {
            sourceBox.append(el("p","ad-warn","This investigation is unavailable for team use. Select another source or continue without it."),
              button("Choose another",()=>load(),"jump"));
          } else {
            sourceBox.append(el("p","muted","Only reviewed public evidence is available. Service readings and private sources stay out."));
            if (!data.items.length) sourceBox.append(el("p","","No eligible investigations on this page."));
            for (const item of data.items) {
              const option=button(item.title,()=>choose(item),"ad-source");
              const reference=el("small","muted",citation(item));
              reference.setAttribute("aria-hidden","true");
              option.append(reference);
              option.title=item.id;
              option.setAttribute("aria-description",when(item.at)+" · "+item.id);
              sourceBox.append(option);
            }
            if (stack.length) sourceBox.append(button("Newer",()=>load(null,stack.slice(0,-1)),"jump"));
            if (data.next_before) sourceBox.append(button("Older",()=>load(null,[...stack,data.next_before]),"jump"));
          }
        } catch (e) {
          if (!current() || token!==fetchID) return;
          sourceBox.replaceChildren(el("p","ad-warn","Could not check the source."),
            button("Retry",()=>load(id,stack),"jump"));
        }
        sourceBox.append(button("Continue without source",reset,"jump"));
      }
      if (wanted===null) reset();
      else load(wanted);
      title.focus({preventScroll:true});
    }

    function review(item,decision) {
      const local=acceptedByAster(item);
      const names={accept:local?"Add owner sign-off":"Review outcome",return:"Request changes",archive:"Close brief"};
      const {body,submit,current,hint,note:mode,enabled}=sheet(names[decision],item);
      body.append(el("h3","",item.title));
      const note=el("textarea","");
      note.required=true;
      note.maxLength=1200;
      if (decision==="return") {
        body.append(label("What should change?",note),el("p","muted","Aster will review your feedback with the previous versions."),mode);
        note.focus();
      } else if (decision==="archive") {
        body.append(el("p","","This ends the assignment. You can still read its history and previous work."));
      }
      const descriptions={accept:"Accepted for local use.",return:"Returned to Aster.",archive:"Closed. History preserved."};
      submit(decision==="accept"?(local?"Sign off as owner":"Accept locally"):names[decision],()=>{
        if (decision==="return"&&!note.reportValidity()) return;
        return {action:"review_brief",decision,project_id:item.project_id,revision:item.revision,
                ...(decision==="return"?{body:note.value.trim()}:{})};
      },()=>descriptions[decision]);
      if (decision!=="accept") return;
      enabled(false);
      body.append(el("p","",item.update_text),el("p","muted",local ?
        "Aster already accepted this work for private use. Your sign-off enables local export. It cannot publish, deploy or transfer funds." :
        "Accepting records your review here. It cannot post, deploy or transfer funds."));
      const work=Object.values(item.work).filter(Boolean);
      Promise.all(work.map(async piece=>{
        const reply=await request("/organization/work?history="+piece.id);
        const record=reply.items.find(v=>v.id===piece.id);
        if (!record) throw Error("Missing work");
        return record;
      })).then(rows=>{
        if (!current()) return;
        for (const w of rows) {
          const block=el("div","ad-proof",el("p","eyebrow",w.name+" · v"+w.version),
            el("strong","",w.title),el("p","ad-copy",w.body));
          if (w.output) block.append(el("pre","",w.output));
          if (w.source_code) block.append(el("details","",el("summary","","View code"),el("pre","",w.source_code)));
          for (const frame of w.story?.frames||[]) block.append(el("p","ad-copy",frame.caption));
          body.append(block);
        }
        enabled(rows.length>0);
      }).catch(()=>{if(current()) hint.textContent="Could not load the exact revisions. Reopen this review.";});
    }

    function timeline(item) {
      const {body,hint,current}=sheet("Brief history");
      body.append(el("h3","",item.title));
      async function load(before) {
        const path="/organization/projects?manager_id=coordinator&project_id="+item.project_id;
        try {
          const reply=await request(path+(before?"&before="+before:""));
          if (!current()) return;
          const page=reply.items[0];
          for (const u of page.updates) {
            const name=(u.kind==="create"||u.member_id==="studio"&&u.kind==="update")?"Owner":u.name;
            const block=el("div","ad-proof",el("p","eyebrow",name+" · "+when(u.created_at)),el("p","ad-copy",u.body));
            const local=u.member_id==="coordinator" && item.local_history?.find(r=>r.revision===u.id);
            if (local) {
              const works=[local.engineering_work,local.marketing_work].filter(Boolean).map(id=>"Work #"+id);
              block.append(el("p","muted","Aster accepted "+works.join(" and ")+" for private use · "+when(local.accepted_at)));
            }
            if (u.work_id) block.append(button("View "+u.work_title+" · v"+u.work_version,()=>{
              dialog.close();
              openWork(u.work_id);
            },"jump"));
            body.append(block);
          }
          if (page.next_update_before) {
            const older=button("Earlier updates",()=>{older.remove();load(page.next_update_before);});
            body.append(older);
          }
        } catch (e) {
          if (current()) hint.textContent="Could not load project history. Reopen the brief to try again.";
        }
      }
      load();
    }

    return {
      update(data) {
        visible=true;
        state=data;
        checkDialog?.();
        peers=new Map(data.members.map(m=>[m.id,m]));
        refresh();
      },
      hide() {
        if (!visible) return;
        cases?.hide();
        weekly?.hide();
        cancelDownloads(true);
        visible=false; epoch++; loading=false;
        if (dialog.open) dialog.close();
      },
      destroy() {
        cases?.destroy();
        weekly?.destroy();
        cancelDownloads(true);
        disposed=true; epoch++; modal++;
        if (dialog.open) dialog.close();
        dialog.replaceChildren();
        host.replaceChildren();
        previous=state=peers=checkDialog=null;
      }
    };
  }
  window.AsterDesk={mount};
})();
