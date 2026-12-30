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
