// Ordinary detached Chats header: real markup/CSS, fictional current caption,
// local logo only. No app, navigation, activation or requests.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const css=read("style.css"),markup=read("index.html"),logo=fs.readFileSync(path.join(portal,"syscoin.svg")).toString("base64");
const head=markup.slice(markup.indexOf('<div class="row rail-head">'),markup.indexOf('<div class="rail-find">')).replace('src="/syscoin.svg"','src="data:image/svg+xml;base64,'+logo+'"');
assert.ok(head.includes('id="rail-close"')&&head.includes('id="rail-home"'));
const wrap='  /* Keep the full exit label beside the compact home icon when a single\n     line no longer fits. The existing smaller threshold still hides it. */\n  #detail .rail-head #rail-close{flex-shrink:1;min-width:44px;min-height:44px;height:auto;white-space:normal}\n';
const prior=css.replace(wrap,'');
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
// Focal intermediate widths (full exit label) plus ordinary, wide and
// smaller icon-only controls. Test exact actual displayed captions.
const layouts=[
  [320,400,2,"wrap"],[420,360,3,"wrap"],
  [320,400,1,"normal"],[568,480,1,"normal"],[1180,480,1,"normal"],
  [320,400,3,"icon"],[860,480,2,"icon"]
];
const expanded=[...layouts.map(x=>[...x,false]),[320,400,2,"wrap",true],[420,360,3,"wrap",true],[568,280,3,"wrap",true],[320,400,3,"icon",true],[1180,480,1,"normal",true]];
for(const [width,height,scale,mode,spacing] of expanded)for(const dir of ["ltr","rtl"])
for(const label of ["Back to Team","Close chats"])for(const hasTouch of [false,true])
test(`Detached rail exit ${width}x${height} ${scale}x ${dir} ${label} ${hasTouch} ${spacing?"spacing":"font-only"}`,async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  async function draw(style){
    await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+style+'</style><dialog id="detail" class="'+(width<860?'rail-only':'with-rail')+'"><aside id="chat-rail" aria-label="Chats">'+head+'</aside><div class="chat-head"></div><section id="chat-body"></section></dialog></html>');
    await p.evaluate(({label,scale,spacing})=>{const a=document.querySelector("#chat-rail");a.querySelector("#rail-close span").textContent=label;
      const es=[a,...a.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>{e.style.setProperty("font-size",sizes[i]*scale+"px","important");if(spacing){e.style.setProperty("line-height","1.5","important");e.style.setProperty("letter-spacing","0.12em","important");e.style.setProperty("word-spacing","0.16em","important");}});document.querySelector("#detail").showModal();},{label,scale,spacing});
    await p.locator("#rail-home img").evaluate(e=>e.decode());
    const measure=()=>p.evaluate(()=>{
      const rail=document.querySelector("#chat-rail"),head=rail.querySelector(".rail-head"),r=rail.getBoundingClientRect(),h=head.getBoundingClientRect();
      const clip={left:Math.max(0,r.left+rail.clientLeft),right:Math.min(innerWidth,r.left+rail.clientLeft+rail.clientWidth),top:Math.max(0,r.top+rail.clientTop),bottom:Math.min(innerHeight,r.top+rail.clientTop+rail.clientHeight)};
      const inside=(a,b)=>a.width>0&&a.height>0&&a.left>=b.left-.6&&a.right<=b.right+.6&&a.top>=b.top-.6&&a.bottom<=b.bottom+.6;
      function inspect(id){const b=document.getElementById(id),box=b.getBoundingClientRect(),span=b.querySelector("span"),style=getComputedStyle(span),icon=b.querySelector("svg,img"),ir=icon.getBoundingClientRect();
        const hidden=style.display==="none"||style.clipPath!=="none",glyphs=[];if(!hidden){const n=span.firstChild;for(const m of n.data.matchAll(/\S/gu)){const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const g=range.getBoundingClientRect();glyphs.push({raw:m[0],full:inside(g,box)&&inside(g,clip),hit:b.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),y:g.top,rect:g.toJSON()});}}
        const x=box.x+box.width/2,y=box.y+box.height/2,hit=(xx,yy)=>b.contains(document.elementFromPoint(xx,yy));
        return {box:box.toJSON(),hidden,glyphs,whole:inside(box,clip),icon:{full:inside(ir,box)&&inside(ir,clip),width:ir.width,height:ir.height},hit:[hit(x,y),hit(box.left+1,y),hit(box.right-1,y),hit(x,box.top+1),hit(x,box.bottom-1)].every(Boolean),focus:b===document.activeElement&&b.matches(":focus-visible"),outline:getComputedStyle(b).outlineStyle};}
      const home=inspect("rail-home"),exit=inspect("rail-close"),a=home.box,b=exit.box;
      const overlap=Math.min(a.right,b.right)>Math.max(a.left,b.left)+.5&&Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+.5;
      return {documentOverflow:document.documentElement.scrollWidth-innerWidth,home,exit,head:h.toJSON(),rail:r.toJSON(),clip,overlap,overflow:rail.scrollWidth-rail.clientWidth,scroll:[rail.scrollLeft,rail.scrollTop],coarse:matchMedia("(any-pointer:coarse)").matches};
    });
    await p.locator("#rail-home").focus();const first=await measure();await p.keyboard.press("Tab");const last=await measure();
    await p.keyboard.press("Shift+Tab");const reverse=await measure();assert.ok(reverse.home.focus);
    const names={home:await p.getByRole("button",{name:"Studio · Back to Team",exact:true}).count(),exit:await p.getByRole("button",{name:label,exact:true}).count()};let ink=null;if(spacing&&!last.exit.hidden){await p.keyboard.press("Tab");const caption=p.locator("#rail-close span"),picture=await p.screenshot({animations:"disabled"});await caption.evaluate(e=>e.style.setProperty("visibility","hidden","important"));const bare=await p.screenshot({animations:"disabled"});await caption.evaluate(e=>e.style.removeProperty("visibility"));const restored=await p.screenshot({animations:"disabled"});const restoredDiff=await rasterChange(p,picture,restored);
      // Chromium may round a single restored glyph antialias pixel by 3 RGB levels.
      // Keep original geometry and paint-difference requirements exact.
      if(!(restoredDiff.sameSize&&restoredDiff.changed===1&&restoredDiff.maxRGB===3&&!restoredDiff.alphaChanged))restoredRaster(restoredDiff);const r=last.exit.box,region={left:Math.max(0,Math.floor(r.left)),top:Math.max(0,Math.floor(r.top)),right:Math.min(width,Math.ceil(r.right)),bottom:Math.min(height,Math.ceil(r.bottom))};ink=await rasterChange(p,picture,bare,region);}
    return {first,last,names,ink};
  }
  const next=await draw(css),good=r=>r.whole&&r.hit&&r.icon.full&&(r.hidden||r.glyphs.length&&r.glyphs.every(g=>g.full&&g.hit));
  for(const g of [next.first,next.last]){
    assert.ok(good(g.home)&&good(g.exit)&&!g.overlap&&g.overflow<=1&&g.documentOverflow<=1,JSON.stringify(g));
    assert.equal(g.coarse,hasTouch);if(width<860){assert.ok(g.exit.box.width>=43.9&&g.exit.box.height>=43.9,JSON.stringify(g.exit));}
    assert.equal(g.exit.hidden,mode==="icon");
    if(!g.exit.hidden)assert.equal(g.exit.glyphs.map(x=>x.raw).join(""),label.replace(/\s/gu,""));
    assert.equal(g.home.icon.width,24);assert.equal(g.home.icon.height,24);assert.equal(g.exit.icon.width,19);assert.equal(g.exit.icon.height,19);
  }
  assert.deepEqual(next.names,{home:1,exit:1});assert.ok(next.first.home.focus&&next.first.home.outline!=="none"&&next.last.exit.focus&&next.last.exit.outline!=="none");
  // Where ordinary fine-pointer or existing icon-only geometry already
  // fits, the compact wrapping adjustment changes neither row footprint
  // nor controls. Both pointer modes preserve the existing wide geometry.
  if(mode!=="wrap"&&prior!==css){const old=await draw(prior);for(const k of ["first","last"])for(const item of ["home","exit"]){assert.deepEqual(next[k][item].box,old[k][item].box,JSON.stringify({mode,item,next,old}));}assert.equal(next.first.head.height,old.first.head.height);}
  if(spacing&&next.ink)assert.ok(next.ink.sameSize&&next.ink.insideChanged>3&&next.ink.outsideMaxRGB<=2,JSON.stringify(next.ink));
  assert.deepEqual(requests,[]);console.log("RAIL_EXIT_CAPTION",JSON.stringify({width,height,scale,dir,label,hasTouch,mode,spacing,ink:next.ink,exit:next.last.exit.box,lines:new Set(next.last.exit.glyphs.map(g=>g.y)).size}));
});
