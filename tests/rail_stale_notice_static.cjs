// Detached literal Chats rail: visible authored status only, no app,
// connection, external data or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
const markup=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<aside id="chat-rail"[\s\S]*?<\/aside>/)[0]
  .replace('aria-label="Chats" hidden','aria-label="Chats"')
  .replace(/(<img) src="[^"]+"/g,"$1");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const kind of ["stale","outcome"])for(const [width,height] of kind==="stale"?[[320,180],[320,240],[320,320],[320,640],[390,240],[568,300]]:[[320,180],[320,240],[568,300]])
for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test((kind==="stale"?"Reconnect":"Decision outcome")+" notice · "+width+"x"+height+" text="+scale+" "+dir,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",hasTouch:true,reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="rail-only">'+markup+'</dialog></html>');
  const id=kind==="stale"?"rail-stale":"rail-outcome",message=kind==="stale"?"Reconnecting. Chats may have changed.":"Decision sent to Alexandra María Rivera Fernández de la Torre.";
  await p.evaluate(({scale,id,message})=>{
    const status=document.getElementById(id);if(id==="rail-outcome")status.textContent=message;status.hidden=false;
    document.querySelector("dialog").showModal();document.activeElement?.blur();
    const elements=[...document.querySelectorAll("#chat-rail,#chat-rail *")].filter(e=>e instanceof HTMLElement),sizes=elements.map(e=>parseFloat(getComputedStyle(e).fontSize));
    elements.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    document.querySelector("#chat-rail").scrollTop=0;
  },{scale,id,message});
  const notice=p.locator("#"+id);
  assert.equal(await notice.getAttribute("role"),"status");
  assert.equal(await notice.innerText(),message);
  // The status can have valid Range geometry, role and hit regions while
  // its foreground is invisible. Suppress only the actual text ink, keeping
  // the status box, padding and any background unchanged. Use a small native
  // paint subset; the entire matrix below still checks every glyph's geometry.
  if((width===320&&height===240&&scale===2)||(width===568&&height===300&&scale===1)){
    const shot=()=>notice.screenshot({animations:"disabled",scale:"css"});
    const original=await notice.evaluate(e=>e.style.cssText),before=await shot();
    const suppress=()=>notice.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));
    const painted=c=>c.sameSize&&!c.alphaChanged&&c.changed>20&&c.maxRGB>32;
    try{
      await suppress();const hidden=await shot(),ink=await rasterChange(p,before,hidden);
      assert.ok(painted(ink),"Visible status foreground: "+JSON.stringify(ink));
      await notice.evaluate((e,css)=>e.style.cssText=css,original);
      restoredRaster(await rasterChange(p,before,await shot()));
      if(width===320&&dir==="ltr"){
        // A painted background by itself must not satisfy this foreground
        // oracle. The exact status text remains present but cannot be read.
        await notice.evaluate(e=>{
          e.style.backgroundColor="rgb(11,30,25)";
          e.style.setProperty("-webkit-text-fill-color","transparent","important");
        });
        const invisible=await shot();await suppress();
        const absent=await rasterChange(p,invisible,await shot());
        assert.ok(!painted(absent),"A background without visible status text must fail");
        restoredRaster(absent);
      }
    }finally{await notice.evaluate((e,css)=>e.style.cssText=css,original);}
    restoredRaster(await rasterChange(p,before,await shot()));
  }
  const result=await p.evaluate(id=>{
    const rail=document.querySelector("#chat-rail"),s=document.getElementById(id),d=document.querySelector("dialog"),n=s.firstChild;
    let total=0,positive=0,complete=0,hit=0;
    const internal={client:s.clientHeight,scroll:s.scrollHeight};
    for(let i=0;i<n.length;i++){
      if(/\s/.test(n.data[i]))continue;
      const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);
      let z=q.getBoundingClientRect(),rr=rail.getBoundingClientRect();
      // Outer rail alone exposes each full glyph, not merely its center.
      rail.scrollTop+=z.top+z.height/2-rr.top-rr.height/2;
      z=q.getBoundingClientRect();rr=rail.getBoundingClientRect();
      const sr=s.getBoundingClientRect(),dr=d.getBoundingClientRect(),x=z.left+z.width/2,y=z.top+z.height/2;
      const clip={left:Math.max(0,sr.left,rr.left,dr.left),right:Math.min(innerWidth,sr.right,rr.right,dr.right),
        top:Math.max(0,sr.top,rr.top,dr.top),bottom:Math.min(innerHeight,sr.bottom,rr.bottom,dr.bottom)};
      total++;positive+=Number(z.width>0&&z.height>0);
      complete+=Number(z.left>=clip.left-.6&&z.right<=clip.right+.6&&z.top>=clip.top-.6&&z.bottom<=clip.bottom+.6);
      hit+=Number(s.contains(document.elementFromPoint(x,y)));
    }
    let buttons=0,reachable=0;
    for(const b of rail.querySelectorAll("#rail-shortcuts button")){
      let br=b.getBoundingClientRect(),rr=rail.getBoundingClientRect();
      rail.scrollTop+=br.top+br.height/2-rr.top-rr.height/2;
      br=b.getBoundingClientRect();buttons++;
      reachable+=Number(br.width>0&&br.height>0&&b.contains(document.elementFromPoint(br.left+br.width/2,br.top+br.height/2)));
    }
    return {total,positive,complete,hit,buttons,reachable,internal,docWidth:document.documentElement.scrollWidth};
  },id);
  assert.equal(result.total,kind==="stale"?33:[...message].filter(c=>/\S/.test(c)).length);
  assert.ok(result.positive===result.total&&result.complete===result.total&&result.hit===result.total,JSON.stringify(result));
  assert.ok(result.internal.client>0&&result.internal.scroll<=result.internal.client+1,JSON.stringify(result));
  assert.ok(result.buttons===4&&result.reachable===4&&result.docWidth<=width,JSON.stringify(result));
  // Removing the visible test notice must leave no box.
  await notice.evaluate((s,kind)=>{if(kind==="stale")s.hidden=true;else s.textContent="";},kind);
  assert.equal(await notice.evaluate(s=>s.getBoundingClientRect().height),0);
  assert.deepEqual(requests,[]);
});
