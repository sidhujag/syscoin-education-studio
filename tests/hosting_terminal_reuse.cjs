// Actual mounted Hosting reader with fictional masked invitation receipts.
// All reads are intercepted. No real address, invitation, clipboard or service action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),site="https://hosting.example.invalid",now=1800000000;
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function fixture(t,width,count,edges=false){
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});
  const errors=[],blocked=[];p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{try{assert.deepEqual(await p.evaluate(()=>posts),[]);assert.deepEqual(errors,[]);assert.deepEqual(blocked,[]);}finally{await p.close();}});
  await p.route("**/*",route=>{
    const u=new URL(route.request().url());
    if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:
      fs.readFileSync(path.join(root,"index.html"),"utf8").replace('<script type="module" src="/app.js"></script>',"")});
    if(u.origin===site&&/^\/(hosting|ui|peer-compute)\.js$|^\/[a-z-]+\.css$|^\/syscoin\.svg$/.test(u.pathname))
      return route.fulfill({path:path.join(root,u.pathname)});
    blocked.push(u.href);return route.abort();
  });
  await p.clock.install({time:new Date(now*1000)});
  await p.goto(site+"/");
  await p.evaluate(async({count,edges,now})=>{
    const {hostingPanel}=await import("/hosting.js");
    window.articles=0;window.reads=0;window.posts=[];window.prompts=[];window.allowed=true;window.freshRead=true;
    const native=document.createElement;document.createElement=function(tag,...args){if(tag==="article")articles++;return native.call(this,tag,...args);};
    window.confirm=question=>{prompts.push(question);return false;};
    const ref=i=>(Math.imul(i+1,2654435761)>>>0).toString(16).padStart(8,"0")+"f".repeat(24);
    const invites=Array.from({length:count},(_,i)=>({ref:ref(i),revision:2,masked:String.fromCharCode(97+i%8)+"•••@e•••.com",
      state:i%2?"revoked":"claimed",delivery:"sent",stage:"invitation",expires:now-100,created:now-(i+1)*86400}));
    invites.unshift({ref:"a1234567"+"1".repeat(24),revision:1,masked:"a•••@e•••.com",state:"pending",delivery:"queued",
      stage:"invitation",expires:now+3600,created:now});
    if(edges){
      Object.assign(invites[1],{ref:"f1c71000"+"1".repeat(24),masked:"a•••@e•••.com"});
      Object.assign(invites[2],{ref:"f1c71000"+"2".repeat(24),masked:"a•••@e•••.com"});
      Object.assign(invites[3],{state:"expired",revision:1});
    }
    window.board={state:"active",batch:"fiction",preview:"",invite:true,email:{enabled:true,invites,proposals:[]}};
    const host={state:"off",slot:"",reader:false,revision:1,options:[]};
    window.panel=hostingPanel({api:async(op,body)=>{
      if(body){posts.push([op,body]);throw Error("Unexpected change");}
      if(op==="assembly"){reads++;if(window.holdAssembly)await window.holdAssembly();return structuredClone(board);}if(op==="meet-host")return structuredClone(host);
      throw Error(op);
    },visible:()=>allowed,fresh:()=>freshRead,freshUntil:()=>freshRead?Date.now()+120000:0,settings:()=>({}),
    coordinator:()=>null,goalChanged:()=>{}});
    document.getElementById("workspace").hidden=false;document.getElementById("team").hidden=true;
    document.getElementById("settings").hidden=false;document.getElementById("hosting").hidden=false;
    document.getElementById("hosting").open=true;
  },{count,edges,now});
  const list=p.locator("#email-invitations"),rows=list.locator("article"),refresh=p.locator("#hosting-refresh");
  await rows.nth(count).waitFor({timeout:8000});
  const wait=async before=>p.waitForFunction(n=>reads===n&&!document.getElementById("hosting-refresh").disabled,before+1,{timeout:8000});
  const read=async(change,pulse=false)=>{
    if(change)await p.evaluate(change);
    const before=await p.evaluate(()=>reads);
    if(pulse)await p.clock.fastForward(15100);else await refresh.evaluate(e=>e.click());
    await wait(before);
  };
  return {p,list,rows,refresh,read,wait};
}
for(const [width,count] of [[320,20],[1180,100],[320,300]])test("Current queued pulse retains terminal receipts without detached articles "+width+" "+count,async t=>{
  const {p,list,rows,read}=await fixture(t,width,count);
  const initial=await list.evaluate(e=>{
    window.initialRows=[...e.children];const selected=initialRows[2],text=selected.querySelector("strong").firstChild;
    selected.scrollIntoView({block:"center"});const range=new Range();range.selectNodeContents(text);
    getSelection().removeAllRanges();getSelection().addRange(range);
    window.detached=false;window.observer=new MutationObserver(records=>{
      for(const r of records)for(const n of r.removedNodes)if(initialRows.slice(1).includes(n))detached=true;
    });observer.observe(e,{childList:true});
    return {created:articles,html:e.innerHTML,selected:getSelection().toString()};
  });
  assert.equal(initial.created,count+1);assert.ok(initial.selected);
  await read(null,true); // existing actual 15s queued delivery timer
  await read();await read(null,true);
  const end=await list.evaluate(e=>{
    observer.disconnect();return {created:articles,html:e.innerHTML,selected:getSelection().toString(),retained:initialRows.slice(1).filter((r,i)=>r===e.children[i+1]&&r.isConnected).length,
      activeNew:initialRows[0]!==e.children[0]&&!initialRows[0].isConnected,detached,reads};
  });
  assert.equal(end.created,count+4,"Only three newly bound actionable rows may be created");
  assert.equal(end.retained,count);assert.equal(end.detached,false);assert.ok(end.activeNew);
  assert.equal(end.html,initial.html);assert.equal(end.selected,initial.selected);assert.equal(end.reads,4);
  const revoke=rows.first().getByRole("button",{name:/Revoke invitation/});
  assert.equal(await revoke.count(),1);
  const old=await revoke.elementHandle(),name=await revoke.getAttribute("aria-label");
  await revoke.focus();await read(null,true);
  assert.ok(await revoke.evaluate(button=>button===document.activeElement&&button.isConnected));
  assert.equal(await old.evaluate(button=>button.isConnected),false);
  assert.equal(await revoke.getAttribute("aria-label"),name);
  assert.ok(await p.evaluate(()=>document.getElementById("hosting").open&&initialRows.slice(1).every(row=>row.isConnected)&&articles===initialRows.length+4));
});
test("Current terminal projection invalidation, selection, identity and batch fences",async t=>{
  const {p,list,rows,refresh,read,wait}=await fixture(t,320,8,true);
  const snapshot=()=>list.evaluate(e=>[...e.children].map(row=>({label:row.querySelector("strong").textContent,detail:row.querySelector("small").textContent,
    actions:[...row.querySelectorAll("button")].map(b=>[b.textContent,b.ariaLabel,b.disabled])})));
  const keep=async index=>rows.nth(index).evaluate(row=>{
    window.kept=row;row.scrollIntoView({block:"center"});const r=new Range();r.selectNodeContents(row.querySelector("strong").firstChild);
    getSelection().removeAllRanges();getSelection().addRange(r);return getSelection().toString();
  });
  const before=await snapshot();assert.notEqual(before[1].label,before[2].label);assert.ok(before[1].label.includes("f1c71000")&&before[2].label.includes("f1c71000"));
  assert.equal(before[3].actions[0][0],"Reissue");
  const selected=await keep(2);
  const oldAction=await rows.first().locator("button").last().elementHandle();
  await read(null,true);
  assert.ok(await rows.nth(2).evaluate(row=>row===kept&&row.isConnected));assert.equal(await p.evaluate(()=>getSelection().toString()),selected);
  assert.equal(await oldAction.evaluate(b=>b.isConnected),false);
  await oldAction.evaluate(b=>b.click());assert.deepEqual(await p.evaluate(()=>prompts),[]);
  await rows.first().locator("button").last().click();assert.equal(await p.evaluate(()=>prompts.length),1); // denied synthetic confirmation, no post
  // Removing a display collision invalidates both rendered identity aliases.
  await rows.nth(1).evaluate(row=>window.collision=row);
  await keep(2);
  await read(()=>board.email.invites[1].masked="b•••@e•••.com");
  const distinct=await snapshot();assert.notEqual(distinct[1].label,before[1].label);assert.notEqual(distinct[2].label,before[2].label);
  assert.equal(await p.evaluate(()=>collision.isConnected||kept.isConnected),false);
  // A state/revision change cannot retain an old terminal row.
  await keep(4);await read(()=>{board.email.invites[4].state="revoked";board.email.invites[4].revision++;});
  assert.equal(await p.evaluate(()=>kept.isConnected),false);assert.match((await snapshot())[4].detail,/Revoked/);
  // An expired invitation is actionable only while invitation delivery is enabled.
  await rows.nth(3).evaluate(row=>window.expired=row);
  await read(()=>board.email.enabled=false);
  assert.equal(await p.evaluate(()=>expired.isConnected),false);assert.equal((await snapshot())[3].actions.length,0);
  await keep(3);const localBefore=(await snapshot())[3].detail;
  const cdp=await p.context().newCDPSession(p);
  await cdp.send("Emulation.setTimezoneOverride",{timezoneId:"America/Los_Angeles"});
  await cdp.send("Emulation.setLocaleOverride",{locale:""});await cdp.send("Emulation.setLocaleOverride",{locale:"fr-FR"});
  assert.deepEqual(await p.evaluate(()=>{const f=Intl.DateTimeFormat().resolvedOptions();return [f.locale,f.timeZone];}),["fr-FR","America/Los_Angeles"]);
  await read();assert.equal(await p.evaluate(()=>kept.isConnected),false);
  const localAfter=(await snapshot())[3].detail;
  const expected=await p.evaluate(()=>"Expired "+new Date(board.email.invites[3].expires*1000).toLocaleString());
  assert.equal(localAfter,expected);assert.notEqual(localAfter,localBefore);
  // Membership/order changes use the previous selected-receipt reconciliation.
  const reselected=await keep(5);
  await read(()=>{const x=board.email.invites.splice(5,1)[0];board.email.invites.splice(1,0,x);});
  assert.ok(await rows.nth(1).evaluate(row=>row===kept&&row.isConnected));assert.equal(await p.evaluate(()=>getSelection().toString()),reselected);
  await read(()=>board.email.invites.splice(1,1));assert.equal(await p.evaluate(()=>kept.isConnected),false);
  // Exact fresh keyboard Refresh binds active controls to current response.
  const earlier=await p.evaluate(()=>reads);await refresh.press("Enter");await wait(earlier);
  await keep(2);await read(()=>board.batch="different-fictional-batch");assert.equal(await p.evaluate(()=>kept.isConnected),false);
  await keep(2);await read(()=>freshRead=false);assert.equal(await p.evaluate(()=>kept.isConnected),false);
  assert.ok(await rows.first().locator("button").last().isDisabled());
  await p.evaluate(()=>{freshRead=true;allowed=false;panel.suspend();document.getElementById("hosting").hidden=true;});
  assert.equal(await rows.count(),0);
  const retired=await p.evaluate(()=>reads);await p.clock.fastForward(32000);assert.equal(await p.evaluate(()=>reads),retired);
});

for(const width of [320,1180])for(const mode of ["failed","empty","newer focus","unchanged","late focus"])
test("Passive invitation history focus retires only the current hidden reader "+width+" "+mode,async t=>{
  const {p,list,rows,refresh,wait}=await fixture(t,width,20);
  const outside=p.locator("#hosting > summary"),old=await rows.nth(2).elementHandle();
  const focusReader=async()=>{
    await list.scrollIntoViewIfNeeded();
    await list.evaluate(e=>{e.scrollTop=80;e.focus({preventScroll:true});});
    assert.ok(await list.evaluate(e=>e===document.activeElement&&e.getClientRects().length&&document.hasFocus()));
  };
  if(mode==="late focus")await outside.focus();else await focusReader();
  const before=await p.evaluate(()=>reads);
  await p.evaluate(()=>{window.holdAssembly=()=>new Promise((resolve,reject)=>{window.settlePoll=failed=>{
    window.holdAssembly=null;failed?reject(Object.assign(Error("Synthetic unavailable"),{status:503})):resolve();
  };});});
  await p.clock.fastForward(15100);
  await p.waitForFunction(()=>typeof settlePoll==="function"&&document.getElementById("hosting-refresh").disabled);
  if(mode==="newer focus"){await outside.focus();assert.ok(await outside.evaluate(e=>e===document.activeElement));}
  if(mode==="late focus")await focusReader();
  const previousScroll=await list.evaluate(e=>e.scrollTop),previousOuter=await p.evaluate(()=>scrollY);
  await p.evaluate(mode=>{
    if(mode==="empty")board.email.invites=[];
    settlePoll(["failed","newer focus","late focus"].includes(mode));
  },mode);
  await wait(before);
  const focus=await p.evaluate(()=>({id:document.activeElement.id,tag:document.activeElement.tagName,outer:scrollY}));
  console.log("INVITATION_RETIRED_READER",JSON.stringify({width,mode,focus,previousScroll,previousOuter}));
  if(mode==="unchanged"){
    assert.ok(await list.evaluate(e=>e===document.activeElement));
    assert.ok(await old.evaluate(e=>e.isConnected));
    assert.equal(await list.evaluate(e=>e.scrollTop),previousScroll);
    assert.equal(await p.evaluate(()=>scrollY),previousOuter);
    assert.equal(await rows.count(),21);
  }else{
    assert.ok(await list.isHidden());assert.equal(await rows.count(),0);assert.equal(await old.evaluate(e=>e.isConnected),false);
    if(mode==="newer focus")assert.ok(await outside.evaluate(e=>e===document.activeElement));
    else{
      assert.ok(await refresh.evaluate(e=>e===document.activeElement&&!e.disabled));
      await p.waitForFunction(async()=>{
        const {elementPlacement}=await import("/ui.js"),e=document.getElementById("hosting-refresh"),r=elementPlacement(e)?.rect;
        return !!r&&elementPlacement(e).full&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      });
    }
    assert.equal(await p.locator("#assembly-message").textContent(),mode==="empty"?"":"Couldn’t check shared work. Refresh.");
  }
  assert.deepEqual(await p.evaluate(()=>[posts,prompts]),[[],[]]);
});
