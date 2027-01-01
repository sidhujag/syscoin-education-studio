// Neutral two-tone blank rectangles: no streams, playback, capture, real call,
// activation or app code. Test the picture itself, not just caption ink.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),style=read("style.css")+"\n"+read("stage.css"),css=read("call-media.css");
const side="inset-inline-end:calc(100% + 3px);inset-inline-start:auto;bottom:50%;transform:translateY(50%);padding:0;line-height:1;background:none;white-space:nowrap";
const original="bottom:min(0px,calc(100% - 1em));left:min(0px,calc((100% - 2em) / 2));padding:0;line-height:1";
const flow=/\/\* A compact keyboard camera column may be too narrow[\s\S]*?\n(?=@container chat \(min-width:541px\) and \(max-height:520px\))/g;
assert.equal(css.split(side).length,2);assert.equal([...css.matchAll(flow)].length,1);
const wideCurrent="#call-bar.call-pane-wide #call-visual:has(#call-presentation:not([hidden])) .call-preview:dir(rtl)::after{left:max(.5px,var(--caption-left))}\n#call-bar.call-pane-wide #call-visual:has(#call-presentation:not([hidden])) .call-preview:dir(ltr)::after{left:clamp(-5.5px,min(var(--caption-left),calc(100% - 2em)),5px)}";
const widePrior="#call-bar.call-pane-wide #call-visual:has(#call-presentation:not([hidden])) .call-preview:dir(rtl)::after{left:max(0px,var(--caption-left))}";
assert.equal(css.split(wideCurrent).length,2);
const old=css.replace(wideCurrent,widePrior).replace(side,original).replace(flow,"").replace("/* In the short presentation grid use the interior gutter for the label.\n   A tiny camera tile remains visible instead of sitting under its caption. */","/* A short presentation tile can be only 12px high. Keep its whole\n   ordinary caption inside the picture instead of clipping the label. */");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser,page;const requests=[];
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});page=await browser.newPage({offline:true,serviceWorkers:"block",reducedMotion:"reduce"});await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});});
after(()=>browser?.close());
const target=[[240,118,"short"],[320,118,"short"],[320,180,"short"],[390,240,"short"]];
const aspects=[["portrait","style=\"aspect-ratio:1/3\""],["landscape","style=\"aspect-ratio:16/9\""],["tiny","style=\"width:15.72px!important;height:7.3px!important;aspect-ratio:auto\""],["short18","style=\"width:18px!important;height:11.8px!important;aspect-ratio:auto\""]];
const keyboard=[[320,240,"tiny",aspects[2][1]],[320,240,"natural",'width="320" height="180"'],[320,240,"medium",'style="width:40px!important;height:20px!important;aspect-ratio:auto"'],[240,180,"wrap",'style="width:40px!important;height:20px!important;aspect-ratio:auto"']];
const regular=[[390,400,"normal"],[640,480,"wide"],[1180,760,"normal"]];
const inside=(a,b)=>b.left>=a.left-.5&&b.right<=a.right+.5&&b.top>=a.top-.5&&b.bottom<=a.bottom+.5;
const overlap=(a,b)=>Math.min(a.right,b.right)-Math.max(a.left,b.left)>.5&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>.5;
const boxSize=r=>[r.width,r.height];
const neighbors=g=>[g.stage,g.room,g.tools];
function markup(mode,attrs,single=false){
  const isKey=mode==="keyboard";
  const blank='<div class="call-room" '+(single?'hidden':'')+'><canvas width="320" height="180"></canvas></div><div class="call-preview"><video '+attrs+' muted></video></div><div id="call-presentation"><div class="studio-stage"><div class="stage-viewport"><canvas width="320" height="180"></canvas></div></div></div>';
  const head=isKey?'<div class="chat-head"><button type="button" id="close" class="icon">×</button><div class="identity"><h2>Fictional label</h2></div><button type="button" id="chat-tools" class="icon">·</button></div>':'<div class="chat-head"><h2 id="person">Example</h2></div>';
  const tools=isKey?'<button type="button" id="mute">M</button><div id="call-screen"><button type="button" id="share-screen">S</button></div><button type="button" id="hangup">×</button>':'<button id="mute" type="button" aria-label="Placeholder"></button><div id="call-screen" class="row" hidden></div><button id="hangup" type="button" aria-label="Placeholder"></button>';
  const tail=isKey?'<section id="chat"><div id="messages">Fictional passage</div></section>':'<section id="chat"><div id="messages">Fictional note</div><div id="send"><textarea id="draft" aria-label="Fictional text"></textarea></div></section>';
  return '<dialog id="detail" data-side="" '+(isKey?'class="keyboard"':'open class="maximized"')+'>'+head+'<div id="chat-body"><div id="group-status" hidden></div>'+(!isKey?'<aside id="chat-side" hidden></aside>':'')+'<div id="chat-main"><div id="call-bar" class="row live '+(mode==="wide"?'call-pane-wide':'')+'"><small id="call-status" '+(!isKey?'role="status" tabindex="-1"':'')+'>'+(isKey?'Fictional status':'Example')+'</small><div id="call-media"><div id="call-visual">'+blank+'</div></div>'+(!isKey?'<div id="call-controls" hidden></div>':'')+'<div id="call-tools" role="group" aria-label="Fictional controls">'+tools+'</div><small id="screen-status"></small></div>'+tail+'</div></div></dialog>';
}
async function state(){return page.evaluate(()=>{const q=s=>document.querySelector(s),rect=e=>e.getBoundingClientRect().toJSON(),e=q(".call-preview"),v=e.firstElementChild,r=rect(e),video=rect(v),s=getComputedStyle(e,"::after"),c=document.createElement("canvas").getContext("2d");c.font=s.font;const advances=["Y","Yo","You"].map(t=>c.measureText(t).width),num=k=>parseFloat(s[k])||0,dir=getComputedStyle(e).direction;
  const origin=s.position==="static"?r.width<video.width+advances[2]+2.5?r.left+(r.width-advances[2])/2:dir==="ltr"?video.right+3:video.left-3-advances[2]:(s.left==="auto"?r.right-num("right")-num("width")-num("paddingRight")-num("paddingLeft"):r.left+num("left"))+num("paddingLeft");
  return {video,preview:r,visual:rect(q("#call-visual")),stage:rect(q("#call-presentation")),room:rect(q(".call-room")),tools:rect(q("#call-tools")),bar:rect(q("#call-bar")),detail:rect(q("#detail")),controls:[...q("#call-tools").querySelectorAll("button")].map(rect),scroll:[q("#call-bar").scrollTop,q("#call-visual").scrollTop,q("#chat-body").scrollTop,scrollX,scrollY],radius:getComputedStyle(v).borderRadius,style:[s.position,s.fontSize,s.lineHeight,s.backgroundColor,s.left,s.right,s.bottom,s.padding,s.transform],origin,advances,dir};
});}
async function observe(theme,width,height,mode,dir,attrs,single=false){
  await page.setViewportSize({width,height});await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+style+'\n'+theme+'\n#detail.keyboard{--visible-top:0px;--visible-height:100dvh}.call-preview[data-hide]::after{visibility:hidden!important}</style>'+markup(mode,attrs,single)+'</html>');
  if(mode==="keyboard")await page.evaluate(()=>document.querySelector("dialog").showModal());
  await page.locator(".call-preview").evaluate(async e=>{e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
  const g=await state(),shots=[];
  for(const hide of [false,true])for(const swap of [false,true]){
    await page.evaluate(({hide,swap})=>{const e=document.querySelector(".call-preview");e.toggleAttribute("data-hide",hide);e.firstElementChild.style.backgroundImage=swap?'linear-gradient(90deg,#0f0 50%,#f00 50%)':'linear-gradient(90deg,#f00 50%,#0f0 50%)';},{hide,swap});
    assert.deepEqual(await state(),g,"picture color and label mask preserve native geometry");shots.push((await page.screenshot({scale:"css",animations:"disabled",caret:"hide"})).toString("base64"));
  }
  const mask=await page.evaluate(async({shots,g})=>{async function decode(src){const im=new Image();im.src="data:image/png;base64,"+src;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const x=c.getContext("2d");x.drawImage(im,0,0);return x.getImageData(0,0,c.width,c.height)}
    const [a,b,c,d]=await Promise.all(shots.map(decode)),diff=(a,b,i)=>Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k]))),contains=(r,x,y)=>r.width>0&&r.height>0&&x>=Math.floor(r.left)&&x<Math.ceil(r.right)&&y>=Math.floor(r.top)&&y<Math.ceil(r.bottom);let picture=0,lost=0,reference=0,visible=0,label=0,pictureOverlap=0,exterior=0,neighbor=0;const glyphs=[0,0,0];
    for(let i=0;i<a.data.length;i+=4){const x=i/4%a.width,y=Math.floor(i/4/a.width),ref=diff(c,d,i),vis=diff(a,b,i);if(contains(g.video,x,y)&&ref>32){picture++;reference+=ref;visible+=vis;if(ref!==vis)lost++;}if(diff(a,c,i)<=32)continue;label++;const j=g.advances.findIndex(v=>x+.5<g.origin+v);if(j>=0)glyphs[j]++;if(contains(g.video,x,y))pictureOverlap++;if(!contains(g.visual,x,y))exterior++;if([g.stage,g.room,g.tools].some(r=>contains(r,x,y)))neighbor++;}
    return {picture,lost,reference,visible,label,glyphs,pictureOverlap,exterior,neighbor};
  },{shots,g});
  const hits=await page.evaluate(async()=>{const result=[];for(const e of document.querySelectorAll("#call-tools button")){if(!e.getClientRects().length)continue;e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));const r=e.getBoundingClientRect();result.push({id:e.id,width:r.width,height:r.height,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});}return result;});
  return {g,mask,hits};
}
function stable(g){return {visual:g.visual,stage:g.stage,room:g.room,tools:g.tools,bar:g.bar,detail:g.detail,controls:g.controls,scroll:g.scroll,radius:g.radius};}
async function check(width,height,mode,dir,kind,attrs,single=false){
  requests.length=0;const a=await observe(old,width,height,mode,dir,attrs,single),b=await observe(css,width,height,mode,dir,attrs,single);console.log("PICTURE",JSON.stringify({width,height,mode,dir,kind,single,old:a.mask,next:b.mask,oldVideo:a.g.video,nextVideo:b.g.video,oldPreview:a.g.preview,nextPreview:b.g.preview}));
  assert.deepEqual(b.hits,a.hits,"native inert control reachability unchanged");assert.ok(b.hits.length&&b.hits.every(x=>x.hit),"every inert control center reachable after scroll");
  assert.deepEqual(stable(b.g),stable(a.g),"peer, stage, visual, controls, bar, scroll and picture radius unchanged");assert.equal(b.g.style[1],"11px");assert.deepEqual(boxSize(b.g.video),boxSize(a.g.video),"picture dimensions unchanged");
  if(mode==="normal"||mode==="wide"){
    if(mode==="wide"&&(kind==="tiny"||kind==="short18")){
      // The wide caption moves only into its existing camera gutter.
      // Its max-content text is independently qualified by the caption
      // fixture. Preserve the exact picture pixels and contrast here.
      assert.deepEqual(b.g.video,a.g.video);assert.deepEqual(b.g.preview,a.g.preview);
      assert.equal(b.mask.picture,a.mask.picture);assert.equal(b.mask.reference,a.mask.reference);
      assert.equal(b.mask.lost,a.mask.lost);assert.equal(b.mask.visible,a.mask.visible);
      assert.equal(b.mask.exterior,0);assert.equal(b.mask.neighbor,0);
    }else{assert.deepEqual(b.g,a.g);assert.deepEqual(b.mask,a.mask,"ordinary layout unchanged");}
  }else{
    assert.ok(b.mask.picture>0&&b.mask.reference>0,"both blank swatches actually visible");assert.equal(b.mask.lost,0,"every strong picture pixel retains its exact two-tone contrast");assert.equal(b.mask.visible,b.mask.reference,"full picture contrast retained");assert.ok(b.mask.glyphs.every(n=>n>0),"each literal caption glyph independently visible");assert.equal(b.mask.pictureOverlap,0);assert.equal(b.mask.exterior,0);assert.equal(b.mask.neighbor,0);
    if(mode==="short"){assert.equal(b.mask.picture,a.mask.picture,"same-origin count of visible picture pixels");assert.deepEqual(b.g.video,a.g.video);assert.deepEqual(b.g.preview,a.g.preview);}
    else {
      // Keyboard repositions the exact-sized video within its wrapper.
      // Compare its contrast to its own same-origin reference, not
      // the edge pixel count at a different fractional raster origin.
      assert.equal(b.g.style[0],"static");assert.ok(inside(b.g.visual,b.g.preview)&&inside(b.g.preview,b.g.video),"grown keyboard wrapper and unchanged-sized picture stay in visual cell");assert.ok(neighbors(b.g).every(r=>!overlap(r,b.g.preview)),"keyboard wrapper cannot overlap peer, stage or controls");
    }
    if(kind==="tiny"&&width<=320&&height<=240)assert.ok(a.mask.lost>0,"R3 tiny picture loses contrast under its caption");
  }
  assert.deepEqual(requests,[]);
}
for(const [w,h,m] of target)for(const dir of ["ltr","rtl"])for(const [kind,attrs] of aspects)test("Picture "+[w,h,m,dir,kind].join(" "),()=>check(w,h,m,dir,kind,attrs));
for(const [w,h,kind,attrs] of keyboard)for(const dir of ["ltr","rtl"])test("Picture "+[w,h,"keyboard",dir,kind].join(" "),()=>check(w,h,"keyboard",dir,kind,attrs));
for(const [w,h,m] of regular)for(const dir of ["ltr","rtl"])for(const [kind,attrs] of aspects.slice(1,m==="wide"?4:3))test("Picture "+[w,h,m,dir,kind].join(" "),()=>check(w,h,m,dir,kind,attrs));
