// Detached fictional Chat rail rows. Exact public glyph helper and CSS;
// no application JS, records, routes or activations.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const {assertWrappedSuffixInk}=require("./support/static_text_ink.cjs");
const source=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=["style.css","portraits.css"].map(source).join("\n"),ui=source("ui.js");
const helpers=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarHue(")).replaceAll("export ","")+"\n"+
  ui.match(/export const visibleName=[\s\S]*?;\n/)[0].replace("export ","")+"\n"+
  ui.match(/export const memberDisplayName=.*?;\n/)[0].replace("export ","");
const initials=Function(helpers+";return avatarInitials")(),giant=Array(15).fill("😀").join("\u200d")+" Name";
assert.equal(giant.length,49);assert.equal(initials(giant),giant.slice(0,-5)+"N");
const ordinary=["A","WW","Wم","漢字","👨‍👩‍👧‍👦 Name","🇨🇦🇨🇦","👩‍💻👩‍💻","Portrait"];
function row(name,{photo=false,count="9",detail=true}={}){
 const label='<span class="rail-name">'+name+'</span>';
 return '<button type="button" class="rail-link"><span class="rail-face" aria-hidden="true"'+
   (photo?' data-portrait="fiction" style="--portrait:linear-gradient(30deg,#acd6ba,#375f4a)"':'')+'>'+initials(name)+'</span>'+
   (detail?'<span class="rail-contact-name">'+label+'<small class="rail-contact-detail">Example role</small></span>':label)+
   (count?'<span class="count">'+count+'</span>':'')+'</button>';
}
const markup=(dir,width,rows)=>'<html dir="'+dir+'"><style>'+css+'</style><aside id="chat-rail" style="width:'+width+'px;height:100dvh"><div class="rail-scroll">'+rows+'</div></aside></html>';
const enlarge=(page,scale)=>page.evaluate(scale=>{const nodes=[...document.querySelectorAll(".rail-link,.rail-link *")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");},scale);
const geometry=page=>page.evaluate(()=>{
 const list=document.querySelector(".rail-scroll"),rect=e=>e.getBoundingClientRect(),inside=(a,b)=>a.left>=b.left-.5&&a.right<=b.right+.5&&a.top>=b.top-.5&&a.bottom<=b.bottom+.5;
 return {list:[list.clientWidth,list.scrollWidth],rows:[...list.querySelectorAll(".rail-link")].map(r=>{
   const face=r.firstElementChild,copy=r.children[1],name=r.querySelector(".rail-name"),role=r.querySelector(".rail-contact-detail"),badge=r.querySelector(".count"),b=rect(r),f=rect(face),c=rect(copy);
   const ranges=(el,tail=false)=>{if(!el)return [];const q=new Range();q.selectNodeContents(el);if(tail&&el.textContent.endsWith(" Name"))q.setStart(el.firstChild,el.textContent.length-4);return [...q.getClientRects()].filter(x=>x.width&&x.height)};
   const nameGlyphs=ranges(name,true),roleGlyphs=ranges(role),glyphs=[...nameGlyphs,...roleGlyphs],count=ranges(badge);
   return {face:[f.x-b.x,f.y-b.y,f.width,f.height],row:[b.width,b.height],copy:c.width,photo:face.hasAttribute("data-portrait"),
     name:name.textContent,mark:face.textContent,nameCount:nameGlyphs.length,roleCount:roleGlyphs.length,faceInside:inside(f,b),copyInside:inside(c,b),
     nameInside:glyphs.length>0&&glyphs.every(x=>inside(x,c)&&inside(x,b)),
     nameHit:glyphs.every(x=>r.contains(document.elementFromPoint(x.x+x.width/2,x.y+x.height/2))),
     countInside:!badge||inside(rect(badge),b)&&count.every(x=>inside(x,b)&&r.contains(document.elementFromPoint(x.x+x.width/2,x.y+x.height/2)))};
 })};
});
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
for(const [width,rail] of [[320,320],[1180,222]])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test(`Chat rail oversized mark retains reading aperture ${width}/${rail} ${scale}× ${dir}`,async t=>{
 const page=await browser.newPage({viewport:{width,height:4000},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>page.close());
 const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await page.setContent(markup(dir,rail,ordinary.map((name,i)=>row(name,{photo:i===ordinary.length-1})).join("")));
 await enlarge(page,scale);
 const current=await geometry(page);
 assert.ok(current.rows.every(r=>r.faceInside&&r.copyInside&&r.copy>0),JSON.stringify(current));
 const list=page.locator(".rail-scroll");
 const crop=await list.evaluate(e=>{const r=e.getBoundingClientRect(),last=e.lastElementChild.getBoundingClientRect();return {x:Math.ceil(r.left),y:Math.floor(r.top),width:Math.floor(r.width),height:Math.ceil(last.bottom-r.top)}});
 assert.ok(crop.height>0&&crop.y+crop.height<=4000);
 const shot=()=>page.screenshot({clip:crop,scale:"css",animations:"disabled"}),painted=await shot();
 const mixed=page.locator(".rail-face").nth(2),clipped=await mixed.screenshot();
 // Reverse only the cap/clip; ordinary artwork and positions must not change.
 const oldFace=await page.addStyleTag({content:"#chat-rail .rail-face:not([data-portrait]){max-width:none;overflow-x:visible}"});
 assert.deepEqual(await geometry(page),current);
 const open=await mixed.screenshot(),change=await rasterChange(page,painted,await shot());
 // Native compositing of clipped layers can round the same antialias
 // color by up to four channel units; no meaningful stroke can disappear.
 assert.ok(change.sameSize&&!change.alphaChanged&&change.maxRGB<=4,JSON.stringify(change));
 await oldFace.evaluate(e=>e.remove());restoredRaster(await rasterChange(page,painted,await shot()));
 // Independently require retained strong mixed-script glyph ink against a
 // transparent-text reference, including RTL and enlarged face geometry.
 await mixed.evaluate(e=>e.style.webkitTextFillColor="transparent");
 const blank=await mixed.screenshot();await mixed.evaluate(e=>e.style.webkitTextFillColor="");
 const mask=await page.evaluate(async uris=>{
   const images=await Promise.all(uris.map(async uri=>{
     const image=new Image();image.src=uri;await image.decode();
     const canvas=document.createElement("canvas");canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;
     const ctx=canvas.getContext("2d");ctx.drawImage(image,0,0);return {w:canvas.width,h:canvas.height,data:ctx.getImageData(0,0,canvas.width,canvas.height).data};
   }));
   const [clipped,open,blank]=images;if(!images.every(x=>x.w===open.w&&x.h===open.h))return {sameSize:false};
   const delta=(source,i)=>Math.max(...[0,1,2].map(j=>Math.abs(source.data[i+j]-blank.data[i+j])));
   let peak=0,core=0,lost=0,gained=0;
   for(let i=0;i<open.data.length;i+=4)peak=Math.max(peak,delta(open,i));
   for(let i=0;i<open.data.length;i+=4){const a=delta(open,i),b=delta(clipped,i);if(a>peak/2){core++;if(b<peak/4)lost++;}if(b>peak/2&&a<peak/4)gained++;}
   return {sameSize:true,peak,core,lost,gained};
 },[clipped,open,blank].map(b=>"data:image/png;base64,"+b.toString("base64")));
 assert.ok(mask.sameSize&&mask.peak>0&&mask.core>0&&!mask.lost&&!mask.gained,JSON.stringify(mask));
 // A wrapped unread badge may improve previously squeezed text, but cannot
 // shrink the ordinary mark or its available name aperture.
 const oldWrap=await page.addStyleTag({content:"#chat-rail .rail-link:has(>.rail-face:not([data-portrait])):has(>.count){flex-wrap:nowrap} #chat-rail .rail-link:has(>.rail-face:not([data-portrait])):has(>.count)>.rail-contact-name{flex:1}"});
 const prior=await geometry(page);
 for(let i=0;i<current.rows.length;i++){
   assert.deepEqual(current.rows[i].face.slice(2),prior.rows[i].face.slice(2));
   assert.ok(current.rows[i].copy>=prior.rows[i].copy-.5,JSON.stringify({current:current.rows[i],prior:prior.rows[i]}));
 }
 await oldWrap.evaluate(e=>e.remove());assert.deepEqual(await geometry(page),current);
 // The same valid authored name in a genuine exact row shape. The trailing
 // readable name and role, not just the badge's layout box, remain reachable.
 await page.setViewportSize({width,height:1200});
 for(const count of ["","9","99+"]){
   await page.setContent(markup(dir,rail,row(giant,{count})));await enlarge(page,scale);
   const result=await geometry(page),g=result.rows[0];
   assert.equal(g.name,giant);assert.equal(g.mark,initials(giant));assert.equal(result.list[0],result.list[1],JSON.stringify(result));
   const readable=g=>g.nameCount>0&&g.roleCount>0&&g.nameInside&&g.nameHit;
   assert.ok(g.faceInside&&g.copyInside&&g.copy>=30&&readable(g)&&g.countInside,JSON.stringify(result));
   if(width===320&&scale===3&&count==="99+")await assertWrappedSuffixInk(page,page.locator(".rail-name"),"Name");
   // An independently hidden name or role must fail even when the other is visible.
   if(width===320&&scale===3&&count==="99+")for(const [selector,missing,surviving] of [[".rail-name","nameCount","roleCount"],[".rail-contact-detail","roleCount","nameCount"]]){
     const label=page.locator(selector),prior=await label.evaluate(e=>{const old=e.style.cssText;e.style.setProperty("display","none","important");return old;});
     try{const absent=(await geometry(page)).rows[0];assert.equal(absent.name,giant);assert.equal(absent[missing],0);assert.ok(absent[surviving]>0&&!readable(absent),JSON.stringify(absent));}
     finally{await label.evaluate((e,style)=>e.style.cssText=style,prior);}
     assert.deepEqual(await geometry(page),result);
   }
 }
 // The direct name variant still anchors ordinary visible text next to
 // its mark in both directions when the new flex aperture grows.
 await page.setContent(markup(dir,rail,row("WW",{detail:false})));await enlarge(page,scale);
 const plain=await page.evaluate(()=>{
   const face=document.querySelector(".rail-face").getBoundingClientRect(),name=document.querySelector(".rail-name"),
     r=name.getBoundingClientRect(),q=new Range();q.selectNodeContents(name);const glyph=q.getBoundingClientRect();
   return {anchor:getComputedStyle(name).direction==="rtl"?face.left-glyph.right:glyph.left-face.right,
     fits:glyph.width<=r.width+.5,face:face.width,copy:r.width};
 });
 assert.ok(plain.copy>0&&(!plain.fits||Math.abs(plain.anchor-10)<=1),JSON.stringify(plain));
 if(scale===1){
   const priorRule=await page.addStyleTag({content:"#chat-rail .rail-link:has(>.rail-face:not([data-portrait])):has(>.count){flex-wrap:nowrap} #chat-rail .rail-link:has(>.rail-face:not([data-portrait])):has(>.count)>.rail-name{flex:0 1 auto;text-align:left}"});
   const prior=await page.evaluate(()=>{const f=document.querySelector(".rail-face").getBoundingClientRect(),n=document.querySelector(".rail-name"),q=new Range();q.selectNodeContents(n);const g=q.getBoundingClientRect();return getComputedStyle(n).direction==="rtl"?f.left-g.right:g.left-f.right;});
   assert.ok(Math.abs(plain.anchor-prior)<=1,JSON.stringify({plain,prior}));await priorRule.evaluate(e=>e.remove());
 }
 await page.setContent(markup(dir,rail,row(giant,{detail:false,count:"99+"})));await enlarge(page,scale);
 const direct=await geometry(page),g=direct.rows[0];assert.equal(g.name,giant);assert.equal(g.mark,initials(giant));
 assert.ok(g.faceInside&&g.copyInside&&g.copy>=30&&g.countInside&&direct.list[0]===direct.list[1],JSON.stringify(direct));
 assert.deepEqual(requests,[]);
});
