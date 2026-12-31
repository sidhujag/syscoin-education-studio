// Exact decoded raster comparison for inert visual-state fixtures. PNG bytes
// (and isolated anti-alias rounding) are not the visual state itself.
const assert=require("node:assert/strict");
async function rasterChange(page,first,second,region=null){
  return page.evaluate(async ([a,b,region])=>{
    const decode=async bytes=>{
      let image,c;
      try{
        image=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
        c=new OffscreenCanvas(image.width,image.height);
      }catch{
        image?.close?.();
        // Native WebKit can reject screenshot PNG Blobs in createImageBitmap.
        // Decode the same bytes via its ordinary image path, not a byte-level comparison.
        image=new Image();image.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));
        await image.decode();c=document.createElement("canvas");c.width=image.naturalWidth;c.height=image.naturalHeight;
      }
      const ctx=c.getContext("2d");ctx.drawImage(image,0,0);image.close?.();
      return {width:c.width,height:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};
    };
    const old=await decode(a),next=await decode(b);
    if(old.width!==next.width||old.height!==next.height)return {sameSize:false};
    let changed=0,maxRGB=0,alphaChanged=0,insideChanged=0,insideMaxRGB=0,outsideMaxRGB=0;
    for(let i=0;i<old.data.length;i+=4){
      const delta=Math.max(Math.abs(old.data[i]-next.data[i]),Math.abs(old.data[i+1]-next.data[i+1]),Math.abs(old.data[i+2]-next.data[i+2]));
      const alpha=old.data[i+3]!==next.data[i+3];
      if(delta||alpha)changed++;
      if(alpha)alphaChanged++;
      maxRGB=Math.max(maxRGB,delta);
      if(region){
        const x=(i/4)%old.width,y=Math.floor(i/4/old.width);
        if(x>=region.left&&x<region.right&&y>=region.top&&y<region.bottom){if(delta||alpha)insideChanged++;insideMaxRGB=Math.max(insideMaxRGB,delta);}
        else outsideMaxRGB=Math.max(outsideMaxRGB,delta);
      }
    }
    return {sameSize:true,changed,maxRGB,alphaChanged,...(region&&{insideChanged,insideMaxRGB,outsideMaxRGB})};
  },[[...first],[...second],region]);
}
function restoredRaster(change){
  // Native Chromium produced up to three rounding pixels (RGB delta <=2)
  // on three unchanged restored states. No geometric/alpha tolerance.
  assert.ok(change.sameSize&&!change.alphaChanged&&change.changed<=3&&change.maxRGB<=2,JSON.stringify(change));
}
module.exports={rasterChange,restoredRaster};
