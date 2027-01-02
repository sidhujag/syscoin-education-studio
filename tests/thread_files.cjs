// No browser, network or media codecs. Exercise DOM identity, requests and URL lifetimes.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const file=(id,mime="image/jpeg",size=3)=>({id,mime,size});
const item=(id,fields={})=>({id,member_id:"owner",created_at:1800000000+id,...fields});
const page=(items,category="media",before=0,thread="dm:ren")=>({items,category,thread,before});

class Element extends EventTarget{
  constructor(tag){super();Object.assign(this,{tag,children:[],dataset:{},className:"",scrollTop:0,scrollLeft:0,classList:{
    add:token=>{this.className+=" "+token;},
    toggle:(token,force=!this.classList.contains(token))=>{
      if(!force)this.classList.remove(token);
      else if(!this.classList.contains(token))this.classList.add(token);
      return !!force;
    },
    contains:token=>this.className.split(/\s+/).includes(token),
    remove:(...tokens)=>{this.className=this.className.split(/\s+/).filter(c=>c&&!tokens.includes(c)).join(" ");}
  }});}
  get isConnected(){return !!(this.attached||this.parent?.isConnected);}
  get parentElement(){return this.parent??null;}
  get firstChild(){return this.children[0]??null;}
  get firstElementChild(){return this.children.find(child=>child instanceof Element)??null;}
  get textContent(){return this.children.map(n=>n instanceof Element?n.textContent:n).join("");}
  set textContent(v){this.replaceChildren(String(v));}
  setAttribute(k,v){this[k]=v;}
  removeAttribute(k){delete this[k];}
  remove(){
    if(this.parent)this.parent.children.splice(this.parent.children.indexOf(this),1);
    this.parent=null;
  }
  insertBefore(n,before){
    if(n instanceof Element){n.remove();n.parent=this;}
    this.children.splice(before?this.children.indexOf(before):this.children.length,0,n);
  }
  append(...nodes){for(const n of nodes)this.insertBefore(n,null);}
  replaceChildren(...nodes){
    for(const n of this.children)if(n instanceof Element)n.parent=null;
    this.children=[];this.append(...nodes);
  }
  replaceWith(n){this.parent.insertBefore(n,this);this.remove();}
  contains(n){return n===this||!!n?.parent&&this.contains(n.parent);}
  matches(sel){
    return sel.split(",").some(s=>{
      const [last,...ancestors]=s.trim().split(/\s+/).reverse();
      const match=(el,part)=>part[0]==="."?el.className.split(" ").includes(part.slice(1)):el.tag===part;
      if(!match(this,last))return false;
      let p=this.parent;
      for(const ancestor of ancestors){
        while(p&&!match(p,ancestor))p=p.parent;
        if(!p)return false;p=p.parent;
      }
      return true;
    });
  }
  closest(sel){
    for(let el=this;el;el=el.parentElement)if(el.matches(sel))return el;
    return null;
  }
  querySelectorAll(sel){
    return this.children.filter(n=>n instanceof Element).flatMap(n=>{
      const matches=sel.split(",").some(s=>s[0]==="."?n.className.split(" ").includes(s.slice(1)):n.tag===s);
      return [...(matches?[n]:[]),...n.querySelectorAll(sel)];
    });
  }
  querySelector(sel){return this.querySelectorAll(sel)[0];}
  focus(){this.focused=true;document.activeElement=this;}
  get paused(){return !this.playing;}
  async play(){this.playing=true;}
  pause(){this.playing=false;}
  load(){this.unloaded=true;}
  showModal(){this.open=true;}
  close(){this.open=false;this.onclose?.();}
  toggle(open){this.open=open;return this.ontoggle();}
}

async function fixture(t,name=id=>"Name "+id){
  const {threadFiles}=await import("../portal/thread-files.js");
  const nodes={},blobs=new Map(),saved=[],jumps=[],calls=[],observers=[],allocations=new Map();
  const get=id=>nodes[id]??=Object.assign(new Element("div"),{id,attached:true});
  // jsdom-free fixture: a live document defaults to its body, not undefined.
  const body=new Element("body");
  global.Element=Element;
  global.getComputedStyle=el=>({direction:el.dir||"ltr"});
  const measured=new Set();
  global.ResizeObserver=class{
    targets=new Set();
    observe(target){this.targets.add(target);measured.add(target);}
    disconnect(){for(const target of this.targets)measured.delete(target);this.targets.clear();}
  };
  global.document=Object.assign(new EventTarget(),{body,activeElement:body,scrollingElement:body,hidden:false,getSelection:()=>null,getElementById:get,createElement:tag=>{
    allocations.set(tag,(allocations.get(tag)||0)+1);
    const el=new Element(tag);
    if(tag==="img")el.decode=async()=>assert(blobs.has(el.src),"decode uses a live object URL");
    el.click=()=>{if(el.download)saved.push([el.download,blobs.get(el.href)]);else return el.onclick?.({isTrusted:false,target:el,currentTarget:el});};
    return el;
  }});
  document.createElementNS=(_,tag)=>Object.assign(new Element(tag),{style:{}});
  global.IntersectionObserver=class{
    constructor(cb){this.cb=cb;this.targets=new Set();observers.push(this);}
    observe(target){this.targets.add(target);}
    unobserve(target){this.targets.delete(target);}
    disconnect(){this.targets.clear();}
    show(target){
      assert(this.targets.has(target));
      this.cb([{target,isIntersecting:true}]);
    }
  };
  let sequence=0;
  t.mock.method(URL,"createObjectURL",blob=>{
    const id="blob:studio-"+(++sequence);blobs.set(id,blob);return id;
  });
  t.mock.method(URL,"revokeObjectURL",id=>blobs.delete(id));
  const root=get("shelf");
  document.querySelectorAll=selector=>{
    assert.equal(selector,".chat-file :is(audio,video)");
    return [root,get("messages")].flatMap(area=>area.querySelectorAll("audio,video")).filter(el=>el.closest(".chat-file"));
  };
  const f={get,root,saved,blobs,jumps,calls,observers,measured,allocations,find:s=>root.querySelector(s),all:s=>root.querySelectorAll(s)};
  f.api=async(op,body,query,_,signal)=>{
    calls.push({op,body,query,signal});
    if(op==="thread_files")return f.read(query,signal);
    if(op==="media")return f.media?f.media(body):{data:"YWJj"};
    throw Error("Unexpected action "+op);
  };
  f.shelf=threadFiles({root,api:f.api,name,jump:id=>jumps.push(id)});
  f.open=()=>f.shelf.open("dm:ren");
  f.tab=key=>f.all(".shelf-tab").find(b=>b.dataset.category===key).click();
  t.after(()=>{
    f.shelf.reset();
    assert.equal(blobs.size,0);
    delete global.document;delete global.IntersectionObserver;delete global.Element;
    delete global.getComputedStyle;delete global.ResizeObserver;
    assert.equal(measured.size,0);
  });
  return f;
}

test("Chat attachments offer files independently of visual preview access changes",async t=>{
  const {mediaDraft,validMedia}=await import("../portal/media.js"),f=await fixture(t);
  const html=require("node:fs").readFileSync(require.resolve("../portal/index.html"),"utf8");
  const picker=html.match(/<input\b[^>]*\bid="files"[^>]*>/)[0],button=html.match(/<button\b[^>]*\bid="attach"[^>]*>/)[0];
  const input=f.get("files"),attach=f.get("attach");
  input.accept=picker.match(/accept="([^"]*)"/)[1];
  attach.ariaLabel=button.match(/aria-label="([^"]*)"/)[1];
  attach.title=button.match(/title="([^"]*)"/)[1];
  const check=visual=>{
    assert.equal(input.accept,"");
    assert.equal(attach.ariaLabel,"Add files");
    assert.equal(attach.title,visual?"Add files · Photos and videos use previews":"Add files · Visual previews unavailable");
  };
  check(true);
  let refusal;
  const draft=mediaDraft({locked:()=>false,feedback:reason=>{refusal=reason;return {getClientRects:()=>[]};}});
  for(const mode of ["previews","none","channel","documents"]){
    draft.setMode(mode);check(mode==="channel"||mode==="previews");
    assert.equal(input.disabled,mode==="none");
    assert.equal(draft.available(),mode!=="none");
    assert.equal(draft.available([{document:true}]),mode!=="none");
    assert.equal(draft.available([{document:false}]),mode==="channel"||mode==="previews");
    refusal=null;
    input.files=[{type:"audio/wav",size:3}];input.onchange();
    assert.deepEqual(draft.list(),[]);
    if(mode==="none")assert.equal(refusal,null);
    else assert.match(refusal,mode==="documents"?/Visual previews unavailable/:/visual previews only/);
  }
  for(const mime of ["audio/wav","audio/mpeg","audio/mp4","audio/webm","audio/ogg"])
    assert.ok(validMedia(file("saved",mime)));
});

for(const [mode,type] of [["previews","video/mp4"],["channel","video/webm"]])
test("Video without dimensions keeps the failed attachment and caption · "+mode,async t=>{
  const {mediaDraft}=await import("../portal/media.js"),f=await fixture(t);
  const input=f.get("files"),caption=f.get("draft"),send=f.get("send"),create=document.createElement;
  send.append(f.get("failed-file"));send.getClientRects=()=>[];
  f.get("attachments").append(f.get("file-previews"));
  f.get("preview-access").append(new Element("span"));
  document.createElementNS=(_,tag)=>Object.assign(new Element(tag),{cloneNode:()=>new Element(tag)});
  const video=Object.assign(create("video"),{videoWidth:0,videoHeight:0});
  document.createElement=tag=>tag==="video"?video:create(tag);
  let error;
  const draft=mediaDraft({api:f.api,locked:()=>false,feedback(){},previewError:reason=>{error=reason;}});
  draft.setMode(mode);caption.value="Keep this caption.";
  input.files=[{type,name:"Clip",size:3}];input.onchange();
  const [entry]=draft.list();
  video.onloadeddata();await entry.prepared;
  assert.ok(entry.failed&&video.unloaded);assert.equal(draft.list()[0],entry);
  assert.equal(caption.value,"Keep this caption.");assert.equal(f.get("post")["aria-disabled"],"true");
  assert.equal(await draft.upload([entry],()=>true),false);assert.deepEqual(f.calls,[]);
  const message=error;draft.reset();
  assert.equal(message,"Your browser can’t preview this file.");
});

test("Explicit filter reads, sparse cursor pages, original message and keyboard navigation",async t=>{
  const f=await fixture(t),thread="pair:red:blue";
  const pages=[page([],"media",75,thread),page([item(55,{media:[file("a")]})],"media",0,thread),
    page([],"media",75,thread),page([],"links",0,thread)];
  f.read=()=>pages.shift();
  assert.equal(f.calls.length,0);
  await f.shelf.open(thread);await f.shelf.open(thread);
  assert.equal(f.calls.length,1);
  assert(!f.find(".shelf-older").hidden);
  await f.find(".shelf-older").click();f.find(".shelf-jump").click();
  assert.deepEqual(f.jumps,[55]);assert(f.find(".shelf-older").hidden);
  await f.find(".shelf-newer").click();
  f.find(".shelf-tab").onkeydown({key:"ArrowRight",preventDefault(){}});
  await tick();
  assert.equal(f.all(".shelf-tab")[1]["aria-selected"],"true");
  assert(f.all(".shelf-tab")[1].focused);
  assert.deepEqual(f.calls.map(x=>x.query),["media","media&before=75","media","links"]
    .map(s=>"&member=pair%3Ared%3Ablue&category="+s));
});

test("Lazy image preview, original reused for download, no remove or analysis",async t=>{
  const f=await fixture(t);
  f.read=()=>page([item(9,{media:[{...file("photo"),analysis:[{state:"unknown",actor:"hidden"}]}]})]);
  await f.open();assert.equal(f.calls.length,1);
  const preview=f.find(".preview");
  assert.equal(f.find(".delete-file"),undefined);assert.equal(f.find(".analysis"),undefined);
  f.observers[0].show(preview);await tick();
  assert(f.blobs.has(f.find("img").src));
  await Promise.all([preview.click(),f.find(".shelf-save").click()]);
  assert.deepEqual(f.calls.slice(1).map(x=>x.body.part),[-1,0]);
  assert(f.get("photo-view").open);assert(f.blobs.has(f.get("photo-full").src));
  assert.equal(f.saved[0][0],"attachment-9-1.jpg");assert.equal(await f.saved[0][1].text(),"abc");
  f.shelf.reset();assert.equal(f.blobs.size,0);assert(!f.get("photo-view").open);
  assert(!f.get("photo-full").src);assert.equal(f.root.children.length,0);
});

test("A successful Shared photo retry restores its label and accessible name",async t=>{
  const f=await fixture(t);
  f.read=()=>page([item(9,{media:[file("photo")]})]);
  await f.open();
  const preview=f.find(".preview"),name=preview.ariaLabel;
  assert.match(name,/^Open photo · /);
  const state=()=>{
    const label=preview.querySelector("span");
    return {name:preview.ariaLabel,text:label.textContent,retry:label.matches(".photo-retry")};
  };
  f.media=()=>{throw Error("Interrupted read");};
  await preview.click();assert(!f.get("photo-view").open);
  assert.deepEqual(state(),{name:"Try again · "+name,text:"Try again",retry:true});
  f.media=()=>({data:"YWJj"});
  await preview.click();assert(f.get("photo-view").open);
  assert.deepEqual(state(),{name,text:"",retry:false});
  assert.deepEqual(f.calls.filter(x=>x.op==="media").map(x=>x.body.part),[0,0]);
});

for(const type of ["video","audio"])test(type+" playback survives a refresh and stops on removal",async t=>{
  const f=await fixture(t);
  const playing=item(80,{media:[file("clip",type+"/webm")]});
  f.read=()=>page([playing]);await f.open();
  await f.find(".preview").click();
  const player=f.find(type);assert(player.playing);
  f.read=()=>page([item(89,{media:[file("new")]}),structuredClone(playing)]);
  await f.shelf.refresh();
  assert.equal(f.find(type),player);assert(player.playing);
  assert.equal(f.calls.filter(x=>x.op==="media").length,1);
  f.read=()=>page([]);await f.shelf.refresh();
  assert(!player.playing&&player.unloaded&&!player.src);
  assert.equal(f.blobs.size,0);
});

test("Replaced chat fences old metadata and cancels remaining media chunks",async t=>{
  const f=await fixture(t),late=Promise.withResolvers(),chunk=Promise.withResolvers();
  f.read=()=>late.promise;
  const first=f.shelf.open("dm:old");
  f.read=()=>page([item(77,{media:[file("clip","audio/wav",300000)]})]);
  await f.open();late.resolve(page([item(10,{media:[file("old")]})],"media",0,"dm:old"));await first;
  assert(f.calls[0].signal.aborted);assert.equal(f.find("article").dataset.event,77);
  f.media=()=>chunk.promise;
  const loading=f.find(".shelf-save").click();
  const outgoing=f.calls.at(-1);
  f.shelf.reset();assert(outgoing.signal.aborted);
  chunk.resolve({data:Buffer.alloc(256*1024).toString("base64")});await loading;
  assert.equal(f.calls.filter(x=>x.op==="media").length,1);
  assert.equal(f.saved.length+f.blobs.size,0);
});

test("Shared provides only the two categories with retrievable chat content",async t=>{
  const f=await fixture(t);
  f.read=q=>page([],new URLSearchParams(q).get("category"));
  await f.open();
  const tabs=f.all(".shelf-tab");
  assert.deepEqual(tabs.map(el=>[el.dataset.category,el.textContent]),[["media","Files & media"],["links","Links"]]);
  for(const [index,key,next] of [[0,"End",1],[1,"Home",0],[0,"ArrowLeft",1],[1,"ArrowRight",0]]){
    let prevented=false;
    tabs[index].onkeydown({key,preventDefault(){prevented=true;}});await tick();
    assert(prevented);assert.equal(document.activeElement,tabs[next]);
    assert.equal(tabs[next]["aria-selected"],"true");assert.equal(tabs[index]["aria-selected"],"false");
  }
  assert.deepEqual(f.calls.map(x=>new URLSearchParams(x.query).get("category")),["media","links","media","links","media"]);
  assert(f.calls.every(x=>x.op==="thread_files"));
});

test("Shared uses the returned source byline only for that message",async t=>{
  const f=await fixture(t),source=item(14,{member_id:"ren",byline:"Earlier author"});
  f.read=()=>page([{...source,media:[file("photo")]}]);
  await f.open();
  const photo=f.find(".shelf-jump");
  assert.match(photo.ariaLabel,/Go to message #14 · Earlier author ·/);
  await f.shelf.refresh();assert.equal(f.find(".shelf-jump"),photo);
  f.read=()=>page([{...source,links:["https://example.invalid/"]}],"links");
  await f.tab("links");
  const link=f.find(".shelf-jump");
  assert.match(link.textContent,/^Earlier author ·/);assert.match(link.ariaLabel,/message #14 · Earlier author ·/);
  link.click();assert.deepEqual(f.jumps,[14]);
  f.read=()=>page([item(15,{member_id:"ren",links:["https://example.invalid/"]})],"links");
  await f.shelf.refresh();assert.match(f.find(".shelf-jump").textContent,/^Name ren ·/);
});

for(const type of ["audio","video"])test("Shared "+type+" retains its player when only the source name changes",async t=>{
  let name="River Park";
  const f=await fixture(t,()=>name);
  const message=item(74,{member_id:"ren",media:[file("clip",type+"/webm")]});
  f.read=()=>page([message]);await f.open();
  const jump=f.find(".shelf-jump"),preview=f.find(".preview");
  await preview.click();
  const player=f.find(type),url=player.src;
  assert(player.playing);
  const delayed=Promise.withResolvers();
  f.read=()=>delayed.promise;
  const pending=f.shelf.refresh(true);
  // A roster update can beat a previously dispatched attachment read.
  name="Former member";
  delayed.resolve(page([message]));await pending;
  assert(f.find(type)===player);assert(player.playing);
  assert.match(jump.ariaLabel,/message #74 · Former member ·/);
  player.focus();
  f.read=()=>page([{...message,byline:"River Park"}]);await f.shelf.refresh(true);
  assert(f.find(type)===player);assert(document.activeElement===player);
  assert(player.playing&&player.src===url&&f.blobs.has(url));
  assert(f.find(".shelf-jump")===jump);assert.match(jump.ariaLabel,/message #74 · River Park ·/);
  assert.equal(jump.title,jump.ariaLabel);
  assert.equal(f.calls.filter(c=>c.op==="media").length,1);
  jump.click();assert.deepEqual(f.jumps,[74]);
  document.body.focus();
  f.read=()=>page([{...message,member_id:"other"}]);await f.shelf.refresh(true);
  assert(!player.playing&&!f.blobs.has(url));
});

test("Shared link updates and drops only its current source label across retry and room changes",async t=>{
  const f=await fixture(t),source=item(51,{member_id:"ren",links:["https://guide.invalid/"]});
  f.read=()=>page([]);await f.open();
  f.read=()=>page([{...source,byline:"Earlier name"}],"links");await f.tab("links");
  const jump=f.find(".shelf-jump");
  assert.match(jump.textContent,/^Earlier name ·/);
  f.read=()=>page([source],"links");await f.shelf.refresh(true);
  assert(f.find(".shelf-jump")===jump);assert.match(jump.textContent,/^Name ren ·/);
  assert.doesNotMatch(jump.ariaLabel,/Earlier name/);
  f.read=()=>{throw Error("Lookup failed");};await f.shelf.refresh(true);
  assert(!f.find(".shelf-jump"));jump.click();assert.deepEqual(f.jumps,[]);
  f.read=()=>page([{...source,byline:"Current name"}],"links");await f.find(".shelf-retry").click();
  const current=f.find(".shelf-jump");assert.match(current.textContent,/^Current name ·/);
  f.read=()=>page([],"media",0,"group:7");await f.shelf.open("group:7");
  f.read=()=>page([source],"links",0,"group:7");await f.tab("links");
  assert.match(f.find(".shelf-jump").textContent,/^Name ren ·/);
  current.click();assert.deepEqual(f.jumps,[]);
});

test("Shared photo retry keeps the corrected chat caption on the same control",async t=>{
  const f=await fixture(t),message=item(72,{member_id:"ren",media:[file("photo")]});
  f.read=()=>page([message]);await f.open();
  const preview=f.find(".preview");
  f.media=()=>{throw Error("Interrupted");};await preview.click();
  assert.match(preview.ariaLabel,/^Try again · Open photo · Name ren ·/);
  f.read=()=>page([{...message,byline:"River\ufe0f Park"}]);await f.shelf.refresh(true);
  assert(f.find(".preview")===preview);
  assert.match(preview.ariaLabel,/^Try again · Open photo · River Park ·/);
  f.media=()=>({data:"YWJj"});await preview.click();
  assert(f.get("photo-view").open);
  assert.match(preview.ariaLabel,/^Open photo · River Park ·/);
});

test("A caption refresh shares one day formatter only across changed media",async t=>{
  const {conversationReadOrder}=await import("../portal/thread-files.js");
  const f=await fixture(t),clip=item(71,{member_id:"ren",media:[file("a"),file("b")]});
  f.read=()=>page([clip]);await f.open();
  const captions=f.all(".shelf-jump");
  const format=Intl.DateTimeFormat,local=Date.prototype.toLocaleDateString;
  let created=0,native=0;
  Intl.DateTimeFormat=new Proxy(format,{construct(target,args){
    if(args[1]?.day==="numeric"&&args[1]?.month==="short")created++;
    return Reflect.construct(target,args);
  }});
  Date.prototype.toLocaleDateString=function(...args){native++;return local.apply(this,args);};
  try{
    const observe=(row,ren)=>f.shelf.observe({items:[row],names:{ren}},conversationReadOrder());
    observe(clip,"Name ren");
    assert.deepEqual([created,native],[0,0]);
    observe(clip,"River Park");
    assert.deepEqual([created,native],[1,0]);
    assert.equal(captions.length,2);
    assert(captions.every(b=>b.isConnected&&b.ariaLabel.includes("River Park")));
    observe(clip,"River Park");
    const link=item(69,{member_id:"ren",links:["https://guide.invalid/"]});
    f.read=()=>page([link],"links");await f.tab("links");
    observe(link,"River Park");
    assert.match(f.find(".shelf-jump").textContent,/^River Park ·/);
    assert.deepEqual([created,native],[1,0]);
  }finally{
    Date.prototype.toLocaleDateString=local;
    Intl.DateTimeFormat=format;
  }
});

test("Shared retained source captions obey exact cross-reader dispatch order",async t=>{
 const {conversationReadOrder}=await import("../portal/thread-files.js");
 const f=await fixture(t,()=>"Former member"),first=item(71,{member_id:"ren",links:["https://guide.invalid/"]});
 const known={items:[first],names:{ren:"Earlier author"}};
 f.read=()=>page([]);await f.open();
 const pending=Promise.withResolvers();f.read=()=>pending.promise;
 const old=f.tab("links");
 const newer=conversationReadOrder();f.shelf.observe(known,newer);
 pending.resolve(page([first],"links"));await old;
 const jump=f.find(".shelf-jump");assert.match(jump.textContent,/^Earlier author ·/);
 jump.focus();
 const older=conversationReadOrder();
 f.read=()=>page([{...first,byline:"Current name"}],"links");await f.shelf.refresh(true);
 f.shelf.observe(known,older);
 assert(f.find(".shelf-jump")===jump);assert.match(jump.textContent,/^Current name ·/);
 const other={...first,id:72};
 f.shelf.observe({items:[other],names:{ren:"Unrelated page name"}},conversationReadOrder());
 assert.match(jump.textContent,/^Current name ·/);
 f.shelf.observe({items:[first],names:{}},conversationReadOrder());
 assert(f.find(".shelf-jump")===jump);assert.match(jump.textContent,/^Former member ·/);
 assert(document.activeElement===jump);
 f.read=()=>page([],"media",0,"group:7");await f.shelf.open("group:7");
 f.read=()=>page([first],"links",0,"group:7");await f.tab("links");
 assert.match(f.find(".shelf-jump").textContent,/^Former member ·/);
});

test("Shared retains exact intervening caption evidence only for the pending page and visit",async t=>{
 const {conversationReadOrder}=await import("../portal/thread-files.js");
 const f=await fixture(t,()=>"Former member"),first=item(71,{member_id:"ren",links:["https://guide.invalid/"],byline:"Old shelf name"});
 f.read=()=>page([]);await f.open();
 const pending=Promise.withResolvers();f.read=()=>pending.promise;
 const old=f.tab("links");
 const known=conversationReadOrder();
 f.shelf.observe({items:[first],names:{ren:"Current caption"}},known);
 for(let i=0;i<20;i++)
   f.shelf.observe({items:[{...first,id:72+i}],names:{ren:"Unrelated name"}},conversationReadOrder());
 pending.resolve(page([first],"links"));await old;
 const jump=f.find(".shelf-jump");assert.match(jump.textContent,/^Current caption ·/);
 assert.match(jump.ariaLabel,/message #71 · Current caption ·/);jump.focus();
 const earlierUnknown=conversationReadOrder();
 f.shelf.observe({items:[first],names:{ren:"More recent caption"}},conversationReadOrder());
 f.shelf.observe({items:[first],names:{}},earlierUnknown);
 assert.match(jump.textContent,/^More recent caption ·/);
 f.shelf.observe({items:[first],names:{}},conversationReadOrder());
 f.shelf.observe({items:[{...first,id:72}],names:{ren:"Unrelated name"}},conversationReadOrder());
 f.shelf.observe({items:[first],names:{ren:"Old Chat name"}},known);
 assert(f.find(".shelf-jump")===jump&&document.activeElement===jump);
 assert.match(jump.textContent,/^Former member ·/);
 f.read=()=>page([{...first,byline:"Fresh shelf name"}],"links");await f.shelf.refresh(true);
 assert(f.find(".shelf-jump")===jump&&document.activeElement===jump);
 assert.match(jump.textContent,/^Fresh shelf name ·/);
 f.shelf.observe({items:[first],names:{ren:"Old after settlement"}},known);
 assert.match(jump.textContent,/^Fresh shelf name ·/);
 f.read=()=>page([],"media",0,"group:7");await f.shelf.open("group:7");
 f.read=()=>page([first],"links",0,"group:7");await f.tab("links");
 assert.match(f.find(".shelf-jump").textContent,/^Old shelf name ·/);
 assert(f.calls.every(call=>call.op==="thread_files"));
});

test("Only HTTP links without credentials, never load external previews",async t=>{
  const f=await fixture(t);
  f.read=()=>page([]);await f.open();
  f.read=()=>page([item(14,{member_id:"ren",links:["https://example.invalid/a","javascript:alert(1)",
    "file:///example","https://example.invalid/a","http://name:pass@example.invalid","https://other.invalid/"]})],"links");
  await f.tab("links");
  assert.equal(f.all("a").length,2);assert.equal(f.all("img").length,0);
  for(const a of f.all("a"))assert.equal(a.rel,"noopener noreferrer");
  assert.match(f.root.textContent,/Name ren/);
  assert(f.calls.every(x=>x.op==="thread_files"));
  f.all(".shelf-jump")[1].click();assert.deepEqual(f.jumps,[14]);
});

test("Wrong receipts, loops, unavailable items and unsupported media stay out",async t=>{
  const f=await fixture(t),photo=item(64,{media:[file("photo")]});
  f.read=()=>page([photo]);await f.open();
  for(const invalid of [page([photo],"media",0,"dm:wrong"),page([photo],"links"),page([photo],"media",66),page([photo,photo])]){
    f.read=()=>invalid;await f.shelf.refresh();
    assert(!f.find("article"));assert(!f.find(".shelf-retry").hidden);
  }
  f.read=()=>page([{...photo,held:true},item(63,{media:[file("x")],simulated:true}),
    item(62,{media:[file("doc","text/html"),file("big","video/mp4",24*1024*1024+1)]})]);
  await f.find(".shelf-retry").click();assert(!f.find("article"));
  f.read=()=>page([photo],"media",64);await f.shelf.refresh();
  f.read=()=>page([],"media",64);await f.find(".shelf-older").click();
  assert(!f.find(".shelf-retry").hidden);assert(f.find(".shelf-older").hidden);
});

for(const type of ["audio","video"])for(const action of ["delayed","buffering","earlier resume","later resume"])
test("Shared "+type+" respects pending playback across "+action,async t=>{
  const {mediaViewer}=await import("../portal/media.js"),f=await fixture(t);
  const clip=file("clip",type+"/webm"),message=item(77,{media:[clip]});
  const main=mediaViewer(f.api,()=>{}),frame=main.render(message,clip);
  f.get("messages").append(frame);
  try{
    f.read=()=>page([message]);await f.open();
    await frame.querySelector(".preview").click();
    const first=frame.querySelector(type);
    if(action!=="delayed")first.dispatchEvent(new Event("play"));
    if(action==="buffering")first.dispatchEvent(new Event("waiting"));
    if(action.endsWith("resume")){first.pause();first.dispatchEvent(new Event("pause"));}
    if(action==="earlier resume")await first.play();
    const held=Promise.withResolvers();f.media=()=>held.promise;
    const opening=f.find(".preview").click();
    if(action==="later resume")await first.play();
    if(action!=="buffering")first.dispatchEvent(new Event("play"));
    first.dispatchEvent(new Event("playing"));
    held.resolve({data:"YWJj"});await opening;
    const copy=f.find(type);
    assert.equal(copy.paused,action==="later resume");
    if(!copy.paused){copy.dispatchEvent(new Event("play"));copy.dispatchEvent(new Event("playing"));}
    assert(!first.paused,"Loading a second copy must not pause the first");
    assert.equal(copy.paused,action==="later resume");
  }finally{frame.release();main.reset();}
});

// Returning keyboard focus to a playing recording does not supersede a
// pending Play request. Both notifications can belong to an earlier cycle.
for(const type of ["audio","video"])for(const refocus of [false,true])
test("Shared "+type+" keeps the pending request across queued playback, refocus "+refocus,async t=>{
  const {mediaViewer}=await import("../portal/media.js"),f=await fixture(t);
  const clip=file("clip",type+"/webm"),message=item(78,{media:[clip]});
  const main=mediaViewer(f.api,()=>{}),frame=main.render(message,clip);
  f.get("messages").append(frame);
  try{
    f.read=()=>page([message]);await f.open();
    await frame.querySelector(".preview").click();
    const first=frame.querySelector(type);
    const emit=name=>{
      for(const listener of require("node:events").getEventListeners(first,name))
        listener.call(first,{type:name,isTrusted:true,target:first});
    };
    emit("play");first.pause();await first.play();
    const held=Promise.withResolvers();f.media=()=>held.promise;
    const opening=f.find(".preview").click();
    if(refocus){first.focus();emit("focusin");}
    emit("pause");emit("play");
    held.resolve({data:"YWJj"});await opening;
    assert.equal(f.find(type).paused,false);
    assert.equal(first.paused,false);
  }finally{document.body.focus();frame.release();main.reset();}
});

test("Partial media can retry, and hiding the shelf leaves an ordinary chat image open",async t=>{
  const {mediaViewer}=await import("../portal/media.js"),f=await fixture(t),pic=file("i");
  f.read=()=>page([item(9,{media:[pic]})]);await f.open();
  f.media=()=>({data:"YQ=="});await f.find(".shelf-save").click();assert(!f.saved.length);
  f.media=()=>({data:"YWJj"});await f.find(".shelf-save").click();assert.equal(f.saved.length,1);
  const main=mediaViewer(f.api,()=>{});
  const frame=main.render(item(22),pic);f.get("messages").append(frame);
  assert(frame.querySelector(".delete-file"));await frame.querySelector(".preview").click();
  const url=f.get("photo-full").src;f.shelf.reset();
  assert(f.blobs.has(url)&&f.get("photo-view").open);
  frame.release();main.reset();assert.equal(f.blobs.size,0);
});

test("An overlapping change coalesces to one fresh read and never publishes the old reply",async t=>{
  const f=await fixture(t),first=Promise.withResolvers(),second=Promise.withResolvers();
  f.read=()=>first.promise;
  const reading=f.open();
  f.shelf.refresh();f.shelf.refresh();
  f.read=()=>second.promise;
  first.resolve(page([item(11,{media:[file("old")]})]));await tick();
  assert.equal(f.calls.length,2);assert(!f.find("article"));
  second.resolve(page([item(21,{media:[file("new")]})]));await reading;
  assert.equal(f.find("article").dataset.event,21);
});

test("Stamped chunk reads assemble the declared bytes exactly once",async t=>{
  const f=await fixture(t),size=2*256*1024+7;
  f.read=()=>page([item(4,{media:[file("recording","audio/mp4",size)]})]);
  f.media=({event_id,id,part})=>{
    assert.equal(event_id,4);assert.equal(id,"recording");
    return {data:Buffer.alloc(part===2?7:256*1024,part).toString("base64")};
  };
  await f.open();
  await f.find(".shelf-save").click();
  const [filename,data]=f.saved[0];
  assert.equal(filename,"attachment-4-1.m4a");
  assert.equal(data.size,size);assert.equal(data.type,"audio/mp4");
  assert.deepEqual([...new Uint8Array(await data.slice(-8).arrayBuffer())],[1,2,2,2,2,2,2,2]);
  assert.deepEqual(f.calls.slice(1).map(c=>c.body.part),[0,1,2]);
});

test("Passive Shared polling joins a slow read without invalidating its accepted metadata",async t=>{
  const f=await fixture(t),first=Promise.withResolvers(),second=Promise.withResolvers();
  f.read=()=>first.promise;
  const opening=f.open();
  // Equivalent to chat refresh ticks while the initial metadata GET is slow.
  assert.equal(f.shelf.refresh(true),undefined);
  assert.equal(f.shelf.refresh(true),undefined);
  f.read=()=>second.promise;
  first.resolve(page([item(11,{media:[file("first")]})]));await tick();
  try{
    assert.equal(f.calls.length,1,"A timer alone must not discard/reissue a current read.");
    assert.equal(f.find("article").dataset.event,11);
    assert.equal(f.find(".shelf-panel")["aria-busy"],"false");
    // An overdue subsequent timer can now really dispatch its new page.
    const refresh=f.shelf.refresh(true);
    assert.ok(refresh instanceof Promise);assert.equal(f.calls.length,2);
    assert.equal(f.shelf.refresh(true),undefined);
    second.resolve(page([item(21,{media:[file("next")]})]));await refresh;
    assert.equal(f.calls.length,2);assert.equal(f.find("article").dataset.event,21);
  }finally{
    second.resolve(page([item(21,{media:[file("next")]})]));await opening;
  }
});

for(const departed of [false,true])test("Shared category completion after confirmed removal · "+(departed?"departed":"owned"),async t=>{
  const f=await fixture(t),first=Promise.withResolvers(),second=Promise.withResolvers();
  f.read=()=>page([]);await f.open();
  f.read=()=>page([],"links");await f.tab("links");
  const tab=f.all(".shelf-tab").find(el=>el.dataset.category==="media");
  // Supply the DOM focus and attribute reads used by the trusted handler.
  document.hasFocus=()=>true;tab.getAttribute=key=>tab[key];
  f.read=()=>first.promise;
  const reading=tab.onclick({isTrusted:true,currentTarget:tab});
  const panel=f.find(".shelf-panel"),status=f.find(".shelf-status");
  assert.equal(document.activeElement,tab);
  f.shelf.removed(11,"old");f.read=()=>second.promise;
  first.resolve(page([item(11,{media:[file("old")]})]));await tick();
  assert.equal(panel["aria-busy"],"true");assert.equal(status.textContent,"Loading…");
  assert.equal(f.find("article"),undefined);
  if(departed){tab.dispatchEvent(new Event("blur"));document.body.focus();tab.focus();}
  second.resolve(page([item(21,{media:[file("new")]})]));await reading;
  assert.equal(panel["aria-busy"],"false");assert.equal(document.activeElement,tab);
  assert.equal(f.find(".shelf-status"),status);assert.equal(status.role,"status");
  assert.equal(status.textContent,departed?"":"1 attachment on this page.");
  assert.equal(status.classList.contains("sr"),!departed);
  assert.equal(f.find("article").dataset.event,21);assert.equal(f.calls.length,4);
});

test("Confirmed Shared removal still discards an overlapping obsolete page despite passive polling",async t=>{
  const f=await fixture(t),first=Promise.withResolvers(),second=Promise.withResolvers(),old=item(11,{media:[file("old")]});
  f.read=()=>page([old]);await f.open();
  f.read=()=>first.promise;
  const reading=f.shelf.refresh(true);
  f.shelf.refresh(true);
  f.shelf.removed(11,"old");
  assert.equal(f.find("article"),undefined,"Confirmed removed media disappears immediately.");
  f.read=()=>second.promise;
  first.resolve(page([old]));await tick();
  assert.equal(f.calls.length,3);assert.equal(f.find("article"),undefined,"The older in-flight page cannot revive the removed file.");
  second.resolve(page([item(21,{media:[file("next")]})]));await reading;
  assert.equal(f.find("article").dataset.event,21);
  assert.equal(f.calls.length,3);
});

test("Shared timer records only an actually dispatched passive read",()=>{
  const fs=require("node:fs"),path=require("node:path");
  const source=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
  const start=source.indexOf("  function updateSide(list,readAt){"),end=source.indexOf("  function hide(",start);
  assert.ok(start>=0&&end>start);
  const build=Function("gallery","Date","discussion","work",`
    let panel="shared",mediaRefresh=0;
    const inside=()=>true;
    ${source.slice(start,end)}
    return {updateSide,setPanel:value=>{panel=value;},last:()=>mediaRefresh};
  `);
  let now=13001,available=false,attempts=0,dispatched=0;const modes=[];
  const timer=build({observe(){},refresh(passive){
    modes.push(passive);attempts++;
    if(available){dispatched++;return Promise.resolve();}
  }},{now:()=>now},{update(){}},{refresh(){}});
  timer.updateSide({});
  assert.deepEqual({attempts,last:timer.last(),dispatched,modes:[...modes]},
    {attempts:1,last:0,dispatched:0,modes:[true]},"Busy poll must not consume the next refresh interval.");
  now+=3000;available=true;timer.updateSide({});
  assert.deepEqual({attempts,last:timer.last(),dispatched,modes:[...modes]},
    {attempts:2,last:now,dispatched:1,modes:[true,true]});
  now+=5000;timer.updateSide({});assert.equal(attempts,2);
  now+=9000;timer.setPanel("profile");timer.updateSide({});assert.equal(attempts,2);
});


test("Unchanged Shared Links page creates no detached citation elements",async t=>{
  const f=await fixture(t);f.read=()=>page([]);await f.open();
  const links=Array.from({length:16},(_,i)=>item(100-i,{links:Array.from({length:4},(_,j)=>"https://example.invalid/"+i+"/"+j)}));
  // Mixed raw spellings normalize to a single destination per exact post.
  links[0].links.push("https://EXAMPLE.invalid/0/0","http://alice:secret@example.invalid/ignored","javascript:ignored");
  f.read=()=>page(links,"links");await f.tab("links");
  const existing=f.all("a"),count=f.allocations.get("a");assert.equal(existing.length,64);
  for(let i=0;i<5;i++)await f.shelf.refresh(true);
  const made=f.allocations.get("a")-count;
  console.log("SHARED_LINK_ALLOCATIONS",JSON.stringify({anchors:made,rows:existing.length,polls:5}));
  assert.equal(made,0);assert.deepEqual(f.all("a"),existing);
  links[0].links[0]="https://example.invalid/changed";
  links[0].links.splice(4,1);
  await f.shelf.refresh(true);
  assert.equal(f.allocations.get("a")-count,1);assert.equal(f.all("a").length,64);
  assert.equal(f.all("a")[0].href,"https://example.invalid/changed");
  assert.deepEqual(f.all("a").slice(1),existing.slice(1));
  assert.ok(f.all("a").every(a=>a.rel==="noopener noreferrer"));
  assert.ok(f.calls.every(call=>call.op==="thread_files"));
});

test("Inert document metadata requires an exact safe filename and digest",async()=>{
 const {validMedia,isDocument}=await import("../portal/media.js");
 const file={id:"file",mime:"application/json",size:13,filename:"résumé.json",sha256:"a".repeat(64)};
 assert.ok(isDocument(file)&&validMedia(file));
 for(const patch of [{filename:"../a"},{filename:"a/b"},{filename:"a\\b"},{filename:"x\u202ey"},{filename:"."},{filename:""},{filename:"é".repeat(121)},{sha256:"A".repeat(64)},{size:0}]){
   assert.equal(validMedia({...file,...patch}),false);
 }
 assert.equal(isDocument({...file,mime:"image/png"}),false);
});

const statusDocument=(id)=>({id,mime:"application/json",size:13,filename:id+".json",sha256:"a".repeat(64)});
for(const [label,files,expected] of [
  ["document only",[statusDocument("doc")],"1 attachment on this page."],
  ["mixed",[statusDocument("doc"),file("photo")],"2 attachments on this page."],
  ["two documents",[statusDocument("doc1"),statusDocument("doc2")],"2 attachments on this page."]
])test("Shared file status · "+label,async t=>{
  const f=await fixture(t);f.read=()=>page([]);await f.open();
  f.read=()=>page([],"links");await f.tab("links");
  const tab=f.all(".shelf-tab").find(el=>el.dataset.category==="media");
  document.hasFocus=()=>true;tab.getAttribute=key=>tab[key];
  f.read=()=>page([item(21,{media:files})]);
  await tab.onclick({isTrusted:true,currentTarget:tab});
  const status=f.find(".shelf-status");
  assert.equal(f.all("article").length,files.length);
  assert.equal(status.role,"status");assert.equal(status.textContent,expected);
  assert.ok(status.classList.contains("sr"));assert.equal(document.activeElement,tab);
  assert.ok(f.calls.every(c=>c.op==="thread_files"));assert.deepEqual(f.saved,[]);assert.deepEqual(f.jumps,[]);
});

for(const category of ["media","links"])test("Shared file status · "+category+" loading and recovery",async t=>{
  t.mock.timers.enable({apis:["setTimeout"]});
  const f=await fixture(t);
  if(category==="links"){f.read=()=>page([]);await f.open();}
  const pending=Promise.withResolvers();f.read=()=>pending.promise;
  const reading=category==="media"?f.open():f.tab("links");
  const status=f.find(".shelf-status"),label=category==="media"?"files and media":"links";
  const statuses=[status.textContent];
  t.mock.timers.tick(2000);
  statuses.push(status.textContent);
  pending.reject(Error("Synthetic refusal"));await reading;
  statuses.push(status.textContent);
  assert.equal(f.find(".shelf-retry").hidden,false);
  const recovery=Promise.withResolvers();f.read=()=>recovery.promise;
  const checking=f.shelf.refresh(true);
  statuses.push(status.textContent);
  t.mock.timers.tick(2000);
  statuses.push(status.textContent);
  recovery.resolve(page([],category));await checking;
  statuses.push(status.textContent);
  assert.equal(f.find(".shelf-retry").hidden,true);
  assert.ok(f.calls.every(c=>c.op==="thread_files"));assert.deepEqual(f.saved,[]);assert.deepEqual(f.jumps,[]);
  assert.deepEqual(statuses,["Loading…","Still loading "+label+"…","Couldn’t load "+label+".","Checking "+label+"…","Still checking "+label+"…",category==="media"?"No files or media yet.":"No links yet."]);
});
