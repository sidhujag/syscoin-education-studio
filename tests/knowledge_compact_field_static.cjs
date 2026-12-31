// Exact neutral Knowledge launcher/field and browser focus, no Studio session.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const {test,before,after}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core"),portal=path.join(__dirname,"../portal");
const read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const knowledge=process.env.STUDIO_KB_PARENT_JS?fs.readFileSync(process.env.STUDIO_KB_PARENT_JS,"utf8"):read("knowledge.js");
const css=read("style.css")+"\n"+(process.env.STUDIO_KB_PARENT_CSS?fs.readFileSync(process.env.STUDIO_KB_PARENT_CSS,"utf8"):read("knowledge.css"));
const markup=read("index.html").match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0],ui=read("ui.js");
const extract=(source,start,end,optional=false)=>{const a=source.indexOf(start),b=source.indexOf(end,a);if(optional&&a<0)return "";assert.ok(a>=0&&b>a);return source.slice(a,b);};
const opening=extract(knowledge,"  function show({kind:","  for(const [value,label] of kinds)"),
  helper=extract(knowledge,"  function revealSearch()","  function toResults(",true),
  tab=extract(knowledge,"  // A fresh native Tab","  // A newer reader gesture",true),
  gestures=extract(knowledge,'  for(const type of ["wheel","touchstart","pointerdown"])box.addEventListener','  search.onkeydown='),
  placement=withReaderClientLeft(ui,(extract(ui,"export function elementPlacement(target){","\n}\n")+"\n}").replace("export ",""));
assert.ok(placement.startsWith("function elementPlacement(target){")&&!placement.includes("\nexport "));
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
async function mount(t,width,height,scale,dir){
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block"});
  t.after(()=>p.close());
  let unexpected=0;await p.route("**/*",route=>{unexpected++;return route.abort();});
  await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><button id="launch">Knowledge</button>${markup}`);
  await p.evaluate(({opening,helper,tab,gestures,placement,scale})=>{
    const d=document.querySelector("#knowledge"),filters=document.querySelector("#knowledge-filters");
    for(const title of ["All","Tools & skills","Notes","Guides"]){const b=document.createElement("button");b.textContent=title;filters.append(b);}
    const items=[d,...d.querySelectorAll("*")].filter(el=>el instanceof HTMLElement),sizes=items.map(el=>parseFloat(getComputedStyle(el).fontSize));
    items.forEach((el,i)=>el.style.fontSize=sizes[i]*scale+"px");
    new Function(`
      const box=document.querySelector("#knowledge"),search=document.querySelector("#knowledge-search"),launch=document.querySelector("#launch"),top=launch;
      const allowed=()=>true,valid=()=>box.open,thread=()=>null,filter=()=>{},dock=()=>false,load=()=>{document.querySelector("#knowledge-status").textContent="Searching…";};
      let session,returnFocus,restoreFocus;
      // A held test frame delays only the extracted app callbacks, never
      // the browser's own focus, wheel, paint or native event dispatch.
      const nativeFrame=window.requestAnimationFrame.bind(window),nativeCancel=window.cancelAnimationFrame.bind(window);
      const pending=new Map();let hold=false,sequence=-1;
      const requestAnimationFrame=fn=>{if(!hold)return nativeFrame(fn);const id=sequence--;pending.set(id,fn);return id;};
      const cancelAnimationFrame=id=>{if(id<0)pending.delete(id);else nativeCancel(id);};
      window.holdAppFrame=()=>{hold=true;};
      window.releaseAppFrame=()=>{hold=false;for(const [id,fn] of [...pending]){if(pending.delete(id))fn(performance.now());}};
      const resultFocus={cancel(){}};
      ${placement}\n${helper}\n${opening}\n${tab}\n${gestures}
      const calls=[],original=search.scrollIntoView;
      search.scrollIntoView=function(options){calls.push(options);return original.call(this,options);};
      window.readCalls=()=>calls.slice();window.clearCalls=()=>{calls.length=0;};
      window.measure=id=>{const el=document.querySelector("#"+id),at=elementPlacement(el),r=at.rect;
        return {focus:document.activeElement===el,full:at.full,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),rect:r.toJSON(),clip:at.clip,
          offsets:[box.scrollTop,box.querySelector(".kb-browser").scrollTop,box.querySelector("#knowledge-results").scrollTop],outerMax:box.scrollHeight-box.clientHeight};};
      launch.onclick=()=>{show({term:"Example"});window.initial=window.measure("knowledge-search");};
    `)();
  },{opening,helper,tab,gestures,placement,scale});
  await p.locator("#launch").focus();await p.keyboard.press("Enter");
  const measure=id=>p.evaluate(id=>window.measure(id),id),settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  return {p,measure,settle,requests:()=>unexpected};
}
const reachable=m=>assert.ok(m.focus&&m.full&&m.hit,JSON.stringify(m));
async function ink(p,rect){
  const paint=await p.screenshot({animations:"disabled",caret:"hide"});
  await p.locator("#knowledge-search").evaluate(el=>el.style.color="transparent");
  const blank=await p.screenshot({animations:"disabled",caret:"hide"});
  await p.locator("#knowledge-search").evaluate(el=>el.style.color="");
  return p.evaluate(async ({paint,blank,rect})=>{
    const decode=async bytes=>{const image=new Image();image.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await image.decode();
      const c=document.createElement("canvas");c.width=image.naturalWidth;c.height=image.naturalHeight;const ctx=c.getContext("2d");ctx.drawImage(image,0,0);
      return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};};
    const a=await decode(paint),b=await decode(blank);let count=0,lo=Infinity,hi=-Infinity,peak=0;
    for(let y=Math.max(0,Math.floor(rect.top));y<Math.min(a.h,Math.ceil(rect.bottom));y++)for(let x=Math.max(0,Math.floor(rect.left));x<Math.min(a.w,Math.ceil(rect.right));x++){
      const i=(y*a.w+x)*4,delta=Math.max(...[0,1,2].map(j=>Math.abs(a.data[i+j]-b.data[i+j])));peak=Math.max(peak,delta);
      if(delta>=48){count++;lo=Math.min(lo,y);hi=Math.max(hi,y);}
    }return {count,peak,span:hi-lo+1};
  },{paint:[...paint],blank:[...blank],rect});
}
for(const [width,height,scale] of [[568,118,1],[568,118,2],[568,118,3],[320,180,3],[320,640,3],[1180,640,1]])for(const dir of ["ltr","rtl"])
test(`Knowledge initial field and keyboard return · ${width}×${height} ${scale}× ${dir}`,async t=>{
  const {p,measure,settle,requests}=await mount(t,width,height,scale,dir);
  reachable(await p.evaluate(()=>window.initial));await settle();const initial=await measure("knowledge-search");reachable(initial);
  if(width===568&&height===118&&scale===3){
    const actual=await ink(p,initial.rect),ref=await mount(t,width,480,scale,dir);await ref.settle();
    const tall=await ref.measure("knowledge-search");reachable(tall);const control=await ink(ref.p,tall.rect);
    assert.ok(actual.count>0&&control.count>0&&actual.peak>=48&&control.peak>=48,JSON.stringify({actual,control}));
    assert.equal(actual.span,control.span,JSON.stringify({actual,control}));assert.equal(ref.requests(),0);
    await ref.p.close();
  }
  await p.keyboard.press("Shift+Tab");await settle();reachable(await measure("knowledge-close"));
  await p.keyboard.press("Tab");await settle();reachable(await measure("knowledge-search"));
  if(initial.outerMax===0)assert.equal((await measure("knowledge-search")).offsets[0],0);
  assert.equal(requests(),0);
});
for(const dir of ["ltr","rtl"])
test(`Knowledge fresh Tab correction yields to a newer wheel · ${dir}`,async t=>{
  const {p,measure,settle,requests}=await mount(t,568,118,3,dir);await settle();reachable(await measure("knowledge-search"));
  await p.keyboard.press("Shift+Tab");await settle();reachable(await measure("knowledge-close"));
  await p.evaluate(()=>window.holdAppFrame());await p.keyboard.press("Tab");
  await p.mouse.move(280,10);await p.mouse.wheel(0,-300);
  await p.waitForFunction(()=>document.querySelector("#knowledge").scrollTop===0);
  const parked=await measure("knowledge-search");assert.ok(parked.focus&&!parked.full&&parked.offsets[0]===0,JSON.stringify(parked));
  const calls=await p.evaluate(()=>window.readCalls());
  await p.evaluate(()=>window.releaseAppFrame());await settle();
  const after=await measure("knowledge-search");
  assert.deepEqual(after.offsets,parked.offsets,JSON.stringify({parked,after}));assert.ok(after.focus&&!after.full);
  assert.deepEqual(await p.evaluate(()=>window.readCalls()),calls);
  // A programmatic parked handoff is not a fresh keyboard Tab.
  await p.locator("#knowledge-close").focus();await settle();
  await p.evaluate(()=>{window.clearCalls();const box=document.querySelector("#knowledge");box.scrollTop=0;document.querySelector("#knowledge-search").focus({preventScroll:true});});
  await settle();assert.deepEqual(await p.evaluate(()=>window.readCalls()),[]);
  assert.equal(requests(),0);
});
