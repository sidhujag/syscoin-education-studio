// Detached geometric picture with four colored corners. No media, call,
// application data, remote requests or activation of the inert button.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test");
const {chromium,webkit}=require("playwright-core");
const css=["style","call-media","stage"].map(n=>fs.readFileSync(path.resolve(__dirname,"../portal/"+n+".css"),"utf8")).join("\n");
const browserType=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
let browser;
before(async()=>browser=await browserType.launch(browserType===webkit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const svg='<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="1280" height="720" fill="#17261f"/><rect width="160" height="160" fill="#ff00ff"/><rect x="1120" width="160" height="160" fill="#ff0000"/><rect y="560" width="160" height="160" fill="#00ff00"/><rect x="1120" y="560" width="160" height="160" fill="#00ffff"/></svg>';
const picture="data:image/svg+xml,"+encodeURIComponent(svg);
const cases=[[240,90],[320,180],[500,90],[568,220],[800,450],[240,350],[320,500]];
for(const [width,height] of cases)for(const dir of ["ltr","rtl"])for(const expanded of [false,true])
test("Detached fitted illustration aperture "+[width,height,dir,expanded].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width:width+32,height:height+180},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{padding:12px}.fixture{width:'+width+'px;height:'+height+'px}</style><button id="before">Before</button><div class="fixture" id="call-media"><div id="call-visual"><section class="studio-stage" id="call-presentation"><div class="stage-viewport"><button id="picture" type="button" aria-label="Sample illustration" aria-pressed="'+expanded+'"><img alt="" width="1280" height="720" src="'+picture+'"></button></div></section></div></div><button id="after">After</button></html>');
 await p.locator("img").evaluate(e=>e.decode());
 await p.locator("#before").focus();await p.keyboard.press("Tab");
 const vp=p.locator(".stage-viewport");
 if(expanded)await vp.evaluate((e,dir)=>e.scrollTo(dir==="rtl"?-320:320,180),dir);
 const measure=()=>vp.evaluate(e=>{const b=e.firstElementChild,a=b.firstElementChild,r=e.getBoundingClientRect(),br=b.getBoundingClientRect(),ir=a.getBoundingClientRect();return {viewport:[r.width,r.height],button:[br.width,br.height],image:[ir.width,ir.height],scroll:[e.scrollLeft,e.scrollTop],focused:document.activeElement===b&&b.matches(":focus-visible"),hit:b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),fit:getComputedStyle(a).objectFit}});
 const g=await measure();
 assert.ok(g.focused&&g.hit,JSON.stringify(g));
 if(expanded){
  assert.ok(Math.abs(g.scroll[0])>=319&&g.scroll[1]>=179,JSON.stringify(g));
  assert.ok(Math.abs(g.button[0]-Math.max(1280,g.viewport[0]*1.6))<1);
  assert.ok(Math.abs(g.button[1]-g.button[0]*9/16)<1);
 }else{
  for(let i=0;i<2;i++){assert.ok(Math.abs(g.button[i]-g.viewport[i])<.75,JSON.stringify(g));assert.ok(Math.abs(g.image[i]-g.viewport[i])<.75,JSON.stringify(g));}
  assert.equal(g.fit,"contain");
 }
 const shot=()=>vp.screenshot({animations:"disabled",scale:"css"}),shown=await shot();
 await vp.evaluate(e=>[e,e.firstElementChild].forEach(x=>x.style.setProperty("outline-style","none","important")));
 const noRing=await shot();assert.deepEqual(await measure(),g);
 const paint=await p.evaluate(async urls=>{
  async function decode(src){const im=new Image();im.src=src;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data}}
  const [a,b]=await Promise.all(urls.map(decode));const marks=[[],[],[],[]],edges=[0,0,0,0];
  for(let i=0;i<a.w*a.h;i++){const k=i*4,r=b.d[k],g=b.d[k+1],bl=b.d[k+2],x=i%a.w,y=Math.floor(i/a.w),m=r>220&&g<40&&bl>220?0:r>220&&g<40&&bl<40?1:r<40&&g>220&&bl<40?2:r<40&&g>220&&bl>220?3:-1;if(m>=0)marks[m].push([x,y]);
   if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[k+j]-b.d[k+j])))<24)continue;
   if(x<10)edges[0]++;if(x>=a.w-10)edges[1]++;if(y<10)edges[2]++;if(y>=a.h-10)edges[3]++;
  }
  return {edges,marks:marks.map(m=>m.length?{n:m.length,w:Math.max(...m.map(x=>x[0]))-Math.min(...m.map(x=>x[0]))+1,h:Math.max(...m.map(x=>x[1]))-Math.min(...m.map(x=>x[1]))+1}:null)};
 },[shown,noRing].map(b=>"data:image/png;base64,"+b.toString("base64")));
 assert.ok(paint.edges.every(n=>n>30),JSON.stringify(paint));
 if(!expanded){
  const corner=160*Math.min(g.image[0]/1280,g.image[1]/720);
  assert.ok(paint.marks.every(m=>m&&Math.abs(m.w-corner)<3&&Math.abs(m.h-corner)<3),JSON.stringify({g,paint,corner}));
 }
 await vp.evaluate(e=>[e,e.firstElementChild].forEach(x=>x.style.removeProperty("outline-style")));await p.keyboard.press("Tab");
 assert.equal(await p.locator("#after").evaluate(e=>e===document.activeElement),true);assert.deepEqual(requests,[]);
});
