import {node,showProgress,elementPlacement,button as control,authoredDisplayName,exactKeyLabels} from "./ui.js";

// A deliberately small MCP Apps host. The relay is the only frame Studio
// talks to. The view never receives a workspace handle or a transport.
const version="2026-01-26",sandbox="ui/notifications/sandbox-";
const rules={permissions:{},csp:{connectDomains:[],resourceDomains:[],frameDomains:[],baseUriDomains:[]}};
const object=x=>x!==null&&typeof x==="object"&&Object.getPrototypeOf(x)===Object.prototype;
const validId=x=>Number.isSafeInteger(x)||(typeof x==="string"&&x.length<=256);

// postMessage also accepts graphs, typed arrays and other non-JSON values.
// Neither side of the bridge may silently round an integer or lose a field.
function valid(value,depth=0,seen=new WeakSet()){
  if(depth>40||JSON.isRawJSON?.(value))return false;
  if(value===null||typeof value==="boolean"||typeof value==="string")return true;
  if(typeof value==="number")return Number.isFinite(value)&&(!Number.isInteger(value)||Number.isSafeInteger(value));
  if(typeof value!=="object"||seen.has(value))return false;
  seen.add(value);
  if(Array.isArray(value)){
    if(value.length!==Object.keys(value).length)return false;
    for(let i=0;i<value.length;i++)if(!Object.hasOwn(value,i)||!valid(value[i],depth+1,seen))return false;
    return true;
  }
  return object(value)&&Object.values(value).every(v=>valid(v,depth+1,seen));
}
function result(item){
  const payload={content:[{type:"text",text:item.summary}]};
  if(item.data!=null)payload.structuredContent=item.data;
  return valid(payload)?payload:null;
}

function mountView(slot,{resource,tool,title,request,active,ready,failed,paused}){
  const saved=Object.hasOwn(resource,"summary"),preview=saved?result(resource):null;
  // Only an explicitly opened private form can propose one of its own calls.
  const schema=tool&&{name:tool.name,title:tool.title||tool.name,inputSchema:tool.inputSchema};
  if((schema&&!valid(schema))||(saved&&!preview)){
    failed(schema?"Use the standard Studio form to keep the exact values.":
      "Return to the Studio result to see the exact values.");
    return;
  }
  const frame=document.createElement("iframe");
  frame.className="ap-view-frame";
  frame.title=title;
  frame.referrerPolicy="no-referrer";
  frame.credentialless=true;
  // The additional HTTP sandbox on the relay denies same-origin privileges
  // and propagates into its child. Never send HTML to a non-opaque document.
  frame.sandbox="allow-scripts allow-same-origin";
  frame.src="/app-sandbox.html";
  let phase="relay",waiting=false;
  const live=()=>phase!=="closed"&&frame.isConnected&&active();
  const send=body=>frame.contentWindow?.postMessage({jsonrpc:"2.0",...body},"*");
  const notify=(method,params)=>send({method,params});
  const visibility=(enter=false)=>notify(sandbox+"visibility",{paused:paused(),...(enter&&{enter})});
  const size=()=>({containerDimensions:{width:frame.clientWidth,height:frame.clientHeight}});
  const observer=new ResizeObserver(()=>{
    if(phase==="ready"&&live())notify("ui/notifications/host-context-changed",size());
  });
  const timeout=setTimeout(()=>{
    if(!live())return;
    close();failed();
  },10000);

  function close(){
    if(phase==="closed")return;
    if(phase==="ready")send({id:"studio-close",method:"ui/resource-teardown",params:{}});
    phase="closed";
    clearTimeout(timeout);
    observer.disconnect();
    removeEventListener("message",receive);
    frame.remove();
  }
  async function receive(event){
    if(!live()||event.source!==frame.contentWindow||event.origin!=="null"||event.ports.length)return;
    const packet=event.data;
    if(!object(packet)||packet.jsonrpc!=="2.0")return;
    const {method,id,params}=packet;
    if(typeof method!=="string")return;
    const answer=result=>send({id,result});
    const deny=(code=-32601,message="This action is unavailable here.")=>send({id,error:{code,message}});
    if(method===sandbox+"proxy-ready"&&phase==="relay"&&id===undefined){
      phase="start";
      notify(sandbox+"resource-ready",{...rules,html:resource.html,paused:paused()});
      return;
    }
    if(method==="ui/initialize"&&phase==="start"&&validId(id)){
      if(params?.protocolVersion!==version||!object(params.appCapabilities)){
        deny(-32602,"Unsupported app version.");close();failed();return;
      }
      phase="initialize";
      const hostContext={theme:"dark",displayMode:"inline",availableDisplayModes:["inline"],
        platform:"web",...size()};
      if(schema)hostContext.toolInfo={tool:schema};
      answer({protocolVersion:version,hostInfo:{name:"Studio",version:"1"},
        hostCapabilities:{sandbox:rules,...(schema?{serverTools:{}}:{})},hostContext});
      return;
    }
    if(method==="ui/notifications/initialized"&&id===undefined&&phase==="initialize"){
      phase="ready";
      clearTimeout(timeout);
      observer.observe(frame);
      // Reconcile focus changes which arrived while the document loaded.
      visibility();
      // A blank form starts empty. A saved result reopens without the
      // original caller's arguments, even in that caller's own conversation.
      notify("ui/notifications/tool-input",{arguments:{}});
      if(preview)notify("ui/notifications/tool-result",preview);
      ready();
      return;
    }
    if(!validId(id)||phase!=="ready")return;
    if(method==="ping")return answer({});
    if(method==="ui/request-display-mode")return answer({mode:"inline"});
    if(!schema)return deny();
    if(method==="tools/list")return answer({tools:[schema]});
    if(method!=="tools/call"||waiting||params?.name!==schema.name)return deny();
    const args=Object.hasOwn(params,"arguments")?params.arguments:{};
    if(!object(args)||!valid(args)||new TextEncoder().encode(JSON.stringify(args)).length>24000)
      return deny(-32602,"Use valid JSON inputs with exact values.");
    waiting=true;
    try{
      const outcome=await request(args);
      if(!live())return;
      if(outcome===null)return deny(-32000,"The user went back without sending.");
      if(outcome?.refused)return deny(-32003,"Studio declined this request. Check the form.");
      const item=outcome?.item;
      if(item?.state==="succeeded"){
        const payload=result(item);
        return payload?answer(payload):deny(-32001,"Check the private result in Studio for exact values.");
      }
      if(item?.state==="failed")
        return answer({isError:true,content:[{type:"text",text:"The operation failed."}]});
      if(item?.state==="withheld")return deny(-32002,"This result is unavailable. Check the private receipt in Studio.");
      deny(-32001,"The outcome is unconfirmed. Check the private receipt in Studio.");
    }catch{
      if(live())deny(-32001,"Check the private result in Studio before trying again.");
    }finally{waiting=false;}
  }
  addEventListener("message",receive);
  slot.append(frame);
  return {close,visibility};
}

const button=(text,press,style="")=>control(text,press,"ap-btn "+style);
const hint=text=>node("p","ap-hint",text);
const caption=text=>node("strong","ap-title",text);
function details(args,tool){
  const fields=node("dl","ap-view-fields");
  const keys=exactKeyLabels(Object.keys(args));
  for(const [key,value] of Object.entries(args)){
    const label=tool.inputSchema.properties?.[key]?.title;
    const title=typeof label==="string"&&label!==key?authoredDisplayName(label):"";
    const exact=keys.get(key),term=node("dt","",title||exact);
    if(title){const mark=node("code","",exact);mark.dir="ltr";term.append(mark);}
    fields.append(term,node("dd","",JSON.stringify(value,null,2)));
  }
  return fields.childElementCount?fields:hint("No input fields.");
}

// All approval controls live in Studio, outside the provider's document.
// The caller owns the request ID, deduplication and private receipt.
export function present({main,bar,resource,tool,source,active,submit,recheck,receipt,restoreControlFocus,exit}){
  const identity=node("div","ap-view-identity");
  const context=hint(tool?"Private form · Review in Studio before sending.":"Saved result · Only you see this view.");
  identity.append(caption(source),context);
  const slot=node("div","ap-view-slot"),note=hint("");
  showProgress(note,"Opening interactive view…","Still opening the view…");
  const banner=node("div","ap-view-banner");
  banner.setAttribute("role","status");
  main.append(identity,note,slot);
  let respond,closed=false,suspended=false,answer=tool?null:resource.summary;
  const summary=node("div","ap-view-summary");
  const live=()=>!closed&&active();
  function done(){
    note.remove();
    slot.classList.add("ap-view-ready");
    // Give Tab a Studio destination after the frame, even while it resumes.
    slot.append(button("Leave interactive view",exit,"ap-view-back"));
  }
  function failed(reason){
    summary.remove();slot.remove();
    note.textContent=reason||"The interactive view didn’t open. The standard view is still available.";
    bar.replaceChildren(button("Back to Studio",exit));
  }
  const paused=()=>slot.hidden||slot.inert||suspended;
  const view=mountView(slot,{resource,tool,title:"App from "+source,request,active:live,ready:done,failed,paused});
  function updateView(hidden=slot.hidden){
    slot.hidden=hidden;
    view?.visibility();
  }
  main.classList.add("ap-view");
  // An input in a nested document can focus itself even when the host
  // frame is inert. The relay also pauses the provider document while
  // someone edits elsewhere, including during startup and late replies.
  function protectEditor(){
    const field=document.activeElement;
    if(live()&&slot.isConnected&&!slot.hidden&&!slot.inert&&field?.matches("input,textarea,select,[contenteditable=true]")&&
       !main.contains(field)&&!bar.contains(field))pause();
  }
  // A suspended frame still receives its reply. Some browsers let a
  // nested result take focus even through a hidden ancestor. Restore only
  // the control it displaced, never a later choice or a different window.
  function protectHost({target,relatedTarget}){
    if(relatedTarget||!paused())return;
    queueMicrotask(()=>{
      if(live()&&paused()&&slot.contains(document.activeElement)&&
         document.hasFocus()&&target.isConnected)target.focus({preventScroll:true});
    });
  }
  document.addEventListener("focusout",protectHost);
  document.addEventListener("focusin",protectEditor);
  protectEditor();
  function focusFeedback(target,reveal){
    if(!target||!target.getClientRects().length)return;
    if(document.activeElement!==target)restoreControlFocus(target,reveal);
    if(reveal&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
  }
  function suspend(){
    if(!live()||suspended)return;
    const prior=document.activeElement,owned=main.contains(prior)||bar.contains(prior);
    const reveal=owned&&elementPlacement(prior)?.full;
    suspended=true;
    updateView();
    // Keep the private frame mounted but out of layout. An unrelated
    // snapshot must never restore these inputs or dispatch a request.
    main.classList.add("ap-view-paused");
    const controls=Array.from(bar.childNodes);
    const notice=node("div","ap-view-summary ap-recheck");
    const message=hint("");
    message.setAttribute("role","status");
    notice.append(caption("Form paused"),message);
    main.append(notice);
    const retry=button("Try again",async()=>{
      if(!live()||retry.disabled)return;
      let follows=document.activeElement===retry;
      const wasVisible=follows&&elementPlacement(retry)?.full,moved=()=>{follows=false;};
      showProgress(message,"Checking access…","Still checking access. Nothing will be sent.",{announce:false});
      if(follows){
        message.tabIndex=-1;focusFeedback(message,wasVisible);
        follows=document.activeElement===message;
        if(follows)message.addEventListener("blur",moved,{once:true});
      }
      retry.disabled=true;
      const pane=main.parentElement,reading=pane.scrollTop,actions=bar.scrollTop;
      let checked;
      try{checked=await recheck();}
      finally{message.removeEventListener("blur",moved);}
      if(!live())return;
      const focused=document.activeElement===message,stayed=follows&&focused;
      const visible=focused&&elementPlacement(message)?.full;
      const show=wasVisible&&pane.scrollTop===reading&&bar.scrollTop===actions;
      if(!checked){wait();if(stayed)focusFeedback(retry,show);return;}
      suspended=false;
      updateView();
      main.classList.remove("ap-view-paused");
      notice.remove();
      bar.replaceChildren(...controls);
      protectEditor();
      // Recovery removes even a deliberately re-focused status. Only that
      // actually removed focus gets the current, non-dispatching target.
      if(focused&&[message,document.body].includes(document.activeElement)){
        const target=main.querySelector(".ap-view-review strong")||bar.querySelector("button")||
          main.querySelector(".ap-view-summary button")||slot.querySelector("iframe");
        focusFeedback(target,stayed?show:visible);
      }
    },"ap-primary");
    function wait(){
      message.textContent="Couldn’t check access. Your edits are still here. Try again to check access without sending.";
      retry.disabled=false;
    }
    bar.replaceChildren(button("Back to Studio",exit),retry);
    wait();
    if(owned&&[prior,document.body].includes(document.activeElement)&&!prior.getClientRects().length)
      focusFeedback(retry,reveal);
  }
  function request(args){
    if(paused())return;
    return new Promise(resolve=>{
      respond=resolve;
      const focused=slot.contains(document.activeElement);
      const review=node("div","ap-view-review");
      const title=caption("Review private request");
      title.tabIndex=-1;
      review.append(title,hint("Send to "+source+" · "+tool.name),
        details(args,tool),hint("Only these inputs go to the provider. Nothing is posted to chat."));
      // Preserve the form and its place while Studio asks for consent.
      updateView(true);
      main.append(review);
      const edit=button("Go back",()=>finish(null));
      const run=button("Run privately",async()=>{
        if(!live()||run.disabled||suspended)return;
        // Disabling a focused button sends focus to the document body.
        // Keep it on the status unless the user moves on while waiting.
        const reveal=document.activeElement===run&&elementPlacement(run)?.full;
        showProgress(banner,"Sending…","Still waiting. Check My results if you leave.",{announce:false});
        if(document.activeElement===run){
          banner.tabIndex=-1;
          focusFeedback(banner,reveal);
        }
        edit.disabled=run.disabled=true;
        const result=await submit(args);
        if(!live())return;
        if(result?.suspended){
          edit.disabled=run.disabled=false;
          suspend();
          banner.replaceChildren();
          return;
        }
        finish(result);
      },"ap-primary");
      const actions=node("div","ap-actions");
      actions.append(edit,run);banner.replaceChildren();bar.replaceChildren(actions,banner);
      if(focused)title.focus({preventScroll:true});
      review.scrollIntoView({block:"nearest"});
      function finish(outcome){
        if(!live()||!respond)return;
        respond=null;
        const focus=document.activeElement;
        const restore=bar.contains(focus)||review.contains(focus);
        const moved=focus&&focus!==document.body&&!restore;
        review.remove();bar.replaceChildren();
        if(outcome){
          const {item,requestId,refused}=outcome;
          const saved=item?.state==="succeeded";
          const status=saved?"Saved to My results":refused?"Request declined. Check the form.":
            item?.state==="failed"?"Request failed":item?.state==="withheld"?
            "Result unavailable":"No confirmation yet";
          banner.textContent=status;
          bar.append(banner);
          if(requestId){
            const open=button(saved?"Open private result":"Check receipt",()=>receipt(requestId),saved?"":"ap-primary");
            bar.append(open);
            if(restore)open.focus({preventScroll:true});
          }
          // Always deliver the provider's reply. After an uncertain response
          // only the original receipt can settle this operation.
          answer=saved?item.summary:null;
          const blocked=!saved&&!refused;
          if(blocked||moved)pause(blocked,item?.state);
          else updateView(false);
        }else updateView(false);
        if(restore&&!outcome?.requestId)slot.querySelector("iframe")?.focus({preventScroll:true});
        resolve(outcome);
      }
    });
  }
  function pause(blocked=false,state){
    // Keep the frame sized during temporary pauses. A blocked result
    // stays out of layout and has no return control.
    slot.inert=true;
    updateView(blocked);
    if(blocked)slot.querySelector("iframe")?.setAttribute("tabindex","-1");
    const before=context.textContent;
    if(tool)context.textContent="Private request · "+(tool.title||tool.name);
    const title=blocked?banner:caption(answer?"Result ready":"Private form");
    const text=answer||(!blocked?"Return to the app to continue without losing your place.":
      state==="withheld"?"Studio can’t show this result. Checking the receipt won’t send another request.":
      state==="failed"?"You can open the receipt to review the outcome.":
      "The request may have finished. Checking its receipt won’t send it again.");
    summary.replaceChildren(title,node("p","",text));
    if(!blocked)summary.append(button("Return to app",()=>{
      summary.remove();
      context.textContent=before;
      slot.inert=false;
      // Enter the mounted frame first. The relay must still own focus
      // when it resumes the form, or a newer choice wins.
      const frame=slot.querySelector("iframe");
      if(frame)restoreControlFocus(frame,false);
      view?.visibility(true);
    }));
    main.append(summary);
  }
  function stop(){
    closed=true;
    document.removeEventListener("focusout",protectHost);
    document.removeEventListener("focusin",protectEditor);
    respond?.(null);
    view?.close();
    main.classList.remove("ap-view","ap-view-paused");
  }
  return {close:stop,suspend};
}
