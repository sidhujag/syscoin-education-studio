// Literal passive Work and Resources summaries, fictional bodies only.
// No app, actual records, service requests or disclosure activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
function disclosure(id,opened=false){
  const start=html.match(new RegExp('<details[^>]*id="'+id+'"[^>]*>'))[0];
  const summary=html.slice(html.indexOf(start)+start.length).match(/<summary>[\s\S]*?<\/summary>/)[0];
  const body=id==="community"?'<div id="community-panel" class="initiative"><p>Fictional reading note.</p></div>':"<p>Fictional reading note.</p>";
  return start.replace(" hidden","").replace(/>$/,opened?" open>":">")+summary+body+"</details>";
}
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const cases=[];
for(const surface of ["work","resources","community"])for(const [width,height] of [[320,240],[390,240],[568,300],[1180,760]])
for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const hasTouch of [false,true])
cases.push({surface,width,height,scale,dir,hasTouch,opened:false});
for(const surface of ["work","resources","community"])for(const [width,height] of [[320,240],[568,300]])
for(const scale of [1,2])for(const dir of ["ltr","rtl"])
cases.push({surface,width,height,scale,dir,hasTouch:true,opened:true});
for(const {surface,width,height,scale,dir,hasTouch,opened} of cases)
test("Disclosure touch · "+surface+" "+width+"x"+height+" text="+scale+" "+dir+" "+(hasTouch?"coarse":"fine")+" "+(opened?"open":"closed"),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  const markup=surface==="work"?'<section id="workspace"><section id="activity"><section class="panel" id="work-tools" aria-labelledby="work-tools-heading"><div class="row"><h2 id="work-tools-heading">Tasks &amp; updates</h2></div>'+
    disclosure("task-directory")+disclosure("experiments",opened)+disclosure("peers")+'</section></section></section>':surface==="resources"?
    '<section class="panel" id="access-resources" aria-labelledby="access-heading"><h2 id="access-heading">Access &amp; resources</h2><details class="settings-disclosure" id="resources" open><summary>Shared resources <span class="pill">Optional</span></summary>'+
    disclosure("project-accounts")+disclosure("compute-receipts",opened)+'</details></section>':disclosure("community",opened);
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell">'+markup+'<p id="following">Fictional following reading.</p></main></html>');
  await p.evaluate(scale=>{
    const es=[...document.querySelectorAll("#work-tools,#work-tools *,#access-resources,#access-resources *,#community,#community *,#following")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));window.scrollTo(0,0);
  },scale);
  const result=await p.evaluate(()=>{
    const es=["task-directory","experiments","peers","project-accounts","compute-receipts","community"].map(id=>document.querySelector("#"+id+">summary")).filter(Boolean);
    const box=e=>{const b=e.getBoundingClientRect();return {x:b.x,y:b.y+scrollY,w:b.width,h:b.height};};
    const records=es.map(e=>({id:e.parentElement.id,text:e.textContent.trim(),s:box(e),d:box(e.parentElement),open:e.parentElement.open,display:getComputedStyle(e).display}));
    const reveal=z=>window.scrollBy(0,z.top+z.height/2-innerHeight/2);
    const targets=es.map((e,i)=>{
      reveal(e.getBoundingClientRect());const b=e.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2,hit=(xx,yy)=>e.contains(document.elementFromPoint(xx,yy));
      return {...records[i],axis:[[0,0],[-1,0],[1,0],[0,-1],[0,1]].every(([dx,dy])=>hit(x+dx*(b.width/2-1),y+dy*(b.height/2-1))),
        fixed:hit(x,y-21)&&hit(x,y+21),inside:b.left>=-.6&&b.right<=innerWidth+.6&&b.top>=-.6&&b.bottom<=innerHeight+.6};
    });
    let chars=0,positive=0,full=0;
    for(const e of [...es,...document.querySelectorAll("details[open]>p,#community[open]>#community-panel>p"),document.querySelector("#following")]){
      const n=e.firstChild;for(let i=0;i<n.length;i++){
        if(/\s/.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);let z=q.getBoundingClientRect();reveal(z);z=q.getBoundingClientRect();const er=e.getBoundingClientRect();
        chars++;positive+=Number(z.width>0&&z.height>0&&e.contains(document.elementFromPoint(z.left+z.width/2,z.top+z.height/2)));
        full+=Number(z.left>=-.6&&z.right<=innerWidth+.6&&z.top>=-.6&&z.bottom<=innerHeight+.6&&z.left>=er.left-.6&&z.right<=er.right+.6);
      }
    }
    const overlap=records.some((a,i)=>records.slice(i+1).some(b=>Math.min(a.s.x+a.s.w,b.s.x+b.s.w)>Math.max(a.s.x,b.s.x)+.6&&Math.min(a.s.y+a.s.h,b.s.y+b.s.h)>Math.max(a.s.y,b.s.y)+.6));
    return {targets,chars,positive,full,overlap,coarse:matchMedia("(any-pointer:coarse)").matches,doc:document.documentElement.scrollWidth};
  });
  assert.equal(result.coarse,hasTouch);
  assert.deepEqual(result.targets.map(x=>x.text),surface==="work"?["Tasks","Experiments & results","Peer work & receipts"]:surface==="resources"?["Distribution receipts","Recent compute results"]:["Community projects"]);
  assert.ok(!result.overlap&&result.doc<=width&&result.chars>0&&result.chars===result.positive&&result.chars===result.full,JSON.stringify(result));
  for(const x of result.targets){
    assert.ok(x.display==="list-item"&&x.axis&&x.inside,JSON.stringify(result));
    if(hasTouch){
      assert.ok(x.s.h>=44&&x.fixed,JSON.stringify(result));
      if(surface==="work"&&!x.open)assert.ok(x.d.h-x.s.h<=1.5,JSON.stringify(result));
    }
  }
  assert.deepEqual(requests,[]);
});

const workSource=fs.readFileSync(path.join(portal,"work.js"),"utf8");
assert.ok(workSource.includes('["Project","Case"].includes(item.category))card.append(brief('));
assert.ok(workSource.includes('"Details · "+item.category+" #"+item.id'));
for(const [width,height,scale,dir,coarse] of [[320,180,1,"ltr",true],[568,220,1,"rtl",true],[1180,480,1,"ltr",true],[320,340,2,"rtl",true],[568,340,2,"ltr",true],[1180,480,1,"ltr",false]])
test("Work initiative reader summary footprint "+[width,height,scale,dir,coarse].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch:coarse,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="workspace"><section id="activity"><div class="columns" id="briefing"><section class="panel"><h2 id="initiatives-title">Work updates</h2><div id="initiatives">'+
   '<article class="initiative"><strong>Fictional case</strong><details class="trace"><summary>Details · Case #16</summary><p>Fictional reading.</p></details></article>'+
   '<article class="initiative"><strong>Fictional project</strong><details class="trace" open><summary>Details · Project #17</summary><p>Fictional project reading.</p></details></article>'+
   '</div><p>Fictional following reading.</p></section></div></section></section></main></html>');
 await p.evaluate(scale=>{const es=[...document.querySelectorAll("#briefing,#briefing *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 const controls=p.locator("#initiatives .initiative>details.trace>summary");
 await p.keyboard.press("Tab");assert.equal(await controls.first().evaluate(e=>e===document.activeElement),true);
 const states=[];
 for(let i=0;i<2;i++){
  const control=controls.nth(i);await control.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  states.push(await control.evaluate(e=>{
   const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,hit=(x,y)=>e.contains(document.elementFromPoint(x,y)),n=e.firstChild,chars=[];
   for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const rs=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0);chars.push(rs.length===1&&rs[0].left>=r.left-.6&&rs[0].right<=r.right+.6&&rs[0].top>=r.top-.6&&rs[0].bottom<=r.bottom+.6&&hit(rs[0].left+rs[0].width/2,rs[0].top+rs[0].height/2));}
   return {text:e.textContent,open:e.parentElement.open,coarse:matchMedia("(any-pointer:coarse)").matches,focus:e===document.activeElement&&e.matches(":focus-visible"),display:getComputedStyle(e).display,w:r.width,h:r.height,
    full:r.top>=-.6&&r.bottom<=innerHeight+.6&&r.left>=-.6&&r.right<=innerWidth+.6,edges:[[x,r.top+1.5],[x,r.bottom-1.5],[r.left+1.5,y],[r.right-1.5,y],[x,y]].every(([x,y])=>hit(x,y)),fixed:hit(x,y-21)&&hit(x,y+21),
    glyphs:chars.length>0&&chars.every(Boolean),doc:document.documentElement.scrollWidth};
  }));
  if(i===0)await p.keyboard.press("Tab");
 }
 console.log("WORK_RESULT_DISCLOSURE",JSON.stringify({width,height,scale,dir,coarse,states}));
 assert.deepEqual(states.map(s=>[s.text,s.open]),[["Details · Case #16",false],["Details · Project #17",true]]);
 for(const s of states){
  assert.ok(s.coarse===coarse&&s.focus&&s.display==="list-item"&&s.full&&s.edges&&s.glyphs&&s.doc<=width,JSON.stringify(s));
  if(coarse)assert.ok(s.w>=44&&s.h>=44&&s.fixed,JSON.stringify(s));else assert.ok(s.h<44,JSON.stringify(s));
 }
 const reader=p.locator(".initiative details[open]>p");await reader.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 assert.ok(await reader.evaluate(e=>{const q=new Range();q.selectNodeContents(e);const r=q.getClientRects()[0];return !!r&&r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));}));
 assert.deepEqual(requests,[]);
});
