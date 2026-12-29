// Literal thread/sidebar control, source-shaped compact presentation, no
// portal script, message data, navigation or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const button=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<button id="side-close"[\s\S]*?<\/button>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height,mode] of [[320,180,"discussion"],[390,340,"discussion"],[900,220,"compact"],[1180,760,"discussion"],[390,340,"profile"]])
for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test("Thread direction · "+width+"x"+height+" "+mode+" "+dir+" "+forcedColors,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors});
  const moved=mode==="compact",side=mode==="profile"?"profile":"discussion",arrow=mode==="compact"||mode==="discussion"&&width<=840;
  const shell='<dialog id="detail" data-side="'+side+'" open>'+(moved?'<div class="chat-head">'+button+'<div class="identity"><h2>Fictional thread</h2></div></div>':'')+
    '<div id="chat-body"><div id="chat-main"></div><aside id="chat-side"><div class="side-head"><h3 id="side-title">Profile</h3>'+(moved?'':button)+'</div><section id="side-discussion"><p>Fictional note.</p></section></aside></div></dialog>';
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+shell+'</html>');
  const s=p.locator("#side-close svg");
  const geometry=await s.evaluate(e=>{
    const r=e.getBoundingClientRect(),b=e.parentElement.getBoundingClientRect(),ps=[...e.querySelectorAll("path")];
    return {svg:[r.width,r.height],button:[b.width,b.height],paths:ps.map(q=>({visible:getComputedStyle(q).display!=="none",transform:getComputedStyle(q).transform})),
      hit:e.parentElement.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))};
  });
  assert.deepEqual(geometry.svg,[20,20]);assert.deepEqual(geometry.button,[44,44]);
  assert.ok(geometry.hit);
  assert.deepEqual(geometry.paths.map(x=>x.visible),[!arrow,arrow]);
  assert.equal(geometry.paths[0].transform,"none");
  const shot=()=>s.screenshot({animations:"disabled",scale:"css"});
  const a=await shot();await s.evaluate(e=>e.querySelectorAll("path").forEach(q=>q.style.visibility="hidden"));const z=await shot();
  // Decode real ink, not merely the transform matrix. Off-shaft pixels
  // distinguish the arrowhead from its symmetric horizontal shaft.
  const ink=await p.evaluate(async([a,z])=>{
    const dec=async v=>{const i=await createImageBitmap(new Blob([Uint8Array.from(v)],{type:"image/png"})),c=new OffscreenCanvas(i.width,i.height),ctx=c.getContext("2d");ctx.drawImage(i,0,0);i.close();return ctx.getImageData(0,0,c.width,c.height);};
    const A=await dec(a),B=await dec(z);let left=0,right=0,total=0,max=0;
    for(let i=0;i<A.data.length;i+=4){
      const delta=Math.max(...[0,1,2].map(j=>Math.abs(A.data[i+j]-B.data[i+j])));
      if(delta>10){total++;const x=i/4%A.width,y=Math.floor(i/4/A.width);if(Math.abs(y-(A.height-1)/2)>2){if(x<A.width/2)left++;else right++;}}
      max=Math.max(max,delta);
    }
    return {left,right,total,max};
  },[[...a],[...z]]);
  assert.ok(ink.total>20&&ink.max>50,JSON.stringify(ink));
  if(arrow)assert.ok(dir==="ltr"?ink.left>10&&ink.right===0:ink.right>10&&ink.left===0,JSON.stringify(ink));
  else assert.ok(ink.left>10&&ink.right>10&&Math.abs(ink.left-ink.right)<=3,JSON.stringify(ink));
  assert.deepEqual(requests,[]);
});
