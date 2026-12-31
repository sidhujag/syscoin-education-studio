// Detached ordinary quote line and quote button. Fictional text only;
// no portal script, identity, data, navigation or action.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style.css","participants.css"].map(f=>fs.readFileSync(path.join(portal,f),"utf8")).join("\n");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height,scale] of [[320,640,1],[320,180,2],[1180,640,1]])
for(const dir of ["ltr","rtl"])for(const tag of ["span","button"])test("Quote reading stripe "+[width,height,scale,dir,tag].join(" "),async t=>{
  const page=await browser.newPage({viewport:{width,height},deviceScaleFactor:1,offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:true});
  t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const text=dir==="rtl"?"مثال قصير!":"Example!";
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="participant-home"><div class="ph-space"><div class="ph-main"><section class="ph-panel"><div class="ph-content"><div class="ph-feed"><article class="ph-post"><div class="ph-message"><'+tag+' class="ph-quote"'+(tag==="button"?' type="button"':'')+'>'+text+'</'+tag+'><p>Fictional text.</p></div></article></div></div></section></div></div></section></main></html>');
  const quote=page.locator(".ph-quote");
  await page.evaluate(scale=>{
    const root=document.querySelector("#participant-home"),nodes=[root,...root.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  await quote.scrollIntoViewIfNeeded();
  const layout=await quote.evaluate(e=>{
    const b=e.getBoundingClientRect(),s=getComputedStyle(e),t=e.firstChild,r=new Range();
    let total=0,reachable=0;
    for(const word of t.data.matchAll(/\S+/gu))for(let i=word.index;i<word.index+word[0].length;i++){
      r.setStart(t,i);r.setEnd(t,i+1);
      const q=[...r.getClientRects()].find(q=>q.width>.01&&q.height>.01);
      total++;
      if(q&&q.left>=b.left-.75&&q.right<=b.right+.75&&q.left>=-.75&&q.right<=innerWidth+.75&&q.top>=-.5&&q.bottom<=innerHeight+.5&&e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)))reachable++;
    }
    r.selectNodeContents(t);const g=r.getBoundingClientRect();
    if(e.tagName==="BUTTON")e.focus({preventScroll:true});
    const hit=e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),focus=e.tagName!=="BUTTON"||document.activeElement===e;
    if(e.tagName==="BUTTON")e.blur();
    return {total,reachable,box:b.toJSON(),gap:[g.left-b.left,b.right-g.right],border:[s.borderLeftWidth,s.borderRightWidth],padding:[s.paddingLeft,s.paddingRight],align:s.textAlign,hit,focus,root:document.documentElement.scrollWidth};
  });
  const pixels=await page.evaluate(async({bytes,layout})=>{
    const im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await im.decode();
    const canvas=document.createElement("canvas");canvas.width=im.naturalWidth;canvas.height=im.naturalHeight;
    const ctx=canvas.getContext("2d");ctx.drawImage(im,0,0);
    const b=layout.box,y=Math.max(0,Math.ceil(b.top)+4),h=Math.min(10,Math.floor(Math.min(b.bottom,innerHeight))-y-3);
    const count=x=>{let n=0,rgba=ctx.getImageData(x,y,1,h).data;for(let i=0;i<rgba.length;i+=4)if(rgba[i]===83&&rgba[i+1]===124&&rgba[i+2]===102)n++;return n};
    return {left:count(Math.floor(b.left)+1),right:count(Math.ceil(b.right)-2),h};
  },{bytes:[...await page.screenshot({animations:"disabled",scale:"css"})],layout});
  const expected=dir==="rtl"?1:0,other=1-expected;
  assert.ok(layout.total>0&&layout.reachable===layout.total&&layout.hit&&layout.focus&&layout.root<=width,JSON.stringify(layout));
  assert.ok(Math.abs(layout.gap[expected]-11)<1,JSON.stringify({layout,pixels}));
  assert.equal(layout.border[expected],"2px");assert.equal(layout.border[other],"0px");
  assert.deepEqual(layout.padding,["9px","9px"]);
  assert.ok(pixels.h>=8&&pixels[dir==="rtl"?"right":"left"]===pixels.h&&pixels[dir==="rtl"?"left":"right"]===0,JSON.stringify({layout,pixels}));
  assert.deepEqual(requests,[]);
});
