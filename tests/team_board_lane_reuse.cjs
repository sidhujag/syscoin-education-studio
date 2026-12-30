// Mounted offline team-board task lanes. All task records and API responses are fictional.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),site="https://board.example.invalid";
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const ids=["ready","working","attention","review","done"];
async function fixture(t,width){
  const p=await browser.newPage({offline:true,viewport:{width,height:760},serviceWorkers:"block"});
  const errors=[],blocked=[];
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{try{assert.deepEqual(errors,[]);assert.deepEqual(blocked,[]);assert.deepEqual(await p.evaluate(()=>writes),[]);}finally{await p.close();}});
  await p.route("**/*",r=>{
    let u=new URL(r.request().url());
    if(u.origin===site&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:fs.readFileSync(root+"/index.html","utf8").replace('<script type="module" src="/app.js"></script>',"")});
    if(u.origin===site&&/^\/(team-board|ui|portraits|portrait-image)\.js$|^\/[a-z-]+\.css$|^\/syscoin\.svg$|^\/(p01|team)\.png$/.test(u.pathname))
      return r.fulfill({path:root+u.pathname});
    blocked.push(u.href);return r.abort();
  });
  await p.goto(site+"/");
  await p.evaluate(async ids=>{
    const {teamBoard}=await import("/team-board.js"),{node,avatarInitials,avatarHue}=await import("/ui.js");
    const {paintPortrait}=await import("/portraits.js");
    window.boardRoot=document.getElementById("team-board");
    for(const id of ["workspace","team","directory","team-board","team-all"])document.getElementById(id).hidden=false;
    window.clock=1800000000;window.names={a:"Alpha",b:"Beta",c:"Gamma",d:"Retired"};
    window.people={a:{id:"a",name:"Alpha",sector:"Engineering",portrait:"p01"},b:{id:"b",name:"Beta",sector:"Research"},c:{id:"c",name:"Gamma",sector:"Research"}};
    window.labels={};window.items=Object.fromEntries(ids.map((id,j)=>[id,Array.from({length:15},(_,i)=>({
      key:"task:"+(j*100+i+1),title:"Task "+j+" / "+i,state:id==="attention"?"blocked":id==="review"?"submitted":id==="ready"?"offered":id==="working"?"working":"approved",
      assignees:["a","b"],creator:"c",closed:id==="done",updated:clock-3600-i*3600,reported_at:clock-36000-i*3600,
      update:"Synthetic next step",blocker:"Synthetic blocker",reviewer:"c",reporter:"d",assignee_count:2,department_count:2
    }))]));
    window.snapshot=()=>({names,lanes:ids.map(id=>({id,count:items[id].length,items:items[id].slice(0,3),before:items[id].length>3?id+"-cursor":""})),
      decisions:{count:0,items:[],before:""},expanded:Object.fromEntries(ids.map(id=>[id,{count:items[id].length,items:items[id].slice(3,15),before:"",offset:3}]))});
    window.creates=0;window.dates=0;window.writes=[];window.opened=[];window.reads=0;window.refused=false;
    const create=document.createElement;
    document.createElement=function(...args){creates++;return create.apply(this,args);};
    const native=Date.prototype.toLocaleString;
    Date.prototype.toLocaleString=function(...args){dates++;return native.apply(this,args);};
    window.board=teamBoard({api:async(op,body)=>{
      if(op!=="team-board"||body){writes.push([op,body]);throw Error("Unexpected action");}
      reads++;if(refused)throw Object.assign(Error("Synthetic scope change"),{status:403});return structuredClone(snapshot());
    },visible:()=>true,now:()=>clock,person:id=>people[id],avatar:p=>{
      // Same avatar inputs and native factory as app.js.
      const face=node("span","avatar",avatarInitials(p.name));
      face.dataset.hue=p.sector==="studio"?0:avatarHue(p.sector||"");
      face.ariaHidden="true";
      return paintPortrait(face,p.portrait);
    },contact:p=>labels[p.id]||p.name,elapsed:t=>Math.floor((clock-t)/3600)+"h ago",
      task:(key,opener)=>opened.push({key,active:document.activeElement===opener,connected:opener.isConnected}),decision:()=>{},evidence:()=>{}});
    await board.refresh();
  },ids);
  return p;
}
const lane=(p,id)=>p.locator('#board-lanes [data-lane="'+id+'"]');
const cards=p=>p.locator("#board-lanes .team-card");
const refresh=p=>p.evaluate(()=>board.refresh());
async function expand(p){
  for(const id of ids){
    const before=await p.evaluate(()=>reads);
    await lane(p,id).locator('[data-board-action="'+id+'-next"]').press("Enter");
    await p.waitForFunction(n=>reads===n+1&&!boardRoot.hasAttribute("aria-busy"),before);
  }
  await p.evaluate(()=>{document.activeElement.blur();window.scrollTo(0,0);});
  assert.equal(await cards(p).count(),75);
}
for(const width of [320,1180])test("No detached task lane construction on unchanged board refresh "+width,async t=>{
  const p=await fixture(t,width);
  async function sample(expected){
    assert.equal(await cards(p).count(),expected);
    const sample=await p.evaluate(async()=>{
      const lanes=document.getElementById("board-lanes"),rows=[...lanes.querySelectorAll(".team-card")],html=lanes.innerHTML;
      rows[1].focus({preventScroll:true});
      let times=[],work=[];
      for(let i=0;i<20;i++){
        const start=performance.now(),before=creates;
        await board.refresh();void lanes.offsetHeight;
        times.push(performance.now()-start);work.push(creates-before);
      }
      return {retained:rows.every((r,i)=>r===lanes.querySelectorAll(".team-card")[i]&&r.isConnected),
        focused:document.activeElement===rows[1],html:html===lanes.innerHTML,work:[...new Set(work)],
        median:times.sort((a,b)=>a-b)[10]};
    });
    assert.ok(sample.retained&&sample.focused&&sample.html,JSON.stringify(sample));
    console.log("BOARD_WORK",JSON.stringify({width,expected,...sample}));
    return sample.work;
  }
  const collapsed=await sample(15);
  await expand(p);
  const expanded=await sample(75);
  // Tools & skills unchanged shell is still rendered and compared. None of
  // the 15 or 75 exact task cards should be constructed again.
  assert.ok([...collapsed,...expanded].every(count=>count<20),"Repeated board reads must not build detached lanes: "+[collapsed,expanded]);
});
test("Board task lane reuse follows every current display and pager transition",async t=>{
  const p=await fixture(t,1180);
  const card=key=>p.locator('[data-task-key="'+key+'"]');
  await expand(p);
  await card("task:1").focus();
  const old=await card("task:1").elementHandle();
  const snapshot=()=>p.locator("#board-lanes").evaluate(e=>e.innerHTML);
  let markup=await snapshot();
  async function change(fn){await p.evaluate(fn);await refresh(p);const next=await snapshot();assert.notEqual(next,markup);markup=next;}
  await change(()=>{items.ready[0].title="Changed exact task title";});
  assert.equal(await card("task:1").locator("strong").textContent(),"Changed exact task title");
  assert.ok(await card("task:1").evaluate(e=>document.activeElement===e));
  assert.equal(await old.evaluate(e=>e.isConnected),false);
  await change(()=>{labels.a="Alpha · exact contact suffix";});
  assert.ok((await card("task:1").locator(".team-owner b").getAttribute("title")).includes("exact contact suffix"));
  await change(()=>{people.a.portrait="p02";});
  assert.equal(await card("task:1").locator(".avatar").first().getAttribute("data-portrait"),"p02");
  await change(()=>{people.a.sector="Research";});
  assert.equal(await card("task:1").locator(".team-place").textContent(),"Research");
  const hue=await p.evaluate(async()=>{const {avatarHue}=await import("/ui.js");return String(avatarHue("Research"));});
  assert.equal(await card("task:1").locator(".avatar").first().getAttribute("data-hue"),hue);
  await change(()=>{names.d="Renamed retired reporter";});
  assert.ok((await card("task:201").locator(".team-progress").textContent()).includes("Renamed retired reporter"));
  await change(()=>{clock+=3600;});
  assert.equal(await card("task:1").locator(".team-updated").textContent(),"Updated 2h ago");
  const cdp=await p.context().newCDPSession(p),priorStamp=await card("task:1").locator(".team-updated").getAttribute("title");
  const oldZone=await p.evaluate(()=>new Intl.DateTimeFormat().resolvedOptions().timeZone);
  await cdp.send("Emulation.setTimezoneOverride",{timezoneId:(await p.evaluate(()=>new Date(items.ready[0].updated*1000).getTimezoneOffset()))?"UTC":"America/Los_Angeles"});
  await refresh(p);
  const local=await p.evaluate(()=>new Date(items.ready[0].updated*1000).toLocaleString());
  const newZone=await p.evaluate(()=>new Intl.DateTimeFormat().resolvedOptions().timeZone);
  console.log("BOARD_ZONE",JSON.stringify({oldZone,newZone,priorStamp,local,count:await cards(p).count()}));
  assert.notEqual("Updated "+local,priorStamp);
  assert.equal(await card("task:1").locator(".team-updated").getAttribute("title"),"Updated "+local);
  assert.ok(await card("task:1").evaluate(e=>document.activeElement===e));
  const priorLocale=await p.evaluate(()=>new Intl.DateTimeFormat().resolvedOptions().locale);
  await cdp.send("Emulation.setLocaleOverride",{locale:priorLocale.startsWith("fr")?"en_US":"fr_FR"});
  await refresh(p);
  const localized=await p.evaluate(()=>new Date(items.ready[0].updated*1000).toLocaleString());
  assert.notEqual(localized,local);
  assert.equal(await card("task:1").locator(".team-updated").getAttribute("title"),"Updated "+localized);
  assert.ok(await card("task:1").evaluate(e=>document.activeElement===e));
  // Civil-day bounds changed, invalidating the old continuation cursors.
  assert.equal(await cards(p).count(),15);
  await expand(p);
  assert.equal(await cards(p).count(),75);
  // New current count is reflected in the compact Ready jump and reflow.
  await p.setViewportSize({width:320,height:760});
  await p.waitForSelector('#board-lanes [data-lane="attention"]:first-child');
  assert.equal(await lane(p,"attention").locator(".ready-jump").textContent(),"15 ready tasks");
  await p.evaluate(async()=>{items.ready.pop();await board.refresh();});
  assert.equal(await lane(p,"attention").locator(".ready-jump").textContent(),"14 ready tasks");
  assert.equal(await cards(p).count(),74);
  await card("task:1").press("Enter");
  assert.deepEqual(await p.evaluate(()=>opened),[{key:"task:1",active:true,connected:true}]);
  const last=await card("task:1").elementHandle();
  await p.evaluate(async()=>{refused=true;await board.refresh();});
  assert.equal(await cards(p).count(),0);
  assert.equal(await last.evaluate(e=>e.isConnected),false);
  await p.waitForSelector(".board-retry");
  await p.evaluate(async()=>{refused=false;await board.refresh();});
  assert.equal(await cards(p).count(),15);
  const recovered=await card("task:1").elementHandle();
  await p.evaluate(async()=>{board.clear();await board.refresh();});
  assert.equal(await cards(p).count(),15);
  assert.equal(await recovered.evaluate(e=>e.isConnected),false);
  await cdp.detach();
});
