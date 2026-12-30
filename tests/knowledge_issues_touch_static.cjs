// Literal Knowledge dialog, fictional local result and both filter labels.
// No app, retrieval, selection, or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
const markup=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
const question=fs.readFileSync(path.join(portal,"knowledge.js"),"utf8").match(/question:"([^"]+)"/)[1];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height,scale] of [[320,240,1],[320,240,2],[568,300,1],[1180,640,1]])
for(const dir of ["ltr","rtl"])for(const hasTouch of [false,true])for(const label of ["1 disputed","Show all"])
test("Knowledge issues touch · "+[width+"x"+height,scale+"x",dir,hasTouch?"coarse":"fine",label].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
 await p.evaluate(({label,scale,question})=>{
   const d=document.querySelector("#knowledge"),q=id=>document.getElementById(id);
   for(const name of ["All","Tools & skills","Notes","Guides"]){const b=document.createElement("button");b.type="button";b.textContent=name;q("knowledge-filters").append(b);}
   q("knowledge-counts").hidden=false;q("knowledge-summary").textContent="1 result · Studio";
   const b=q("knowledge-issues");b.hidden=false;b.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="'+question+'"/></svg>';b.append(label);
   q("knowledge-list").innerHTML='<article class="kb-entry"><button type="button" class="kb-card"><strong id="reading-title">Fictional reading.</strong></button></article>';
   d.showModal();document.activeElement?.blur();
   const es=[...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
   es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },{label,scale,question});
 const issue=p.locator("#knowledge-issues");assert.equal(await p.getByRole("button",{name:label,exact:true}).count(),1);
 await p.locator("#knowledge-filters button").last().focus();await p.keyboard.press("Tab");
 assert.ok(await issue.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 await issue.evaluate(e=>e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"}));
 const observed=await issue.evaluate(e=>{
   const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,hit=(xx,yy)=>e.contains(document.elementFromPoint(xx,yy));
   let clip={left:0,right:innerWidth,top:0,bottom:innerHeight};
   for(let a=e.parentElement;a;a=a.parentElement){const z=a.getBoundingClientRect(),s=getComputedStyle(a);if(!a.getClientRects().length)continue;
     if(s.overflowX!=="visible"){clip.left=Math.max(clip.left,z.left+a.clientLeft);clip.right=Math.min(clip.right,z.left+a.clientLeft+a.clientWidth);}
     if(s.overflowY!=="visible"){clip.top=Math.max(clip.top,z.top+a.clientTop);clip.bottom=Math.min(clip.bottom,z.top+a.clientTop+a.clientHeight);}
   }
   const n=e.lastChild,glyphs=[];for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const rs=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0);glyphs.push(rs.length===1?rs[0]:null);}
   const svg=e.querySelector("svg").getBoundingClientRect(),s=getComputedStyle(e),counts=e.parentElement,summary=counts.querySelector("#knowledge-summary").getBoundingClientRect();
   const overlap=Math.min(r.right,summary.right)>Math.max(r.left,summary.left)+.5&&Math.min(r.bottom,summary.bottom)>Math.max(r.top,summary.top)+.5;
   return {coarse:matchMedia("(any-pointer:coarse)").matches,focus:e===document.activeElement,w:r.width,h:r.height,min:s.minHeight,full:r.left>=clip.left-.6&&r.right<=clip.right+.6&&r.top>=clip.top-.6&&r.bottom<=clip.bottom+.6,overlap,
     edges:[[x,y],[x,r.top+1.5],[x,r.bottom-1.5],[r.left+1.5,y],[r.right-1.5,y]].every(([xx,yy])=>hit(xx,yy)),footprint:[[x,y-21],[x,y+21],[x-21,y],[x+21,y]].every(([xx,yy])=>hit(xx,yy)),
     glyphs:glyphs.length>0&&glyphs.every(g=>g&&g.left>=r.left-.6&&g.right<=r.right+.6&&hit(g.left+g.width/2,g.top+g.height/2)),svg:svg.width===16&&svg.height===16&&hit(svg.left+8,svg.top+8),overflow:counts.scrollWidth-counts.clientWidth};
 });
 assert.ok(observed.coarse===hasTouch&&observed.focus&&observed.full&&observed.edges&&!observed.overlap&&observed.glyphs&&observed.svg&&observed.overflow<=1,JSON.stringify(observed));
 if(hasTouch)assert.ok(observed.w>=44&&observed.h>=44&&observed.footprint,JSON.stringify(observed));
 else {assert.ok(["auto","0px"].includes(observed.min));if(scale===1)assert.ok(Math.abs(observed.h-32)<.5,JSON.stringify(observed));}
 const text=p.locator("#reading-title");await text.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 assert.ok(await text.evaluate(e=>{const q=new Range();q.selectNodeContents(e);const r=q.getClientRects()[0];return !!r&&r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));}));
 assert.deepEqual(requests,[]);
});
