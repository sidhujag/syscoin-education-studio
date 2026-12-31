// Actual Knowledge recovery and first-page controls with offline fictional read fixtures.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const dialog=html.match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0],origin="https://knowledge.example.invalid";
let browser;before(async()=>{browser=process.env.STUDIO_STATIC_WEBKIT?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
for(const [width,dir] of [[390,"ltr"],[1180,"rtl"]])for(const coarse of [false,true])for(const mode of ["list","detail","retired","first"])
test("Knowledge recovery touch "+width+" "+dir+" "+coarse+" "+mode,async t=>{
  const p=await browser.newPage({viewport:{width,height:760},hasTouch:coarse,offline:!process.env.STUDIO_STATIC_WEBKIT,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const unexpected=[];
  await p.route("**/*",r=>{
    const u=new URL(r.request().url());
    if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:'<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/knowledge.css"><button id="top-knowledge">Knowledge</button><button id="rail-knowledge" hidden></button><button id="open-knowledge" hidden></button><dialog id="detail"></dialog><div id="side-knowledge"></div>'+dialog+'</html>'});
    if(u.origin===origin&&/^\/(style.css|knowledge.css|knowledge.js|ui.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});
    unexpected.push(u.href);return r.abort();
  });
  await p.goto(origin);
  await p.evaluate(async mode=>{
    const {knowledge}=await import("/knowledge.js");
    const items=[0,1,2].map(i=>({key:"method:"+(100+i),kind:"method",title:"Fictional reference "+i,byline:"Reader",timestamp:1800000000,summary:"Fictional notes",scope:"Studio",status:"local",revision:1,body:"Fictional text",checks:0,uses:0,local_checks:0,local_uses:0,evidence:[],task_key:"task:1"}));
    window.calls=[];let refused=false;
    knowledge({api:async(op,body,q)=>{
      const params=new URLSearchParams(q),key=params.get("item"),before=params.get("before");
      calls.push([op,body,key,before]);
      if(!refused&&(mode==="list"&&!key||["detail","retired"].includes(mode)&&key)){
        refused=true;throw Object.assign(Error("Fictional refusal"),{status:mode==="retired"?404:503});
      }
      if(key)return {item:items.find(i=>i.key===key)};
      const i=before?Number(before):0;
      return {items:[items[i]],before:i<2?String(i+1):"",total:3,disputed:0};
    },allowed:()=>true,thread:()=>null,dock:()=>false,dismiss:()=>{},task:(id,back)=>{window.returnTask=back;return true;},showChat:()=>{},addCitation:()=>false});
  },mode);
  const activate=locator=>coarse?locator.tap():locator.click();
  await activate(p.locator("#top-knowledge"));
  const card=p.locator('[data-item="method:100"]');
  let action;
  if(mode==="list"){
    action=p.locator("#knowledge-status").getByRole("button",{name:"Try again",exact:true});
  }else if(mode==="first"){
    await card.waitFor();
    for(let i=1;i<=2;i++){
      await activate(p.locator("#knowledge-more"));await p.locator('[data-item="method:'+(100+i)+'"]').waitFor();
    }
    await activate(p.locator('[data-item="method:102"]'));
    await activate(p.locator("#knowledge-detail").getByRole("button",{name:"Open task",exact:true}));
    await p.waitForFunction(()=>!document.getElementById("knowledge").open&&typeof returnTask==="function");
    await p.evaluate(()=>returnTask(true));
    await p.locator("#knowledge-detail h3").waitFor();
    await activate(p.locator("#knowledge-back"));
    action=p.locator("#knowledge-results").getByRole("button",{name:"First results",exact:true});
  }else{
    await card.waitFor();await activate(card);
    action=p.locator("#knowledge-detail").getByRole("button",{name:mode==="retired"?"Refresh results":"Try again",exact:true});
  }
  await action.waitFor();await action.evaluate(e=>e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"}));
  const sample=await action.evaluate(e=>{
    const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,hit=(xx,yy)=>e.contains(document.elementFromPoint(xx,yy));
    return {width:r.width,height:r.height,coarse:matchMedia("(any-pointer:coarse)").matches,
      edges:[[x,y],[x,r.top+1],[x,r.bottom-1],[r.left+1,y],[r.right-1,y]].every(([xx,yy])=>hit(xx,yy)),
      footprint:[[x,y-21],[x,y+21],[x-21,y],[x+21,y]].every(([xx,yy])=>hit(xx,yy))};
  });
  assert.equal(sample.coarse,coarse);assert.ok(sample.edges,JSON.stringify(sample));
  if(coarse)assert.ok(sample.width>=44&&sample.height>=44&&sample.footprint,JSON.stringify(sample));
  else assert.ok(sample.height<44,JSON.stringify(sample));
  await activate(action);
  if(mode==="detail")await p.locator("#knowledge-detail h3").waitFor();
  else await card.waitFor();
  const calls=await p.evaluate(()=>window.calls);
  assert.ok(calls.every(([op,body])=>op==="knowledge"&&body===null));assert.deepEqual(unexpected,[]);
  if(mode==="list")assert.deepEqual(calls,Array(2).fill(["knowledge",null,null,null]));
  if(mode==="detail")assert.deepEqual(calls,[["knowledge",null,null,null],...Array(2).fill(["knowledge",null,"method:100",null])]);
  if(mode==="retired")assert.deepEqual(calls,[["knowledge",null,null,null],["knowledge",null,"method:100",null],["knowledge",null,null,null]]);
  if(mode==="first")assert.deepEqual(calls,[["knowledge",null,null,null],["knowledge",null,null,"1"],["knowledge",null,null,"2"],["knowledge",null,"method:102",null],["knowledge",null,null,"1"],["knowledge",null,null,"2"],["knowledge",null,"method:102",null],["knowledge",null,null,null]]);
});
