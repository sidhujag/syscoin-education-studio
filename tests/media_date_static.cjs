// Offline fictional label geometry only. No app, media, links, navigation,
// file access, actions or handlers. Use native CSS and inert controls.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const labels=["Sep 1","Sep 2"],accessible=s=>"Fictional date "+s;
const tile=(s,id)=>'<article class="shelf-entry"><div class="shelf-meta"><button type="button" class="shelf-jump" id="'+id+'" aria-label="'+accessible(s)+'" title="'+accessible(s)+'">'+s+'</button><button type="button" class="shelf-save" disabled tabindex="-1" aria-hidden="true">·</button></div></article>';
// A line-center hit and a day-only mutation can miss a clipped month glyph.
// Compare each glyph's native ink with the same button, temporarily
// unclipped but geometrically identical. Blank captures remove background.
async function assertWholeDatePaint(page,loc,image,initial){
  const geometry=()=>loc.evaluate(e=>{
    const b=e.getBoundingClientRect(),n=e.firstChild,glyphs=[];
    for(let i=0;i<n.length;i++){
      if(/\s/.test(n.textContent[i]))continue;
      const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const r=q.getBoundingClientRect();
      glyphs.push({char:n.textContent[i],x:r.left-b.left,y:r.top-b.top,w:r.width,h:r.height,
        hit:e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))});
    }
    const root=e.closest(".thread-shelf"),chain=[];
    if(!root)throw Error("Missing inert shelf fixture");
    for(let n=e;;n=n.parentElement){
      const r=n.getBoundingClientRect();
      chain.push({tag:n.tagName,rect:r.toJSON(),scroll:[n.scrollLeft,n.scrollTop]});
      if(n===root)break;
    }
    return {width:b.width,height:b.height,chain,pageScroll:[scrollX,scrollY],glyphs};
  });
  const styles=()=>loc.evaluate(e=>{
    const root=e.closest(".thread-shelf"),values=[];
    if(!root)throw Error("Missing inert shelf fixture");
    for(let n=e;;n=n.parentElement){values.push(n.getAttribute("style"));if(n===root)break;}
    return values;
  });
  const actual=initial||await image(loc),original=await geometry(),savedStyles=await styles();
  const restore=()=>loc.evaluate((e,values)=>{
    let n=e;
    for(const style of values){if(style===null)n.removeAttribute("style");else n.setAttribute("style",style);n=n.parentElement;}
  },savedStyles);
  const hideInk=()=>loc.evaluate(e=>e.style.setProperty("color","transparent","important"));
  const shape=g=>({...g,glyphs:g.glyphs.map(({hit,...r})=>r)});
  let blank,reference,referenceBlank;
  try{
    await hideInk();blank=await image(loc);await restore();
    await loc.evaluate(e=>{
      // A row or tile may clip the month without affecting the button's
      // own clip. Remove paint clipping only inside this inert shelf.
      const root=e.closest(".thread-shelf");
      if(!root)throw Error("Missing inert shelf fixture");
      for(let n=e;;n=n.parentElement){
        // Attribute edits, not CSSOM mutation, retain an absent style
        // attribute exactly when the original chain is restored.
        n.setAttribute("style",(n.getAttribute("style")||"")+";overflow:visible!important;clip-path:none!important;mask-image:none!important");
        if(n===root)break;
      }
    });
    assert.deepEqual(shape(await geometry()),shape(original),"Unclipped native reference preserves every glyph rectangle");
    reference=await image(loc);await hideInk();referenceBlank=await image(loc);
  }finally{await restore();}
  assert.deepEqual(await styles(),savedStyles,"Native reference restores every fixture inline style");
  assert.deepEqual(await geometry(),original,"Native reference restores exact original geometry");
  const coverage=await page.evaluate(async ([images,glyphs])=>{
    const decode=async bytes=>{
      const bitmap=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
      const canvas=new OffscreenCanvas(bitmap.width,bitmap.height),ctx=canvas.getContext("2d");
      ctx.drawImage(bitmap,0,0);bitmap.close();
      return {width:canvas.width,height:canvas.height,data:ctx.getImageData(0,0,canvas.width,canvas.height).data};
    };
    const [actual,blank,reference,referenceBlank]=await Promise.all(images.map(decode));
    if([blank,reference,referenceBlank].some(x=>x.width!==actual.width||x.height!==actual.height))return {sameSize:false};
    const delta=(a,b,i)=>Math.max(...[0,1,2].map(j=>Math.abs(a.data[i+j]-b.data[i+j])));
    return {sameSize:true,glyphs:glyphs.map(g=>{
      let expected=0,missing=0;
      for(let y=Math.max(0,Math.floor(g.y)-1);y<Math.min(actual.height,Math.ceil(g.y+g.h)+1);y++)
        for(let x=Math.max(0,Math.floor(g.x)-1);x<Math.min(actual.width,Math.ceil(g.x+g.w)+1);x++){
          const i=4*(y*actual.width+x);
          // Strong reference ink absent from the actual raster is clipping,
          // not a one-channel antialias/gradient rounding difference.
          if(delta(reference,referenceBlank,i)>16){expected++;if(delta(actual,blank,i)<=2)missing++;}
        }
      return {char:g.char,expected,missing};
    })};
  },[[actual,blank,reference,referenceBlank].map(a=>[...a]),original.glyphs]);
  assert.ok(coverage.sameSize&&coverage.glyphs.every(g=>g.expected>0&&g.missing===0),"Full per-glyph native ink: "+JSON.stringify(coverage));
  assert.ok(original.glyphs.every(g=>g.hit),"Every nonspace date glyph center is hittable");
}

for(const {width,coarse,scale} of [
  ...[[88,false],[96,true]].flatMap(([width,coarse])=>[1,2].map(scale=>({width,coarse,scale}))),
  {width:130,coarse:false,scale:2},{width:146,coarse:true,scale:2}
])test("Passive media date labels at "+width+"px coarse="+coarse+" text="+scale,async t=>{
  const page=await browser.newPage({viewport:{width:320,height:240},hasTouch:coarse,offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const requests=[];await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><section class="thread-shelf" style="width:'+width+'px;margin:20px"><div class="shelf-list" data-category="media">'+tile(labels[0],"date1")+tile(labels[1],"date2")+'</div></section></body></html>');
  await page.evaluate(scale=>{
    window.fixtureClicks=0;document.addEventListener("click",()=>fixtureClicks++);
    const nodes=[...document.querySelectorAll(".shelf-meta button")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  assert.equal(await page.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
  const one=page.locator("#date1"),two=page.locator("#date2");
  const measure=loc=>loc.evaluate(e=>{
    const r=e.getBoundingClientRect(),sib=e.nextElementSibling.getBoundingClientRect(),range=new Range();
    range.selectNodeContents(e);
    const parts=[...range.getClientRects()].filter(x=>x.width&&x.height);
    return {text:e.textContent,label:e.getAttribute("aria-label"),title:e.title,box:r.toJSON(),sibling:sib.toJSON(),tile:e.closest(".shelf-entry").getBoundingClientRect().toJSON(),lines:parts.length,
      glyphRegion:{left:Math.floor(Math.min(...parts.map(q=>q.left-r.left)))-1,right:Math.ceil(Math.max(...parts.map(q=>q.right-r.left)))+1,
        top:Math.floor(Math.min(...parts.map(q=>q.top-r.top)))-1,bottom:Math.ceil(Math.max(...parts.map(q=>q.bottom-r.top)))+1},
      glyphsVisible:parts.length>0&&parts.every(q=>q.left>=r.left-.5&&q.right<=r.right+.5&&q.top>=r.top-.5&&q.bottom<=r.bottom+.5&&e.contains(document.elementFromPoint(q.left+q.width/2,q.top+q.height/2))),
      hit:e===document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)};
  });
  const original=await measure(one),other=await measure(two);
  for(const [m,label] of [[original,labels[0]],[other,labels[1]]]){
    assert.equal(m.label,accessible(label));assert.equal(m.title,accessible(label));assert.equal(m.text,label);assert.ok(m.hit);
    assert.equal(m.tile.width,width);assert.ok(m.box.right<=m.sibling.left);
    if(scale===1)assert.equal(m.lines,1,"ordinary compact date remains one line");
    if(coarse)assert.ok(m.box.width>=44&&m.box.height>=44&&m.sibling.width>=44&&m.sibling.height>=44);
  }
  assert.ok((await one.ariaSnapshot()).includes(accessible(labels[0])));assert.ok((await two.ariaSnapshot()).includes(accessible(labels[1])));
  const image=loc=>loc.screenshot({animations:"disabled",caret:"hide",scale:"css"});
  const a=await image(one);
  await assertWholeDatePaint(page,one,image,a);
  await assertWholeDatePaint(page,two,image);
  // Same native button and location, differing fictional day. A screenshot
  // must not be identical; exact restore is the stability control.
  await one.evaluate((e,{label,name})=>{e.textContent=label;e.setAttribute("aria-label",name);e.title=name;},{label:labels[1],name:accessible(labels[1])});
  const b=await image(one),mutated=await measure(one);
  assert.deepEqual(mutated.box,original.box);assert.equal(mutated.label,accessible(labels[1]));
  assert.ok((await one.ariaSnapshot()).includes(accessible(labels[1])));
  // Native gradient dithering may change RGB by one, even on a restored
  // label. Require a real changed glyph instead of different PNG bytes.
  const region={};for(const edge of ["left","top","right","bottom"])
    region[edge]=(edge==="left"||edge==="top"?Math.min:Math.max)(original.glyphRegion[edge],mutated.glyphRegion[edge]);
  const changed=await rasterChange(page,a,b,region);
  assert.ok(changed.sameSize&&!changed.alphaChanged&&changed.insideMaxRGB>1&&changed.outsideMaxRGB<=1,JSON.stringify(changed));
  assert.ok(original.glyphsVisible&&other.glyphsVisible&&mutated.glyphsVisible,"Full date glyphs remain visible");
  await one.evaluate((e,{label,name})=>{e.textContent=label;e.setAttribute("aria-label",name);e.title=name;},{label:labels[0],name:accessible(labels[0])});
  assert.deepEqual(await measure(one),original);
  const restored=await rasterChange(page,a,await image(one));
  assert.ok(restored.sameSize&&!restored.alphaChanged&&restored.maxRGB<=1,JSON.stringify(restored));
  // Inert fixture verifies natural focus without activating either label.
  await page.keyboard.press("Tab");assert.ok(await one.evaluate(e=>document.activeElement===e));
  await page.keyboard.press("Tab");assert.ok(await two.evaluate(e=>document.activeElement===e));
  assert.equal(await page.evaluate(()=>fixtureClicks),0);assert.deepEqual(requests,[]);
});
