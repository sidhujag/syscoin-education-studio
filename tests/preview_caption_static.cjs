// Detached blank-rectangle caption paint. Existing layout hooks are inert:
// no app, streams, capture, playback, activation, actual call or network.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),style=read("style.css")+"\n"+read("stage.css"),css=read("call-media.css");
const overlay='/* A narrow portrait may be smaller than its ordinary caption. Let the\n   label use the surrounding presentation gutter without resizing the\n   tile; the picture itself keeps its rounded clipping. */\n#call-visual:has(#call-presentation:not([hidden])) .call-preview{overflow:visible}\n#call-visual:has(#call-presentation:not([hidden])) .call-preview video{border-radius:inherit}\n#call-visual:has(#call-presentation:not([hidden])) .call-preview::after{\n  --caption-pad:clamp(0px,calc((100% - 2em - 5px) / 2),5px);\n  width:max-content;white-space:nowrap;padding-inline:var(--caption-pad);\n  bottom:min(5px,calc(100% - 1.5em - 4px));\n  --caption-left:min(5px,max(calc((100% - 2em) / 2),calc(100% - 2em - 2 * var(--caption-pad))));\n  left:var(--caption-left)\n}\n/* Keep the label on the available inner side when a right-to-left wide\n   camera rail places the preview flush at its physical left edge. */\n#call-bar.call-pane-wide #call-visual:has(#call-presentation:not([hidden])) .call-preview:dir(rtl)::after{left:max(.5px,var(--caption-left))}\n#call-bar.call-pane-wide #call-visual:has(#call-presentation:not([hidden])) .call-preview:dir(ltr)::after{left:clamp(-5px,min(var(--caption-left),calc(100% - 2em)),5px)}\n';
const compact="inset-inline-end:calc(100% + 3px);inset-inline-start:auto;bottom:50%;transform:translateY(50%);padding:0;line-height:1;background:none;white-space:nowrap";
const keyboard='  #detail.keyboard #call-visual:has(#call-presentation:not([hidden])) .call-preview::after{\n    --caption-pad:clamp(0px,calc((100% - 2em - 1px) / 2),3px);\n    left:min(1px,max(calc((100% - 2em) / 2),calc(100% - 2em - 2 * var(--caption-pad))));\n    bottom:min(1px,calc(100% - 1.5em - 2px));padding:1px var(--caption-pad)\n  }\n';
const keyboardFlow="/* A compact keyboard camera column may be too narrow for an absolute\n   side label. Keep the caption in the column, beside or below the picture. */\n@container chat (max-width:540px) and (max-height:280px){\n  #detail.keyboard #chat-main #call-bar.live:has(#hangup:not([hidden])) #call-visual:has(#call-presentation:not([hidden])) .call-preview{\n    display:inline-flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:3px;background:none\n  }\n  #detail.keyboard #chat-main #call-bar.live:has(#hangup:not([hidden])) #call-visual:has(#call-presentation:not([hidden])) .call-preview video{flex:none;margin:0}\n  #detail.keyboard #chat-main #call-bar.live:has(#hangup:not([hidden])) #call-visual:has(#call-presentation:not([hidden])) .call-preview::after{position:static;flex:none;padding:0;line-height:1;background:none;white-space:nowrap}\n}\n";
for(const part of [overlay,compact,keyboard,keyboardFlow])assert.equal(css.split(part).length,2,"exact one focal caption rule");
const old=css.replace(overlay,"").replace(compact,"bottom:0;left:0;padding:0;line-height:1").replace(keyboard,"").replace(keyboardFlow,"").replace("/* In the short presentation grid use the interior gutter for the label.\n   A tiny camera tile remains visible instead of sitting under its caption. */","/* A short presentation tile can be only 12px high. Keep its whole\n   ordinary caption inside the picture instead of clipping the label. */");
assert.notEqual(old,css);
// The old caption on today's tile is the layout control. The clipping
// witness predates the minimum camera height, which can now fit all of “You”.
const cameraFloor="#detail:not(.keyboard) &{min-height:44px}";
assert.equal(old.split(cameraFloor).length,2);
const earlier=old.replace(cameraFloor,"");
const useW=process.env.STUDIO_STATIC_WEBKIT==="1";let browser,page;const requests=[];
before(async()=>{browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH});page=await browser.newPage({offline:true,serviceWorkers:"block",reducedMotion:"reduce"});await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});});
after(()=>browser?.close());
const cases=[[240,118,"short"],[640,480,"wide"],[320,180,"short"],[240,281,"normal"],[390,281,"normal"],[1180,760,"normal"],[240,180,"pair"]];
const aspects=[["portrait","aspect-ratio:1/3"],["landscape","aspect-ratio:16/9"],["tiny","width:15.72px!important;height:7.3px!important;aspect-ratio:auto"],["short18","width:18px!important;height:11.8px!important;aspect-ratio:auto"]];
const geomKeys=["r","video","bar","port","detail","room","stage","tools","controls","tracks","scroll"];
const sameGeometry=x=>Object.fromEntries(geomKeys.map(k=>[k,x[k]]));
const intersect=(a,b)=>Math.min(a.right,b.right)-Math.max(a.left,b.left)>.5&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>.5;
const contains=(a,b)=>b.left>=a.left-.5&&b.right<=a.right+.5&&b.top>=a.top-.5&&b.bottom<=a.bottom+.5;
async function measure(){return page.evaluate(()=>{
  const e=document.querySelector(".call-preview"),bar=e.closest("#call-bar"),port=e.closest("#call-visual"),detail=e.closest("#detail"),s=getComputedStyle(e,"::after"),box=x=>x.getBoundingClientRect().toJSON(),r=box(e),br=box(bar),pr=box(port),dr=box(detail),canvas=document.createElement("canvas").getContext("2d");
  canvas.font=s.font;const advances=[0,...["Y","Yo","You"].map(x=>canvas.measureText(x).width)],num=k=>parseFloat(s[k])||0;
  const width=num("width")+(s.boxSizing==="border-box"?0:num("paddingLeft")+num("paddingRight")+num("borderLeftWidth")+num("borderRightWidth")),height=num("height")+(s.boxSizing==="border-box"?0:num("paddingTop")+num("paddingBottom")+num("borderTopWidth")+num("borderBottomWidth")),left=s.left==="auto"?r.right-num("right")-width:r.left+num("left"),top=r.bottom-num("bottom")-height+(s.transform==="none"?0:new DOMMatrix(s.transform).f),origin=left+num("paddingLeft")+num("borderLeftWidth");
  return {r,video:box(e.firstChild),bar:br,port:pr,detail:dr,room:box(port.querySelector(".call-room")),stage:box(port.querySelector("#call-presentation")),tools:box(document.querySelector("#call-tools")),controls:[...document.querySelectorAll("#call-tools button")].map(box),tracks:[getComputedStyle(port).gridTemplateColumns,getComputedStyle(port).gridTemplateRows],scroll:[bar.scrollTop,bar.scrollHeight,bar.clientHeight,port.scrollTop,scrollX,scrollY],font:s.font,fontSize:s.fontSize,background:s.backgroundColor,style:[s.bottom,s.left,s.padding,s.lineHeight,s.content],advances,origin,caption:{left,right:left+width,top,bottom:top+height,width,height},visible:r.width>0&&r.height>0&&r.top>=br.top-.5&&r.bottom<=br.bottom+.5&&r.top>=pr.top-.5&&r.bottom<=pr.bottom+.5&&r.top>=dr.top-.5&&r.bottom<=dr.bottom+.5&&r.left>=0&&r.right<=innerWidth};
});}
// Decode each screenshot only once for the independent strong glyph masks.
// Exact same-origin unclipped reference, with the established >32/<=2
// strong/missing thresholds. Keep tile overhang separate from visual spill.
async function ink(g,A,B,R,Q){return page.evaluate(async({g,urls})=>{
  async function decode(src){const im=new Image();im.src="data:image/png;base64,"+src;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const x=c.getContext("2d");x.drawImage(im,0,0);return x.getImageData(0,0,c.width,c.height);}
  const [a,b,r,q]=await Promise.all(urls.map(decode)),counts=[0,0,0];let x0=Infinity,x1=-Infinity,y0=Infinity,y1=-Infinity,n=0,out=0,visualOut=0,neighbor=0,missing=0,reference=0;
  const inside=(box,x,y)=>box.width>0&&box.height>0&&x>=Math.ceil(box.left)&&x<Math.floor(box.right)&&y>=Math.ceil(box.top)&&y<Math.floor(box.bottom);
  const delta=(a,b,i)=>Math.max(Math.abs(a.data[i]-b.data[i]),Math.abs(a.data[i+1]-b.data[i+1]),Math.abs(a.data[i+2]-b.data[i+2]));
  for(let y=0;y<a.height;y++)for(let x=0;x<a.width;x++){const i=(y*a.width+x)*4,d=delta(a,b,i),ref=delta(r,q,i);
    if(ref>32){reference++;if(d<=2)missing++;}if(d<=32)continue;n++;x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);
    if(x<Math.floor(g.r.left)||x>=Math.ceil(g.r.right)||y<Math.floor(g.r.top)||y>=Math.ceil(g.r.bottom))out++;
    if(!inside(g.port,x,y))visualOut++;
    if([g.room,g.stage,g.tools].some(box=>inside(box,x,y)))neighbor++;
    const j=g.advances.slice(1).findIndex(edge=>x+.5<g.origin+edge);if(j>=0)counts[j]++;
  }
  return {n,out,visualOut,neighbor,missing,reference,counts,width:n?x1-x0+1:0,height:n?y1-y0+1:0};
},{g,urls:[A,B,R,Q].map(b=>b.toString("base64"))});}
const shot=()=>page.screenshot({scale:"css",animations:"disabled",caret:"hide"});
const mask=on=>page.locator("#mask").evaluate((e,on)=>e.textContent=on?".call-preview::after{color:transparent!important}":"",on);
async function observe(theme,markup,dir,width,height,reference){
  await page.setViewportSize({width,height});
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+style+'\n'+theme+'\nvideo{background:#111}</style>'+markup+'<style id="mask"></style></html>');
  await page.locator(".call-preview").evaluate(async e=>{e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
  const g=await measure(),A=await shot();await mask(true);assert.deepEqual(await measure(),g,"text mask preserves exact layout and scroll");const B=await shot();await mask(false);
  let R=A,Q=B;if(reference){const port=page.locator("#call-visual");await port.evaluate(e=>e.style.overflow="visible");assert.deepEqual(await measure(),g,"unclipped reference preserves exact layout and scroll");R=await shot();await mask(true);assert.deepEqual(await measure(),g);Q=await shot();await mask(false);await port.evaluate(e=>e.style.removeProperty("overflow"));}
  assert.deepEqual(await measure(),g,"exact geometry restoration");const result=await ink(g,A,B,R,Q);
  return {g,ink:result,A};
}
for(const [width,height,mode] of cases)for(const dir of ["ltr","rtl"])for(const [kind,aspect] of aspects)test("Inert preview caption "+[width,height,mode,dir,kind].join(" "),async()=>{
  requests.length=0;
  const blank='<div class="call-room"><canvas width="320" height="180"></canvas></div><div class="call-preview"><video muted style="'+aspect+'"></video></div><div id="call-presentation" '+(mode==="pair"?"hidden":"")+'><div class="studio-stage"><div class="stage-viewport"><canvas width="320" height="180"></canvas></div></div></div>';
  const markup='<dialog id="detail" data-side="" open class="maximized"><div class="chat-head"><h2 id="person">Example</h2></div><div id="chat-body"><div id="group-status" hidden></div><aside id="chat-side" hidden></aside><div id="chat-main"><div id="call-bar" class="row live '+(mode==="wide"?"call-pane-wide":"")+'"><small id="call-status" role="status" tabindex="-1">Example</small><div id="call-media"><div id="call-visual">'+blank+'</div></div><div id="call-controls" hidden></div><div id="call-tools" role="group" aria-label="Fictional controls"><button id="mute" type="button" aria-label="Placeholder"></button><div id="call-screen" class="row" hidden></div><button id="hangup" type="button" aria-label="Placeholder"></button></div><small id="screen-status"></small></div><section id="chat"><div id="messages">Fictional note</div><div id="send"><textarea id="draft" aria-label="Fictional text"></textarea></div></section></div></div></dialog>';
  const base=await observe(old,markup,dir,width,height,false),next=await observe(css,markup,dir,width,height,mode!=="pair");
  console.log("CAPTION_APERTURE",JSON.stringify({width,height,mode,dir,kind,old:base.ink,next:next.ink,tile:next.g.r,caption:next.g.caption}));
  assert.deepEqual(sameGeometry(next.g),sameGeometry(base.g),"caption must not resize video, tile, peer, stage, controls or grid");
  assert.equal(next.g.fontSize,base.g.fontSize);assert.equal(next.g.fontSize,"11px","ordinary caption size retained");
  if(mode==="pair"){
    assert.deepEqual(next.g.style,base.g.style);assert.deepEqual(next.ink,base.ink,"non-presentation control unchanged");
    restoredRaster(await rasterChange(page,base.A,next.A));
  }else{
    assert.ok(base.g.visible&&next.g.visible,"whole blank preview reachable within native layout");
    if(mode==="short"){
      assert.ok(contains(next.g.port,next.g.stage)&&next.g.stage.height>=50,
        "the entire picture row and its 44px target fit inside the media grid");
      // The side caption has no background. A transparent line box can
      // extend beyond the tiny aperture, but every painted glyph must be
      // inside the visual with no loss versus the same-origin reference.
      assert.equal(next.g.background,"rgba(0, 0, 0, 0)");
    }else{
      assert.ok([next.g.port,next.g.bar,next.g.detail].every(box=>contains(box,next.g.caption)),"complete caption rect inside visual/bar/detail bounds");
      assert.ok([next.g.room,next.g.stage,next.g.tools].every(box=>!intersect(box,next.g.caption)),"caption background envelope cannot cover neighboring content or controls");
    }
    assert.ok(next.ink.counts.every(n=>n>0)&&next.ink.reference>0,"independent visible ink for each literal glyph");
    assert.equal(next.ink.missing,0,"no strong glyph pixel lost versus same-origin unclipped reference");
    assert.equal(next.ink.visualOut,0,"no caption ink beyond visual");assert.equal(next.ink.neighbor,0,"no caption ink over neighboring peer/stage/tools");
    if(kind==="tiny"||kind==="short18"||width===240&&height===118||kind==="portrait"&&width<=390){
      const witness=mode==="short"?await observe(earlier,markup,dir,width,height,false):base;
      assert.ok(witness.ink.counts.some(n=>n===0),"known baseline narrow/short caption lacks a glyph region");
    }
    // For a roomy tile, keep the original placement; opening the rounded
    // tile clip can recover an edge pixel but must not lose existing ink.
    const roomy=mode==="short"?base.g.r.width>=22&&base.g.r.height>=11:base.g.r.width>=37&&base.g.r.height>=25.5;
    if(roomy&&mode!=="short"){assert.deepEqual(next.g.style,base.g.style,"roomy caption placement unchanged");assert.ok(next.ink.n>=base.ink.n,"ordinary caption has no ink loss");}
  }
  assert.deepEqual(requests,[]);
});
