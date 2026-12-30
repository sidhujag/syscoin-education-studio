// Literal Conversation history header and filter, fictional reading body.
// No app, queries, conversation access, selection or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
const markup=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<dialog id="chat-history"[\s\S]*?<\/dialog>/)[0].replace('<div id="conversations"></div>','<div id="conversations"><p>Fictional reading overview.</p></div>').replace('id="chat-back" hidden','id="chat-back"').replace('id="chat-more" hidden','id="chat-more"');
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height] of [[320,180],[320,240],[390,240],[568,300],[1180,760]])
for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const hasTouch of [false,true])
test("History touch · "+width+"x"+height+" text="+scale+" "+dir+" "+(hasTouch?"coarse":"fine"),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await p.evaluate(scale=>{
    const d=document.querySelector("dialog");d.showModal();document.activeElement?.blur();
    const es=[...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));d.scrollTop=0;
  },scale);
  assert.equal(await p.getByRole("heading",{name:"Conversation history",exact:true}).count(),1);
  for(const name of ["Back to Chats","All","Direct","Channels","Between agents","New channel","Newer conversations","Show more"])
    assert.equal(await p.getByRole("button",{name,exact:true}).count(),1);
  const result=await p.evaluate(()=>{
    const d=document.querySelector("dialog"),heading=d.querySelector("h2"),reader=d.querySelector("#conversations p"),controls=[...d.querySelectorAll("button")].filter(e=>!e.hidden);
    const box=e=>{const b=e.getBoundingClientRect(),dr=d.getBoundingClientRect();return {x:b.x-dr.x,y:b.y-dr.y+d.scrollTop,w:b.width,h:b.height};};
    const records=controls.map(e=>({id:e.id,text:e.textContent.trim(),b:box(e),minHeight:getComputedStyle(e).minHeight})),hb=box(heading);
    const overlap=(a,b)=>Math.min(a.x+a.w,b.x+b.w)>Math.max(a.x,b.x)+.6&&Math.min(a.y+a.h,b.y+b.h)>Math.max(a.y,b.y)+.6;
    const anyOverlap=records.some((a,i)=>overlap(a.b,hb)||records.slice(i+1).some(b=>overlap(a.b,b.b)));
    const clip=()=>{const r=d.getBoundingClientRect();return {l:Math.max(0,r.left),r:Math.min(innerWidth,r.right),t:Math.max(0,r.top),b:Math.min(innerHeight,r.bottom)};};
    const reveal=z=>{const dr=d.getBoundingClientRect();d.scrollTop+=z.top+z.height/2-dr.top-dr.height/2;};
    const targets=controls.map((e,i)=>{
      reveal(e.getBoundingClientRect());const b=e.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2,c=clip(),hit=(xx,yy)=>e.contains(document.elementFromPoint(xx,yy));
      return {...records[i],axis:[[0,0],[-1,0],[1,0],[0,-1],[0,1]].every(([dx,dy])=>hit(x+dx*(b.width/2-1),y+dy*(b.height/2-1))),
        fixed:hit(x,y-21)&&hit(x,y+21),inside:b.left>=c.l-.6&&b.right<=c.r+.6&&b.top>=c.t-.6&&b.bottom<=c.b+.6};
    });
    let chars=0,positive=0,full=0;
    for(const e of [heading,...controls,reader]){
      const n=e.firstChild;
      for(let i=0;i<n.length;i++){
        if(/\s/.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);let z=q.getBoundingClientRect();reveal(z);z=q.getBoundingClientRect();
        const c=clip(),er=e.getBoundingClientRect(),hit=e.contains(document.elementFromPoint(z.left+z.width/2,z.top+z.height/2));
        chars++;positive+=Number(z.width>0&&z.height>0&&hit);
        full+=Number(z.left>=c.l-.6&&z.right<=c.r+.6&&z.top>=c.t-.6&&z.bottom<=c.b+.6&&z.left>=er.left-.6&&z.right<=er.right+.6);
      }
    }
    return {targets,chars,positive,full,anyOverlap,coarse:matchMedia("(any-pointer:coarse)").matches,overflow:d.scrollWidth-d.clientWidth,doc:document.documentElement.scrollWidth};
  });
  assert.equal(result.coarse,hasTouch);
  assert.equal(result.targets.length,8);
  assert.ok(!result.anyOverlap&&result.overflow<=1&&result.doc<=width&&result.chars>0&&result.positive===result.chars&&result.full===result.chars,JSON.stringify(result));
  for(const x of result.targets){
    assert.ok(x.axis&&x.inside,JSON.stringify(result));
    if(hasTouch)assert.ok(x.b.w>=44&&x.b.h>=44&&x.fixed,JSON.stringify(result));
    else if(["chat-back","chat-more"].includes(x.id)){assert.ok(["0px","auto"].includes(x.minHeight),JSON.stringify(x));if(scale===1)assert.ok(Math.abs(x.b.h-41.6)<.5,JSON.stringify(x));}
  }
  assert.deepEqual(requests,[]);
});
