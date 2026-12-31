// Offline native scrollbar paint on an inert reader using the existing CSS.
// No application, messages, controls, requests or actions are mounted.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
const W=process.env.STUDIO_STATIC_WEBKIT==="1",engine=W?webkit:chromium;
let browser;
before(async()=>browser=await engine.launch(W?{}:{executablePath:process.env.CHROME_PATH,ignoreDefaultArgs:["--hide-scrollbars"]}));
after(()=>browser?.close());
function contrast(a,b){
  const lum=rgb=>rgb.split(",").map(v=>Number(v)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
    .reduce((n,v,i)=>n+v*[.2126,.7152,.0722][i],0);
  const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);
}
for(const width of [390,1180])for(const dir of ["ltr","rtl"])for(const forced of W?["none"]:["none","active"])
test("Native reader scrollbar contrast "+[width,dir,forced].join(" "),async t=>{
  const page=await browser.newPage({viewport:{width,height:640},offline:true,reducedMotion:"reduce",serviceWorkers:"block",forcedColors:forced,colorScheme:"dark"});
  const requests=[],errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  t.after(async()=>{await page.close();assert.deepEqual(requests,[]);assert.deepEqual(errors,[])});
  const lines=Array.from({length:80},(_,i)=>'<p style="padding:8px 0;margin:0">Fictional line '+i+'</p>').join("");
  await page.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><dialog id="detail" open><div id="chat"><div id="messages">'+lines+'</div></div></dialog></html>');
  const pane=page.locator("#messages");
  await pane.evaluate(e=>{window.wheels=0;e.addEventListener("wheel",event=>{if(event.isTrusted)wheels++},{passive:true})});
  const state=()=>pane.evaluate(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect();
    return {rect:r.toJSON(),clientWidth:e.clientWidth,clientHeight:e.clientHeight,clientLeft:e.clientLeft,offsetWidth:e.offsetWidth,
      scrollHeight:e.scrollHeight,scrollTop:e.scrollTop,color:s.scrollbarColor,forced:matchMedia("(forced-colors:active)").matches}});
  const before=await state(),distance=Math.min(900,before.scrollHeight-before.clientHeight);
  assert.ok(distance>=300&&before.clientHeight>=75&&before.rect.width>100,JSON.stringify(before));
  const shot=()=>pane.screenshot({scale:"css",animations:"disabled",caret:"hide"});
  const ready=await shot();
  await page.mouse.move(before.rect.x+before.rect.width/2,before.rect.y+before.rect.height/2);
  await page.mouse.wheel(0,distance);
  await page.waitForFunction(distance=>document.getElementById("messages").scrollTop>=distance-1&&wheels>0,distance,{timeout:5000});
  await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const moved=await state(),afterScroll=await shot();
  assert.ok(moved.scrollTop>before.scrollTop);
  assert.deepEqual({...moved,scrollTop:before.scrollTop},before,"native wheel leaves reader geometry unchanged");
  const paint=await page.evaluate(async({ready,afterScroll,color})=>{
    async function decode(bytes){
      const img=new Image();img.src="data:image/png;base64,"+btoa(bytes.map(c=>String.fromCharCode(c)).join(""));
      await img.decode();const canvas=new OffscreenCanvas(img.naturalWidth,img.naturalHeight),ctx=canvas.getContext("2d");
      ctx.drawImage(img,0,0);return {w:canvas.width,h:canvas.height,data:ctx.getImageData(0,0,canvas.width,canvas.height).data};
    }
    const [a,b]=await Promise.all([decode(ready),decode(afterScroll)]);
    if(a.w!==b.w||a.h!==b.h)throw Error("Wheel changed screenshot size");
    const thumb=(color.match(/rgba?\(([^)]*)\)/)||[])[1]?.split(/[ ,/]+/).slice(0,3).join(",");
    const colorAt=(image,x,y)=>{const i=(y*image.w+x)*4;return Array.from(image.data.slice(i,i+3)).join(",")};
    const matches=[];
    // Inspect only the narrow edge stripes reserved by the reader padding.
    // Require the same pair of native colors moving in BOTH directions.
    const band=Math.min(11,Math.floor(a.w/2));
    for(const [edge,x0,x1] of [["left",0,band],["right",a.w-band,a.w]]){
      const pairs=new Map();
      for(let y=4;y<a.h-4;y++)for(let x=x0;x<x1;x++){
        const u=colorAt(a,x,y),v=colorAt(b,x,y);
        if(u!==v)pairs.set(u+"|"+v,(pairs.get(u+"|"+v)||0)+1);
      }
      for(const [pair,count] of pairs){
        const [u,v]=pair.split("|"),reverse=pairs.get(v+"|"+u)||0;
        if(reverse&&(!thumb||u===thumb))matches.push({edge,thumb:u,track:v,leave:count,enter:reverse,paired:Math.min(count,reverse)});
      }
    }
    return matches.sort((a,b)=>b.paired-a.paired)[0]||null;
  },{ready:[...ready],afterScroll:[...afterScroll],color:before.color});
  if(forced==="active"){
    assert.equal(before.forced,true);assert.equal(before.color,"auto");
  }else{
    assert.equal(before.forced,false);
    // A hidden overlay does not prove paint, but still must select the
    // intended authored thumb color rather than the old low-contrast ink.
    const thumb=(before.color.match(/rgba?\(([^)]*)\)/)||[])[1]?.split(/[ ,/]+/).slice(0,3).join(",");
    assert.equal(thumb,"102,132,120");
  }
  if(W&&!paint&&before.offsetWidth===before.clientWidth){
    t.diagnostic("Native overlay did not paint a qualified thumb in this WebKit run");
    return;
  }
  assert.ok(paint&&paint.paired>0,"expected a painted native thumb/track color pair shifting under wheel");
  const ratio=contrast(paint.thumb,paint.track);
  console.log("READER_SCROLLBAR_NATIVE",JSON.stringify({width,dir,forced,paint,ratio,before,moved}));
  assert.ok(ratio>=3,"painted scrollbar contrast "+ratio+" below 3:1");
});
