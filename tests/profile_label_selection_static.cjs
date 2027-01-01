// Exact inert profile display function; no profile read, session or action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(portal,"portraits.js"),"utf8");
const show=source.match(/  function show\(p\)\{[\s\S]*?\n  \}/)[0];
const paint=source.match(/export function paintPortrait\(el,key\)\{[\s\S]*?\n\}/)[0].replace("export function","function");
const script=name=>"data:text/javascript;base64,"+fs.readFileSync(path.join(portal,name)).toString("base64");
const engine=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
let browser;before(async()=>browser=await engine.launch(engine===chromium?{executablePath:process.env.CHROME_PATH}:{}));after(()=>browser?.close());
async function freshPage(t){
  const page=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await page.setContent("<!doctype html><main></main>");t.after(()=>assert.deepEqual(requests,[]));return page;
}
async function setup(t){
  const page=await freshPage(t);
  await page.evaluate(async ({show,paint,ui,images})=>{
    const {$,node,avatarInitials,elementPlacement}=await import(ui),{portraitImage,portraitStyle}=await import(images);
    // Same local caption tree as workspacePortraits; the inert change button
    // has no action, and no stylesheet references the portrait background.
    const profile=node("div","portrait-profile"),avatar=node("span","avatar"),caption=node("div"),name=node("strong"),agent=node("small"),change=node("button","","Change portrait");
    avatar.ariaHidden="true";caption.append(name,agent);profile.append(avatar,caption,change);profile.hidden=true;document.querySelector("main").append(profile);
    window.render=Function("$","profile","avatar","name","agent","change","portraitImage","portraitStyle","avatarInitials","elementPlacement","owner","let currentProfile;\n"+paint+show+"\nreturn show;")($,profile,avatar,name,agent,change,portraitImage,portraitStyle,avatarInitials,elementPlacement,()=>true);
    window.labels={name,agent};
    window.snapshot=()=>({hidden:profile.hidden,id:profile.dataset.id||null,name:name.textContent,agent:agent.textContent,initials:avatar.textContent,portrait:avatar.dataset.portrait||null,style:avatar.style.getPropertyValue("--portrait"),changeHidden:change.hidden});
    window.expected=p=>{
      const hidden=!(p?.appearance_managed||portraitImage(p?.portrait));
      if(hidden)return {hidden:true,id:null,name:"",agent:"",initials:"",portrait:null,style:"",changeHidden:change.hidden};
      const style=portraitStyle(p.portrait);
      return {hidden:false,id:p.id,name:p.name,agent:p.appearance_managed?(p.appearance_status||(p.portrait?"Agent-managed appearance":"Awaiting reviewed appearance")):"AI agent · "+p.id,
        initials:avatarInitials(p.name),portrait:style?p.portrait:null,style:style?style.backgroundImage+" "+style.backgroundPosition+" / "+style.backgroundSize+" no-repeat":"",changeHidden:!!p.appearance_managed};
    };
  },{show,paint,ui:script("ui.js"),images:script("portrait-image.js")});return page;
}

test("Identical passive profile display retains selected name and exact agent ID",async t=>{
  const page=await setup(t);
  const result=await page.evaluate(()=>{
    const p={id:"fictional-agent-17",name:"Fictional reader",portrait:"p01",appearance_managed:false};
    render(p);const {name,agent}=labels,n=name.firstChild,a=agent.firstChild,selection=getSelection(),states=[];
    const observer=new MutationObserver(()=>{});observer.observe(name,{childList:true});observer.observe(agent,{childList:true});
    for(const [target,start] of [[name,0],[agent,"AI agent · ".length]]){
      const range=new Range();range.setStart(target.firstChild,start);range.setEnd(target.firstChild,target.firstChild.length);
      selection.removeAllRanges();selection.addRange(range);const before=selection.toString();
      render({...p});render({...p});
      states.push({before,after:selection.toString(),identity:name.firstChild===n&&agent.firstChild===a,mutations:observer.takeRecords().length});
    }
    render({...p,id:"fictional-agent-18",name:"Other reader"});const changed=snapshot();
    observer.disconnect();return {states,changed};
  });
  assert.deepEqual(result.states,[{before:"Fictional reader",after:"Fictional reader",identity:true,mutations:0},
    {before:"fictional-agent-17",after:"fictional-agent-17",identity:true,mutations:0}]);
  assert.equal(result.changed.name,"Other reader");assert.equal(result.changed.agent,"AI agent · fictional-agent-18");
});

test("A managed profile awaiting a portrait keeps selected initials across refresh",async t=>{
  const page=await setup(t);
  assert.ok(await page.evaluate(()=>{
    const person={id:"fictional-agent",name:"Fictional reader",portrait:null,appearance_managed:true};
    render(person);
    const text=document.querySelector(".portrait-profile .avatar").firstChild,s=getSelection();
    s.setBaseAndExtent(text,text.length,text,0);
    render({...person});
    return text.isConnected&&s.anchorNode===text&&s.focusNode===text&&s.toString()===text.data;
  }));
});

test("Changed names, managed appearance and hidden reset retain exact prior display",async t=>{
  const page=await setup(t);
  const results=await page.evaluate(()=>{
    const variants=[{id:"fictional-a",name:"",portrait:"p01"},{id:"fictional-a",name:"École reader",portrait:"p02"},
      {id:"fictional-b",name:"Same name",portrait:"p02",appearance_managed:true},
      {id:"fictional-b",name:"Same name",portrait:null,appearance_managed:true},
      {id:"fictional-b",name:"Same name",portrait:null,appearance_managed:true,appearance_status:"Fictional appearance reviewed"},
      {id:"fictional-c",name:"Same name",portrait:"invalid"},null,
      {id:"fictional-d",name:"Same name",portrait:"p03"}];
    return variants.map(p=>{render(p);const actual=snapshot(),reference=expected(p);if(JSON.stringify(actual)!==JSON.stringify(reference))throw Error(JSON.stringify({p,actual,reference}));
      const {name,agent}=labels,a=name.firstChild,b=agent.firstChild,obs=new MutationObserver(()=>{});obs.observe(name,{childList:true});obs.observe(agent,{childList:true});
      render(p&&{...p});const same=name.firstChild===a&&agent.firstChild===b,mutations=obs.takeRecords().length;obs.disconnect();return {same,mutations};});
  });
  assert.equal(results.length,8);assert.ok(results.every(r=>r.same&&r.mutations===0),JSON.stringify(results));
});

const choice=source.slice(source.indexOf("  function showChoice(){"),source.indexOf("  function show(p){"));
const who=source.match(/  const who=id=>[^\n]+;/)[0];
async function choicePage(t){
  const page=await freshPage(t);
  await page.evaluate(async ({choice,who,paint,ui,images})=>{
    const {$,node,avatarInitials,elementPlacement}=await import(ui),{portraitStyle}=await import(images);
    const card=node("details","panel"),setup=node("div","portrait-setup"),row=node("div","portrait-row"),select=node("select"),
      thumb=node("span","avatar"),edit=node("button"),appearanceStatus=node("small");
    thumb.ariaHidden="true";row.append(thumb,select,edit,appearanceStatus);card.append(node("summary","","Portraits"),row);card.open=true;
    document.querySelector("main").append(setup,card);
    const data={owner_portrait:"p01",founder_pending:false,members:[{id:"fictional-agent",name:"Fictional reader",appearance_managed:true,portrait:null}]};
    const state=()=>data,owner=()=>true,member=id=>data.members.find(p=>p.id===id);
    // No portrait picker is open in this detached Settings row.
    const {update,showChoice}=Function("$","node","avatarInitials","elementPlacement","portraitStyle","card","setup","select","thumb","edit","appearanceStatus","state","owner","member","picker",
      paint+who+choice+";return {update,showChoice};")($,node,avatarInitials,elementPlacement,portraitStyle,card,setup,select,thumb,edit,appearanceStatus,state,owner,member,{update(){}});
    update();select.value="fictional-agent";showChoice();
    window.appearance={row:appearanceStatus,select,edit,data,update};
    window.choiceSnapshot=()=>({selected:select.value,status:appearanceStatus.textContent,statusHidden:appearanceStatus.hidden,editHidden:edit.hidden,edit:edit.textContent,portrait:thumb.dataset.portrait||null});
  },{choice,who,paint,ui:script("ui.js"),images:script("portrait-image.js")});return page;
}
test("Identical managed appearance status survives passive Settings refresh",async t=>{
  const page=await choicePage(t),result=await page.evaluate(()=>{
    const {row,select,data,update}=appearance,text=row.firstChild,option=select.selectedOptions[0],selection=getSelection(),range=new Range();
    range.selectNodeContents(row);selection.removeAllRanges();selection.addRange(range);const before=selection.toString();
    const observer=new MutationObserver(()=>{});observer.observe(row,{childList:true});
    for(let i=0;i<12;i++){data.members[0]={...data.members[0],working:i%2===0};update();}
    const after={text:selection.toString(),same:row.firstChild===text,option:select.selectedOptions[0]===option,mutations:observer.takeRecords().length};
    observer.disconnect();return {before,after,display:choiceSnapshot()};
  });
  assert.deepEqual(result,{before:"Awaiting reviewed appearance",after:{text:"Awaiting reviewed appearance",same:true,option:true,mutations:0},
    display:{selected:"fictional-agent",status:"Awaiting reviewed appearance",statusHidden:false,editHidden:true,edit:"Choose portrait",portrait:null}});
});
test("Changed Settings appearance, portrait and managed visibility retain their exact display",async t=>{
  const page=await choicePage(t),result=await page.evaluate(()=>{
    const {row,data,update}=appearance,observer=new MutationObserver(()=>{});observer.observe(row,{childList:true});
    const variants=[{appearance_status:"Fictional appearance reviewed"},{appearance_status:"",portrait:"p02"},
      {appearance_managed:false},{appearance_managed:true,portrait:null}];
    const out=[];for(const fields of variants){data.members[0]={...data.members[0],...fields};update();const count=observer.takeRecords().length,node=row.firstChild;
      update();out.push({display:choiceSnapshot(),changed:count,unchanged:observer.takeRecords().length,same:row.firstChild===node});}
    observer.disconnect();return out;
  });
  const display=(status,portrait,managed)=>({selected:"fictional-agent",status,statusHidden:!managed,editHidden:managed,edit:portrait?"Change portrait":"Choose portrait",portrait});
  assert.deepEqual(result,[
    {display:display("Fictional appearance reviewed",null,true),changed:1,unchanged:0,same:true},
    {display:display("Agent-managed appearance","p02",true),changed:1,unchanged:0,same:true},
    {display:display("Agent-managed appearance","p02",false),changed:0,unchanged:0,same:true},
    {display:display("Awaiting reviewed appearance",null,true),changed:1,unchanged:0,same:true}
  ]);
});
