// Synthetic PNG oracle; no portal markup, data, external requests, or actions.
const assert=require("node:assert/strict"),{before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
test("regional ink count excludes neighboring glyphs",async t=>{
  const page=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const region={left:2,right:10,top:1,bottom:7};
  const images=await page.evaluate(region=>{
    const pixels=Array.from({length:16*12},(_,i)=>[i%16,Math.floor(i/16)]);
    const inside=pixels.filter(([x,y])=>x>=region.left&&x<region.right&&y>=region.top&&y<region.bottom);
    const boundary=[[region.right,region.top],[region.left,region.bottom]];
    const outside=[...boundary,...pixels.filter(p=>![...inside,...boundary].some(q=>p[0]===q[0]&&p[1]===q[1]))];
    const shot=(n,m,outer=64,width=16)=>{
      const c=document.createElement("canvas");c.width=width;c.height=12;
      const ctx=c.getContext("2d");ctx.fillStyle="#fff";ctx.fillRect(0,0,width,12);
      ctx.fillStyle="rgb(191,255,255)";for(const [x,y] of inside.slice(0,n))ctx.fillRect(x,y,1,1);
      ctx.fillStyle=`rgb(${255-outer},255,255)`;for(const [x,y] of outside.slice(0,m))ctx.fillRect(x,y,1,1);
      return Array.from(atob(c.toDataURL("image/png").split(",")[1]),s=>s.charCodeAt(0));
    };
    // One changed pixel at the included left/top boundary, plus neighboring
    // paint outside (including the excluded right and bottom boundaries).
    return {base:shot(0,0),mutant:shot(1,31),lowDelta:shot(1,31,1),small:shot(4,0),large:shot(31,0),mismatch:shot(0,0,64,15)};
  },region);
  const cmp=async(key,r=region)=>rasterChange(page,Buffer.from(images.base),Buffer.from(images[key]),r);
  for(const [key,outside] of [["mutant",64],["lowDelta",1]]){
    const delta=await cmp(key);
    assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.changed===32&&delta.insideMaxRGB===64&&delta.outsideMaxRGB===outside,JSON.stringify(delta));
    // The former global count predicate gives a false pass for either local threshold.
    for(const threshold of [3,30]){assert.ok(delta.changed>threshold&&delta.insideMaxRGB>32);assert.ok(!(delta.insideChanged>threshold&&delta.insideMaxRGB>32));}
    assert.equal(delta.insideChanged,1);
  }
  for(const [key,count] of [["small",4],["large",31]]){
    const delta=await cmp(key);assert.equal(delta.insideChanged,count);assert.equal(delta.changed,count);assert.equal(delta.outsideMaxRGB,0);assert.equal(delta.insideMaxRGB,64);
  }
  const global=await cmp("mutant",null);assert.deepEqual(global,{sameSize:true,changed:32,maxRGB:64,alphaChanged:0});
  assert.deepEqual(await cmp("mismatch"),{sameSize:false});
});
