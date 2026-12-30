// Inert image-viewer artwork: exact static dialog/CSS, synthetic solid SVG,
// no portal script, real attachment, action or external request.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),source=n=>fs.readFileSync(path.join(root,n),"utf8");
const css=source("style.css"),html=source("index.html").match(/<dialog id="photo-view"[\s\S]*?<\/dialog>/)[0];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(async()=>browser?.close());
const image="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='320' height='240'%3E%3Crect width='320' height='240' fill='%23997755'/%3E%3C/svg%3E";
for(const [width,height] of [[320,480],[320,180],[568,118]])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test(`Photo close artwork remains inside its hit target ${width}×${height} ${scale}× ${dir}`,async t=>{
 const page=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>page.close());
 const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+html+'</html>');
 await page.evaluate(async ({image,scale})=>{
   const d=document.querySelector("#photo-view"),im=d.querySelector("img"),btn=d.querySelector("button");
   im.src=image;await im.decode();d.showModal();
   const nodes=[d,btn],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
   if(scale!==1)nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
 },{image,scale});
 const btn=page.locator("#photo-close");
 const geometry=()=>page.evaluate(()=>{
   const btn=document.querySelector("#photo-close"),img=document.querySelector("#photo-full"),d=document.querySelector("#photo-view");
   const r=btn.getBoundingClientRect(),i=img.getBoundingClientRect(),b=d.getBoundingClientRect(),rect=x=>x.toJSON(),within=(x,y)=>x.left>=y.left-.5&&x.right<=y.right+.5&&x.top>=y.top-.5&&x.bottom<=y.bottom+.5;
   const hit=(x,y)=>document.elementFromPoint(x,y)===btn,cx=(r.left+r.right)/2,cy=(r.top+r.bottom)/2;
   return {button:rect(r),image:rect(i),dialog:rect(b),focused:btn===document.activeElement,
     full:within(r,b)&&within(i,b)&&within(b,{left:0,right:innerWidth,top:0,bottom:innerHeight}),
     separated:innerWidth>innerHeight?r.left>=i.right-.5:r.bottom<=i.top+.5,
     nominal:hit(cx,cy)&&hit(cx-21,cy)&&hit(cx+21,cy)&&hit(cx,cy-21)&&hit(cx,cy+21)};
 });
 async function artwork(g){
   const ink=await page.screenshot({animations:"disabled"});
   await btn.evaluate(e=>e.style.webkitTextFillColor="transparent");
   const blank=await page.screenshot({animations:"disabled"});
   await btn.evaluate(e=>e.style.webkitTextFillColor="");
   return page.evaluate(async ([a,b,g])=>{
     const imgs=await Promise.all([a,b].map(async uri=>{
       const im=new Image();im.src=uri;await im.decode();const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;
       const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};
     }));
     const [one,two]=imgs;if(one.w!==two.w||one.h!==two.h)return {sameSize:false};
     const delta=i=>Math.max(...[0,1,2].map(j=>Math.abs(one.data[i+j]-two.data[i+j])));
     let peak=0;for(let i=0;i<one.data.length;i+=4)peak=Math.max(peak,delta(i));
     let count=0,outside=0,inImage=0,notHit=0;const positions=[];
     const inside=(x,y,r)=>x>=r.left&&x<=r.right&&y>=r.top&&y<=r.bottom;
     for(let i=0;i<one.data.length;i+=4){
       if(peak<=0||delta(i)<peak/4)continue;
       count++;const x=i/4%one.w+.5,y=Math.floor(i/4/one.w)+.5;
       positions.push(i/4);
       if(!inside(x,y,g.button))outside++;
       if(inside(x,y,g.image))inImage++;
       if(document.elementFromPoint(x,y)!==document.querySelector("#photo-close"))notHit++;
     }
     return {sameSize:true,peak,count,outside,inImage,notHit,positions};
   },[... [ink,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),g]);
 }
 const g=await geometry(),paint=await artwork(g);
 assert.ok(g.focused&&g.full&&g.separated&&g.nominal,JSON.stringify(g));
 assert.ok(paint.sameSize&&paint.peak>=100&&paint.count>0&&!paint.outside&&!paint.inImage&&!paint.notHit,
   JSON.stringify({peak:paint.peak,count:paint.count,outside:paint.outside,inImage:paint.inImage,notHit:paint.notHit}));
 if(scale<3){
   // Reproduce the former ordinary geometry without shrinking the close
   // glyph. Its painted pixels, image aperture, hit target and focus must
   // remain exactly the same where the 44px control was sufficient.
   const old=await page.addStyleTag({content:"#photo-view{--photo-tools:56px} #photo-close{width:44px;height:44px;grid-template:none}"});
   const prior=await geometry(),oldPaint=await artwork(prior);
   assert.deepEqual(g,prior);assert.deepEqual(paint.positions,oldPaint.positions);
   await old.evaluate(e=>e.remove());assert.deepEqual(await geometry(),g);
 }
 assert.deepEqual(requests,[]);
});
