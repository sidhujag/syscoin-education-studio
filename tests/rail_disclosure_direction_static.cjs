// Neutral rail disclosure chrome only: no app, directory, navigation or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const expanded of [false,true])
test("Rail disclosure direction "+[width,dir,expanded].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:300},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  const requests=[],errors=[];
  p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  t.after(async()=>{await p.close();assert.deepEqual(requests,[]);assert.deepEqual(errors,[])});
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+' #chat-rail{width:240px;margin:20px} .rail-label h3 button[data-suppress]::after{visibility:hidden!important}</style><aside id="chat-rail"><div class="row rail-label"><h3><button type="button" aria-expanded="'+expanded+'">Fictional section</button></h3></div></aside></html>');
  const button=p.locator(".rail-label button");
  const state=()=>button.evaluate(e=>{const s=getComputedStyle(e,"::after");return {rect:e.getBoundingClientRect().toJSON(),transform:s.transform,color:s.color,content:s.content,expanded:e.getAttribute("aria-expanded")}});
  const before=await state();assert.equal(before.expanded,String(expanded));assert.equal(before.content,'""');
  const shot=()=>p.screenshot({scale:"css",animations:"disabled"});
  const on=await shot();await button.evaluate(e=>e.setAttribute("data-suppress",""));
  let off;try{off=await shot();assert.deepEqual(await state(),before);}
  finally{await button.evaluate(e=>e.removeAttribute("data-suppress"));}
  restoredRaster(await rasterChange(p,on,await shot()));
  const ink=await p.evaluate(async({on,off})=>{
    const decode=async bytes=>{const im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await im.decode();
      const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;
      const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};};
    const [a,b]=await Promise.all([decode(on),decode(off)]);
    if(a.w!==b.w||a.h!==b.h)throw Error("Disclosure changed screenshot geometry");
    const pixels=[];
    for(let i=0;i<a.data.length;i+=4)if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])))>20)pixels.push([i/4%a.w,Math.floor(i/4/a.w)]);
    const xs=pixels.map(x=>x[0]),ys=pixels.map(x=>x[1]),left=Math.min(...xs),right=Math.max(...xs),top=Math.min(...ys),bottom=Math.max(...ys);
    const mean=(rows,axis)=>rows.reduce((n,x)=>n+x[axis],0)/rows.length;
    const H=mean(pixels.filter(x=>Math.abs(x[1]-(top+bottom)/2)<=1),0)-mean(pixels.filter(x=>x[1]===top||x[1]===bottom),0);
    const V=mean(pixels.filter(x=>Math.abs(x[0]-(left+right)/2)<=1),1)-mean(pixels.filter(x=>x[0]===left||x[0]===right),1);
    return {count:pixels.length,width:right-left+1,height:bottom-top+1,H,V};
  },{on:[...on],off:[...off]});
  console.log("RAIL_DISCLOSURE_DIRECTION",JSON.stringify({width,dir,expanded,before,ink}));
  assert.ok(ink.count>=8&&ink.width>=3&&ink.height>=3,JSON.stringify(ink));
  if(expanded)assert.ok(ink.V>.5,"expanded native chevron points downward "+JSON.stringify(ink));
  else assert.ok(dir==="ltr"?ink.H>.5:ink.H<-.5,"collapsed native chevron points to logical inline end "+JSON.stringify(ink));
});
