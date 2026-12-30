// Detached fictional map and People row glyphs only. No app, records or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=["style","team-board","portraits"].map(n=>fs.readFileSync(path.resolve(__dirname,"../portal/"+n+".css"),"utf8")).join("\n");
const samples=[["W","Example"],["WW","Wide sample"],["漢字","漢字サンプル"],["Wم","مثال مختلط"],["😀😀","Emoji sample"],["🇨🇦🇨🇦","Flag sample"],["AB","Photo control",true],["👨‍".repeat(20)+"👩","Giant cluster"]];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [280,300,316,320,480,1180])for(const dir of ["ltr","rtl"])for(const scale of [1,2,3])
test(`Directory fallback marks fit and preserve text aperture ${width} ${dir} ${scale}x`,async t=>{
  const p=await browser.newPage({viewport:{width,height:1000},offline:true,serviceWorkers:"block"});
  t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const rows=samples.map(([mark,name,photo])=>'<div class="directory-contact"><button type="button" class="person"><span class="avatar"'+(photo?' data-portrait="fictional"':"")+'>'+mark+'</span><span class="copy"><strong>'+name+'</strong><small>Reader</small></span><span class="time">Now</span></button></div>').join("");
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main id="directory" class="team-operating"><section id="team-map" class="map"><div id="root">'+rows+'</div></section><section id="people">'+rows+'</section></main></html>');
  const result=await p.evaluate(scale=>{
    const nodes=[...document.querySelectorAll(".person *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
    const contained=(g,r)=>g.left>=r.left-.5&&g.right<=r.right+.5&&g.top>=r.top-.5&&g.bottom<=r.bottom+.5;
    const fragments=e=>{const range=new Range();range.selectNodeContents(e);return [...range.getClientRects()];};
    const intersects=(a,b)=>a.left<b.right-.5&&a.right>b.left+.5&&a.top<b.bottom-.5&&a.bottom>b.top+.5;
    return [...document.querySelectorAll(".person")].map(row=>{
      const face=row.querySelector(".avatar"),copy=row.querySelector(".copy"),name=copy.querySelector("strong");
      const r=face.getBoundingClientRect(),c=copy.getBoundingClientRect(),rr=row.getBoundingClientRect(),f=fragments(face),n=fragments(name);
      const inkRect=f.reduce((b,g)=>({top:Math.min(b.top,g.top),bottom:Math.max(b.bottom,g.bottom)}),{top:Infinity,bottom:-Infinity});
      return {text:face.textContent,name:name.textContent,giant:name.textContent==="Giant cluster",overflowX:getComputedStyle(face).overflowX,aperture:c.width,rowWidth:rr.width,clipped:face.scrollWidth>face.clientWidth,photo:face.hasAttribute("data-portrait"),w:r.width,h:r.height,
        positive:f.length>0&&f.every(g=>g.width>0&&g.height>0),inside:f.every(g=>contained(g,r)),
        oneLine:inkRect.bottom-inkRect.top<2*parseFloat(getComputedStyle(face).fontSize),separate:!intersects(r,c)&&n.every(g=>!intersects(g,r)),
        nameInside:n.length>0&&n.every(g=>g.width>0&&g.height>0&&contained(g,c)&&contained(g,rr)),
        rowInside:contained(r,rr)&&contained(c,rr)&&row.scrollWidth-row.clientWidth<=1};
    });
  },scale);
  assert.equal(result.length,samples.length*2);
  assert.deepEqual(result.map(r=>r.name),[...samples,...samples].map(x=>x[1]));
  for(const r of result){
    assert.ok(r.separate&&r.nameInside&&r.rowInside,JSON.stringify(r));
    if(r.giant){
      assert.ok(r.aperture>=80&&r.aperture>=r.rowWidth*.25&&r.overflowX==="clip"&&r.clipped&&r.positive&&r.oneLine&&Math.abs(r.w-r.h)<.5,JSON.stringify(r));
      continue;
    }
    if(r.photo||scale===1)assert.deepEqual([r.w,r.h],[32,32],JSON.stringify(r));
    else assert.ok(Math.abs(r.w-r.h)<.5,JSON.stringify(r));
    if(!r.photo)assert.ok(r.positive&&r.inside&&r.oneLine,JSON.stringify(r));
  }
  if(width===280&&scale>1){
    const mixed=p.locator("#root .avatar").nth(3),clipped=await mixed.screenshot();
    await mixed.evaluate(e=>e.style.overflowX="visible");
    const open=await mixed.screenshot();
    await mixed.evaluate(e=>{e.style.overflowX="";e.style.webkitTextFillColor="transparent";});
    const blank=await mixed.screenshot();
    await mixed.evaluate(e=>e.style.webkitTextFillColor="");
    // Compare actual glyph masks against the same text-hidden reference.
    // Relative ink strength ignores weak antialias rounding, but losing a
    // strongly-painted pixel to the background means the badge clips a stroke.
    const mask=await p.evaluate(async uris=>{
      const images=await Promise.all(uris.map(async uri=>{
        const image=new Image();image.src=uri;await image.decode();
        const canvas=document.createElement("canvas");canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;
        const ctx=canvas.getContext("2d");ctx.drawImage(image,0,0);
        return {w:canvas.width,h:canvas.height,data:ctx.getImageData(0,0,canvas.width,canvas.height).data};
      }));
      const [clipped,open,blank]=images;
      if(!images.every(x=>x.w===open.w&&x.h===open.h))return {sameSize:false};
      const delta=(source,i)=>Math.max(...[0,1,2].map(channel=>Math.abs(source.data[i+channel]-blank.data[i+channel])));
      let peak=0;
      for(let i=0;i<open.data.length;i+=4)peak=Math.max(peak,delta(open,i));
      let core=0,lost=0,gained=0;
      for(let i=0;i<open.data.length;i+=4){
        const a=delta(open,i),b=delta(clipped,i);
        if(a>peak/2){core++;if(b<peak/4)lost++;}
        if(b>peak/2&&a<peak/4)gained++;
      }
      return {sameSize:true,peak,core,lost,gained};
    },[clipped,open,blank].map(buf=>"data:image/png;base64,"+buf.toString("base64")));
    assert.ok(mask.sameSize&&mask.peak>0&&mask.core>0&&!mask.lost&&!mask.gained,JSON.stringify(mask));
  }
  assert.deepEqual(requests,[]);
});
