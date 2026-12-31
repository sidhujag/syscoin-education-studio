// Detached text-only ink witnesses for exact authored glyph regions.
const assert=require("node:assert/strict");
const {rasterChange,restoredRaster}=require("./static_raster.cjs");
async function assertTextInkRegions(page,label,{geometry,original,shot,regions,labelText,positive="Each authored word fragment must paint",negative="A transparent word fragment must not pass the ink witness"}){
  const suppress=()=>label.evaluate(e=>{const prior=e.style.cssText;e.style.setProperty("-webkit-text-fill-color","transparent","important");return prior;});
  const restore=prior=>label.evaluate((e,prior)=>e.style.cssText=prior,prior);
  const ink=async()=>{
    const before=await shot(),prior=await suppress();
    try{
      assert.deepEqual(await geometry(),original);
      const blank=await shot(),changes=[];
      for(const region of regions)changes.push(await rasterChange(page,before,blank,region));
      return changes;
    }finally{await restore(prior);restoredRaster(await rasterChange(page,before,await shot()));}
  };
  const visible=await ink();
  assert.ok(visible.every(c=>c.sameSize&&!c.alphaChanged&&c.insideChanged>20&&c.insideMaxRGB>32),positive+": "+JSON.stringify({labelText,visible}));
  // A transparent name retains its native ranges and hit geometry but no glyph ink.
  const before=await shot(),prior=await suppress();
  try{const absent=await ink();assert.ok(absent.every(c=>c.sameSize&&!c.alphaChanged&&c.changed===0&&c.maxRGB===0),negative+": "+JSON.stringify(absent));}
  finally{await restore(prior);restoredRaster(await rasterChange(page,before,await shot()));}
}
async function assertWrappedSuffixInk(page,label,suffix){
  const geometry=()=>label.evaluate((e,suffix)=>{
    const n=e.firstChild,start=n.length-suffix.length;
    const bounds=(a,b)=>{const q=new Range();q.setStart(n,a);q.setEnd(n,b);return [...q.getClientRects()].filter(r=>r.width&&r.height).map(r=>r.toJSON());};
    const letters=[];let offset=start;for(const c of suffix){letters.push(bounds(offset,offset+c.length));offset+=c.length;}
    return {suffix:n.data.slice(start),box:e.getBoundingClientRect().toJSON(),letters,prefix:bounds(0,start)};
  },suffix);
  const original=await geometry();assert.equal(original.suffix,suffix);assert.ok(original.letters.every(r=>r.length===1),JSON.stringify(original));
  const glyphs=original.letters.map(r=>r[0]),x=Math.floor(Math.min(...glyphs.map(r=>r.left))),y=Math.floor(Math.min(...glyphs.map(r=>r.top))),right=Math.ceil(Math.max(...glyphs.map(r=>r.right))),bottom=Math.ceil(Math.max(...glyphs.map(r=>r.bottom)));
  const clip={x,y,width:right-x,height:bottom-y};
  // No ink from the oversized preceding grapheme can satisfy the suffix check.
  assert.ok(original.prefix.every(r=>r.right<=x||r.left>=right||r.bottom<=y||r.top>=bottom),JSON.stringify(original));
  const regions=glyphs.map(r=>({left:Math.ceil(r.left)-x,right:Math.floor(r.right)-x,top:Math.ceil(r.top)-y,bottom:Math.floor(r.bottom)-y}));
  assert.ok(regions.every(r=>r.right>r.left&&r.bottom>r.top),JSON.stringify(regions));
  const shot=()=>page.screenshot({clip,scale:"css",animations:"disabled"});
  await assertTextInkRegions(page,label,{geometry,original,shot,regions,labelText:suffix,
    positive:"Each authored suffix glyph must paint",negative:"A transparent suffix must not pass the ink witness"});
}
module.exports={assertTextInkRegions,assertWrappedSuffixInk};
