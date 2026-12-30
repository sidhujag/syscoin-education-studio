// Detached ordinary text-field artwork using the actual dialog/field CSS.
// Fictional text, no portal JS, record, submit or action handler.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(async()=>browser?.close());
for(const [height,scale] of [[118,1],[118,2],[118,3],[180,3],[240,3]])for(const dir of ["ltr","rtl"])
test(`One native text line fits in the short dialog ${height}px ${scale}× ${dir}`,async t=>{
 const page=await browser.newPage({viewport:{width:320,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>page.close());
 const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog class="site-request"><form><div class="decision-body"><h2>Fictional text</h2><button type="button" id="previous">Previous</button><label>Example field<textarea rows="3" dir="auto">ÅyQ</textarea></label></div><button type="button">Next</button></form></dialog></html>');
 await page.evaluate(scale=>{
   const dialog=document.querySelector("dialog");dialog.showModal();
   const nodes=[dialog,...dialog.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
   nodes.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");
   document.querySelector("#previous").focus();
 },scale);
 await page.keyboard.press("Tab");
 const field=page.locator("textarea");
 assert.ok(await field.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const selection=await field.evaluate(e=>[e.selectionStart,e.selectionEnd,e.value]);
 // The browser may defer native focus scrolling. Bring the inert field
 // into the local scroll aperture, proving the whole control is reachable
 // without modifying its value, selection, or dialog structure.
 await field.evaluate(e=>e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"}));
 const reachable=await field.evaluate(e=>{
   const r=e.getBoundingClientRect(),d=e.closest("dialog"),b=d.getBoundingClientRect();
   const inner={left:b.left+d.clientLeft,right:b.left+d.clientLeft+d.clientWidth,top:b.top+d.clientTop,bottom:b.top+d.clientTop+d.clientHeight};
   const hit=(x,y)=>document.elementFromPoint(x,y)===e;
   return {selection:[e.selectionStart,e.selectionEnd,e.value],focused:e===document.activeElement,
     full:r.left>=inner.left-.5&&r.right<=inner.right+.5&&r.top>=inner.top-.5&&r.bottom<=inner.bottom+.5,
     hit:hit(r.x+r.width/2,r.y+r.height/2),overflow:document.documentElement.scrollWidth-innerWidth};
 });
 assert.ok(reachable.full&&reachable.hit&&reachable.focused&&reachable.overflow<=1,JSON.stringify(reachable));assert.deepEqual(reachable.selection,selection);
 // Hide the caret, not the authored glyphs. Each raster's positive text
 // ink is measured against exactly the same field with only text hidden.
 await field.evaluate(e=>{e.blur();e.setSelectionRange(0,0);});
 async function measure(){
   await field.evaluate(e=>{e.scrollTop=0;e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});});
   const geometry=await field.evaluate(e=>{
     const s=getComputedStyle(e),r=e.getBoundingClientRect(),d=e.closest("dialog"),b=d.getBoundingClientRect();
     const padding=parseFloat(s.paddingTop)+parseFloat(s.paddingBottom),line=parseFloat(s.lineHeight);
     return {height:r.height,aperture:e.clientHeight-padding,line,full:r.top>=b.top+d.clientTop-.5&&r.bottom<=b.top+d.clientTop+d.clientHeight+.5,hit:document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===e};
   });
   const painted=await field.screenshot({animations:"disabled"});
   await field.evaluate(e=>e.style.webkitTextFillColor="transparent");
   const blank=await field.screenshot({animations:"disabled"});
   await field.evaluate(e=>e.style.webkitTextFillColor="");
   const mask=await page.evaluate(async uris=>{
     const images=await Promise.all(uris.map(async u=>{
       const im=new Image();im.src=u;await im.decode();const canvas=document.createElement("canvas");canvas.width=im.naturalWidth;canvas.height=im.naturalHeight;
       const ctx=canvas.getContext("2d");ctx.drawImage(im,0,0);return {w:canvas.width,h:canvas.height,data:ctx.getImageData(0,0,canvas.width,canvas.height).data};
     }));
     const [a,b]=images;if(a.w!==b.w||a.h!==b.h)return {sameSize:false};
     let peak=0;for(let i=0;i<a.data.length;i+=4)peak=Math.max(peak,...[0,1,2].map(j=>Math.abs(a.data[i+j]-b.data[i+j])));
     const strong=[];for(let i=0;i<a.data.length;i+=4){const delta=Math.max(...[0,1,2].map(j=>Math.abs(a.data[i+j]-b.data[i+j])));if(delta>=peak/4&&peak>0)strong.push(i/4);}
     return {sameSize:true,width:a.w,peak,strong};
   },[painted,blank].map(b=>"data:image/png;base64,"+b.toString("base64")));
   return {geometry,mask};
 }
 const actual=await measure();
 // Reference: same native control, font, text, padding, width and scroll,
 // but with an independently explicit cap large enough for one line.
 await field.evaluate(e=>e.style.minHeight="calc(1lh + 22px)");
 const reference=await measure();
 assert.ok(reference.mask.sameSize&&reference.mask.peak>=100&&reference.mask.strong.length>0,"reference must contain actual painted glyphs");
 assert.ok(actual.mask.sameSize&&actual.mask.width===reference.mask.width);
 assert.deepEqual(actual.mask.strong,reference.mask.strong,"all strong native glyph pixels must be present");
 assert.ok(actual.geometry.aperture>=actual.geometry.line-1&&actual.geometry.full&&actual.geometry.hit,JSON.stringify(actual.geometry));
 assert.equal(await field.inputValue(),"ÅyQ");
 // When the pre-existing max/rows sizing already fits one line, the new
 // minimum must not change its ordinary height.
 await field.evaluate(e=>e.style.minHeight="0px");
 const oldHeight=await field.evaluate(e=>e.getBoundingClientRect().height);
 if(oldHeight>=actual.geometry.line+22-.5)assert.ok(Math.abs(actual.geometry.height-oldHeight)<=.5,JSON.stringify({oldHeight,actual:actual.geometry}));
 assert.deepEqual(requests,[]);
});
