// Actual-shaped inert chat attachments; native focus/geometry only.
// No chat script, toggle handlers, records, requests or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const css=read("style.css"),source=read("chat.js");
for(const literal of ['detail=node("details","trace")','detail.append(node("summary","","Work #"+work.id+" · Revision "+work.version+" · "+work.title),body)','if(item.work)bubble.append(attachedWork(api,item))'])assert.ok(source.includes(literal),literal);
const rule=' :is(#messages,.discussion-list) .bubble>details.trace>summary{min-height:45px;align-content:center}\n';
const oldCss=css.replace(rule,"");assert.notEqual(oldCss,css);
const useW=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
function record(id,open,title){
 return '<article><div class="message-head"><strong>Fictional agent</strong></div><div class="bubble"><p class="answer">Fictional private update.</p><details class="trace" id="'+id+'"'+(open?' open':'')+'><summary>Work #'+(open?'5':'4')+' · Revision 2 · '+title+'</summary><div><p class="answer">Fictional revision text.</p></div></details></div></article>';
}
function markup(surface){
 const rows=record("closed",false,"Spanish caption")+record("opened",true,"Review document");
 const box=surface==="main"?'<div id="chat-main"><section id="chat"><div id="messages" role="log">'+rows+'</div></section></div>':
   '<aside id="chat-side"><section id="side-discussion"><div class="discussion-list" role="log">'+rows+'</div></section></aside>';
 return '<dialog id="detail" class="maximized" open'+(surface==="thread"?' data-side="discussion"':'')+'><button id="before" type="button">Before</button><div id="chat-body">'+box+'</div><button id="after" type="button">After</button></dialog>';
}
const matrix=[];
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const coarse of [true,false])matrix.push([width,1,dir,coarse]);
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const coarse of [true,false])matrix.push([width,2,dir,coarse]);
for(const [width,scale,dir,coarse] of matrix)test("Chat Work revision target "+[width,scale,dir,coarse?"coarse":"fine"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:coarse,isMobile:coarse}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 for(const surface of ["main","thread"]){
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style id="theme">'+oldCss+'</style>'+markup(surface)+'</html>');
  assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
  await p.evaluate(scale=>{const els=[...document.querySelectorAll("#detail,#detail *")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
  const ids=["closed","opened"],log=p.locator(surface==="main"?"#messages":".discussion-list");
  async function measure(){
   const out={};
   for(const id of ids){
    const control=p.locator("#"+id+">summary");await control.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
    out[id]=await control.evaluate(e=>{
     const r=e.getBoundingClientRect(),d=e.parentElement,l=e.closest("#messages,.discussion-list"),b=l.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,style=getComputedStyle(e),hit=(x,y)=>e.contains(document.elementFromPoint(x,y));
     const top=Math.max(0,b.top+l.clientTop),bottom=Math.min(innerHeight,b.top+l.clientTop+l.clientHeight),left=Math.max(0,b.left+l.clientLeft),right=Math.min(innerWidth,b.left+l.clientLeft+l.clientWidth);
     let count=0,glyphs=0;const n=e.firstChild;
     for(const m of n.data.matchAll(/\S/gu)){
      const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const rs=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0);count++;
      if(rs.length===1&&rs[0].left>=r.left-.6&&rs[0].right<=r.right+.6&&rs[0].top>=r.top-.6&&rs[0].bottom<=r.bottom+.6&&hit(rs[0].x+rs[0].width/2,rs[0].y+rs[0].height/2))glyphs++;
     }
     // Native hit testing rounds fractional viewport edges. Count the
     // longest uninterrupted sequence of integer CSS-pixel hits across
     // the real summary, including only one boundary rounding pixel.
     let run=0,strip=0;
     for(let yy=Math.floor(r.top);yy<Math.ceil(r.bottom);yy++){
       run=hit(x,yy)?run+1:0;strip=Math.max(strip,run);
     }
     return {text:e.textContent,open:d.open,marker:style.listStyleType,display:style.display,w:r.width,h:r.height,offset:[r.x-b.x,r.y-b.y+l.scrollTop],
      full:r.left>=left-.6&&r.right<=right+.6&&r.top>=top-.6&&r.bottom<=bottom+.6,
      edges:[[r.left+1.5,y],[r.right-1.5,y],[x,r.top+1.5],[x,r.bottom-1.5]].every(([x,y])=>hit(x,y)),strip,count,glyphs,
      spill:l.scrollWidth-l.clientWidth,doc:document.documentElement.scrollWidth-innerWidth};
    });
   }
   return out;
  }
  async function move(key,expected){
   await p.keyboard.press(key);
   // Chromium may insert its implicit native scroll-reader stop; allow
   // that actual log only, not any unrelated intermediate control.
   if(await log.evaluate(e=>e===document.activeElement))await p.keyboard.press(key);
   assert.ok(await p.locator(expected).evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"),expected);
  }
  async function order(){
   await p.locator("#before").focus();await move("Tab","#closed>summary");await move("Tab","#opened>summary");await move("Tab","#after");
   await move("Shift+Tab","#opened>summary");await move("Shift+Tab","#closed>summary");await move("Shift+Tab","#before");
  }
  const old=await measure();await order();await p.evaluate(css=>document.getElementById("theme").textContent=css,css);
  const next=await measure();await order();
  console.log("CHAT_WORK_REVISION_TOUCH",JSON.stringify({width,scale,dir,coarse,surface,old,next}));
  assert.deepEqual(ids.map(id=>next[id].open),[false,true]);
  for(const id of ids){const a=old[id],b=next[id];
   assert.deepEqual([b.text,b.open,b.marker,b.display],[a.text,a.open,a.marker,a.display]);
   assert.ok(b.full&&b.edges&&b.count>0&&b.glyphs===b.count&&b.spill<=1&&b.doc<=1,JSON.stringify({id,b}));
   if(coarse)assert.ok(b.w>=44&&b.h>=44-.05&&b.strip>=44,JSON.stringify({id,b}));else assert.deepEqual(b,a);
  }
  if(coarse&&scale===1)assert.ok(ids.some(id=>old[id].h<44&&old[id].strip<44),JSON.stringify(old));
  const body=p.locator("#opened .answer");await body.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  assert.ok(await body.evaluate(e=>{const q=new Range();q.selectNodeContents(e);const r=q.getClientRects()[0];return r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
 }
});
