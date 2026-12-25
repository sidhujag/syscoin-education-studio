// Exact decoded raster comparison for inert visual-state fixtures. PNG bytes
// (and isolated anti-alias rounding) are not the visual state itself.
const assert=require("node:assert/strict");
async function rasterChange(page,first,second){
  return page.evaluate(async ([a,b])=>{
    const decode=async bytes=>{
      const image=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
      const c=new OffscreenCanvas(image.width,image.height),ctx=c.getContext("2d");
      ctx.drawImage(image,0,0);image.close();
      return {width:c.width,height:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};
    };
    const old=await decode(a),next=await decode(b);
    if(old.width!==next.width||old.height!==next.height)return {sameSize:false};
    let changed=0,maxRGB=0,alphaChanged=0;
    for(let i=0;i<old.data.length;i+=4){
      const delta=Math.max(...[0,1,2].map(j=>Math.abs(old.data[i+j]-next.data[i+j])));
      const alpha=old.data[i+3]!==next.data[i+3];
      if(delta||alpha)changed++;
      if(alpha)alphaChanged++;
      maxRGB=Math.max(maxRGB,delta);
    }
    return {sameSize:true,changed,maxRGB,alphaChanged};
  },[[...first],[...second]]);
}
function restoredRaster(change){
  // Native Chromium produced up to three rounding pixels (RGB delta <=2)
  // on three unchanged restored states. No geometric/alpha tolerance.
  assert.ok(change.sameSize&&!change.alphaChanged&&change.changed<=3&&change.maxRGB<=2,JSON.stringify(change));
}
module.exports={rasterChange,restoredRaster};
