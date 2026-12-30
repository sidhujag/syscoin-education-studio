// Detached exact Knowledge markup/CSS: a selected reference needs an actual
// reading aperture, including at large text on short landscape screens.
// No application modules, access checks, network or control activation.
const {test,before,after}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const css=read("style.css")+"\n"+read("knowledge.css"),markup=read("index.html").match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

const modes=[
  [568,118,3,true],[1180,118,3,true],
  [568,118,2,false],[1180,118,2,true],
  [568,118,1,false],[1180,118,1,false],
  [568,180,3,false],[1180,180,3,true],
  [568,220,3,false],[568,221,3,false],[1180,640,1,false]
];
for(const [width,height,scale,needsOuter] of modes)for(const dir of ["ltr","rtl"])
test("Knowledge selected short reading · "+width+"x"+height+" text="+scale+" "+dir,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await p.evaluate(scale=>{
    const d=document.querySelector("#knowledge"),q=s=>d.querySelector(s);
    d.classList.add("kb-selected");q("#knowledge-back").hidden=false;
    q("#knowledge-detail").innerHTML='<div class="kb-intro"><h3>Reference notes</h3><small class="kb-meta">Fictional author · Revision 3</small></div><p class="kb-text">Compare the report.</p>';
    q("#knowledge-list").innerHTML='<article class="kb-entry"><button type="button" class="kb-card" aria-current="true"><span class="kb-tags"><span class="kb-status">Reference</span></span><strong>Reference notes</strong><span class="kb-summary">Compare the report.</span></button></article>';
    for(const title of ["All","Tools & skills","Notes","Guides"]){const btn=document.createElement("button");btn.type="button";btn.textContent=title;q("#knowledge-filters").append(btn);}
    const els=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
    els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
    d.showModal();
    window.gestures=[];window.activations=[];
    for(const type of ["click","submit","input","change"])d.addEventListener(type,e=>{activations.push(type);e.preventDefault();});
    d.addEventListener("wheel",e=>gestures.push({trusted:e.isTrusted,delta:e.deltaY,
      pane:e.target.closest("#knowledge-detail")?"detail":e.target.closest(".kb-top")?"header":"other"}),{capture:true,passive:true});
  },scale);
  const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const sample=()=>p.evaluate(()=>{
    const d=document.querySelector("#knowledge"),e=d.querySelector("#knowledge-detail"),head=d.querySelector(".kb-top"),b=e.getBoundingClientRect(),dr=d.getBoundingClientRect();
    const clip={top:Math.max(0,b.top,dr.top+d.clientTop),bottom:Math.min(innerHeight,b.bottom,dr.top+d.clientTop+d.clientHeight),
      left:Math.max(0,b.left,dr.left+d.clientLeft),right:Math.min(innerWidth,b.right,dr.left+d.clientLeft+d.clientWidth)};
    const stats=[];
    for(const el of e.querySelectorAll("h3,.kb-text")){
      const n=el.firstChild,seen=[],positive=[];let min=Infinity,max=0,total=0;
      for(const m of n.data.matchAll(/\S/gu)){
        const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const r=range.getBoundingClientRect();
        total++;min=Math.min(min,r.height);max=Math.max(max,r.height);
        if(r.width<=0||r.height<=0)continue;positive.push(m.index);
        if(r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5&&r.left>=clip.left-.5&&r.right<=clip.right+.5&&
           el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))seen.push(m.index);
      }
      stats.push({text:n.data,total,min,max,positive:positive.length,seen});
    }
    return {header:head.getBoundingClientRect().toJSON(),clip,stats,outer:d.scrollTop,outerMax:d.scrollHeight-d.clientHeight,
      inner:e.scrollTop,innerMax:e.scrollHeight-e.clientHeight,client:e.clientHeight,overflow:Math.max(d.scrollWidth-d.clientWidth,e.scrollWidth-e.clientWidth),
      y:getComputedStyle(d).overflowY,focus:document.activeElement.id};
  });
  const first=await sample(),seen=first.stats.map(s=>new Set(s.seen));
  assert.deepEqual(first.stats.map(s=>s.total),[14,17]);
  assert.ok(first.stats.every(s=>s.positive===s.total&&s.min>0),JSON.stringify(first));
  assert.equal(first.outer,0);assert.ok(first.overflow<=1,JSON.stringify(first));
  let current=first,outerGesture;
  if(needsOuter){
    // The old hidden outer pane never provides enough visible height.
    // Expose the inner reader only with a trusted real wheel on its header.
    const cursor=await p.locator("#knowledge-refresh").evaluate(el=>{
      const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
      return {x,y,hit:el.contains(document.elementFromPoint(x,y))};
    });
    assert.ok(cursor.hit,JSON.stringify(cursor));
    await p.mouse.move(cursor.x,cursor.y);
    await p.mouse.wheel(0,500);
    await p.waitForFunction(()=>gestures.length===1);
    outerGesture=await p.evaluate(()=>gestures[0]);
    assert.ok(outerGesture.trusted&&outerGesture.delta===500,JSON.stringify(outerGesture));
    await settle();current=await sample();
    if(first.y==="auto"&&first.outerMax>1){
      await p.waitForFunction(()=>{const d=document.querySelector("#knowledge");return d.scrollTop>=d.scrollHeight-d.clientHeight-1;});
      await settle();current=await sample();
    }
    current.stats.forEach((s,i)=>s.seen.forEach(j=>seen[i].add(j)));
  }else{
    // At normal text or already adequate short heights, keep the header
    // stationary and the original single inner scrolling aperture.
    assert.ok(first.outerMax<=1,JSON.stringify(first));
    assert.ok(Math.abs(first.client-(first.clip.bottom-first.clip.top))<=1,JSON.stringify(first));
  }
  const exposed=current;
  // Target each unobserved line's center using native wheel events. The
  // chosen delta is measured from current native glyph geometry, never
  // from a programmatic scrollTop change. On the old insufficient aperture
  // a plain wheel traversal still cannot fit the glyphs.
  if(needsOuter)for(let i=0;i<40&&seen.some((v,j)=>v.size<current.stats[j].total);i++){
    const room=current.clip.bottom-current.clip.top;if(room<4)break;
    const index=seen.findIndex((v,j)=>v.size<current.stats[j].total),x=(current.clip.left+current.clip.right)/2,y=(current.clip.top+current.clip.bottom)/2;
    const target=await p.evaluate(({index,seen})=>{
      const e=document.querySelector("#knowledge-detail"),n=e.querySelectorAll("h3,.kb-text")[index].firstChild;
      const next=[...n.data.matchAll(/\S/gu)].find(m=>!seen.includes(m.index)),range=new Range();
      range.setStart(n,next.index);range.setEnd(n,next.index+next[0].length);const r=range.getBoundingClientRect();return r.y+r.height/2;
    },{index,seen:[...seen[index]]});
    const old=current.inner,delta=room<current.stats[index].max?24:Math.round(target-y);
    if(!delta||delta>0&&current.inner>=current.innerMax-1||delta<0&&current.inner<=0)break;
    await p.mouse.move(x,y);await p.mouse.wheel(0,delta);
    try{await p.waitForFunction(old=>Math.abs(document.querySelector("#knowledge-detail").scrollTop-old)>.5,old,{timeout:1500});}catch{break;}
    await settle();current=await sample();current.stats.forEach((s,j)=>s.seen.forEach(k=>seen[j].add(k)));
  }
  const tail=current,counts=seen.map((s,i)=>({total:tail.stats[i].total,seen:s.size,positive:tail.stats[i].positive}));
  console.log("KNOWLEDGE_SELECTED_SHORT",JSON.stringify({width,height,scale,dir,needsOuter,first,exposed,tail,counts,outerGesture}));
  if(needsOuter){
    assert.ok(exposed.outer>0&&exposed.outerMax>0&&exposed.outer>=exposed.outerMax-1,JSON.stringify(exposed));
    assert.ok(tail.inner>0&&tail.outer===exposed.outer,JSON.stringify({exposed,tail}));
    assert.deepEqual(counts,[{total:14,seen:14,positive:14},{total:17,seen:17,positive:17}]);
  }
  // Native tab order returns to every header control. No control action is
  // invoked; the first focus is the dialog's ordinary Back button.
  const back=p.locator("#knowledge-back"),refresh=p.locator("#knowledge-refresh"),close=p.locator("#knowledge-close");
  await back.focus();await p.keyboard.press("Tab");
  const hit=async l=>l.evaluate(e=>{const r=e.getBoundingClientRect(),d=e.closest("dialog"),b=d.getBoundingClientRect();
    return e===document.activeElement&&e.matches(":focus-visible")&&r.width>0&&r.height>0&&r.top>=Math.max(0,b.top)-.5&&r.bottom<=Math.min(innerHeight,b.bottom)+.5&&
      e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));});
  assert.ok(await hit(refresh));
  await p.keyboard.press("Tab");assert.ok(await hit(close));
  await p.keyboard.press("Shift+Tab");assert.ok(await hit(refresh));
  await p.keyboard.press("Shift+Tab");assert.ok(await hit(back));
  const gesture=await p.evaluate(()=>({events:gestures,activations}));
  assert.deepEqual(gesture.activations,[]);assert.deepEqual(requests,[]);
  if(needsOuter){
    assert.ok(gesture.events.every(e=>e.trusted));
    // Compositor dispatch can retarget a wheel after scrolling the header.
    // The pre-wheel hit and exact trusted first gesture plus measured outer
    // displacement establish that scroll independently of its late target.
    assert.deepEqual(gesture.events[0],outerGesture);
    assert.ok(gesture.events.some(e=>e.pane==="detail"&&e.delta!==0));
  }else assert.deepEqual(gesture.events,[]);
});
