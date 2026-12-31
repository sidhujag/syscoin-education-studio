// Genuine reader motion during the exact neutral Knowledge loading handoff.
// All records, requests and results below are inert local fixture stand-ins.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const {test,before,after}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core"),portal=path.join(__dirname,"../portal");
const read=name=>fs.readFileSync(path.join(portal,name),"utf8"),css=read("style.css")+"\n"+read("knowledge.css"),markup=read("index.html").match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
const knowledge=process.env.STUDIO_KB_PARENT_JS?fs.readFileSync(process.env.STUDIO_KB_PARENT_JS,"utf8"):read("knowledge.js");
const a=knowledge.indexOf("  async function load("),b=knowledge.indexOf("  function filter(",a);assert.ok(a>=0&&b>a);
const loading=knowledge.slice(a,b);
const pending=loading.includes("identifyPending()")?knowledge.match(/^  function identifyPending\(\)[\s\S]*?^  }/m)[0]:"";
const load=pending+"\n"+loading,ui=read("ui.js");
const helpers=withReaderClientLeft(ui,["elementPlacement","watchReaderScroll","searchResultFocus","showProgress"].map(name=>ui.match(new RegExp("export function "+name+"[\\s\\S]*?\\n}\\n"))[0].replace("export ","")).join("\n"));
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
for(const dir of ["ltr","rtl"])for(const action of ["retry","paging"])for(const mode of ["wheel","stationary","newer"])
test(`Knowledge short header reader during ${action} · ${mode} ${dir}`,async t=>{
  const p=await browser.newPage({viewport:{width:568,height:118},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  let attempted=0;await p.route("**/*",route=>{attempted++;return route.abort();});
  await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style>${markup}`);
  await p.evaluate(({load,helpers,action})=>{
    const box=document.querySelector("#knowledge"),filters=document.querySelector("#knowledge-filters");
    for(const title of ["All","Tools & skills","Notes","Guides"]){const el=document.createElement("button");el.textContent=title;filters.append(el);}
    const els=[box,...box.querySelectorAll("*")].filter(el=>el instanceof HTMLElement),sizes=els.map(el=>parseFloat(getComputedStyle(el).fontSize));
    els.forEach((el,i)=>el.style.fontSize=sizes[i]*3+"px");
    new Function("action",`
      const $=id=>document.getElementById(id),node=(tag,cls,text)=>{const el=document.createElement(tag);el.className=cls;el.textContent=text||"";return el;};
      const box=$("knowledge"),search=$("knowledge-search"),list=$("knowledge-list"),scroll=$("knowledge-results"),status=$("knowledge-status"),more=$("knowledge-more"),issues=$("knowledge-issues"),first=node("button","","First results"),detail=$("knowledge-detail"),back=$("knowledge-back");
      const valid=()=>box.open,isDocked=()=>false,searchProblem=()=>"",searchText=()=>search.value,distinguishCards=()=>{},summary=()=>{},inspect=()=>{};
      const reset=()=>{list.replaceChildren();status.textContent="";more.hidden=first.hidden=true;};
      let read,key="",kind="",before="next",composing=false,readerTransfer,cursors=[],target=null,displayed=null;
      let resolve;const result=new Promise(r=>resolve=r),get=()=>result;window.finish=()=>resolve({items:[{key:"new"}],before:null,total:3});
      const card=item=>{const row=node("article","kb-entry"),button=node("button","kb-card");button.dataset.item=item.key;
        const title=node("strong","","Fictional item "+item.key);title.style.fontSize="48px";button.append(title);row.append(button);return row;};
      ${helpers}
      const resultFocus=searchResultFocus(search,()=>list.querySelector("[data-item]"),()=>read,"strong");
      ${load}
      let trigger=more;
      if(action==="retry"){
        // Exactly the first-page Retry location in load()'s error branch.
        status.textContent="Couldn’t load results. ";trigger=node("button","","Try again");trigger.style.fontSize="42px";status.append(trigger);
      }else{list.append(card({key:"one"}),card({key:"two"}));more.hidden=false;}
      box.showModal();trigger.focus();
      trigger.onclick=()=>{window.loading=action==="retry"?load(false,null,trigger):load(true);};
      window.measure=()=>({offsets:[box.scrollTop,scroll.parentElement.scrollTop,scroll.scrollTop],focus:document.activeElement.id||document.activeElement.dataset.item,
        header:box.querySelector(".kb-top").getBoundingClientRect().toJSON(),outerMax:box.scrollHeight-box.clientHeight,
        title:elementPlacement(list.querySelector('[data-item="new"] strong'))?.full});
    `)(action);
  },{load,helpers,action});
  const measure=()=>p.evaluate(()=>window.measure()),settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  await p.keyboard.press("Enter");await settle();const before=await measure();
  assert.equal(before.focus,"knowledge-status");assert.ok(before.outerMax>0&&before.offsets[0]>0,JSON.stringify(before));
  if(mode==="wheel"){
    await p.mouse.move(280,Math.max(2,Math.min(10,before.header.bottom/2)));await p.mouse.wheel(0,-300);
    await p.waitForFunction(()=>document.querySelector("#knowledge").scrollTop===0);await settle();
  }else if(mode==="newer"){
    for(let i=0;i<12&&(await measure()).focus!=="knowledge-close";i++)await p.keyboard.press("Shift+Tab");
    await settle();assert.equal((await measure()).focus,"knowledge-close");
  }
  const parked=await measure();
  if(mode==="wheel"){assert.equal(parked.focus,"knowledge-status");assert.equal(parked.offsets[0],0);assert.deepEqual(parked.offsets.slice(1),before.offsets.slice(1));}
  await p.evaluate(async()=>{window.finish();await window.loading;});await settle();
  const after=await measure();console.log("KNOWLEDGE_COMPACT_MOTION",JSON.stringify({dir,action,mode,before,parked,after}));
  assert.equal(after.focus,mode==="newer"?"knowledge-close":"new");
  if(mode!=="stationary")assert.deepEqual(after.offsets,parked.offsets);
  else if(action==="retry")assert.ok(after.title,JSON.stringify(after));
  assert.equal(attempted,0);
});
