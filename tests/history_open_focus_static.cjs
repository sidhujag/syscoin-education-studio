// Detached History launcher focus: exercise the exact neutral opening code
// against repository markup and styles, without a Studio session or requests.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const {test,before,after}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const app=process.env.STUDIO_HISTORY_PARENT?fs.readFileSync(process.env.STUDIO_HISTORY_PARENT,"utf8"):read("app.js"),ui=read("ui.js"),css=read("style.css"),html=read("index.html");
const extract=(s,start,end)=>{const a=s.indexOf(start),b=s.indexOf(end,a);assert.ok(a>=0&&b>a);return s.slice(a,b).replace(/^export /,"");};
const landing=extract(ui,"export function watchFreshTabLanding(","\n}\n")+"\n}\n";
const opening=landing+extract(app,"function openHistory(","// An intervening focus move"),loading=extract(app,"let historyFilterRead;","function finishHistoryFilter(")+extract(app,"function historyLoading(","function captureHistoryFocus("),placement=withReaderClientLeft(ui,extract(ui,"export function elementPlacement(target){","\n}\n")+"\n}");
assert.ok(placement.startsWith("function elementPlacement(target){")&&!placement.includes("\nexport "));
const dialog=html.match(/<dialog id="chat-history"[\s\S]*?<\/dialog>/)[0];
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
for(const [width,height,scale] of [[568,118,1],[568,118,2],[568,118,3],[320,180,2],[320,180,3],[320,640,3],[1180,640,1]])for(const dir of ["ltr","rtl"])
test(`History opening · ${width}×${height} ${scale}× ${dir}`,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block"});let attempted=0;t.after(()=>p.close());
  await p.route("**/*",route=>{attempted++;return route.abort();});
  await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><button id="launch">History</button><dialog id="detail"></dialog>${dialog}`);
  await p.evaluate(({opening,loading,placement,scale})=>{
    const d=document.querySelector("#chat-history"),items=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),
      sizes=items.map(e=>parseFloat(getComputedStyle(e).fontSize));
    items.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
    // Only inert presentation dependencies. No actual service/request, records or action.
    new Function(`
      const $=id=>document.getElementById(id),node=(tag,cls,text)=>{const e=document.createElement(tag);e.className=cls;e.textContent=text||"";return e;};
      const text=(id,value)=>$(id).textContent=value,historyAllowed=()=>true,historyOpen=()=> $("chat-history").open,historyNotice=()=>{},hasRail=()=>false,conversation=()=>null;
      const showProgress=(el,copy)=>{el.textContent=copy;return el;},refresh=()=>{};
      let historyProjection,focusHistory,revealChats,briefing,chatKind="",version=0,view="activity";
      ${placement}\n${loading}\n${opening}
      window.historyRevealCalls=[];
      const close=$("history-close"),scrollIntoView=close.scrollIntoView;
      close.scrollIntoView=function(options){window.historyRevealCalls.push({full:elementPlacement(this).full,options});return scrollIntoView.call(this,options);};
      $("launch").onclick=()=>{openHistory();const b=$("history-close"),at=elementPlacement(b),r=at.rect;window.historyOpenImmediate={focus:document.activeElement===b,full:at.full,hit:b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:$("chat-history").scrollTop};};
    `)();
  },{opening,loading,placement,scale});
  await p.locator("#launch").focus();await p.keyboard.press("Enter");
  const measured=await p.evaluate(placement=>new Function(`${placement}
    const b=document.querySelector("#history-close"),d=document.querySelector("#chat-history"),at=elementPlacement(b),r=at.rect;
    const text=b.firstChild,range=new Range(),glyphs=[];
    for(let i=0;i<text.length;i++){if(/\\s/.test(text.data[i]))continue;range.setStart(text,i);range.setEnd(text,i+1);
      const g=range.getBoundingClientRect();
      glyphs.push(g.top>=at.clip.top-.5&&g.bottom<=at.clip.bottom+.5&&g.left>=at.clip.left-.5&&g.right<=at.clip.right+.5&&b.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)));
    }
    return {reveals:window.historyRevealCalls,immediate:window.historyOpenImmediate,focus:document.activeElement===b,keyboard:b.matches(":focus-visible"),full:at.full,hit:b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:d.scrollTop,rect:r.toJSON(),clip:at.clip,glyphs,overflow:d.scrollWidth-d.clientWidth};
  `)(),placement);
  assert.equal(attempted,0);
  assert.ok(measured.immediate.focus&&measured.immediate.full&&measured.immediate.hit&&measured.focus&&measured.keyboard&&measured.full&&measured.hit&&measured.glyphs.length>0&&measured.glyphs.every(Boolean),JSON.stringify(measured));
  assert.ok(measured.overflow<=1,JSON.stringify(measured));
  assert.ok(measured.reveals.length<=1&&measured.reveals.every(call=>!call.full),JSON.stringify(measured));
  if(measured.reveals.length)assert.deepEqual(measured.reveals[0].options,{block:"nearest",behavior:"instant"});
  if(scale===1){assert.deepEqual(measured.reveals,[]);assert.deepEqual([measured.immediate.scroll,measured.scroll],[0,0],JSON.stringify(measured));}
});
