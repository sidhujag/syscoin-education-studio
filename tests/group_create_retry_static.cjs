// Detached actual channel picker, intercepted local assets and synthetic receipts.
// The fake server records a creation whose receipt was lost; never call Studio.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const dialog=html.match(/<dialog id="group-picker"[\s\S]*?<\/dialog>/)[0],origin="https://channel.example.invalid";
let browser;before(async()=>{browser=process.env.STUDIO_STATIC_WEBKIT?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH})});after(()=>browser?.close());
for(const width of [320,1180])for(const mode of ["lost-network","lost-503","rejected","existing-add","close-unknown"])
test("Channel creation receipt · "+mode+" · "+width,async t=>{
  const p=await browser.newPage({viewport:{width,height:440},offline:!process.env.STUDIO_STATIC_WEBKIT,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const unexpected=[];
  await p.route("**/*",r=>{
    const u=new URL(r.request().url());
    if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:'<!doctype html><html><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><button id="new-group">New channel</button>'+dialog+'</html>'});
    if(u.origin===origin&&/^\/(style.css|groups.js|ui.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});
    unexpected.push(u.href);return r.abort();
  });
  await p.goto(origin);
  await p.evaluate(async mode=>{
    const {groups}=await import("/groups.js");
    const people=[{id:"sam",name:"Sam",role:"Independent agent",sector:"engineering",rank:"manager"},
      {id:"dara",name:"Dara",role:"Independent agent",sector:"engineering",rank:"staff",manager_id:"sam"}];
    window.calls=[];window.created=[];window.opened=[];window.refreshed=0;
    const unknown=["lost-network","lost-503","close-unknown"].includes(mode);
    const picker=groups({api:async(op,body)=>{
      calls.push({op,body:structuredClone(body)});
      const receipt=created.find(row=>row.request_id===body.request_id);
      if(receipt)return {group_id:receipt.id};
      if(calls.length===1){
        if(unknown)created.push({id:42,request_id:body.request_id,title:body.title,members:body.members});
        const error=Error(mode==="rejected"?"Name not accepted":"Temporarily unavailable");
        if(mode!=="lost-network")error.status=mode==="rejected"?400:503;
        throw error;
      }
      if(body.action==="create_group"){
        const id=42+created.length;created.push({id,request_id:body.request_id,title:body.title,members:body.members});
        return {group_id:id};
      }
      return {group_id:7,added:body.members.length};
    },state:()=>({version:17,members:people}),allowed:()=>true,
    session:()=>({fresh_until:Date.now()/1000+600}),opened:row=>opened.push(row),refresh:()=>refreshed++,confirmPeople:()=>false});
    picker.open(mode==="existing-add"?{id:7,title:"Existing group",revision:3,members:[],people:[]}:null);
  },mode);
  const title=p.locator("#group-name"),save=p.locator("#group-save"),notice=p.locator("#group-notice");
  const sam=p.getByRole("checkbox",{name:"Sam",exact:true}),dara=p.getByRole("checkbox",{name:"Dara",exact:true});
  if(mode!=="existing-add")await title.fill("Original channel");
  await sam.check();await save.press("Enter");await p.waitForFunction(()=>calls.length===1&&!document.getElementById("group-save").disabled);
  const observation=()=>p.evaluate(()=>({title:document.getElementById("group-name").value,readOnly:document.getElementById("group-name").readOnly,
    selections:[...document.querySelectorAll('#group-people input[type="checkbox"]')].map(el=>[el.ariaLabel,el.checked,el.disabled]),
    caption:document.getElementById("group-save").textContent,retryLabel:document.getElementById("group-save").ariaLabel,status:document.getElementById("group-notice").textContent,focus:document.activeElement.id}));
  const first=await observation();
  assert.equal(first.focus,"group-save");assert.ok(await save.isEnabled());
  if(mode==="close-unknown"){
    await p.locator("#group-close").press("Enter");await p.waitForFunction(()=>!document.getElementById("group-picker").open);
    assert.equal(await p.evaluate(()=>calls.length),1);
    await p.locator("#new-group").press("Enter");
    const fresh=await observation();
    assert.equal(fresh.readOnly,false);assert.equal(fresh.title,"");assert.equal(fresh.status,"");assert.ok(fresh.selections.every(item=>!item[1]&&!item[2]));
    assert.match(first.status,/may exist/i);assert.equal(first.caption,"Retry");assert.equal(first.retryLabel,"Retry original channel creation");assert.deepEqual(unexpected,[]);return;
  }
  if(mode!=="existing-add"){
    // A real keyboard edit, not an injected value, attempts a new title.
    await title.focus();await p.keyboard.press("Control+a");await p.keyboard.type("Changed channel");
  }
  // A physical click cannot change the retained reviewed membership while
  // the receipt is unresolved. Definite refusal and existing Add can edit.
  await dara.scrollIntoViewIfNeeded();const box=await dara.boundingBox();assert.ok(box);await p.mouse.click(box.x+box.width/2,box.y+box.height/2);
  const second=await observation();
  if(["lost-network","lost-503"].includes(mode)){
    // Keep search available for reviewing the existing choices, no write.
    await p.locator("#group-find").fill("Dara");
    const filtered=await observation();assert.equal(filtered.selections.length,1);
    await p.locator("#group-find").fill("");
  }
  await save.press("Enter");await p.waitForFunction(()=>!document.getElementById("group-picker").open);
  const result=await p.evaluate(()=>({calls,created,opened,refreshed}));
  console.log("GROUP_CREATE_RETRY",JSON.stringify({width,mode,first,second,result}));
  assert.equal(result.calls.length,2);assert.deepEqual(unexpected,[]);
  if(["lost-network","lost-503"].includes(mode)){
    assert.match(first.status,/may exist/i);assert.equal(first.caption,"Retry");assert.equal(first.retryLabel,"Retry original channel creation");assert.equal(first.readOnly,true);
    assert.ok(first.selections.every(item=>item[2]));assert.equal(second.title,"Original channel");
    assert.deepEqual(second.selections,first.selections);assert.deepEqual(result.calls[0],result.calls[1]);assert.equal(result.created.length,1);
    assert.deepEqual(result.created[0].members,["sam"]);assert.equal(result.opened[0].thread,"group:42");
  }else{
    assert.equal(first.readOnly,false);assert.equal(first.selections.find(item=>item[0]==="Dara")[2],false);
    assert.notEqual(result.calls[0].body.request_id,result.calls[1].body.request_id);
    assert.deepEqual(result.calls[1].body.members,["sam","dara"]);
    if(mode==="rejected"){
      assert.equal(result.created.length,1);assert.equal(result.created[0].title,"Changed channel");assert.equal(result.opened[0].thread,"group:42");
    }else{assert.equal(result.created.length,0);assert.equal(result.refreshed,1);}
  }
});
