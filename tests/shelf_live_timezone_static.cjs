// Mounted Shared Media, same Chromium page through a native timezone override.
// Every attachment, preview and response is fictional and local to this fixture.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict"),path=require("node:path");
const {chromium}=require("playwright-core");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const site="https://media.example.invalid",at=Date.UTC(2026,10,2,3,4)/1000;
for(const [width,dir,pending] of [[320,"ltr",false],[1180,"rtl",true]])test("Shared media retained timezone labels at "+width+" "+dir,async t=>{
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",locale:"en-US"});t.after(()=>p.close());
  const cdp=await p.context().newCDPSession(p),requests=[],errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  const zone=async value=>{await cdp.send("Emulation.setTimezoneOverride",{timezoneId:""});await cdp.send("Emulation.setTimezoneOverride",{timezoneId:value});};
  await zone("UTC");
  await p.route("**/*",route=>{
    const u=new URL(route.request().url());
    if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset=utf-8><link rel=stylesheet href="/style.css"><div id="side-shared"></div><dialog id="photo-view"><img id="photo-full"></dialog>'});
    if(u.origin===site&&/^\/(style.css|thread-files.js|media.js|ui.js)$/.test(u.pathname))
      return route.fulfill({path:path.join(__dirname,"../portal",u.pathname)});
    requests.push(u.href);return route.abort();
  });
  await p.goto(site+"/");
  await p.evaluate(async({at,dir})=>{
    document.documentElement.dir=dir;
    const {threadFiles}=await import("/thread-files.js"),root=document.getElementById("side-shared");
    const canvas=document.createElement("canvas");canvas.width=canvas.height=2;
    const paint=canvas.getContext("2d");paint.fillStyle="#748fbc";paint.fillRect(0,0,2,2);
    const data=canvas.toDataURL("image/png").split(",")[1],size=atob(data).length;
    const make=id=>({id,mime:"image/png",size});
    window.rows=[{id:81,member_id:"eng",created_at:at,media:[make("old"),make("sibling")]},
      {id:80,member_id:"eng",created_at:at,media:[{id:"audio",mime:"audio/mpeg",size:5}]}];
    window.calls=[];window.fail=true;window.wait=false;window.formatters=0;
    const Native=Intl.DateTimeFormat;
    Intl.DateTimeFormat=new Proxy(Native,{construct(target,args){
      if(args[1]?.day==="numeric"&&args[1]?.month==="short")formatters++;
      return Reflect.construct(target,args);
    }});
    window.shelf=threadFiles({root,name:()=>"Sam",jump:()=>{},api:async(op,body,query)=>{
      calls.push([op,body,query]);
      if(op==="thread_files")return {thread:"dm:eng",category:"media",items:structuredClone(rows),before:0};
      if(op==="media"){
        if(body.part===0&&body.id==="old"){
          if(fail)throw Error("Fictional interrupted image");
          if(wait)await new Promise(resolve=>window.release=resolve);
        }
        return {data};
      }
      throw Error(op);
    }});
    window.addCard=()=>rows.unshift({id:82,member_id:"eng",created_at:at,media:[make("new")]});
    await shelf.open("dm:eng");
  },{at,dir});
  const old=p.locator('.shelf-entry[data-event="81"]').first(),button=old.locator(".preview");
  const native=()=>p.evaluate(at=>{
    const d=new Date(at*1000);
    return {day:d.toLocaleDateString([],{day:"numeric",month:"short"}),when:"Sam · "+d.toLocaleString()};
  },at);
  const read=()=>p.locator(".shelf-entry").evaluateAll(rows=>rows.map(row=>({
    event:+row.dataset.event,filename:row.mediaName.filename,day:row.mediaName.day,
    caption:row.querySelector(".shelf-jump").textContent,back:row.querySelector(".shelf-jump").ariaLabel,
    title:row.querySelector(".shelf-jump").title,open:row.querySelector(".preview")?.ariaLabel,
    marked:row.mediaName.marked
  })));
  const check=(state,expected,retry=false)=>{
    assert.ok(state.length>=2);
    for(const row of state){
      const audio=row.filename.endsWith(".mp3");
      assert.equal(row.day,expected.day);assert.equal(row.caption,expected.day+(audio?"":" · "+row.filename.slice("attachment-".length)));
      assert.equal(row.back,"Go to message #"+row.event+" · "+expected.when+" · "+row.filename);
      assert.equal(row.title,row.back);
      assert.equal(row.open,(retry&&row.filename==="attachment-81-1.png"?"Try again · ":"")+(audio?"Play audio · ":"Open photo · ")+expected.when+" · "+row.filename);
      assert.equal(!!row.marked,!audio);
    }
  };
  const first=await native();check(await read(),first);
  assert.equal(await p.evaluate(()=>formatters),1);
  await button.focus();await p.keyboard.press("Enter");
  await p.getByRole("button",{name:new RegExp("^Try again · Open photo · .*attachment-81-1")}).waitFor();
  await p.evaluate(pending=>{window.retained=document.querySelector('.shelf-entry[data-event="81"]');window.retainedButton=retained.querySelector(".preview");
    fail=false;wait=pending;
  },pending);
  if(pending){await p.keyboard.press("Enter");await p.waitForFunction(()=>!!window.release);}
  const originalReads=()=>p.evaluate(()=>calls.filter(([op,body])=>op==="media"&&body.part===0).length);
  const pendingReads=await originalReads();
  await zone("America/Los_Angeles");
  const now=await native();assert.notEqual(now.day,first.day);
  await p.evaluate(async()=>{addCard();await shelf.refresh();});
  check(await read(),now,true);
  assert.equal(await originalReads(),pendingReads,"Refresh must not restart any original media read");
  assert.equal(await p.evaluate(()=>formatters),2,"Changed and new media share one fresh formatter");
  assert.ok(await p.evaluate(()=>retained.isConnected&&retainedButton===retained.querySelector(".preview")&&document.activeElement===retainedButton));
  if(pending)await p.evaluate(()=>{wait=false;release();});else await p.keyboard.press("Enter");
  await p.locator("#photo-view[open]").waitFor();
  await p.evaluate(()=>{document.getElementById("photo-view").close();retainedButton.focus();});
  check(await read(),now);
  await zone("UTC");
  assert.deepEqual(await native(),first);
  await p.evaluate(()=>shelf.refresh());
  check(await read(),first);
  assert.equal(await p.evaluate(()=>formatters),3,"Reverse timezone change uses one formatter");
  assert.ok(await p.evaluate(()=>retained.isConnected&&retainedButton===retained.querySelector(".preview")&&document.activeElement===retainedButton));
  const steady=await read();
  const changes=await p.evaluate(async()=>{
    const list=document.querySelector(".shelf-list"),seen=[];
    const observer=new MutationObserver(records=>seen.push(...records));
    observer.observe(list,{subtree:true,attributes:true,childList:true,characterData:true,attributeFilter:["aria-label","title"]});
    try{await shelf.refresh();await new Promise(requestAnimationFrame);return seen.length+observer.takeRecords().length;}
    finally{observer.disconnect();}
  });
  assert.equal(changes,0,"Unchanged refresh must not mutate shelf nodes or labels");
  assert.deepEqual(await read(),steady);
  assert.equal(await p.evaluate(()=>formatters),3,"Unchanged retained rows do not format again");
  assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
});

// The same local timestamp is visible in Files and Links. Keep the exact row,
// its focused control and any file reader through the timezone change.
for(const width of [320,1180])for(const category of ["files","links"])
test("Shared "+category+" retained timezone labels at "+width,async t=>{
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",locale:"en-US"});t.after(()=>p.close());
  const cdp=await p.context().newCDPSession(p),requests=[],errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  const zone=async value=>{await cdp.send("Emulation.setTimezoneOverride",{timezoneId:""});await cdp.send("Emulation.setTimezoneOverride",{timezoneId:value});};
  await zone("UTC");
  await p.route("**/*",route=>{
    const u=new URL(route.request().url());
    if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset=utf-8><link rel=stylesheet href="/style.css"><div id="side-shared"></div><dialog id="photo-view"><img id="photo-full"></dialog>'});
    if(u.origin===site&&/^\/(style.css|thread-files.js|media.js|ui.js)$/.test(u.pathname))
      return route.fulfill({path:path.join(__dirname,"../portal",u.pathname)});
    requests.push(u.href);return route.abort();
  });
  await p.goto(site+"/");
  await p.evaluate(async({at,category,width})=>{
    document.documentElement.dir=width===320?"ltr":"rtl";
    const {threadFiles}=await import("/thread-files.js"),root=document.getElementById("side-shared");
    window.make=id=>({id,member_id:"eng",created_at:at,work:{id,version:1,title:"Fictional note "+id},
      links:["https://reading.example.invalid/note-"+id]});
    window.rows=[make(81),make(80)];window.calls=[];window.jumps=[];
    window.shelf=threadFiles({root,name:()=>"Sam",jump:id=>jumps.push(id),api:async(op,body,query)=>{
      calls.push([op,body,query]);
      if(op==="thread_files"){
        const kind=new URLSearchParams(query).get("category");
        return {thread:"dm:eng",category:kind,items:kind===category?structuredClone(rows):[],before:0};
      }
      if(op==="briefing")return {message_id:81,work:{id:81,version:1,title:"Fictional note 81",body:"A fictional reading passage. ".repeat(60)}};
      throw Error(op);
    }});
    await shelf.open("dm:eng");
  },{at,category,width});
  await p.getByRole("tab",{name:category==="files"?"Files":"Links"}).click();
  const row=p.locator('.shelf-entry[data-event="81"]'),back=row.locator(".shelf-jump");
  await row.waitFor();
  if(category==="files"){
    await row.locator("summary").focus();await p.keyboard.press("Enter");
    await row.locator(".shelf-document").waitFor();
  }
  await back.focus();
  const native=()=>p.evaluate(at=>"Sam · "+new Date(at*1000).toLocaleString(),at);
  const read=()=>p.locator(".shelf-entry").evaluateAll(rows=>rows.map(row=>{
    const b=row.querySelector(".shelf-jump");
    return {event:+row.dataset.event,caption:b.textContent,name:b.ariaLabel,title:b.title};
  }));
  const check=(state,when)=>{
    assert.ok(state.length>=2);
    for(const row of state){
      assert.equal(row.caption,when);
      assert.equal(row.name,"Go to message #"+row.event+" · "+when);
      assert.equal(row.title,row.name);
    }
  };
  await p.evaluate(()=>{
    window.retained=document.querySelector('.shelf-entry[data-event="81"]');
    window.retainedButton=retained.querySelector(".shelf-jump");
    window.retainedReader=retained.querySelector(".shelf-document");
  });
  const owned=()=>p.evaluate(()=>retained.isConnected&&retainedButton===retained.querySelector(".shelf-jump")&&
    document.activeElement===retainedButton&&retainedReader===retained.querySelector(".shelf-document"));
  const first=await native();check(await read(),first);assert.ok(await owned());
  const before=await p.evaluate(()=>calls.length);
  await zone("America/Los_Angeles");const now=await native();assert.notEqual(now,first);
  await p.evaluate(async()=>{rows.unshift(make(82));await shelf.refresh();});
  check(await read(),now);assert.ok(await owned());
  assert.equal(await p.evaluate(()=>calls.length),before+1);
  await zone("UTC");assert.equal(await native(),first);
  await p.evaluate(()=>shelf.refresh());
  check(await read(),first);assert.ok(await owned());
  const steady=await read(),changes=await p.evaluate(async()=>{
    const list=document.querySelector(".shelf-list"),seen=[];
    const observer=new MutationObserver(records=>seen.push(...records));
    observer.observe(list,{subtree:true,attributes:true,childList:true,characterData:true,attributeFilter:["aria-label","title"]});
    try{await shelf.refresh();await new Promise(requestAnimationFrame);return seen.length+observer.takeRecords().length;}
    finally{observer.disconnect();}
  });
  assert.equal(changes,0);assert.deepEqual(await read(),steady);assert.ok(await owned());
  assert.equal(await p.evaluate(()=>calls.length),before+3);
  assert.deepEqual(await p.evaluate(()=>jumps),[]);
  assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
});

for(const [width,dir] of [[320,"ltr"],[1180,"rtl"]])for(const variant of ["literal","ignorable URL","NFC URL","ignorable author","NFC author"])
test("Shared links · repeated URL names exact source message "+width+" "+dir+(variant==="literal"?"":" "+variant),async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",locale:"en-US"});t.after(()=>p.close());
 const cdp=await p.context().newCDPSession(p),requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));
 const zone=async value=>{await cdp.send("Emulation.setTimezoneOverride",{timezoneId:""});await cdp.send("Emulation.setTimezoneOverride",{timezoneId:value});};await zone("UTC");
 await p.route("**/*",route=>{const u=new URL(route.request().url());
  if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:
    '<!doctype html><meta charset=utf-8><link rel=stylesheet href="/style.css"><div id="side-shared"></div><dialog id="photo-view"><img id="photo-full"></dialog>'});
  if(u.origin===site&&/^\/(style.css|thread-files.js|media.js|ui.js)$/.test(u.pathname))return route.fulfill({path:path.join(__dirname,"../portal",u.pathname)});
  requests.push(u.href);return route.abort();});
 await p.goto(site+"/");
 await p.evaluate(async({at,dir,variant})=>{document.documentElement.dir=dir;const {threadFiles}=await import("/thread-files.js"),root=document.getElementById("side-shared");
  window.same="https://reading.example.invalid/"+(variant==="NFC URL"?"Café":variant==="ignorable URL"?"Sample":"reference");
  window.duplicate=variant==="ignorable URL"?same+"\u034f":variant==="NFC URL"?same.normalize("NFD"):same;
  window.other="https://reading.example.invalid/ordinary";
  window.authors=variant==="ignorable author"?["Sam","Sam\u034f"]:variant==="NFC author"?["Café","Cafe\u0301"]:["Sam","Sam"];
  window.make=(id,url)=>({id,member_id:id===82&&variant.endsWith("author")?"other":"eng",created_at:at,links:[url]});window.rows=[make(81,same),make(79,other)];window.calls=[];window.jumps=[];
  window.shelf=threadFiles({root,name:id=>authors[id==="other"?1:0],jump:id=>jumps.push(id),api:async(op,body,query)=>{
   calls.push([op,body,query]);if(op!=="thread_files")throw Error(op);const category=new URLSearchParams(query).get("category");
   return {thread:"dm:eng",category,items:category==="links"?structuredClone(rows):[],before:0};}});await shelf.open("dm:eng");},{at,dir,variant});
 await p.getByRole("tab",{name:"Links"}).click();
 const row=id=>p.locator(`.shelf-entry[data-event="${id}"]`),back=id=>row(id).locator(".shelf-jump");await back(81).focus();
 await p.evaluate(()=>{window.retained=document.querySelector('.shelf-entry[data-event="81"]');window.retainedButton=retained.querySelector(".shelf-jump");});
 const owned=()=>p.evaluate(()=>retained.isConnected&&retainedButton===retained.querySelector(".shelf-jump")&&document.activeElement===retainedButton);
 const when=()=>p.evaluate(at=>authors.map(author=>author+" · "+new Date(at*1000).toLocaleString()),at);
 const expected=await p.evaluate(()=>[same,duplicate,other]);
 const read=()=>p.locator(".shelf-entry").evaluateAll(rows=>rows.map(row=>{const b=row.querySelector(".shelf-jump"),a=row.querySelector(".shelf-link");return {id:+row.dataset.event,caption:b.textContent,name:b.ariaLabel,title:b.title,url:a.getAttribute("href"),text:a.querySelector("small").textContent};}));
 const check=(state,time,ids,marked)=>{assert.deepEqual(state.map(r=>r.id),ids);for(const r of state){
  const raw=expected[r.id===79?2:r.id===82?1:0],caption=time[r.id===82?1:0];
  assert.equal(r.caption,caption+(marked.includes(r.id)?" · Message #"+r.id:""));assert.equal(r.name,"Go to message #"+r.id+" · "+caption);assert.equal(r.title,r.name);
  assert.equal(r.url,new URL(raw).href);assert.equal(r.text,raw);
 }};
 const first=await when();check(await read(),first,[81,79],[]);assert.ok(await owned());const count=await p.evaluate(()=>calls.length);
 await p.evaluate(async()=>{rows.unshift(make(82,duplicate));await shelf.refresh();});const duplicate=await read();console.log("SHARED_LINK_SOURCE_IDENTITY",JSON.stringify({width,dir,variant,duplicate}));
 check(duplicate,first,[82,81,79],[82,81]);assert.ok(await owned());
 // Every non-space glyph of the exact visible source reference must be
 // readable in the actual native control. No link or jump is activated.
 for(const id of [82,81]){const geometry=await back(id).evaluate(async(el,id)=>{el.scrollIntoView({block:"center",behavior:"instant"});const {elementPlacement}=await import("/ui.js"),p=elementPlacement(el),n=el.firstChild,r=new Range(),needle="Message #"+id,start=n.data.lastIndexOf(needle),glyphs=[];for(let i=start;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);const g=r.getBoundingClientRect();glyphs.push({positive:g.width>0&&g.height>0,full:g.top>=p.clip.top-.5&&g.bottom<=p.clip.bottom+.5&&g.left>=p.clip.left-.5&&g.right<=p.clip.right+.5,hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});}return {start,glyphs};},id);assert.ok(geometry.start>=0&&geometry.glyphs.length===10&&geometry.glyphs.every(g=>g.positive&&g.full&&g.hit),JSON.stringify({id,geometry}));}
 assert.ok(await owned());
 await zone("America/Los_Angeles");const west=await when();assert.notDeepEqual(west,first);await p.evaluate(()=>shelf.refresh());check(await read(),west,[82,81,79],[82,81]);assert.ok(await owned());
 await p.evaluate(async()=>{rows=rows.filter(r=>r.id!==82);await shelf.refresh();});check(await read(),west,[81,79],[81]);assert.ok(await owned());
 await zone("UTC");await p.evaluate(()=>shelf.refresh());check(await read(),first,[81,79],[81]);assert.ok(await owned());
 const changes=await p.evaluate(async()=>{const seen=[],observer=new MutationObserver(records=>seen.push(...records));observer.observe(document.querySelector(".shelf-list"),{subtree:true,attributes:true,childList:true,characterData:true});try{await shelf.refresh();await new Promise(requestAnimationFrame);return seen.length+observer.takeRecords().length;}finally{observer.disconnect();}});
 assert.equal(changes,0);assert.ok(await owned());assert.equal(await p.evaluate(()=>calls.length),count+5);
 assert.deepEqual(await p.evaluate(()=>jumps),[]);assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
});
