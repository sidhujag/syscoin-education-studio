// Literal native disclosure layout only: no runtime projects, invitation
// forms, state changes, action handlers, activation or network.
const fs=require("node:fs"),path=require("node:path"),a=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const r=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),css=r("style.css"),source=r("community.js"),html=r("index.html").match(/<details id="community"[\s\S]*?<\/details>/)[0];
for(const s of ['section(project?"Invite one more viewer":"Start an opt-in project")','box.dataset.key=project?.id||"new"','const box=invitation(null,projects,now,projectNames),old=forms.get(box.dataset.key)','children.push(actionRow(box,same,null))','const invite=invitation(p,projects,now,projectNames),old=forms.get(invite.dataset.key)','box.append(invite)'])a.ok(source.includes(s),s);
const needle='\n #community-panel>details.trace[data-key="new"]>summary,#community-panel>[data-project]>details.trace[data-key]>summary{min-height:44px;align-content:center}',old=css.replace(needle,"");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let b;
before(async()=>b=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>b?.close());
for(const [width,height] of [[320,640],[568,300],[1180,640]])for(const dir of ["ltr","rtl"])for(const coarse of [false,true])for(const scale of [1,2])
test("Community fixed disclosure touch "+[width,height,dir,coarse?"coarse":"fine",scale+"x"].join(" "),async t=>{
 const p=await b.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",hasTouch:coarse,reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 t.after(async()=>{await p.close();a.deepEqual(requests,[])});
 const opened=dir==="rtl",fixed=(key,id,text)=>'<details class="trace" data-key="'+key+'" id="'+id+'"'+(opened?' open':'')+'><summary>'+text+'</summary><p>Fictional passive reading content.</p></details>';
 const inner=fixed("new","start","Start an opt-in project")+'<details class="trace" data-project="fictional" open><summary><bdi>Fictional project</bdi></summary><p>Fictional reading content.</p>'+fixed("fictional","invite","Invite one more viewer")+'</details>';
 const content=html.replace(" hidden>"," open>").replace('<div id="community-panel" class="initiative"></div>','<div id="community-panel" class="initiative">'+inner+'</div>');
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style id="theme">'+old+'</style><main class="shell">'+content+'</main></html>');
 await p.evaluate(scale=>{
  const els=[document.querySelector("#community"),...document.querySelectorAll("#community *")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  if(scale!==1)els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  window.activations=0;document.addEventListener("click",e=>{window.activations++;e.preventDefault();e.stopImmediatePropagation()},{capture:true});
 },scale);
 a.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
 const targets=["#community>summary","#start>summary","#community-panel>[data-project]>summary","#invite>summary"].map(s=>p.locator(s));
 const states=()=>p.locator("#community, #community-panel details").evaluateAll(nodes=>nodes.map(e=>e.open));
 a.deepEqual(await states(),[true,opened,true,opened]);
 async function measure(l){
  await l.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  return l.evaluate(e=>{
   const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,hit=(x,y)=>e.contains(document.elementFromPoint(x,y));
   let run=0,longest=0;for(let z=.5;z<innerHeight;z+=1){if(hit(x,z))longest=Math.max(longest,++run);else run=0}
   const n=e.querySelector("bdi")?.firstChild||e.firstChild,glyphs=[];
   for(const m of n.data.matchAll(/\S/gu)){
    const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);
    const boxes=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0);
    const g=boxes[0];glyphs.push({c:m[0],full:boxes.length===1&&g.x>=Math.max(0,r.x)-.5&&g.right<=Math.min(innerWidth,r.right)+.5&&g.y>=Math.max(0,r.y)-.5&&g.bottom<=Math.min(innerHeight,r.bottom)+.5,hit:!!g&&hit(g.x+g.width/2,g.y+g.height/2),rel:g&&[g.x-r.x,g.y-r.y,g.width,g.height]});
   }
   const s=getComputedStyle(e);
   return {text:e.textContent,open:e.parentElement.open,marker:s.listStyleType,display:s.display,rect:[r.x,r.y+scrollY,r.width,r.height],run:longest,
      full:r.top>=-.5&&r.bottom<=innerHeight+.5&&r.left>=-.5&&r.right<=innerWidth+.5,edges:[hit(r.left+1,y),hit(r.right-1,y),hit(x,r.top+1),hit(x,r.bottom-1)],glyphs,overflow:document.documentElement.scrollWidth-innerWidth};
  });
 }
 async function focusOrder(){
  await targets[0].focus();
  for(const l of targets.slice(1)){await p.keyboard.press("Tab");a.ok(await l.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"));}
  for(const l of targets.slice(0,-1).reverse()){await p.keyboard.press("Shift+Tab");a.ok(await l.evaluate(e=>e===document.activeElement));}
  a.deepEqual(await states(),[true,opened,true,opened]);
 }
 const sample=async()=>{const out=[];for(const l of targets)out.push(await measure(l));return out;};
 const prior=await sample();await focusOrder();await p.evaluate(s=>document.getElementById("theme").textContent=s,css);const next=await sample();await focusOrder();
 console.log("COMMUNITY_FIXED_TOUCH",JSON.stringify({width,height,dir,coarse,scale,prior:prior.map(({text,rect,run})=>({text,rect,run})),next:next.map(({text,rect,run})=>({text,rect,run}))}));
 for(let i=0;i<next.length;i++){
  const m=next[i];a.ok(m.full&&m.edges.every(Boolean)&&m.glyphs.length>0&&m.glyphs.every(g=>g.full&&g.hit)&&m.overflow<=1,JSON.stringify(m));
  a.deepEqual([m.text,m.open,m.marker,m.display],[prior[i].text,prior[i].open,prior[i].marker,prior[i].display]);
  if(coarse)a.ok(m.rect[3]>=44&&m.run>=44,JSON.stringify(m));
  if(coarse&&scale===1&&(i===1||i===3))a.ok(prior[i].rect[3]<44&&prior[i].run<44,JSON.stringify(prior[i]));
  if(coarse&&(i===0||i===2))a.deepEqual(m.rect.slice(2),prior[i].rect.slice(2));
 }
 if(!coarse)a.deepEqual(next,prior);
 a.equal(await p.evaluate(()=>window.activations),0);
});
