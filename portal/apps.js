// The shell owns the session and chat. Everything below is native UI over the
// same authorized operations a headless client sees. No server-supplied markup.
import {node} from "./ui.js";

const symbols={
  back:"M15 5l-7 7 7 7",close:"M6 6l12 12M6 18 18 6",
  expand:"M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6",
  restore:"M10 4v6H4m16 0h-6V4m0 16v-6h6M4 14h6v6",
  pin:"M14 3l7 7-4 1-4 5-1 4-8-8 4-1 5-4zM8 16l-5 5",
  search:"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6",
  lock:"M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3m-4 4v3",
  next:"M9 5l7 7-7 7",ok:"M4 12l5 5L20 6"
};
function icon(name){
  const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg"),path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");
  svg.setAttribute("aria-hidden","true");
  path.setAttribute("d",symbols[name]);svg.append(path);return svg;
}
function button(text,run,cls=""){
  const b=node("button","ap-btn "+cls,text);
  b.type="button";b.onclick=run;return b;
}
function toolButton(name,label,run){
  const b=button("",run,"ap-icon");
  b.title=label;b.ariaLabel=label;b.append(icon(name));return b;
}
const div=(cls,...children)=>{
  const el=node("div","ap-"+cls);el.append(...children);return el;
};
const hint=text=>node("p","ap-hint",text);
const heading=text=>node("h3","ap-title",text);
const line=(...items)=>items.filter(Boolean).join(" · ");
const label=text=>String(text).replaceAll("_"," ").replace(/^\w/,s=>s.toUpperCase());
const id=()=>crypto.randomUUID();
const identity=app=>({app:app.id,revision:app.revision});
const when=time=>time?new Date(time*1000).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}):"";
const logo=name=>node("span","ap-mark",Array.from(name.trim()||"A")[0].toUpperCase());
const stateName={succeeded:"Saved",unconfirmed:"Unconfirmed",withheld:"Withheld",failed:"Failed"};
function status(text=""){
  const el=hint(text);el.setAttribute("role","status");return el;
}
function row(title,subtitle,run,name){
  const b=button("",run,"ap-row");
  if(name)b.append(logo(name));
  const copy=node("span","ap-copy");
  copy.append(node("strong","",title),node("small","",subtitle));
  b.append(copy,icon("next"));return b;
}
function resultBody(result){
  const body=div("result",node("p","ap-answer",result.summary));
  const data=result.data;
  if(!data||typeof data!=="object"||!Object.keys(data).length)return body;
  // Bound the native preview even for many tiny or deeply nested values.
  // The original structured result remains available without another call.
  let remaining=200;
  function render(value,depth=0){
    if(value===null)return node("span","ap-empty","Not provided");
    if(value==="")return node("span","ap-empty","Empty text");
    if(typeof value==="boolean")return value?"Yes":"No";
    if(typeof value!=="object")return String(value);
    const array=Array.isArray(value),entries=Object.entries(value);
    if(!entries.length)return node("span","ap-empty",array?"No items":"No fields");
    if(depth>=6||entries.length>remaining)return node("span","ap-empty","See JSON for details");
    remaining-=entries.length;
    if(array){
      const records=value.some(v=>v&&typeof v==="object");
      const list=node("ul",records?"ap-records":"ap-items");
      for(const item of value){
        const row=node("li");row.append(render(item,depth+1));list.append(row);
      }
      return list;
    }
    const values=node("dl","ap-values");
    for(const [key,item] of entries){
      if(!depth&&result.choices&&Array.isArray(item)&&item.length===result.choices.length&&
        item.every((v,i)=>v===result.choices[i]))continue;
      const detail=node("dd");
      detail.append(render(item,depth+1));
      values.append(node("dt","",label(key)),detail);
    }
    return values;
  }
  const values=render(data);
  if(values.matches("dl:empty"))return body;
  const raw=node("details","ap-json");
  const summary=node("summary","","View JSON");
  summary.dataset.returnKey="view-json";
  raw.append(summary);
  raw.ontoggle=()=>{
    if(raw.open&&!raw.querySelector("pre"))raw.append(node("pre","",JSON.stringify(data,null,2)));
  };
  body.append(values,raw);
  return body;
}

// Render ordinary object schemas. Omit untouched optional inputs. An enum
// option's value is its index, so false, 0, null and strings stay distinct.
function field(schema,required){
  if(!schema||typeof schema!=="object")return;
  const options=(schema.anyOf||schema.oneOf)?.filter(v=>v.type!=="null");
  if(options?.length===1)schema={...schema,...options[0]};
  const type=Array.isArray(schema.type)?schema.type.filter(v=>v!=="null"): [schema.type];
  const kind=type.length===1?type[0]:null;
  const choices=schema.enum??(Object.hasOwn(schema,"const")?[schema.const]:kind==="boolean"?[true,false]:null);
  if(Array.isArray(choices)&&choices.length&&choices.every(v=>v===null||["string","boolean","number"].includes(typeof v))){
    const input=node("select");
    input.append(new Option(required?"Choose…":"Use default",""));
    choices.forEach((v,i)=>input.append(new Option(String(v),String(i))));
    const index=choices.length===1&&required?0:choices.indexOf(schema.default);
    if(index>=0)input.value=String(index);
    return {input,value:()=>input.value===""?undefined:choices[Number(input.value)]};
  }
  if(!["string","integer","number"].includes(kind))return;
  const input=node("input");
  input.type=kind==="string"?"text":"number";
  if(kind!=="string"){
    input.step=kind==="integer"?"1":"any";
    if(Number.isFinite(schema.minimum))input.min=schema.minimum;
    if(Number.isFinite(schema.maximum))input.max=schema.maximum;
  }
  if(schema.default!=null)input.value=String(schema.default);
  input.addEventListener("input",()=>{
    const length=Array.from(input.value).length;
    input.setCustomValidity(kind==="integer"&&length&&!Number.isSafeInteger(input.valueAsNumber)?"Enter a whole number within the supported range.":
      kind==="string"&&length&&length<schema.minLength?"Use at least "+schema.minLength+" characters.":
      kind==="string"&&length>schema.maxLength?"Use at most "+schema.maxLength+" characters.":"");
  });
  return {input,value:()=>input.value===""?undefined:kind==="string"?input.value:input.valueAsNumber};
}
function operationForm(app,tool,draft,submit){
  const schema=tool.inputSchema||{},required=new Set(schema.required||[]);
  const form=node("form","ap-form"),controls=[];
  form.autocomplete="off";form.onsubmit=e=>e.preventDefault();
  form.append(heading(tool.title||label(tool.name)));
  if(tool.description)form.append(hint(tool.description));
  let supported=schema.type==="object"&&[...required].every(k=>Object.hasOwn(schema.properties||{},k));
  for(const [key,s] of Object.entries(schema.properties||{})){
    const needed=required.has(key),entry=field(s,needed);
    const title=s?.title||label(key);
    if(!entry){
      if(needed)supported=false;
      else form.append(hint(title+" is optional and will be omitted."));
      continue;
    }
    const wrap=node("label","ap-field",title),input=entry.input;
    if(!needed)wrap.append(node("small","","Optional"));
    input.required=needed;input.ariaLabel=title;input.dataset.returnKey="field:"+key;
    if(draft.has(key)){
      input.value=draft.get(key);
      input.dispatchEvent(new Event("input"));
    }
    input.oninput=()=>draft.set(key,input.value);
    wrap.append(input);
    if(s.description)wrap.append(node("small","ap-detail",s.description));
    form.append(wrap);controls.push([key,entry]);
  }
  if(!supported){
    form.append(hint("This operation needs an input that Studio can’t display yet."));
    return {form};
  }
  const run=button("Run privately",null,"ap-primary");
  form.id="app-inputs-"+id();
  run.type="submit";run.setAttribute("form",form.id);
  const notice=hint(controls.length?"Only these inputs go to "+app.provider+". Your chat stays here.":
    "This sends a request with no inputs to "+app.provider+".");
  form.append(div("consent",icon("lock"),notice));
  form.onsubmit=e=>{
    e.preventDefault();
    const args=Object.create(null);
    for(const [key,entry] of controls){
      const value=entry.value();
      if(value!==undefined)args[key]=value;
    }
    submit(args,run);
  };
  return {form,run};
}

// One controller per authenticated shell. Closing a view retains only local
// input drafts and in-flight identities. A session change clears them all.
export function createApps(host){
  const frame=div("panel"),top=div("top"),body=div("scroll"),main=div("content");
  const tabs=div("tabs"),bar=div("bar");
  frame.setAttribute("role","region");frame.ariaLabel="Apps";
  body.append(main);frame.append(top,tabs,body,bar);host.root.replaceChildren(frame);
  const stack=[],drafts=new Map(),calls=new Map(),sends=new Map(),votes=new Map();
  const cards=new Map();
  let session=0,serial=0,pinRead=0,accessRead=0,origin,expanded=false,timer,pruning=false;
  const current=()=>stack.at(-1);
  const valid=o=>!document.hidden&&(!host.current||host.current(o));
  const live=token=>token===serial&&!!current()&&valid(origin);
  const message=e=>e?.status>=400&&e.status<500?e.message:"Couldn’t load this right now. Check your connection and try again.";
  const definite=e=>e?.status>=400&&e.status<500&&e.status!==408;
  const scoped=(app,tool)=>[app.id,app.revision,tool.name,tool.version];
  function recoverFocus(control){
    if(document.activeElement===document.body&&control?.isConnected&&!document.hidden)
      control.focus({preventScroll:true});
  }
  function close(){
    if(!stack.length)return;
    serial++;clearTimeout(timer);stack.length=0;origin=null;
    document.removeEventListener("visibilitychange",visibility);
    main.replaceChildren();top.replaceChildren();tabs.replaceChildren();bar.replaceChildren();host.hide();
  }
  function clear(){
    session++;pinRead++;close();
    for(const map of [drafts,calls,sends,votes])map.clear();
    for(const slot of cards.keys())slot.replaceChildren();
    cards.clear();
  }
  function resize(){
    expanded=!expanded;
    frame.classList.toggle("ap-wide",expanded);
    host.show(expanded);
    const b=top.querySelector(".ap-size");
    b.title=b.ariaLabel=expanded?"Return to panel":"Expand app";
    b.replaceChildren(icon(expanded?"restore":"expand"));
  }
  function launch(view,launcher){
    origin=host.origin(launcher);
    if(!valid(origin))return;
    stack.length=0;expanded=false;frame.classList.remove("ap-wide");
    host.show(false,launcher);
    document.addEventListener("visibilitychange",visibility);
    push(view);
  }
  function remember(){
    const v=current();
    if(!v)return;
    v.scroll=body.scrollTop;
    v.jsonOpen=!!main.querySelector(".ap-json[open]");
    const focus=document.activeElement;
    v.focus=frame.contains(focus)?focus.dataset.returnKey:null;
    v.caret=v.focus&&focus.selectionStart!=null?[focus.selectionStart,focus.selectionEnd,focus.selectionDirection]:null;
  }
  function push(view,replace=false){
    if(replace)stack.pop();
    else remember();
    stack.push(view);paint(Boolean(view.scroll),stack.length===1||host.root.contains(document.activeElement)||document.activeElement===document.body);
  }
  function back(){
    if(stack.length<2)return close();
    stack.pop();paint(true);
  }
  function escape(){
    if(!current())return false;
    if(expanded)resize();
    else back();
    return true;
  }
  function visibility(){
    if(document.hidden){
      remember();serial++;clearTimeout(timer);main.replaceChildren();tabs.replaceChildren();bar.replaceChildren();return;
    }
    if(valid(origin))refresh();
    else close();
  }
  async function refresh(){
    const v=current(),token=serial,change=++accessRead;
    if(!live(token))return;
    // Don't rebuild an active editor (or contact its provider) just because
    // someone voted elsewhere. Recheck installation and access first.
    if(v.app?.id&&["app","tool"].includes(v.kind)){
      const app=v.app;
      try{
        const next=await lookup(app.id,token);
        if(change!==accessRead||!live(token))return;
        if(next.revision!==app.revision)throw Object.assign(Error("This installation changed. Open it again from Apps."),{status:409});
        const same=next.enabled===app.enabled&&next.pinned===app.pinned&&next.subscribed===app.subscribed&&
          ["invoke","present","subscribe"].every(key=>next.permissions[key]===app.permissions[key]);
        if(same&&main.childElementCount)return;
        Object.assign(app,next);
        if(!app.enabled)forget(app);
        if(v.kind==="tool"&&(!app.enabled||!app.permissions.invoke))return back();
      }catch(e){
        if(change!==accessRead||!live(token))return;
        if(definite(e))forget(app);
        serial++;bar.replaceChildren();top.querySelector(".ap-pin")?.remove();
        main.replaceChildren(hint(message(e)),button("Browse apps",()=>push({kind:"directory",title:"Apps"},true)));
        return;
      }
    }
    if(main.childElementCount)remember();
    delete v.result;
    paint(true);
  }
  function pinControl(app){
    const pin=toolButton("pin",app.pinned?"Unpin app":"Pin app",()=>preference(app,{pinned:!app.pinned},pin));
    pin.classList.add("ap-pin");pin.ariaPressed=String(app.pinned);
    top.querySelector(".ap-size").before(pin);
  }
  function paint(returning=false,focus=true){
    const token=++serial,v=current();
    if(!valid(origin))return;
    const recover=focus&&!returning&&v.kind==="result"&&document.activeElement===document.body;
    clearTimeout(timer);main.replaceChildren();bar.replaceChildren();tabs.replaceChildren();body.scrollTop=0;
    const title=node("h2","ap-heading",v.title);
    title.tabIndex=-1;title.title=v.title;
    if(v.app?.provider)title.dataset.provider=v.app.provider;
    const size=toolButton(expanded?"restore":"expand",expanded?"Return to panel":"Expand app",resize);
    size.classList.add("ap-size");
    top.replaceChildren(toolButton("back","Back",back),title,size,toolButton("close","Close Apps",close));
    if(v.app?.enabled&&v.kind!=="preview")pinControl(v.app);
    if(focus&&!recover&&(!returning||host.root.contains(document.activeElement)||document.activeElement===document.body))
      title.focus({preventScroll:true});
    const loading=status("Loading…");
    main.append(loading);
    const render={directory:directory,shared:directory,updates:directory,app:appPage,tool:toolPage,
      results:history,result:receipt,preview:preview,card:detail};
    Promise.resolve().then(()=>live(token)&&render[v.kind](v,token)).catch(e=>{
      if(!live(token))return;
      // Tools can be offline while local results and consent still work.
      bar.replaceChildren();
      if(v.kind!=="app")main.replaceChildren();
      main.append(hint(message(e)),button("Try again",()=>paint(),"ap-retry"));
    }).finally(()=>{
      if(!live(token))return;
      loading.remove();
      if(recover)recoverFocus(main.querySelector(".ap-retry")||title);
      if(returning){
        // Only reopen the freshly authorized view. Retain no old JSON.
        const details=v.jsonOpen&&main.querySelector(".ap-json");
        if(details){details.open=true;details.ontoggle();}
        body.scrollTop=v.scroll||0;
        if(v.focus&&document.activeElement===title){
          const control=Array.from(frame.querySelectorAll("[data-return-key]")).find(b=>b.dataset.returnKey===v.focus);
          control?.focus({preventScroll:true});
          if(v.caret&&control?.selectionStart!=null)control.setSelectionRange(...v.caret);
        }
      }
    });
  }
  async function catalog(params={}){
    const seq=++pinRead;
    const page=await host.api({action:"catalog",...params});
    if(seq===pinRead)host.pins?.(page.pins||[]);
    return page;
  }
  function open(app=null,launcher){
    launch(app?{kind:"app",title:app.name||"App",app}:{kind:"directory",title:"Apps"},launcher);
  }
  const shared=launcher=>launch({kind:"shared",title:"Apps"},launcher);
  const openApp=app=>push({kind:"app",title:app.name,app});
  function segment(text,value,active,click){
    const b=button(text,click,"ap-segment");
    b.ariaPressed=String(active===value);
    b.dataset.returnKey=value;
    return b;
  }
  // Stable search element. A late or reversed page cannot overwrite a
  // newer query. More appends without resetting the conversation or input.
  function list(v,token,{name,read,item,empty,filters,local=false}){
    const out=div("list"),notice=status(),more=button("Show more",()=>load(true),"ap-more");
    const search=node("form","ap-search"),input=node("input");
    input.type="search";input.placeholder=input.ariaLabel=name;input.value=v.query||"";
    input.autocomplete="off";input.maxLength=160;input.dataset.returnKey="search";
    search.append(icon("search"),input);
    if(filters){
      const filter=node("select");
      filter.ariaLabel="Filter apps";
      for(const key of filters)filter.add(new Option(label(key),key));
      filter.value=v.filter||filters[0];filter.onchange=()=>{v.filter=filter.value;reset();};
      search.append(filter);
    }
    more.hidden=true;main.append(search,out,notice,more);
    let seq=0,next,loaded=0;
    const reset=()=>{v.pages=1;load();};
    input.oninput=e=>{
      if(e.isComposing)return;
      clearTimeout(timer);seq++;v.query=input.value;
      if(local){filterRows();return;}
      out.replaceChildren();more.hidden=true;
      timer=setTimeout(reset,250);
    };
    search.onsubmit=e=>{e.preventDefault();if(!local)reset();};
    function filterRows(){
      const term=(v.query||"").trim().toLocaleLowerCase();
      for(const el of out.children)el.hidden=!el.textContent.toLocaleLowerCase().includes(term);
      notice.textContent=Array.from(out.children).some(el=>!el.hidden)?"":term?"No matching updates on this page.":empty;
    }
    async function load(append=false){
      clearTimeout(timer);
      const number=++seq;
      if(!append){out.replaceChildren();next=0;loaded=0;}
      more.disabled=true;notice.textContent="Loading…";
      const wait=setTimeout(()=>{
        if(live(token)&&number===seq)notice.textContent="Still loading. You can keep using chat.";
      },2000);
      try{
        do{
          const page=await read(next);
          if(!live(token)||number!==seq)return;
          if(page.restart){
            out.replaceChildren();more.hidden=true;
            notice.replaceChildren("Search order changed. ",button("Start from the first page",reset,"ap-link"));
            return;
          }
          for(const data of page.items){
            const el=item(data);
            el.dataset.returnKey=String(data.id??data.event??data.request_id??data.name);
            out.append(el);
          }
          next=local?(page.more?page.after:null):page.next;
          loaded++;
        }while(!append&&next!=null&&loaded<(v.pages||1));
        v.pages=loaded;
        more.hidden=next==null;
        notice.textContent=out.childElementCount?"":v.query?"No matches. Try a different search.":empty;
        if(local)filterRows();
      }catch(e){
        if(!live(token)||number!==seq)return;
        notice.replaceChildren(message(e)+" ",button("Try again",()=>load(append),"ap-link"));
      }finally{
        clearTimeout(wait);
        if(number===seq)more.disabled=false;
      }
    }
    return load();
  }
  function directory(v,token){
    const nav=div("segments");
    const pages=[["directory","Browse"],["updates","Updates"]];
    if(origin.destination)pages.splice(1,0,["shared","Shared"]);
    for(const [key,title] of pages)nav.append(segment(title,key,v.kind,()=>{
      if(v.kind===key)return;
      const views=v.views||{};
      views[v.kind]={query:v.query,filter:v.filter,pages:v.pages,scroll:body.scrollTop};
      push({kind:key,title:"Apps",views,...views[key]},true);
    }));
    tabs.append(nav);
    if(v.kind==="directory"){
      return list(v,token,{name:"Search apps",filters:["all","enabled","pinned","subscribed"],
        read:cursor=>catalog({cursor,query:v.query||"",filter:v.filter||"all"}),
        item:a=>row(a.name,line(a.provider,a.enabled?"Enabled":"",a.description),()=>openApp(a),a.name),
        empty:"No apps available here."});
    }
    const updates=v.kind==="updates";
    if(updates){
      main.append(div("between",hint("Shared changes from apps you follow."),button("Refresh",()=>paint(),"ap-link")));
    }else main.append(hint(line("Shared in this chat",origin.label)));
    return list(v,token,{name:updates?"Filter loaded updates":"Search shared items",local:updates,
      read:cursor=>host.api(updates?{action:"updates",after:cursor}:
        {action:"shared",destination:origin.destination,query:v.query||"",cursor}),
      item:c=>row(c.summary,line(c.name,c.mode==="live"?"Live":"Snapshot",c.author,c.audience),()=>openCard(c),c.name),
      empty:updates?"Follow an app to see changes here.":"No app results have been shared here."});
  }

  async function lookup(id,token){
    const data=await catalog({query:id});
    if(!live(token))return;
    const found=data.items.find(item=>item.id===id);
    if(!found)throw Object.assign(Error("This app is no longer available."),{status:403});
    return found;
  }
  function forget(app){
    for(const [key,value] of drafts)if(value.app===app.id)drafts.delete(key);
  }
  async function preference(app,values,control){
    const token=serial,entry=session;
    if(!live(token)||control.disabled)return;
    control.disabled=true;
    const info=status("Saving…");
    if(control.nextElementSibling?.getAttribute("role")==="status")control.nextElementSibling.remove();
    control.after(info);
    try{
      const {item}=await host.api({action:"preferences",...identity(app),...values});
      if(entry!==session)return;
      Object.assign(app,item);
      accessRead++;
      if(!item.enabled)forget(app);
      catalog().catch(()=>{});
      if("enabled" in values)host.changed?.(null);
      if(!live(token))return;
      if("pinned" in values){
        control.ariaPressed=String(item.pinned);
        control.title=control.ariaLabel=item.pinned?"Unpin app":"Pin app";
        info.remove();
      }else if("subscribed" in values){
        control.textContent=item.subscribed?"Unfollow updates":"Follow updates";
        info.textContent=item.subscribed?"Following shared updates.":"No longer following.";
      }else paint(true);
    }catch(e){
      if(live(token))info.textContent=message(e);
    }finally{
      control.disabled=false;
      if(live(token)&&document.activeElement===document.body)control.focus({preventScroll:true});
    }
  }
  function settings(app){
    const box=node("details","ap-settings"),access=app.permissions;
    box.append(node("summary","","Access & updates"),hint(line(
      access.invoke?"Run privately":"No run permission",
      access.present?"Share permitted results":"No sharing permission"
    )));
    if(access.subscribe){
      box.append(hint("Follow changes to shared items you can see. Find them under Apps → Updates."));
      const follow=button(app.subscribed?"Unfollow updates":"Follow updates",
        ()=>preference(app,{subscribed:!app.subscribed},follow));
      box.append(follow);
    }else box.append(hint("Following shared updates isn’t available for this app."));
    box.append(hint("Disabling turns this app off for you, removes your pin and stops updates."));
    const disable=button("Disable app",()=>preference(app,{enabled:false},disable),"ap-link");
    box.append(disable);
    return box;
  }
  async function appPage(v,token){
    if(typeof v.app==="string"){
      const app=await lookup(v.app,token);
      if(app){v.app=app;v.title=app.name;paint();}
      return;
    }
    const a=v.app;
    main.append(div("identity",logo(a.name),div("copy",node("strong","",a.provider),
      hint(line(a.builtin?"Built into Studio":"",a.enabled?"Enabled for you":"Off for you")))));
    if(a.description)main.append(hint(a.description));
    if(!a.enabled){
      const enable=button("Enable app",()=>preference(a,{enabled:true},enable),"ap-primary");
      const allowed=a.permissions.invoke?(a.permissions.present?
        "You choose when to run privately and share permitted results.":"You can run privately. Sharing is unavailable."):
        "You don’t have permission to run operations.";
      main.append(div("box",heading("Enable for yourself"),hint(allowed+" Enabling won’t send anything from your chat or follow updates."),enable));
      return;
    }
    const historyButton=button("My results",()=>push({kind:"results",title:"My results",app:a}),"ap-link");
    historyButton.dataset.returnKey="results";
    main.append(div("between",a.permissions.invoke?historyButton:hint("Personal settings"),settings(a)));
    if(!a.permissions.invoke){
      main.append(hint("You can’t run operations on this installation."));
      return;
    }
    let first=await host.api({action:"tools",...identity(a)});
    if(!live(token))return;
    if(first.items.length===1&&first.next==null){
      return toolPage({app:a,tool:first.items[0]},token);
    }
    return list(v,token,{name:"Find an operation",empty:"No available operations.",
      read:cursor=>{
        if(first&&!cursor&&!v.query){const result=first;first=null;return result;}
        first=null;
        return host.api({action:"tools",...identity(a),query:v.query||"",cursor});
      },
      item:tool=>row(tool.title||label(tool.name),tool.description,
        ()=>push({kind:"tool",title:a.name,app:a,tool}))});
  }
  function history(v,token){
    const a=v.app;
    main.append(hint(line(a.name,a.provider,"Only you in Studio")));
    return list(v,token,{name:"Search my results",empty:"No private results yet.",
      read:cursor=>host.api({action:"results",...identity(a),cursor,query:v.query||""}),
      item:r=>row(r.state==="succeeded"?r.summary:stateName[r.state]||"Unavailable",
        line(label(r.tool),when(r.updated)),()=>showReceipt(a,r.request_id))});
  }
  // A request can outlive its original form. Only the latest matching
  // view may observe settlement, without replaying the action.
  function settle(record,error){
    record.pending=false;
    const resume=record.resume;
    delete record.resume;
    resume?.(error);
  }
  async function toolPage({app,tool},token){
    const {item}=await host.api({action:"describe",...identity(app),tool:tool.name,version:tool.version});
    if(!live(token))return;
    if(tool.name!==item.name||tool.version!==item.version)throw Error();
    const key=JSON.stringify([...scoped(app,tool),origin.destination?.thread,origin.destination?.root]);
    if(!drafts.has(key))drafts.set(key,{app:app.id,fields:new Map()});
    const draft=drafts.get(key).fields;
    const note=status(),{form,run}=operationForm(app,item,draft,async(args,run)=>{
      if(!live(token)||calls.has(key))return;
      const request_id=id(),record={request_id,pending:true},check=accessRead;
      calls.set(key,record);
      for(const entry of form.elements)entry.disabled=true;
      run.textContent="Running privately…";
      note.textContent="You can come back to My results.";
      try{
        const data=await host.api({action:"call",...identity(app),tool:item.name,version:item.version,arguments:args,request_id});
        if(calls.get(key)!==record)return;
        if(data.item.state!=="unconfirmed")calls.delete(key);
        settle(record);
        if(live(token))showReceipt(app,request_id,check===accessRead?data.item:null);
      }catch(e){
        if(calls.get(key)!==record)return;
        const denied=definite(e)&&e.status!==409;
        if(denied)calls.delete(key);
        settle(record,denied?e:null);
        if(!live(token))return;
        if(denied)rejected(e);
        else showReceipt(app,request_id,e?.status===409?null:{state:"unconfirmed"});
      }
    });
    function rejected(e){
      for(const entry of form.elements)entry.disabled=false;
      run.textContent="Run privately";
      note.textContent=message(e);
      recoverFocus(run);
    }
    main.append(form);
    if(!run)return;
    bar.append(run,note);
    const previous=calls.get(key);
    if(previous){
      update();
      if(previous.pending)previous.resume=update;
    }
    function update(error){
      if(!live(token))return;
      if(error)return rejected(error);
      const held=calls.get(key)===previous;
      for(const entry of form.elements)entry.disabled=held;
      note.textContent=!held?"Request finished. ":previous.pending?"A request is in progress. ":"Your last request is unconfirmed. ";
      note.append(button("Check receipt",()=>showReceipt(app,previous.request_id),"ap-link"));
      if(held&&!previous.pending)note.append(button("Start a new request",()=>{
        if(!live(token)||calls.get(key)!==previous)return;
        calls.delete(key);draft.clear();paint();
      },"ap-link"));
      if(!previous.pending)recoverFocus(note.querySelector("button"));
    }
  }
  function showReceipt(app,source,result){
    push({kind:"result",title:app.name,app,source,result});
  }
  async function receipt(v,token){
    const {app,source}=v;
    const r=v.result||(await host.api({action:"receipt",...identity(app),request_id:source})).item;
    delete v.result;
    if(!live(token))return;
    if(r.state!=="unconfirmed"){
      for(const [key,value] of calls)if(value.request_id===source)calls.delete(key);
    }
    main.append(div("private",icon("lock"),"Only you in Studio"),hint(line(app.provider,when(r.updated))));
    if(r.state!=="succeeded"){
      const copy={
        unconfirmed:"The app may have received this request. Check the original receipt without sending it again.",
        failed:"The app couldn’t finish this request. Go back to check your inputs.",
        withheld:"This result isn’t available with your current access."
      };
      main.append(heading(stateName[r.state]||"Unavailable"),hint(copy[r.state]||copy.withheld));
      if(r.state!=="failed")main.append(button("Check receipt",()=>paint(),"ap-retry"));
      else recoverFocus(top.firstElementChild);
      return;
    }
    main.append(resultBody(r));
    const actions=div("actions");
    if(r.present&&app.permissions.present&&origin.destination&&!origin.readOnly){
      const share=button("Share…",()=>push({kind:"preview",title:"Review sharing",app,source}),"ap-primary");
      share.dataset.returnKey="share";actions.append(share);
    }
    if(["app","tool"].includes(stack.at(-2)?.kind))actions.append(button("Change inputs",back));
    if(actions.childElementCount)bar.append(actions);
    if(!r.present||!app.permissions.present)main.append(hint("This result is private. Sharing isn’t available."));
    else if(!origin.destination||origin.readOnly)main.append(hint("To share, open My results from a conversation you can post in."));
  }

  async function preview(v,token){
    const {app,source}=v,{destination}=origin;
    if(!destination||origin.readOnly)return;
    const base={...identity(app),source,destination};
    const [view,{item}]=await Promise.all([
      host.api({action:"preview",...base}),
      host.api({action:"receipt",...identity(app),request_id:source})
    ]);
    if(!live(token))return;
    if(item.state!=="succeeded"||!item.present||item.summary!==view.title){
      main.append(hint("This result is no longer available to share."));return;
    }
    main.append(div("audience",hint("Share as yourself with"),heading(view.audience)),hint(line(app.name,app.provider)));
    const key=JSON.stringify([app.id,app.revision,source,destination.thread,destination.root]);
    const saved=sends.get(key);
    const controls=div("segments"),help=hint(),notice=status(),send=button("",publish,"ap-primary");
    let mode=saved?.body.mode||(v.stamp===view.stamp&&v.mode)||"snapshot";
    v.stamp=view.stamp;
    function select(value){
      v.mode=mode=value;
      for(const [i,b] of Array.from(controls.children).entries())b.ariaPressed=String(i===(value==="live"?1:0));
      send.textContent=value==="live"?"Share live poll":"Share snapshot";
      help.textContent=value==="live"?"Share this result and let people vote on its options in Studio. Votes update this message.":
        "Share a fixed copy of this result. Later private runs won’t change it.";
    }
    if(view.choices?.length){
      controls.append(segment("Snapshot","snapshot",mode,()=>select("snapshot")),
        segment("Live poll","live",mode,()=>select("live")));
      main.append(controls);
    }
    select(mode);
    // A second tap where "Share…" opened this view must not publish. Keep
    // the reviewed destination visible even below a long structured result.
    const recipient=node("span","ap-destination","To "+view.audience);
    recipient.title=view.audience;
    const confirmation=div("confirmation",recipient,send);
    main.append(help,resultBody(item));bar.append(confirmation,notice);
    function locked(record){
      for(const el of controls.children)el.disabled=true;
      const changed=record.body.stamp!==view.stamp;
      send.disabled=record.pending||changed;
      send.textContent=record.pending?"Sharing…":"Retry same share";
      if(!send.disabled)send.dataset.returnKey="retry-share";
      notice.textContent=record.pending?"Waiting for confirmation.":changed?
        "Delivery is unconfirmed and the audience changed. Check Shared before starting over. ":
        "Delivery is unconfirmed. Retry the same share to check or finish it without a duplicate.";
      if(changed&&!record.pending)notice.append(button("Review a separate post",()=>{
        if(!live(token))return;
        sends.delete(key);paint();
      },"ap-link"));
      if(!record.pending)recoverFocus(changed?notice.querySelector("button"):send);
    }
    function rejected(error){
      confirmation.remove();
      notice.replaceChildren(message(error)+" ",button("Check audience again",()=>paint(),"ap-link"));
      recoverFocus(notice.querySelector("button"));
    }
    if(saved){
      locked(saved);
      if(saved.pending)saved.resume=error=>{
        if(!live(token))return;
        if(error)return rejected(error);
        if(sends.get(key)===saved)return locked(saved);
        confirmation.remove();notice.textContent="Shared with the original audience.";
      };
    }
    async function publish(){
      if(!live(token)||send.disabled)return;
      const job=sends.get(key)||{body:{action:"share",...base,mode,stamp:view.stamp,request_id:id()}};
      if(job.pending||job.body.stamp!==view.stamp)return;
      job.pending=true;sends.set(key,job);locked(job);
      try{
        const {item:card}=await host.api(job.body);
        if(sends.get(key)!==job)return;
        sends.delete(key);
        settle(job);
        if(live(token))openCard(card,true);
        host.changed?.(card);
      }catch(e){
        if(sends.get(key)!==job)return;
        if(definite(e))sends.delete(key);
        settle(job,definite(e)?e:null);
        if(!live(token))return;
        if(definite(e))rejected(e);
        else locked(job);
      }
    }
  }
  function openCard(c,justShared=false,launcher){
    const view={kind:"card",title:c.name,card:c,justShared};
    if(launcher)launch(view,launcher);
    else push(view,justShared);
  }
  async function detail(v,token){
    const {event,destination}=v.card;
    const {items}=await host.api({action:"shared",destination,events:[event]});
    if(!live(token))return;
    const c=items.find(row=>row.event===event);
    if(!c){
      main.append(hint("This shared item is no longer available."));return;
    }
    if(v.justShared)main.append(div("private",icon("ok"),"Shared in chat"));
    main.append(hint(line("Shared by "+c.author,c.audience)));
    const slot=div("slot");main.append(slot);
    card(slot,c,true);
    if(c.data==null&&!c.choices)return;
    // A focused result can be pinned directly. Read permitted catalog
    // metadata only here. Rendering the timeline never visits an app.
    let app;
    try{app=await lookup(c.app,token);}
    catch(e){if(live(token))main.append(hint(message(e)));return;}
    if(!live(token)||app.revision!==c.revision||!app.enabled||!app.permissions.invoke)return;
    pinControl(app);
    bar.append(button("Open app privately",()=>openApp(app)),hint("Your private runs won’t change this post."));
  }

  // An inline card receives only the current chat projection. Reading or
  // voting on it never calls a provider. Reuse the same ID after a lost ACK.
  function card(slot,c,full=false){
    // A chat draw can register several slots in a detached fragment before
    // inserting any of them. Prune once the current draw has finished.
    if(!pruning){
      pruning=true;
      queueMicrotask(()=>{
        for(const el of cards.keys())if(!el.isConnected)cards.delete(el);
        pruning=false;
      });
    }
    const entry=session,observed=votes.get(c.event);
    slot.dataset.appEvent=String(c.event);
    slot.dataset.appStamp=c.stamp;
    slot.dataset.appFull=String(full);
    const livePoll=c.mode==="live";
    const header=div("card-head",logo(c.name),div("copy",node("strong","",c.name),node("small","",c.provider)),
      node("span",livePoll?"ap-live":"ap-snapshot",livePoll?"Live poll":"Snapshot"));
    const box=div("card",header,full?resultBody(c):node("p","ap-summary",c.summary));
    if(!full){
      box.ariaLabel=line("Shared by "+c.author,c.audience);
      box.append(hint(c.destination?.thread.startsWith("owner:")?c.audience:line(c.author,c.audience)));
    }
    const notice=status(),options=[],time=node("small","",when(c.updated));
    if(livePoll&&c.choices?.length){
      const opts=div("choices");
      c.choices.forEach((title,index)=>{
        const b=button("",()=>vote(c.choice===index?null:index),"ap-choice");
        b.append(node("span","",title),node("strong"));
        b.dataset.returnKey="vote:"+c.event+":"+index;
        options.push(b);opts.append(b);
      });
      box.append(opts);
    }else if(livePoll)notice.textContent="Only the shared summary is available.";
    if(!full)box.append(div("foot",time,button("Open",e=>{
      if(session===entry)openCard(c,false,e.currentTarget);
    },"ap-open")));
    box.append(notice);slot.replaceChildren(box);
    cards.set(slot,renderVote);
    renderVote();
    // Each mounted surface owns its latest authorized projection. Finishing
    // an operation releases its controls even if that projection changed.
    function renderVote(attempt,item,error){
      if(!options.length)return;
      const same=attempt?.body.stamp===c.stamp;
      if(same&&item){
        if(!item.choices?.length)return card(slot,item,full);
        let counts=item.counts;
        if(observed===attempt&&!(item.updated>c.updated)){
          // A peer vote can change totals without changing our stamp.
          // Preserve that read and apply just the confirmed personal delta.
          counts=[...c.counts];
          if(c.choice!=null)counts[c.choice]--;
          if(item.choice!=null)counts[item.choice]++;
        }
        c={...c,counts,choice:item.choice,stamp:item.stamp,updated:Math.max(c.updated||0,item.updated||0)};
        slot.dataset.appStamp=c.stamp;time.textContent=when(c.updated);
      }
      const job=votes.get(c.event),changed=job&&job.body.stamp!==c.stamp;
      for(const [index,b] of options.entries()){
        const selected=c.choice===index;
        b.lastChild.textContent=c.counts[index];
        b.ariaPressed=String(selected);
        b.ariaLabel=line(c.choices[index],String(c.counts[index])+" votes",selected?"Withdraw vote":"Vote");
        b.ariaDisabled=String(!!job&&(job.pending||!changed));
      }
      notice.textContent="";
      if(job?.pending)notice.textContent="Saving vote…";
      else if(changed)notice.textContent="Poll changed. "+(c.choice==null?"No vote is selected.":"Your current choice is "+c.choices[c.choice]+".");
      else if(job){
        const retry=button("Retry same vote",()=>vote(job.body.choice,job),"ap-link");
        retry.dataset.returnKey="retry-vote:"+c.event;
        notice.append("Vote unconfirmed. ",retry);
      }else if(same&&error)notice.textContent=error;
      else if(c.choice!=null)notice.textContent="Select your choice again to withdraw your vote.";
    }
    async function vote(choice,retry){
      const context=host.origin(slot),stamp=c.stamp;
      const prior=votes.get(c.event);
      if(entry!==session||!slot.isConnected||cards.get(slot)!==renderVote||prior?.pending||!valid(context))return;
      if(retry?retry!==prior||retry.body.stamp!==stamp:prior?.body.stamp===stamp)return;
      if(context.readOnly){notice.textContent="This conversation is read-only.";return;}
      const job={pending:true,body:retry?.body||{action:"vote",event:c.event,stamp,choice,request_id:id()}};
      function mounted(){
        if(valid(context))return true;
        // A discussion changes the panel epoch but leaves the channel
        // mounted. Recheck that exact source and audience before updating.
        if(!context.destination)return false;
        for(const inline of cards.keys()){
          if(!inline.isConnected||inline.dataset.appFull==="true"||
             inline.dataset.appEvent!==String(c.event)||inline.dataset.appStamp!==stamp)continue;
          const now=host.origin(inline);
          if(valid(now)&&now.source===context.source&&now.revision===context.revision&&
             now.readOnly===context.readOnly&&now.destination?.thread===context.destination.thread&&
             now.destination?.root===context.destination.root)return true;
        }
        return false;
      }
      votes.set(c.event,job);updateVotes(job);
      try{
        const {item}=await host.api(job.body);
        if(votes.get(c.event)!==job)return;
        votes.delete(c.event);
        const authorized=mounted();
        updateVotes(job,authorized?item:null);
        if(authorized)host.changed?.(item);
      }catch(e){
        if(votes.get(c.event)!==job)return;
        job.pending=false;
        if(definite(e))votes.delete(c.event);
        updateVotes(job,null,definite(e)&&mounted()?message(e):"");
        if(slot.dataset.appEvent===String(c.event)&&slot.dataset.appStamp===stamp)
          recoverFocus(slot.querySelector("[role=status] button")||slot.querySelector(".ap-choice"));
      }
    }
  }
  function updateVotes(job,item,error){
    for(const [slot,render] of cards){
      if(!slot.isConnected){cards.delete(slot);continue;}
      if(slot.dataset.appEvent===String(job.body.event))render(job,item,error);
    }
  }
  return {open,shared,catalog,card,refresh,active:()=>!!current(),escape,close,clear};
}
