// Actual authored Peer work disclosure and both fictional filter labels; no action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=["style","knowledge"].map(name=>fs.readFileSync(path.join(portal,name+".css"),"utf8")).join("\n"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const peer=html.match(/<details class="learn learn-item" id="peers"[\s\S]*?<p id="peer-counts"><\/p>/)[0].replace("data-work-tool hidden","data-work-tool open")+"</details>";
let b;before(async()=>b=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]}));after(()=>b?.close());
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const coarse of [false,true])for(const scale of [1,2])test("Peer attention target "+[width,dir,coarse,scale].join(" "),async t=>{
 const p=await b.newPage({viewport:{width,height:480},hasTouch:coarse,offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[],states=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 for(const filtered of [false,true]){
  const caption=filtered?"Show all records":"1 needs attention",label=filtered?" · 1 needs attention":"";
  const markup=peer.replace('<p id="peer-counts"></p>','<p id="peer-counts">3 open · 1 active · 2 checked by peers · 4 uses'+label+' <button type="button" class="'+(filtered?"quiet":"peer-flag")+'" data-peer-attention="true">'+caption+'</button></p>');
  await p.setContent('<html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="activity"><div id="work-tools">'+markup+'</div></section></main></html>');
  await p.evaluate(scale=>{const es=[...document.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
  const target=p.getByRole("button",{name:caption,exact:true});assert.equal(await target.count(),1);await target.focus();await target.scrollIntoViewIfNeeded();
  const measured=await target.evaluate(e=>{const b=e.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2,s=getComputedStyle(e),hit=(x,y)=>e.contains(document.elementFromPoint(x,y));return {h:b.height,w:b.width,focus:e===document.activeElement,coarse:matchMedia("(any-pointer:coarse)").matches,full:b.top>=-.6&&b.left>=-.6&&b.bottom<=innerHeight+.6&&b.right<=innerWidth+.6,nominal:[[-21,0],[21,0],[0,-21],[0,21]].every(([dx,dy])=>hit(x+dx,y+dy)),hit:hit(x,y),min:s.minHeight};});
  console.log("PEER_ATTENTION",JSON.stringify({width,dir,coarse,scale,filtered,measured}));assert.equal(measured.coarse,coarse);assert.ok(measured.focus&&measured.full&&measured.hit,JSON.stringify(measured));states.push(measured);
 }
 assert.ok(states.length===2);for(const m of states){if(coarse)assert.ok(m.h>=44&&m.w>=44&&m.nominal,JSON.stringify(m));else assert.equal(m.min,"38px");}
 assert.deepEqual(requests,[]);
});
