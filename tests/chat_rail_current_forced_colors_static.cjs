// Inert owner-chat rail: native paint and keyboard focus only.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const icon='<svg width="19" height="19" aria-hidden="true" viewBox="0 0 24 24"><path d="M10 3 6 21M18 3l-4 18M3 9h18M2 15h18"/></svg>';
for(const [width,height,scale] of [[320,340,2],[900,340,1],[1180,340,1],[320,640,2],[568,640,1],[900,640,1],[1180,640,1]])for(const dir of ["ltr","rtl"])for(const [forcedColors,colorScheme] of [["active","light"],["active","dark"],["none","dark"]])for(const kind of ["thread","shortcut"])test("Chat rail current marker "+[width,height,dir,forcedColors,colorScheme,kind].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.emulateMedia({forcedColors,colorScheme});
 const row='<button id="row" class="'+(kind==="thread"?"rail-link":"")+'" type="button">'+icon+'<span class="'+(kind==="thread"?"rail-name":"")+'" dir="auto">'+(kind==="thread"?"Release planning":"All tasks")+'</span></button>';
 const other='<button id="other" type="button" class="'+(kind==="thread"?"rail-link":"")+'">'+icon+'<span>Other</span></button>';
 await p.setContent('<!doctype html><html dir="'+dir+'"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'#chat-rail{width:min(100%,' +(width===320?308:width===568?544:width===900?(height>500?244:182):(height>500?280:222))+'px);font-size:15px}#chat-rail button{transition:none!important}#row[data-bare]::before{content:none!important}</style></head><body><aside id="chat-rail" aria-label="Chats"><div class="rail-scroll" id="rail-scroll"><div id="rail-channels">'+(kind==="thread"?row+other:"")+'</div></div><div id="rail-shortcuts">'+(kind==="shortcut"?row+other+'<button type="button">'+icon+'<span>Knowledge</span></button><button type="button">'+icon+'<span>History</span></button>':"")+'</div></aside></body></html>');
 // Scale computed text, including compact rules with explicit font sizes.
 if(scale!==1)await p.evaluate(scale=>{const nodes=[...document.querySelectorAll("#chat-rail,#chat-rail *")],sizes=nodes.map(el=>parseFloat(getComputedStyle(el).fontSize));nodes.forEach((el,i)=>el.style.fontSize=sizes[i]*scale+"px")},scale);
 const target=p.locator("#row"),next=p.locator("#other");
 const details=el=>{let s=getComputedStyle(el),a=getComputedStyle(el,"::before"),b=el.getBoundingClientRect(),label=el.querySelector("span"),l=label.getBoundingClientRect();return {fg:s.color,bg:s.backgroundColor,outline:s.outlineStyle,outlineWidth:s.outlineWidth,focus:document.activeElement===el,marker:a.content,markerBorder:a.borderInlineStartWidth,markerPointer:a.pointerEvents,rect:[b.x,b.y,b.width,b.height],label:[l.x,l.y,l.width,l.height],icon:(()=>{const q=el.querySelector("svg").getBoundingClientRect();return [q.left,q.right,q.width]})(),visible:b.left>=0&&b.right<=innerWidth&&b.top>=0&&b.bottom<=innerHeight&&l.width>0&&el.contains(document.elementFromPoint(l.x+l.width/2,l.y+l.height/2))}};
 const update=async chosen=>target.evaluate((e,[k,c])=>{if(k==="thread"){if(c)e.setAttribute("aria-current","true");else e.removeAttribute("aria-current")}else e.classList.toggle("current",c)},[kind,chosen]);
 await p.mouse.move(width-1,height-1);
 const idle=await target.evaluate(details),idleImage=await target.screenshot({animations:"disabled"});
 await update(true);
 const chosen=await target.evaluate(details),chosenImage=await target.screenshot({animations:"disabled"});
 const change=await rasterChange(p,idleImage,chosenImage);
 console.log("RAIL_MARKER",JSON.stringify({width,height,dir,forcedColors,colorScheme,kind,idle,chosen,change}));
 assert.ok(idle.visible&&chosen.visible);assert.deepEqual(chosen.rect,idle.rect);assert.deepEqual(chosen.label,idle.label);
 assert.ok(change.sameSize&&change.changed>3&&change.maxRGB>2,"Current rail row should be visually distinguishable: "+JSON.stringify(change));
 if(forcedColors==="active"){
  assert.equal(chosen.marker,'""');assert.equal(chosen.markerBorder,"3px");assert.equal(chosen.markerPointer,"none");
  await target.evaluate(e=>e.dataset.bare="");
  const bare=await target.screenshot({animations:"disabled"});
  await target.evaluate(e=>delete e.dataset.bare);
  const inset=kind==="shortcut"&&(width===900||height>500)?0:4;
  const x=dir==="ltr"?inset:chosen.rect[2]-inset-3;
  const stripeLeft=chosen.rect[0]+x;if(chosen.icon[2]>0)assert.ok(dir==="ltr"?stripeLeft+3<=chosen.icon[0]+1:stripeLeft>=chosen.icon[1]-1,"Marker does not cover icon");
  if(height>500||kind==="thread")assert.ok(dir==="ltr"?stripeLeft+3<=chosen.label[0]+1:stripeLeft>=chosen.label[0]+chosen.label[2]-1,"Marker does not cover label");
  const stripe=await rasterChange(p,bare,chosenImage,{left:Math.floor(x)-1,top:8,right:Math.ceil(x)+4,bottom:Math.ceil(chosen.rect[3])-8});
  assert.ok(stripe.sameSize&&stripe.insideChanged>3&&stripe.insideMaxRGB>2&&stripe.outsideMaxRGB<=2,"Visible inset marker: "+JSON.stringify(stripe));
 }else assert.notEqual(chosen.bg,idle.bg);
 await p.keyboard.press("Tab");
 const currentFocused=await target.evaluate(details);assert.ok(currentFocused.focus&&currentFocused.outline==="solid"&&parseFloat(currentFocused.outlineWidth)>=2);assert.equal(currentFocused.marker,chosen.marker);
 // Focus can expand the actual exact channel title; compare focused geometry to itself, not the old ellipsized rectangle.
 const glyphs=kind==="thread"?await target.evaluate(e=>{const n=e.querySelector(".rail-name").firstChild,q=new Range(),out=[];for(const m of n.data.matchAll(/\S/gu)){q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);for(const r of q.getClientRects())if(r.width>0&&r.height>0)out.push({rect:r.toJSON(),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});}return out;}):[];
 if(kind==="thread")assert.ok(glyphs.length&&glyphs.every(g=>g.hit),JSON.stringify(glyphs));
 const focusedShot=()=>target.screenshot({animations:"disabled",scale:"css",caret:"hide"});
 const focusedImage=await focusedShot();const former=await target.getAttribute("style");
 await target.evaluate(e=>e.style.setProperty("outline-style","none","important"));
 const noOutline=await target.evaluate(details);assert.deepEqual(noOutline.rect,currentFocused.rect);assert.deepEqual(noOutline.label,currentFocused.label);assert.ok(noOutline.focus&&noOutline.outline==="none");
 const withoutOutline=await focusedShot();
 await target.evaluate((e,s)=>s===null?e.removeAttribute("style"):e.setAttribute("style",s),former);
 assert.deepEqual(await target.evaluate(details),currentFocused);
 restoredRaster(await rasterChange(p,focusedImage,await focusedShot()));
 const focusChange=await rasterChange(p,withoutOutline,focusedImage);console.log("FOCUS_RASTER",JSON.stringify({width,height,dir,forcedColors,colorScheme,kind,chosen:chosen.rect,focused:currentFocused.rect,glyphs:glyphs.length,focusChange}));assert.ok(focusChange.sameSize&&focusChange.changed>3&&focusChange.maxRGB>2,"Current row retains a separate keyboard focus indicator");
 await p.keyboard.press("Tab");
 const focused=await next.evaluate(details);assert.ok(focused.focus&&focused.outline==="solid"&&parseFloat(focused.outlineWidth)>=2);
 assert.equal((await target.evaluate(details)).focus,false);assert.equal((await target.evaluate(details)).marker,chosen.marker);
 await p.keyboard.press("Tab");await update(false);
 const restored=await target.screenshot({animations:"disabled"});restoredRaster(await rasterChange(p,idleImage,restored));
 assert.deepEqual(requests,[]);
});
