// Exact inert profile display function; no profile read, session or action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(portal,"portraits.js"),"utf8");
const show=source.match(/  function show\(p\)\{[\s\S]*?\n  \}/)[0];
const paint=source.match(/export function paintPortrait\(el,key\)\{[\s\S]*?\n\}/)[0].replace("export function","function");
const script=name=>"data:text/javascript;base64,"+fs.readFileSync(path.join(portal,name)).toString("base64");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function setup(t){
  const page=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await page.setContent("<!doctype html><main></main>");t.after(()=>assert.deepEqual(requests,[]));
  await page.evaluate(async ({show,paint,ui,images})=>{
    const {node,avatarInitials}=await import(ui),{portraitImage,portraitStyle}=await import(images);
    // Same local caption tree as workspacePortraits; the inert change button
    // has no action, and no stylesheet references the portrait background.
    const profile=node("div","portrait-profile"),avatar=node("span","avatar"),caption=node("div"),name=node("strong"),agent=node("small"),change=node("button","","Change portrait");
    avatar.ariaHidden="true";caption.append(name,agent);profile.append(avatar,caption,change);profile.hidden=true;document.querySelector("main").append(profile);
    window.render=Function("profile","avatar","name","agent","change","portraitImage","portraitStyle","avatarInitials","owner",paint+show+"\nreturn show;")(profile,avatar,name,agent,change,portraitImage,portraitStyle,avatarInitials,()=>true);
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
