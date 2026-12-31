// Native read-only dialog header layouts; literal public markup, synthetic
// body text, no portal script, data, network or form submission.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const cases=[
  ["message-history","Edit history","Close edit history"],
  ["preview-details","Preview access","Close preview details"]
];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
function markup(id){
  const open=html.match(new RegExp('<dialog id="'+id+'"[^>]*>'))[0];
  const row=html.slice(html.indexOf(open)+open.length).match(/<(div|form)[^>]*class="row"[^>]*>[\s\S]*?<\/\1>/)[0];
  return open+row+'<p'+(id==="preview-details"?' id="preview-description"':'')+'>Fictional reading.</p></dialog>';
}
for(const [id,title,label] of cases)
for(const [width,height,scale] of [[280,240,2],[280,240,3],[320,240,2],[320,240,3],[390,240,3],[280,180,3],[390,600,1],[1180,760,1]])
for(const direction of ["ltr","rtl"])
for(const forcedColors of ["none","active"])
test(id+" · "+width+"x"+height+" text="+scale+" "+direction+" "+forcedColors,async t=>{
  const page=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.emulateMedia({forcedColors,colorScheme:"dark"});
  await page.setContent('<!doctype html><html lang="en" dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup(id)+'</html>');
  await page.evaluate(scale=>{
    const d=document.querySelector("dialog"),row=d.querySelector(".row");
    d.showModal();
    const nodes=[...row.children],sizes=nodes.map(node=>parseFloat(getComputedStyle(node).fontSize));
    nodes.forEach((node,i)=>node.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    document.activeElement?.blur();
  },scale);
  assert.equal(await page.getByRole("button",{name:label,exact:true}).count(),1);
  const heading=page.getByRole("heading",{name:title,exact:true});assert.equal(await heading.count(),1);
  const button=page.locator("dialog>.row button");
  await button.scrollIntoViewIfNeeded();
  const geometry=await page.evaluate(()=>{
    const row=document.querySelector("dialog>.row"),heading=row.firstElementChild,button=row.lastElementChild;
    const rect=e=>{const {x,y,right,bottom,width,height}=e.getBoundingClientRect();return {x,y,right,bottom,width,height};};
    const r=rect(row),b=rect(button),h=rect(heading),words=[];
    for(const e of [heading,button]){
      const text=e.firstChild,s=getComputedStyle(e),range=document.createRange();
      for(const match of text.textContent.matchAll(/\S+/g)){
        range.setStart(text,match.index);range.setEnd(text,match.index+match[0].length);
        const glyphs=[...range.getClientRects()].filter(x=>x.width>0&&x.height>0);
        const probe=e.cloneNode(false);probe.removeAttribute("id");probe.textContent=match[0];
        Object.assign(probe.style,{position:"fixed",visibility:"hidden",whiteSpace:"nowrap",width:"max-content",height:"auto",padding:0,border:0,minWidth:0,minHeight:0,margin:0});
        row.append(probe);const intrinsic=probe.getBoundingClientRect().width;probe.remove();
        words.push({word:match[0],lines:new Set(glyphs.map(x=>x.y)).size,positive:glyphs.length>0,intrinsic,available:r.width-(e===button?parseFloat(s.paddingLeft)+parseFloat(s.paddingRight)+parseFloat(s.borderLeftWidth)+parseFloat(s.borderRightWidth):0)});
      }
    }
    return {r,b,h,words,hit:button.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),docWidth:document.documentElement.scrollWidth};
  });
  const {r,b,h,words}=geometry,inside=(a,z)=>a.x>=z.x-.6&&a.right<=z.right+.6&&a.y>=z.y-.6&&a.bottom<=z.bottom+.6;
  assert.ok(inside(b,r)&&inside(h,r)&&inside(b,{x:0,y:0,right:width,bottom:height})&&geometry.hit&&geometry.docWidth<=width,JSON.stringify(geometry));
  assert.ok(h.right<=b.x+.6||b.right<=h.x+.6||h.bottom<=b.y+.6,JSON.stringify(geometry));
  for(const w of words)assert.ok(w.positive&&(w.intrinsic>w.available+.6||w.lines===1),JSON.stringify(geometry));
  if(scale===1)assert.ok(Math.abs((h.y+h.height/2)-(b.y+b.height/2))<1,JSON.stringify(geometry));
  {
    assert.ok(b.width>=44&&b.height>=44,JSON.stringify(geometry));
    const shot=()=>page.screenshot({scale:"css",animations:"disabled"});
    // Synchronize real paint after scroll, then capture the same rendered inline
    // shape in both visibility states. No outside-pixel allowance is introduced.
    const frame=()=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const closeGeometry=()=>button.evaluate(e=>{const r=new Range(),node=e.firstElementChild?.firstChild||e.firstChild;r.selectNodeContents(node);const d=e.closest("dialog");return {text:e.textContent,box:e.getBoundingClientRect().toJSON(),parts:[...r.getClientRects()].map(x=>x.toJSON()),scroll:[d.scrollLeft,d.scrollTop]}});
    await frame();
    const initial=await closeGeometry(),first=await shot();
    await frame();const same=await shot();
    assert.deepEqual(await rasterChange(page,first,same),{sameSize:true,changed:0,maxRGB:0,alphaChanged:0});
    await button.evaluate(e=>{const span=document.createElement("span");span.append(e.firstChild);e.append(span);});
    assert.deepEqual(await closeGeometry(),initial);
    await frame();const raw=await shot();
    const wrapped=await rasterChange(page,first,raw);
    assert.ok(wrapped.sameSize&&!wrapped.alphaChanged&&wrapped.maxRGB<=2,JSON.stringify(wrapped));
    await button.evaluate(e=>e.firstElementChild.style.visibility="hidden");
    await frame();assert.deepEqual(await closeGeometry(),initial);
    const blank=await shot();
    const pixels=await page.evaluate(async({raw,blank,b})=>{
      async function decode(bytes){const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));const c=new OffscreenCanvas(im.width,im.height),ctx=c.getContext("2d");ctx.drawImage(im,0,0);im.close();return ctx.getImageData(0,0,c.width,c.height);}
      const a=await decode(raw),z=await decode(blank);let ink=0,outside=0;
      for(let i=0;i<a.data.length;i+=4){if(Math.max(...[0,1,2].map(j=>Math.abs(a.data[i+j]-z.data[i+j])))<=2)continue;
        ink++;const x=(i/4)%a.width,y=Math.floor(i/4/a.width);
        if(x+1<b.x||x>b.right||y+1<b.y||y>b.bottom)outside++;
      }return {ink,outside};
    },{raw:[...raw],blank:[...blank],b});
    assert.ok(pixels.ink>20&&pixels.outside===0,JSON.stringify({pixels,b}));
  }
  await heading.scrollIntoViewIfNeeded();
  // Forced colors can override transparent text fill. Hide only the inline
  // text in that mode, using a stable locator while its accessible name is hidden.
  const glyphHeading=page.locator("dialog>.row>h2");
  const shot=()=>glyphHeading.screenshot({scale:"css",animations:"disabled"});
  const painted=c=>c.sameSize&&!c.alphaChanged&&c.changed>20&&c.maxRGB>32;
  const ink=async()=>{
    const before=await shot();
    if(forcedColors==="active"){
      const geometry=()=>glyphHeading.evaluate(e=>{
        const text=e.firstElementChild?.firstChild||e.firstChild,r=new Range();r.selectNodeContents(text);
        return {text:e.textContent,box:e.getBoundingClientRect().toJSON(),ranges:[...r.getClientRects()].map(q=>q.toJSON())};
      });
      const original=await geometry();
      await glyphHeading.evaluate(e=>{const span=document.createElement("span");span.append(...e.childNodes);e.append(span);});
      try{
        assert.deepEqual(await geometry(),original);
        assert.deepEqual(await rasterChange(page,before,await shot()),{sameSize:true,changed:0,maxRGB:0,alphaChanged:0});
        await glyphHeading.evaluate(e=>e.firstElementChild.style.visibility="hidden");
        assert.deepEqual(await geometry(),original);
        return await rasterChange(page,before,await shot());
      }finally{await glyphHeading.evaluate(e=>{const span=e.firstElementChild;span.replaceWith(...span.childNodes);});}
    }
    const original=await glyphHeading.evaluate(e=>{const prior=e.style.cssText;e.style.setProperty("-webkit-text-fill-color","transparent","important");return prior;});
    try{return await rasterChange(page,before,await shot());}
    finally{await glyphHeading.evaluate((e,prior)=>e.style.cssText=prior,original);}
  };
  const before=await shot(),change=await ink();
  assert.ok(painted(change),JSON.stringify({title,change}));
  restoredRaster(await rasterChange(page,before,await shot()));
  if(id==="message-history"&&width===320&&height===240&&scale===2&&direction==="ltr"){
    if(forcedColors==="none"){
      await heading.evaluate(e=>e.style.setProperty("opacity","0","important"));
      const absent=await ink();assert.ok(!painted(absent),"An invisible heading must fail the ink oracle");restoredRaster(absent);
      await heading.evaluate(e=>e.style.removeProperty("opacity"));restoredRaster(await rasterChange(page,before,await shot()));
    }
    // An opaque heading background is not evidence that any glyph is painted.
    const prior=await heading.evaluate(e=>{
      const saved=e.style.cssText;
      e.style.setProperty("background-color","#d34f96","important");
      e.style.setProperty("color","transparent","important");
      e.style.setProperty("-webkit-text-fill-color","transparent","important");
      e.style.setProperty("forced-color-adjust","none","important");
      return saved;
    });
    try{
      const absent=await ink();assert.ok(!painted(absent),"An opaque background is not glyph ink");restoredRaster(absent);
    }finally{await heading.evaluate((e,prior)=>e.style.cssText=prior,prior);}
    restoredRaster(await rasterChange(page,before,await shot()));
  }
  assert.deepEqual(requests,[]);
});
