// Native offline sidebar chrome only: exact public heading/Close markup
// with fictional static panel content. No app, contacts, media or actions.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const dir=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(dir,"style.css"),"utf8");
const header=fs.readFileSync(path.join(dir,"index.html"),"utf8").match(/<div class="side-head">[\s\S]*?<\/div>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height,pane] of [[320,340,"profile"],[568,320,"profile"],[1180,340,"profile"],[1180,760,"profile"],[320,340,"shared"]])
for(const scale of [1,2,3])for(const [forcedColors,colorScheme] of [["none","dark"],["active","light"],["active","dark"]])
test("Sidebar Close · complete native icon "+width+"x"+height+" "+pane+" text="+scale+" "+forcedColors+" "+colorScheme,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors,colorScheme});
  await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" data-side="'+pane+'"><div class="chat-head"><button type="button">Fictional header</button></div><div id="chat-body"><aside id="chat-side" aria-labelledby="side-title">'+header+'<section id="'+(pane==="profile"?"person-more":"side-shared")+'"><p>Static fictional reading.</p><button type="button" id="reader-next">Read example</button></section></aside><div id="chat-main"><div id="chat"><div id="messages"></div></div></div></div></dialog></html>');
  await p.evaluate(({scale,pane})=>{
    const d=document.querySelector("dialog");if(pane==="shared")document.querySelector("#side-title").textContent="Shared";
    d.showModal();const ns=[...d.querySelectorAll("*")],sizes=ns.map(e=>parseFloat(getComputedStyle(e).fontSize));
    ns.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    window.activations=[];d.addEventListener("click",e=>{activations.push(e.type);e.preventDefault();});
  },{scale,pane});
  const close=p.locator("#side-close"),head=p.locator(".side-head");
  const geometry=()=>close.evaluate(e=>{
    const r=e.getBoundingClientRect(),h=e.parentElement.getBoundingClientRect(),svg=e.querySelector("svg"),
      s=getComputedStyle(e),title=e.parentElement.querySelector("h3").getBoundingClientRect();
    return {width:r.width,height:r.height,top:r.top,bottom:r.bottom,left:r.left,right:r.right,header:[h.top,h.bottom],titleRight:title.right,
      focused:e===document.activeElement,focusVisible:e.matches(":focus-visible"),outline:s.outlineStyle,
      hit:e.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)),label:e.getAttribute("aria-label"),svg:svg?svg.getAttribute("aria-hidden"):null};
  });
  const initial=await geometry();
  assert.equal(initial.label,"Close side panel");
  assert.equal(initial.width,32);assert.equal(initial.height,32);
  assert.ok(initial.hit&&initial.top>=0&&initial.bottom<=height&&initial.titleRight<=initial.left+.5,JSON.stringify(initial));
  // Capture the unfocused native icon, then a roomy copy of exactly the same
  // icon and native styling within the same actual modal viewport. Reference
  // positioning avoids consuming the short sidebar's reader space.
  await p.locator(".chat-head button").focus();
  const raw=await close.screenshot({scale:"css",animations:"disabled"});
  await close.evaluate(e=>{const ref=e.cloneNode(true);e.hidden=true;ref.id="side-close";
    Object.assign(ref.style,{position:"absolute",left:"10px",top:"10px",width:"100px",height:"100px",zIndex:"21",borderRadius:"0",backgroundColor:getComputedStyle(e.closest("#chat-side")).backgroundColor});
    e.closest("dialog").append(ref);window.closeReference=ref;});
  const roomy=p.locator("dialog > #side-close"),reference=await roomy.screenshot({scale:"css",animations:"disabled"});
  const raster=await p.evaluate(async ([a,b])=>{
    async function ink(bytes,inset=0){
      const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"})),c=new OffscreenCanvas(im.width,im.height),ctx=c.getContext("2d");
      ctx.drawImage(im,0,0);const data=ctx.getImageData(0,0,im.width,im.height).data,at=(inset*im.width+inset)*4,bg=[data[at],data[at+1],data[at+2]],points=[];
      for(let y=inset;y<im.height-inset;y++)for(let x=inset;x<im.width-inset;x++){
        const i=(y*im.width+x)*4;if(Math.max(...bg.map((v,j)=>Math.abs(v-data[i+j])))>64)points.push([x,y]);
      }
      return {count:points.length,width:im.width,height:im.height,left:Math.min(...points.map(p=>p[0])),right:Math.max(...points.map(p=>p[0])),top:Math.min(...points.map(p=>p[1])),bottom:Math.max(...points.map(p=>p[1]))};
    }
    // The roomy reference may start on a fractional modal pixel; ignore only its
    // outer two pixels, far beyond the centered glyph. Actual ink stays whole.
    return {actual:await ink(a),reference:await ink(b,2)};
  },[[...raw],[...reference]]);
  await p.evaluate(()=>{closeReference.remove();document.querySelector(".side-head #side-close").hidden=false;});
  const a=raster.actual,b=raster.reference;
  assert.ok(a.count>0&&b.count>0,JSON.stringify(raster));
  // Fractional native placement can move antialiasing by a pixel. Cropping
  // the enlarged glyph's lower stroke cannot satisfy full ink coverage.
  assert.ok(a.count>=b.count*.85&&a.count<=b.count*1.15&&Math.abs((a.right-a.left)-(b.right-b.left))<=1&&Math.abs((a.bottom-a.top)-(b.bottom-b.top))<=1,JSON.stringify({initial,raster}));
  assert.ok(a.top>=1&&a.bottom<a.height-1&&a.left>=1&&a.right<a.width-1,JSON.stringify(raster));
  await p.keyboard.press("Tab");const focused=await geometry();
  assert.ok(focused.focused&&focused.focusVisible&&focused.hit&&focused.outline==="solid",JSON.stringify(focused));
  await p.keyboard.press("Shift+Tab");assert.ok(await p.locator(".chat-head button").evaluate(e=>e===document.activeElement));
  assert.deepEqual(await p.evaluate(()=>activations),[]);assert.deepEqual(requests,[]);
});
