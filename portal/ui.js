export const $ = id => document.getElementById(id);
export const text = (id,value) => { $(id).textContent=value; };
export const evidenceLabels = {contested:"Disputed",proven:"Used by another operator",checked:"Checked by another operator",
  local:"Operator independence unconfirmed",untested:"No reported checks"};
export const evidenceLabel=({status,published})=>published&&status==="untested"?"Tests passed":evidenceLabels[status];
// Tie feedback to this particular placeholder. A newer read, a view switch
// or an error can replace it without an old timer changing the new status.
export function showProgress(target,initial,slow,{announce=true}={}){
  const status=node("span","",initial);
  if(announce)status.setAttribute("role","status");
  target.replaceChildren(status);
  setTimeout(()=>{
    if(!status.isConnected||target.firstChild!==status)return;
    status.className="still-loading";
    status.textContent=slow;
  },2000);
  return target;
}
// Preserve the first visible message, even if the oldest message on the
// current page disappears or polling rebuilds the article while a sheet is open.
export function rememberPosition(box){
  const end=box.scrollHeight-box.clientHeight-box.scrollTop<40;
  if(end)return ()=>{box.scrollTop=box.scrollHeight;};
  const bounds=box.getBoundingClientRect(),scroll=box.scrollTop,anchors=new Map();
  // Membership markers have no message ID. Use the first readable post
  // still on the page after a poll, even if earlier rows rolled off.
  for(const row of box.children){
    const id=row.dataset.message||row.dataset.threadRoot;
    if(!id)continue;
    const rect=row.getBoundingClientRect();
    if(rect.bottom<=bounds.top)continue;
    if(rect.top>=bounds.bottom)break;
    anchors.set(id,rect.top-bounds.top);
  }
  return ()=>{
    const live=Array.from(box.children).find(el=>anchors.has(el.dataset.message||el.dataset.threadRoot));
    if(live)box.scrollTop+=live.getBoundingClientRect().top-box.getBoundingClientRect().top-anchors.get(live.dataset.message||live.dataset.threadRoot);
    else box.scrollTop=scroll;
  };
}

// A focused control can still be deliberately clipped or scrolled out of
// view. Capture its placement against every scrollport and the visual viewport
// before replacing it; only reveal a previously fully visible owned control.
export function elementPlacement(target){
  if(!target||!target.getClientRects().length)return null;
  const rect=target.getBoundingClientRect();
  let {left,right,top,bottom}=rect;
  const vp=window.visualViewport;
  left=Math.max(left,vp?.offsetLeft||0);
  right=Math.min(right,vp?vp.offsetLeft+vp.width:innerWidth);
  top=Math.max(top,vp?.offsetTop||0);
  bottom=Math.min(bottom,vp?vp.offsetTop+vp.height:innerHeight);
  for(let parent=target.parentElement;parent;parent=parent.parentElement){
    if(!parent.getClientRects().length)continue; // e.g. display:contents
    const style=getComputedStyle(parent),box=parent.getBoundingClientRect();
    if(style.overflowX!=="visible"){
      left=Math.max(left,box.left+parent.clientLeft);
      right=Math.min(right,box.left+parent.clientLeft+parent.clientWidth);
    }
    if(style.overflowY!=="visible"){
      top=Math.max(top,box.top+parent.clientTop);
      bottom=Math.min(bottom,box.top+parent.clientTop+parent.clientHeight);
    }
  }
  return {rect,visible:left<right&&top<bottom,
    full:left<=rect.left+.5&&right>=rect.right-.5&&top<=rect.top+.5&&bottom>=rect.bottom-.5};
}

// Actual trusted reader motion, scoped to the currently focused control.
// Works for the page or an independent scrollport. A gesture at its boundary
// or programmatic layout movement does not release automatic reveal.
export function watchReaderScroll({events,scrollEvents=events,focused,position,limit,accepts=()=>true}){
  let intent=null,motion=null,touch=null,viewport=position();
  const confirm=()=>{
    const y=position();
    if(intent&&performance.now()-intent.at>500)intent=null;
    if(intent&&focused()===intent.row&&Math.sign(y-intent.y)===intent.dir)motion=intent.row;
    viewport=y;
  };
  const begin=(e,dir,from=viewport)=>{
    const row=focused();
    if(!e.isTrusted||!dir||!row||!accepts(e,row))return;
    const y=position(),end=limit();
    if(dir<0&&from<=0&&y<=0||dir>0&&from>=end&&y>=end){intent=null;return;}
    // The compositor may move before delivery of the passive input event.
    intent={row,dir,y:from,at:performance.now()};confirm();
  };
  const direction={ArrowUp:-1,PageUp:-1,Home:-1,ArrowDown:1,PageDown:1,End:1};
  const wheel=e=>{if(!e.ctrlKey)begin(e,Math.sign(e.deltaY));};
  const key=e=>{
    // Home/End may be modified by Ctrl or Meta on the native platform.
    // Only actual scroll motion grants ownership; other shortcuts do not.
    const edge=e.key==="Home"||e.key==="End";
    if(e.target===focused()&&!e.altKey&&(edge||!e.ctrlKey&&!e.metaKey)&&Object.hasOwn(direction,e.key))
      begin(e,direction[e.key]);
  };
  const startTouch=e=>{
    const row=focused();
    touch=e.isTrusted&&e.touches.length===1&&row&&accepts(e,row)?{row,y:e.touches[0].clientY,scroll:viewport}:null;
  };
  const moveTouch=e=>{
    if(!e.isTrusted||!touch||e.touches.length!==1||focused()!==touch.row){touch=null;return;}
    const y=e.touches[0].clientY;begin(e,Math.sign(touch.y-y),touch.scroll);touch.y=y;touch.scroll=position();
  };
  const endTouch=()=>{touch=null;};
  const active=()=>motion||intent?.row||touch?.row;
  const moved=e=>{if(e.target!==active())intent=motion=touch=null;viewport=position();};
  const left=e=>{if(e.target===active())intent=motion=touch=null;};
  const guard=new AbortController(),options={capture:true,passive:true,signal:guard.signal};
  for(const [type,fn] of [["wheel",wheel],["keydown",key],["touchstart",startTouch],["touchmove",moveTouch],
    ["touchend",endTouch],["touchcancel",endTouch],["focusin",moved],["focusout",left]])
    events.addEventListener(type,fn,options);
  scrollEvents.addEventListener("scroll",confirm,options);
  return {focused(){confirm();return focused()===motion?motion:null;},close(){guard.abort();}};
}

// These are display-only fallback glyphs, not member identifiers.
const initialsSegmenter=typeof Intl.Segmenter==="function"?new Intl.Segmenter(undefined,{granularity:"grapheme"}):null;
export function graphemePrefix(text,count){
  // Ordinary ASCII initials do not need grapheme segmentation.
  if(/^[\x00-\x7f]*$/.test(text))return text.slice(0,count);
  if(!initialsSegmenter)return [...text].slice(0,count).join("");
  let result="";
  for(const {segment} of initialsSegmenter.segment(text)){
    result+=segment;
    if(--count===0)break;
  }
  return result;
}
export function avatarInitials(name){
  const [first,second]=name.trim().split(/\s+/u,2);
  const letters=second?graphemePrefix(first,1)+graphemePrefix(second,1):graphemePrefix(first,2);
  return graphemePrefix(letters.toUpperCase(),2);
}
export function avatarHue(id){
  if(id==="coordinator")return 0;
  if(id==="owner")return 1;
  return Array.from(String(id)).reduce((n,c)=>(n*3+c.codePointAt(0))%4,0);
}
// Roster labels are display text. They never select provider keys or spending limits.
const departments={studio:"Coordination",engineering:"Engineering",marketing:"Marketing",community:"Community",developers:"Developers"};
export const departmentName=key=>Object.hasOwn(departments,key)?departments[key]:key;
export const memberRole=p=>[p.role,departmentName(p.sector)].filter(Boolean).join(" · ");
// Current roster presentation only: names can collide even after a search.
// Show the existing role label, and the exact ID only if that also collides.
export function memberDisambiguators(people){
  const names=new Map(),roles=new Map(),key=s=>s.normalize("NFC").toLowerCase();
  const roleKey=p=>JSON.stringify([key(p.name),key(memberRole(p))]);
  const members=[...people];
  for(const p of members){
    const name=key(p.name),role=roleKey(p);
    names.set(name,(names.get(name)||0)+1);roles.set(role,(roles.get(role)||0)+1);
  }
  return new Map(members.filter(p=>names.get(key(p.name))>1).map(p=>[p.id,
    [memberRole(p),roles.get(roleKey(p))>1?p.id:""].filter(Boolean).join(" · ")||p.id]));
}
// Display labels stay unchanged. Discovery tolerates accent, apostrophe and
// word-order differences. Match the apostrophe aliases in client_roster._name_key
// without rewriting an independent member's displayed name or a channel query.
const memberSearchText=value=>value.normalize("NFKD").replace(/[‘’‛ʼʻ]/gu,"'").replace(/\p{M}/gu,"").toLowerCase();
export function matchesMember(p,term){
  if(term.trim()===p.id)return true;
  const searchable=memberSearchText([p.name,p.role,departmentName(p.sector)].join(" "));
  return memberSearchText(term).trim().split(/\s+/u).every(word=>searchable.includes(word));
}

export function node(tag, cls, value) {
  const item=document.createElement(tag);
  if(cls) item.className=cls;
  if(value != null) item.textContent=value;
  return item;
}

// Presentation only: callers supply labels, data and already-authorized handlers.
export function button(label,run,cls=""){
  const b=node("button",cls,label);b.type="button";b.onclick=run;
  return b;
}
export function pathIcon(d){
  const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg"),path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");
  path.setAttribute("d",d);svg.append(path);return svg;
}
export const line=(...items)=>items.filter(Boolean).join(" · ");
export const countLabel=(n,noun)=>n+" "+noun+(n===1?"":"s");
export const operatorGroupEvidence=(checks,uses)=>"Other operator groups: "+checks+" checked · "+uses+" used";
export const localTimestamp=seconds=>new Date(seconds*1000).toLocaleString();
export const calendarDate=(seconds,utc=false)=>seconds?new Date(seconds*1000).toLocaleDateString(undefined,{
  month:"short",day:"numeric",year:"numeric",timeZone:utc?"UTC":undefined}):"";
export const labelPair=(title,subtitle)=>[node("strong","",title),node("small","",subtitle)];
export function facts(rows,cls="learn-facts"){
  const list=node("dl",cls);
  for(const [name,value] of rows)if(value!=null&&value!=="")list.append(node("dt","",name),node("dd","",value));
  return list;
}

export function waitTime(seconds){
  const s=Math.max(0,Math.floor(seconds));
  if(s<60)return s+"s";
  if(s<3600)return Math.floor(s/60)+"m"+(s%60?" "+s%60+"s":"");
  const h=Math.floor(s/3600),m=Math.floor(s%3600/60);
  return (h>=24?Math.floor(h/24)+"d ":"")+h%24+"h"+(m?" "+m+"m":"");
}

// Retain the existing display budget without cutting a translated character,
// accent or emoji in half. Older browsers still never split a surrogate pair.
function citationTitle(value){
  const title=typeof value==="string"?value.trim():"";
  if(title.length<=140)return title;
  const segments=typeof Intl.Segmenter==="function"?
    new Intl.Segmenter(undefined,{granularity:"grapheme"}).segment(title):title;
  let end=0;
  for(const part of segments){
    const piece=typeof part==="string"?part:part.segment;
    if(end+piece.length>140)break;
    end+=piece.length;
  }
  return title.slice(0,end);
}
export function citation(raw,title=""){
  if(typeof raw!=="string"||raw.length>2048||!/^https?:\/\//i.test(raw))return;
  try{
    const url=new URL(raw);
    if(url.username||url.password)return;
    const shown=citationTitle(title),label=shown?shown+" · "+url.host:raw;
    const a=node("a","citation",label);
    a.href=url.href;a.target="_blank";a.rel="noopener noreferrer";
    return a;
  }catch{return;}
}

function linkEnd(raw){
  const pairs={")":"(","]":"[","}":"{"};
  const balance={};
  for(const c of raw)balance[c]=(balance[c]||0)+1;
  while(raw){
    const c=raw.at(-1),open=pairs[c];
    if(!/[.,!?:;’”»'。，、！？]/u.test(c)&&!(open&&balance[c]>(balance[open]||0)))break;
    balance[c]--;raw=raw.slice(0,-1);
  }
  return raw;
}

export function answerWithSources(answer){
  const value=node("p","answer");
  let offset=0;
  for(const match of answer.matchAll(/https?:\/\/[^\s<>"\x60]+/gi)){
    const raw=linkEnd(match[0]);
    const a=citation(raw);
    if(a){
      value.append(answer.slice(offset,match.index),a);
      offset=match.index+raw.length;
    }
  }
  value.append(answer.slice(offset));
  return value;
}
