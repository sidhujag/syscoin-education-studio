// Detached local reading geometry only: no application import, network,
// stored records, navigation, or submitted actions.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const css=read("style.css"),source=read("inbox.js"),ui=read("ui.js");
const helpers=source.slice(source.indexOf("  function scrollBounds("),source.indexOf("  function updateCounts("));
const status=source.slice(source.indexOf("  let noticeRead="),source.indexOf("  function update(inbox)"));
const tracker=ui.match(/^export function watchReaderScroll\([\s\S]*?\n\}/m)[0].replace("export function","function");
assert.ok(tracker.startsWith("function watchReaderScroll(")&&!tracker.includes("\nexport "));
const landing=ui.match(/^export function watchFreshTabLanding\([\s\S]*?^\}/m)[0].replace("export ","");
const code=landing+"\n"+helpers+status+";return {stale,readingClip};";
const markup=read("index.html").match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height] of [[320,180],[320,340],[568,320],[1180,340]])
for(const mode of (height===180?["stationary","newer","return","changed"]:["stationary","newer"]))
test("Detached reader warning round trip "+[width,height,mode].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  const rows=Array.from({length:48},(_,i)=>'<button type="button" class="lineitem" data-thread="item'+i+'"><span class="copy"><strong>Fictional name</strong><small>Mentioned you in Fictional review '+i+'</small></span><small class="count">1</small></button>').join("");
  await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><span id="rail-stale" hidden>Local notice</span>'+markup.replace('<div id="inbox-items"></div>','<div id="inbox-items">'+rows+'</div>'));
  await p.evaluate(({code,tracker})=>{
    const $=id=>document.getElementById(id),dialog=$("chat-inbox"),list=$("inbox-items"),rows=[...list.children];
    const readingMarks=new WeakMap(rows.map((r,i)=>[r,{action:i,reading:i}])),rowMotion=new WeakSet();
    const listReader=new Function(tracker+";return watchReaderScroll")()({
      events:list,focused:()=>list.contains(document.activeElement)&&document.activeElement.dataset.thread?document.activeElement:null,
      position:()=>list.scrollTop,limit:()=>list.scrollHeight-list.clientHeight
    });
    const {stale,readingClip}=new Function("$","dialog","list","readingMarks","rowMotion","listReader",code)($,dialog,list,readingMarks,rowMotion,listReader);
    dialog.showModal();$("inbox-close").focus();
    const focused=rows[9];focused.focus();focused.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    window.localStatus=stale;window.localChanged=key=>{const row=rows.find(r=>r.dataset.thread===key);readingMarks.set(row,{...readingMarks.get(row),reading:"changed"});};
    window.localRead=()=>{
      const clip=readingClip(),x=(clip.left+clip.right)/2,y=(clip.top+clip.bottom)/2;
      const hit=document.elementFromPoint(x,y)?.closest("[data-thread]");
      return {x,y,clip,marker:hit?.dataset.thread,top:hit?.getBoundingClientRect().top,scroll:list.scrollTop,
        outer:dialog.scrollTop,active:document.activeElement.dataset.thread,moved:listReader.focused()===focused};
    };
    window.localMarker=key=>{
      const e=rows.find(r=>r.dataset.thread===key),r=e.getBoundingClientRect(),c=readingClip();
      const top=Math.max(r.top,c.top),bottom=Math.min(r.bottom,c.bottom),left=Math.max(r.left,c.left),right=Math.min(r.right,c.right);
      return {top:r.top,visible:top<bottom&&left<right&&e.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2))};
    };
  },{code,tracker});
  const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const read=()=>p.evaluate(()=>localRead()),marker=key=>p.evaluate(k=>localMarker(k),key);
  async function wheel(delta){
    const start=await read();
    await p.mouse.move(start.x,start.y);await p.mouse.wheel(0,delta);
    await p.waitForFunction(({y,delta})=>Math.sign(delta)*(localRead().scroll-y)>100,{y:start.scroll,delta});
    await p.waitForFunction(y=>Math.abs(localRead().scroll-y)<1,start.scroll+delta);
    await settle();
  }
  await wheel(400);const before=await read();
  assert.ok(before.marker&&before.moved&&before.active==="item9",JSON.stringify(before));
  await p.evaluate(()=>localStatus(true));await settle();const warning=await read();
  const retained=await marker(before.marker);
  const outside=before.y<warning.clip.top||before.y>=warning.clip.bottom;
  assert.ok(retained.visible&&(Math.abs(retained.top-before.top)<=1||outside&&Math.abs((retained.top-warning.clip.top)-(before.top-before.clip.top))<=1),JSON.stringify({before,warning,retained}));
  await p.evaluate(()=>localStatus(true));await settle();assert.equal((await read()).scroll,warning.scroll);
  if(mode==="newer"||mode==="return")await wheel(260);
  if(mode==="return")await wheel(-260);
  if(mode==="changed")await p.evaluate(key=>localChanged(key),warning.marker);
  const chosen=mode==="stationary"?before:await read();
  await p.evaluate(()=>localStatus(false));await settle();const recovered=await read(),position=await marker(chosen.marker);
  assert.equal(recovered.active,"item9");assert.ok(position.visible&&Math.abs(position.top-chosen.top)<=1,JSON.stringify({before,warning,chosen,recovered,position}));
  if(mode==="stationary")assert.ok(Math.abs(recovered.scroll-before.scroll)<=1,JSON.stringify({before,recovered}));
  assert.deepEqual(requests,[]);
});
