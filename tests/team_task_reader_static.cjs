// Passive fictional task title and native header targets; no portal runtime.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(x=>fs.readFileSync(path.join(portal,x+".css"),"utf8")).join("\n");
const markup=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<dialog id="team-task"[\s\S]*?<\/dialog>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});});
after(async()=>{await browser?.close();});
for(const [width,height] of [[320,180],[320,240],[568,180],[568,320],[1180,760]])
for(const scale of [1,2,3])for(const label of ["Results","Member tasks"])
test(`Team task reader · ${width}x${height} ${scale}× ${label}`,async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",hasTouch:true});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 const title="Fictional project reader title";
 for(const dir of ["ltr","rtl"]){
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  const baseline=await p.evaluate(({scale,label,title})=>{
   const dia=document.querySelector("#team-task"),back=dia.querySelector("#team-task-list"),work=dia.querySelector("#team-task-work");
   back.hidden=false;back.textContent=label;work.innerHTML='<article class="task-page"><h2 class="task-title"></h2><p>More neutral example text.</p></article>';
   work.querySelector(".task-title").textContent=title;dia.showModal();
   const es=[dia,...dia.querySelectorAll("*")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
   es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
   document.activeElement.blur();dia.scrollTop=work.scrollTop=0;
   return {outer:dia.scrollHeight-dia.clientHeight,inner:work.scrollHeight-work.clientHeight,work:work.clientHeight};
  },{scale,label,title});
  const result=await p.evaluate(()=>{
   const dia=document.querySelector("#team-task"),work=dia.querySelector("#team-task-work"),title=work.querySelector(".task-title"),n=title.firstChild;
   let total=0,positive=0,complete=0,hit=0,maxGlyph=0;
   for(let i=0;i<n.length;i++){
    if(/\s/.test(n.data[i]))continue;
    const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);
    let z=r.getBoundingClientRect(),wr=work.getBoundingClientRect();
    // Reveal each character using the existing inner reader, then the outer
    // modal only if its header pushes the reader out of the viewport.
    work.scrollTop+=z.top+z.height/2-wr.top-wr.height/2;
    z=r.getBoundingClientRect();let dr=dia.getBoundingClientRect();
    dia.scrollTop+=z.top+z.height/2-dr.top-dr.height/2;
    z=r.getBoundingClientRect();wr=work.getBoundingClientRect();dr=dia.getBoundingClientRect();
    const clip={top:Math.max(0,wr.top,dr.top),bottom:Math.min(innerHeight,wr.bottom,dr.bottom),
      left:Math.max(0,wr.left,dr.left),right:Math.min(innerWidth,wr.right,dr.right)};
    total++;positive+=Number(z.width>0&&z.height>0);maxGlyph=Math.max(z.height,maxGlyph);
    complete+=Number(z.top>=clip.top-.6&&z.bottom<=clip.bottom+.6&&z.left>=clip.left-.6&&z.right<=clip.right+.6);
    hit+=Number(title.contains(document.elementFromPoint(z.x+z.width/2,z.y+z.height/2)));
   }
   return {total,positive,complete,hit,maxGlyph,outer:dia.scrollTop,inner:work.scrollTop};
  });
  assert.equal(await p.locator(".task-title").innerText(),title);
  assert.equal(result.total,[...title].filter(c=>/\S/.test(c)).length);
  assert.ok(result.positive===result.total&&result.complete===result.total&&result.hit===result.total,JSON.stringify({dir,baseline,result}));
  if(height>460)assert.equal(baseline.outer,0,JSON.stringify(baseline));
  if(width===320&&height===180&&scale===3)assert.ok(baseline.outer>0&&baseline.inner>0&&result.outer>0&&result.inner>0,JSON.stringify({baseline,result}));
  // Reach both literal header controls from the end of the reader without
  // activating either. Native focus scrolling, never an artificial click.
  await p.locator("#team-task-close").focus();
  await p.keyboard.press("Tab");
  for(const id of ["team-task-list","team-task-close"]){
   await p.waitForTimeout(150);
   const geo=await p.locator("#"+id).evaluate(e=>{const r=e.getBoundingClientRect();return {focused:e===document.activeElement,
     visible:e.matches(":focus-visible"),positive:r.width>0&&r.height>0,rect:r.toJSON(),scroll:e.closest("dialog").scrollTop,
     full:r.top>=-.6&&r.bottom<=innerHeight+.6&&r.left>=-.6&&r.right<=innerWidth+.6,
     hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
   assert.ok(geo.focused&&geo.visible&&geo.positive&&geo.full&&geo.hit,JSON.stringify({dir,id,geo}));
   if(id==="team-task-list")await p.keyboard.press("Shift+Tab");
  }
  assert.equal(await p.locator("#team-task-list").innerText(),label);assert.equal(await p.locator("#team-task-close").innerText(),"‹ Back to Team");
 }
 assert.deepEqual(requests,[]);
});
