// Literal channel membership mode buttons, inert native paint and focus only.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[320,640,2],[568,340,1],[1180,760,1]])for(const dir of ["ltr","rtl"])for(const [forcedColors,colorScheme] of [["active","light"],["active","dark"],["none","dark"]])for(const mode of ["add","remove","humans"])test("Channel membership selected mode "+[width,dir,forcedColors,colorScheme,mode].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());const requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.emulateMedia({forcedColors,colorScheme});
 await p.setContent('<!doctype html><html dir="'+dir+'"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'#group-modes button{transition:none!important}</style></head><body><dialog id="group-picker" aria-labelledby="group-title"><form id="group-form"><div class="row"><h2 id="group-title">Channel settings</h2><button class="icon" type="button" aria-label="Close channel settings" id="group-close">×</button></div><div id="group-modes" class="segments"><button id="group-add" type="button" aria-pressed="false">Add agents</button><button id="group-remove" type="button" aria-pressed="false">Remove agents</button><button id="group-humans" type="button" aria-pressed="false">People</button></div></form></dialog></body></html>');
 if(scale!==1)await p.evaluate(s=>{const nodes=[...document.querySelectorAll("#group-picker,#group-picker *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*s+"px")},scale);
 await p.evaluate(()=>{document.getElementById("group-picker").showModal();document.activeElement.blur()});
 await p.mouse.move(width-1,height-1);
 const target=p.locator("#group-"+mode),other=p.locator("#group-"+(mode==="add"?"remove":"add"));
 const details=e=>{let s=getComputedStyle(e),b=e.getBoundingClientRect(),r=new Range();r.selectNodeContents(e);const l=r.getBoundingClientRect();return {decoration:s.textDecorationLine,thickness:s.textDecorationThickness,fg:s.color,bg:s.backgroundColor,focus:e===document.activeElement,outline:s.outlineStyle,outlineWidth:s.outlineWidth,rect:[b.x,b.y,b.width,b.height],visible:b.top>=0&&b.bottom<=innerHeight&&b.left>=0&&b.right<=innerWidth&&l.width>0&&l.left>=b.left&&l.right<=b.right&&e.contains(document.elementFromPoint(l.x+l.width/2,l.y+l.height/2))}};
 const idle=await target.evaluate(details),idleImage=await target.screenshot({animations:"disabled"});
 await target.evaluate(e=>e.setAttribute("aria-pressed","true"));
 const selected=await target.evaluate(details),selectedImage=await target.screenshot({animations:"disabled"}),change=await rasterChange(p,idleImage,selectedImage);
 console.log("MODE",JSON.stringify({width,dir,forcedColors,colorScheme,mode,idle,selected,change}));
 assert.ok(idle.visible&&selected.visible);assert.deepEqual(selected.rect,idle.rect);
 assert.ok(change.sameSize&&change.changed>3&&change.maxRGB>2,"Selected membership mode must have different native paint: "+JSON.stringify(change));
 if(forcedColors==="active"){
  assert.equal(selected.decoration,"underline");assert.ok(parseFloat(selected.thickness)>=2);
  await target.evaluate(e=>e.style.setProperty("text-decoration-line","none","important"));
  const bare=await target.screenshot({animations:"disabled"});
  await target.evaluate(e=>e.style.removeProperty("text-decoration-line"));
  const marker=await rasterChange(p,bare,selectedImage);assert.ok(marker.sameSize&&marker.changed>3&&marker.maxRGB>2,"Actual underline paint");
 }else assert.notEqual(idle.bg,selected.bg);
 for(let i=0;i<6&&!await target.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 const focused=await target.evaluate(details);assert.ok(focused.focus&&focused.outline==="solid"&&parseFloat(focused.outlineWidth)>=2);assert.equal(focused.decoration,selected.decoration);
 // The native focus outline is outside the button crop. Isolate its
 // actual paint on the same focused control using the full viewport.
 const focusedImage=await p.screenshot({animations:"disabled"});
 await target.evaluate(e=>e.style.setProperty("outline-style","none","important"));
 const noOutline=await p.screenshot({animations:"disabled"});
 await target.evaluate(e=>e.style.removeProperty("outline-style"));
 const focusChange=await rasterChange(p,noOutline,focusedImage);assert.ok(focusChange.sameSize&&focusChange.changed>3&&focusChange.maxRGB>2);
 for(let i=0;i<6&&!await other.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 const newer=await other.evaluate(details);assert.ok(newer.focus&&newer.outline==="solid");assert.equal(newer.decoration,"none");
 assert.equal((await target.evaluate(details)).decoration,selected.decoration);
 // Compare the restored selection with the original unfocused raster,
 // since a neighboring button’s outline can extend into this button’s clip.
 await p.evaluate(()=>document.activeElement.blur());
 await target.evaluate(e=>e.setAttribute("aria-pressed","false"));
 restoredRaster(await rasterChange(p,idleImage,await target.screenshot({animations:"disabled"})));
 assert.deepEqual(requests,[]);
});
