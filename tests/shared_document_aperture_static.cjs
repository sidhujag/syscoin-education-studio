// Detached Shared Files reading geometry only. No runtime, real file, or download.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(x=>fs.readFileSync(path.join(portal,x+".css"),"utf8")).join("\n");
const index=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const header=index.slice(index.indexOf('<div class="chat-head">'),index.indexOf('<div id="chat-body">'));
const corpus="Résumé Ä é ñ Å café.\nمرحَبًا بالعالم 12.5!\nשָׁלוֹם עולם 10.2!\nFictional reading line.\nRepeat the observation.";
const total=[...corpus.matchAll(/\P{M}\p{M}*/gu)].filter(m=>!/\s/u.test(m[0])).length;
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});});
after(()=>browser?.close());
for(const height of [160,180,240])for(const scale of [1,2,3])for(const direction of ["ltr","rtl"])
test(`Shared document aperture · 320x${height} ${scale}× ${direction}`,async t=>{
 const p=await browser.newPage({viewport:{width:320,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" data-side="shared">'+header+
 '<div id="chat-body"><div id="chat-main"><section id="chat"></section></div><aside id="chat-side"><div class="side-head"><h3 id="side-title">Shared</h3><button id="side-close" class="icon chat-exit" aria-label="Close shared">×</button></div><div id="side-shared"><div class="thread-shelf"><div class="shelf-tabs" role="tablist"><button class="shelf-tab" role="tab" tabindex="-1">Media</button><button class="shelf-tab" role="tab" aria-selected="true">Files</button><button class="shelf-tab" role="tab" tabindex="-1">Links</button></div><div class="shelf-panel" role="tabpanel"><div class="shelf-list" data-category="files"><article class="shelf-entry"><details class="shelf-work" open><summary><strong>Reading notes</strong><small>Work #81 · Revision 1</small></summary><div><div class="shelf-document" role="region" aria-label="Text for Reading notes" tabindex="0"><span></span></div><button class="shelf-save">Download text</button></div></details></article></div></div></div></div></aside></div></dialog></html>');
 const result=await p.evaluate(({scale,corpus})=>{
  const d=document.querySelector("#detail"),box=document.querySelector(".shelf-document"),span=box.firstElementChild,outer=document.querySelector("#side-shared");
  d.showModal();document.activeElement?.blur();document.querySelector("#person").textContent="Sam";document.querySelector("#sector").textContent="Member";document.querySelector("#chat-avatar").textContent="SM";span.textContent=corpus;
  // Enlarge this reading text only, preserving the production modal geometry.
  const sizes=[box,span].map(e=>parseFloat(getComputedStyle(e).fontSize));
  [box,span].forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  const aperture=box.clientHeight,fullHeight=box.scrollHeight;
  box.scrollTop=outer.scrollTop=0;
  const n=span.firstChild,r=new Range(),glyphs=[];
  for(const m of n.data.matchAll(/\P{M}\p{M}*/gu)){
   if(/\s/u.test(m[0]))continue;
   r.setStart(n,m.index);r.setEnd(n,m.index+m[0].length);
   // Some engines include a zero-width caret at a line boundary.
   const rects=()=>[...r.getClientRects()].filter(z=>z.width>0&&z.height>0);
   let rs=rects();if(rs.length!==1){glyphs.push({c:m[0],positive:false,count:rs.length});continue;}
   let z=rs[0],b=box.getBoundingClientRect();
   box.scrollTop+=z.top+z.height/2-b.top-b.height/2;
   z=rects()[0];let o=outer.getBoundingClientRect();
   outer.scrollTop+=z.top+z.height/2-o.top-o.height/2;
   z=rects()[0];b=box.getBoundingClientRect();o=outer.getBoundingClientRect();const dr=d.getBoundingClientRect();
   const clip={top:Math.max(0,b.top,o.top,dr.top),bottom:Math.min(innerHeight,b.bottom,o.bottom,dr.bottom),left:Math.max(0,b.left,o.left,dr.left),right:Math.min(innerWidth,b.right,o.right,dr.right)};
   const full=z.left>=clip.left-.6&&z.right<=clip.right+.6&&z.top>=clip.top-.6&&z.bottom<=clip.bottom+.6;
   glyphs.push({c:m[0],h:z.height,positive:true,full,hit:span.contains(document.elementFromPoint(z.left+z.width/2,z.top+z.height/2))});
  }
  const selection=getSelection();selection.setBaseAndExtent(n,n.length,n,0);
  const selected=selection.toString();selection.removeAllRanges();
  // Compare ordinary aperture geometry to the old cap, retaining all styles.
  const rect=box.getBoundingClientRect().toJSON(),previous=box.style.maxHeight;
  box.style.maxHeight="32dvh";const old=box.getBoundingClientRect().toJSON();box.style.maxHeight=previous;
  return {total:glyphs.length,positive:glyphs.filter(g=>g.positive).length,complete:glyphs.filter(g=>g.full&&g.hit).length,maxGlyph:Math.max(...glyphs.filter(g=>g.positive).map(g=>g.h)),failed:glyphs.filter(g=>!g.full||!g.hit).slice(0,8),aperture,fullHeight,rect,old,selected,text:n.data,font:getComputedStyle(span).fontSize,inner:box.scrollTop,outer:outer.scrollTop,role:box.getAttribute("role"),name:box.getAttribute("aria-label"),tabIndex:box.tabIndex};
 },{scale,corpus});
 assert.equal(total,87);assert.equal(result.total,total);assert.equal(result.positive,total);
 assert.equal(result.complete,total,JSON.stringify(result));
 assert.equal(result.text,corpus);assert.equal(result.selected,corpus);assert.equal(result.font,14*scale+"px");
 assert.ok(result.fullHeight>result.aperture,"Long text still has its own scroll region");
 assert.deepEqual([result.role,result.name,result.tabIndex],["region","Text for Reading notes",0]);
 if(scale<3||height===240){assert.equal(result.rect.height,result.old.height,"Aperture stays unchanged where old cap accommodates a line");assert.equal(result.rect.width,result.old.width);}
 assert.deepEqual(requests,[]);
});
