// Native inert label/checkbox geometry only. No operational fields,
// credential data, app scripts, access requests, toggle or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),read=f=>fs.readFileSync(path.join(root,f),"utf8");
const css=read("style.css"),html=read("index.html"),label=html.match(/<label class="consent"><input type="checkbox" id="ssh-jobs" checked>[^<]+<\/label>/)[0];
const original=css.replace("\n@media(any-pointer:coarse){#ssh-options>label.consent:has(>#ssh-jobs){min-height:45px;align-items:center}}","");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height] of [[320,640],[568,340],[1180,760]])for(const dir of ["ltr","rtl"])for(const touch of [false,true])for(const scale of [1,2])
test("Settings associated checkbox label touch "+[width,height,dir,touch?"coarse":"fine",scale+"x"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",hasTouch:touch,reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 // Keep the exact passive Settings/resources grid ancestors; omit all
 // unrelated credential/connection/action fields. Sentinels are inert.
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style id="theme">'+original+'</style>'+
  '<main class="shell"><section id="settings"><section class="panel" id="access-resources"><h2>Access &amp; resources</h2>'+
  '<details id="resources" class="settings-disclosure" open><summary>Shared resources <span class="pill">Optional</span></summary>'+
  '<div id="resource-body" class="columns"><div><form id="ssh" autocomplete="off"><div id="ssh-options"><button type="button" id="before">Before</button>'+label+
  '<button type="button" id="after">After</button></div></form></div><div><p>Fictional readings.</p></div></div></details></section></section></main></html>');
 await p.evaluate(scale=>{
  const nodes=[...document.querySelectorAll("#settings,#settings *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
  if(scale!==1)nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  window.clicks=window.changes=window.submits=0;
  document.addEventListener("click",e=>{window.clicks++;e.preventDefault();e.stopImmediatePropagation()},{capture:true});
  document.addEventListener("change",()=>window.changes++,{capture:true});
  document.addEventListener("submit",e=>{window.submits++;e.preventDefault()},{capture:true});
 },scale);
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),touch);
 const box=p.locator("#ssh-jobs"),target=p.locator("#ssh-options>label.consent");
 async function measure(){
  await target.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  return target.evaluate(e=>{
   const r=e.getBoundingClientRect(),i=e.querySelector("input"),v=i.getBoundingClientRect(),hit=(x,y)=>e.contains(document.elementFromPoint(x,y)),
      x=r.x+r.width/2,y=r.y+r.height/2;
   let run=0,first=null;
   for(let yy=.5;yy<innerHeight;yy+=1){if(hit(x,yy)){first??=yy;run++;}else if(first!==null)break;}
   let glyphs=0,count=0;const n=e.lastChild,range=new Range();
   for(const m of n.data.matchAll(/\S/gu)){
    range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);
    const boxes=[...range.getClientRects()].filter(q=>q.width>0&&q.height>0);count++;
    if(boxes.length===1){const q=boxes[0];if(q.left>=r.left-.6&&q.right<=r.right+.6&&q.top>=r.top-.6&&q.bottom<=r.bottom+.6&&hit(q.x+q.width/2,q.y+q.height/2))glyphs++;}
   }
   return {text:e.textContent.trim(),associated:e.control===i&&i.labels.length===1&&i.labels[0]===e,checked:i.checked,
    rect:[r.x,r.y+scrollY,r.width,r.height],input:[v.x-r.x,v.y-r.y,v.width,v.height],run,count,glyphs,
    full:r.left>=-.6&&r.right<=innerWidth+.6&&r.top>=-.6&&r.bottom<=innerHeight+.6,
    edges:[[r.left+1.5,y],[r.right-1.5,y],[x,r.top+1.5],[x,r.bottom-1.5]].every(([x,y])=>hit(x,y)),checkboxHit:i===document.elementFromPoint(v.x+v.width/2,v.y+v.height/2),
    overflow:document.documentElement.scrollWidth-innerWidth};
  });
 }
 async function keyboard(){
  await p.locator("#before").focus();await p.keyboard.press("Tab");
  assert.ok(await box.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"&&e.checked));
  await p.keyboard.press("Tab");assert.ok(await p.locator("#after").evaluate(e=>e===document.activeElement));
  await p.keyboard.press("Shift+Tab");assert.ok(await box.evaluate(e=>e===document.activeElement&&e.checked));
  await p.keyboard.press("Shift+Tab");assert.ok(await p.locator("#before").evaluate(e=>e===document.activeElement));
 }
 const a=await measure();await keyboard();
 await p.evaluate(s=>document.querySelector("#theme").textContent=s,css);const b=await measure();await keyboard();
 console.log("SETTINGS_LABEL_TOUCH",JSON.stringify({width,height,dir,touch,scale,a,b}));
 assert.ok(b.associated&&b.checked&&b.full&&b.edges&&b.checkboxHit&&b.count>0&&b.glyphs===b.count&&b.overflow<=1,JSON.stringify(b));
 assert.deepEqual(b.input.slice(2),a.input.slice(2));assert.equal(b.text,a.text);
 if(touch){assert.ok(b.rect[3]>=44&&b.run>=44,JSON.stringify(b));if(scale===1&&width===1180)assert.ok(a.rect[3]<44&&a.run<44,JSON.stringify(a));}
 else assert.deepEqual(b,a);
 assert.deepEqual(await p.evaluate(()=>[window.clicks,window.changes,window.submits]),[0,0,0]);
});
