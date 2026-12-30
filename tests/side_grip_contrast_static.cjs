// Detached desktop separator: forced colors must paint a grip, not erase the divider.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [860,1180])for(const colorScheme of ["light","dark"])for(const dir of ["ltr","rtl"])for(const forcedColors of ["active","none"])
test("Desktop separator paints and retains its focus target "+[width,colorScheme,dir,forcedColors].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:640},colorScheme,forcedColors,offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><dialog id="detail" open><div id="chat-body"><section id="chat-main"></section><section id="chat-side"><div class="side-size" tabindex="0" role="separator" aria-orientation="vertical" aria-controls="chat-side" aria-label="Side panel width"></div></section></div></dialog></html>');
  const grip=p.locator(".side-size"),measure=()=>grip.evaluate(e=>{
    const r=e.getBoundingClientRect(),s=getComputedStyle(e),mark=getComputedStyle(e,"::before");
    const hits=[r.left+1,r.left+r.width/2,r.right-1].map(x=>e===document.elementFromPoint(x,r.top+r.height/2));
    return {rect:r.toJSON(),hits,role:e.getAttribute("role"),direction:s.direction,expectedColor:s.color,gripColor:mark.color,gripBg:mark.backgroundColor,
      gripWidth:parseFloat(mark.width),gripHeight:parseFloat(mark.height),outlineWidth:parseFloat(s.outlineWidth),focused:e.matches(":focus-visible")};
  });
  assert.equal(await p.evaluate(()=>matchMedia("(forced-colors:active)").matches),forcedColors==="active");
  const initial=await measure(),r=initial.rect;
  // Use the system foreground independently of the grip's own paint. WebKit
  // can match forced-colors without replacing the ancestor's authored color.
  const expectedColor=forcedColors==="active"?await p.evaluate(()=>{
    const swatch=document.createElement("span");
    swatch.style.cssText="position:fixed;visibility:hidden;forced-color-adjust:none;color:CanvasText";
    document.body.append(swatch);const color=getComputedStyle(swatch).color;swatch.remove();return color;
  }):initial.expectedColor;
  assert.ok(r.width===11&&r.height>42&&r.left>=0&&r.right<=width&&r.top>=0&&r.bottom<=640,JSON.stringify(initial));
  assert.equal(initial.direction,dir);assert.equal(initial.role,"separator");assert.deepEqual(initial.hits,[true,true,true]);
  assert.equal(initial.gripWidth,3);assert.equal(initial.gripHeight,32);
  // Crop the middle of the actual grip. A preexisting black/white divider can
  // contribute one pixel column; count NEW foreground pixels instead of
  // arbitrary differences (which also count an erased divider).
  const clip={x:Math.floor(r.left+r.width/2-2),y:Math.ceil(r.top+r.height/2-14),width:4,height:28};
  const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled"}),painted=await shot();
  const hidden=await p.addStyleTag({content:".side-size::before{visibility:hidden!important}"}),blank=await shot();
  const ink=await p.evaluate(async ([a,b,color])=>{
    const decode=async bytes=>{
      let image,canvas;
      try{image=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));canvas=new OffscreenCanvas(image.width,image.height);}
      catch{
        image?.close?.();image=new Image();image.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));
        await image.decode();canvas=document.createElement("canvas");canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;
      }
      const ctx=canvas.getContext("2d");ctx.drawImage(image,0,0);image.close?.();
      return ctx.getImageData(0,0,canvas.width,canvas.height).data;
    };
    const old=await decode(a),now=await decode(b),rgb=color.match(/\d+/g).slice(0,3).map(Number);
    const isInk=(x,i)=>rgb.every((v,j)=>Math.abs(x[i+j]-v)<=2);
    let added=0,erased=0;
    for(let i=0;i<old.length;i+=4){const was=isInk(old,i),is=isInk(now,i);if(is&&!was)added++;if(was&&!is)erased++;}
    return {added,erased};
  },[[...blank],[...painted],expectedColor]);
  assert.ok(ink.added>=48&&ink.erased===0,JSON.stringify({initial,expectedColor,ink}));
  await hidden.evaluate(e=>e.remove());
  assert.deepEqual(await measure(),initial);restoredRaster(await rasterChange(p,painted,await shot()));
  // The grip is still keyboard reachable and its focus ring still paints.
  const focusClip={x:Math.floor(r.left),y:Math.ceil(r.top),width:11,height:24};
  const focusShot=()=>p.screenshot({clip:focusClip,scale:"css",animations:"disabled"}),unfocused=await focusShot();
  await p.keyboard.press("Tab");
  // Native WebKit includes the enclosing dialog in its Tab order. Require
  // the exact intermediate dialog, never programmatically focus the grip.
  if(await p.evaluate(()=>document.activeElement===document.querySelector("#detail")))
    await p.keyboard.press("Tab");
  const focused=await measure();assert.ok(focused.focused&&focused.outlineWidth>=2,JSON.stringify(focused));
  assert.deepEqual(focused.rect,r);assert.deepEqual(focused.hits,initial.hits);
  const focusInk=await rasterChange(p,unfocused,await focusShot());
  assert.ok(focusInk.sameSize&&focusInk.changed>8&&focusInk.maxRGB>2,JSON.stringify(focusInk));
  assert.deepEqual(requests,[]);
});
