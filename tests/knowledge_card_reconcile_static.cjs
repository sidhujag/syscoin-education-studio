// Exact detached Knowledge card presentation; no records, action handlers or API.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(portal,"knowledge.js"),"utf8");
const display=source.slice(source.indexOf("  const cardLabels="),source.indexOf("  function resolved("));
const icons=source.slice(source.indexOf("const icons="),source.indexOf("// A citation"));
const content=source.slice(source.indexOf("function badge("),source.indexOf("function evidence("));
const labels=source.match(/const kindName=.*?;/)[0]+source.match(/const visibleGuideTitle=.*?;/)[0]+source.match(/  const revision=item=>[\s\S]*?;/)[0];
const moduleURL="data:text/javascript;base64,"+fs.readFileSync(path.join(portal,"ui.js")).toString("base64");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function setup(t){
  const page=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const requests=[];await page.route("**/*",route=>{requests.push(route.request().url());return route.abort()});
  await page.setContent("<!doctype html><main></main>");t.after(()=>assert.deepEqual(requests,[]));
  await page.evaluate(async ({moduleURL,display,icons,content,labels})=>{
    const {node,pathIcon,line,calendarDate,memberDisplayName,evidenceLabel,inReview,releaseUsage,identitySuffixes,authoredDisplayName}=await import(moduleURL);
    const list=document.querySelector("main"),queries=list.querySelectorAll.bind(list);
    let sweeps=0;list.querySelectorAll=selector=>{if(selector===".kb-card[data-item]")sweeps++;return queries(selector);};
    const {present,distinguishCards}=Function("list","node","pathIcon","line","calendarDate","memberDisplayName","evidenceLabel","inReview","releaseUsage","identitySuffixes","authoredDisplayName",
      'const kind="",total=0,disputes=0,summary=()=>{};'+labels+icons+content+display+";return {present,distinguishCards};")
      (list,node,pathIcon,line,calendarDate,memberDisplayName,evidenceLabel,inReview,releaseUsage,identitySuffixes,authoredDisplayName);
    const entries=new Map();
    window.make=(id,title="Sample "+id,summary="Fictional caption")=>({id:"note:"+id,title,summary,kind:"note",status:"local",byline:"Example",timestamp:0});
    window.appendPage=items=>{
      const page=items.map(item=>{
        const entry=node("article","kb-entry"),card=node("button","kb-card"),row=node("div","kb-row");
        card.dataset.item=item.id;present(card,item);
        const destination=node("button","","Details");destination.dataset.destination="";row.append(destination,node("button","","Copy"));entry.append(card,row);
        entries.set(item.id,{entry,card});return entry;
      });list.append(...page);distinguishCards();
    };
    window.update=(id,item)=>present(entries.get(id).card,item);
    window.reorder=ids=>{list.append(...ids.map(id=>entries.get(id).entry));distinguishCards();};
    window.snapshot=()=>[...queries(".kb-card[data-item]")].map(card=>({id:card.dataset.item,title:card.querySelector("strong").textContent,
      marker:card.querySelector(".kb-identity")?.textContent||null,labels:[...card.parentElement.querySelectorAll(".kb-row button")].map(b=>b.getAttribute("aria-label"))}));
    window.getSweeps=()=>sweeps;window.getCard=id=>entries.get(id).card;
  },{moduleURL,display,icons,content,labels});return page;
}

test("Unchanged card refresh does not rescan retained Knowledge results or replace selected text",async t=>{
  const page=await setup(t),r=await page.evaluate(()=>{
    const items=Array.from({length:100},(_,i)=>make(i+1,i%20===0?"Same title":undefined));
    appendPage(items.slice(0,50));appendPage(items.slice(50));const before=snapshot(),sweeps=getSweeps();
    const card=getCard("note:1"),title=card.querySelector("strong").firstChild,marker=card.querySelector(".kb-identity").firstChild;
    const range=new Range();range.selectNodeContents(title);const selection=getSelection();selection.removeAllRanges();selection.addRange(range);
    const selected=selection.toString(),observer=new MutationObserver(()=>{});observer.observe(document.querySelector("main"),{subtree:true,attributes:true,attributeFilter:["aria-label"],characterData:true,childList:true});
    for(const item of items)update(item.id,{...item});const records=observer.takeRecords().length;observer.disconnect();
    return {same:JSON.stringify(before)===JSON.stringify(snapshot()),sweeps:getSweeps()-sweeps,records,selected,after:selection.toString(),
      identity:card.querySelector("strong").firstChild===title&&card.querySelector(".kb-identity").firstChild===marker};
  });
  assert.deepEqual(r,{same:true,sweeps:0,records:0,selected:"Same title",after:"Same title",identity:true});
});

test("Pages, changed captions, reordered collisions and removed cards retain exact visual and accessible marks",async t=>{
  const page=await setup(t),r=await page.evaluate(()=>{
    const a=make(1,"École"),b=make(2,"E\u0301cole"),c=make(3,"Unique"),d=make(4,"École");
    const stages=[];appendPage([a,c]);stages.push(snapshot());
    appendPage([b,d]);stages.push(snapshot());
    reorder([d.id,c.id,b.id,a.id]);stages.push(snapshot());
    update(c.id,{...c,title:"École"});stages.push(snapshot());
    update(c.id,c);stages.push(snapshot());
    update(d.id,null);update(b.id,null);stages.push(snapshot());
    return stages;
  });
  const plain=(id,title)=>({id:"note:"+id,title,marker:null,labels:[null,null]});
  const marked=(id,title)=>({...plain(id,title),marker:" · note:"+id,labels:["Details · note:"+id,"Copy · note:"+id]});
  const a=plain(1,"École"),b=marked(2,"E\u0301cole"),c=plain(3,"Unique"),d=marked(4,"École"),am=marked(1,"École");
  assert.deepEqual(r,[[a,c],[am,c,b,d],[d,c,b,am],[d,marked(3,"École"),b,am],[d,c,b,am],[c,a]]);
});

test("Changed summaries update the reader without rescanning unrelated identity labels",async t=>{
  const page=await setup(t),r=await page.evaluate(()=>{
    const items=Array.from({length:100},(_,i)=>make(i+1,i%12===0?"Comparable title":undefined));
    for(let i=0;i<items.length;i+=20)appendPage(items.slice(i,i+20));
    const before=snapshot(),sweeps=getSweeps();
    for(let i=0;i<items.length;i++)update(items[i].id,{...items[i],summary:"Current summary "+i});
    return {sweeps:getSweeps()-sweeps,same:JSON.stringify(snapshot())===JSON.stringify(before),
      summaries:items.map(item=>getCard(item.id).querySelector(".kb-summary").textContent)};
  });
  assert.deepEqual(r,{sweeps:0,same:true,summaries:Array.from({length:100},(_,i)=>"Current summary "+i)});
});

test("Identity and destination changes still reconcile complete collision labels",async t=>{
 const p=await setup(t),result=await p.evaluate(()=>{
  const a={...make(1,"Comparable title"),release:"peer:1:1",kind:"tool",state:"approved",revision:1,checks:1,uses:0},b={...a,id:"note:2",release:"peer:2:1"};
  appendPage([a,b]);const stages=[];
  const sample=label=>stages.push({label,marks:snapshot().map(r=>r.marker),actions:snapshot().map(r=>r.labels),sweeps:getSweeps()});
  sample("base");
  for(const [label,fields] of [["summary",{summary:"Changed summary"}],["title",{title:"Different"}],["byline",{byline:"Another member"}],["date",{timestamp:1800000000}],["status",{status:"checked"}],["revision",{revision:2}],["usage",{checks:2}],["kind",{skill:true}],["destination",{source:"https://example.invalid"}]]){
    update(b.id,{...b,...fields});sample(label);update(b.id,b);sample(label+" restored");
  }
  update(b.id,null);sample("removed");return stages;
 });
 const base=result[0];assert.deepEqual(base.marks,[" · note:1"," · note:2"]);
 for(const r of result){
  if(r.label==="removed")assert.deepEqual(r.marks,[null]);
  else if(["title","byline","date","status","revision","usage","kind"].includes(r.label))assert.deepEqual(r.marks,[null,null],r.label);
  else assert.deepEqual(r.marks,base.marks,r.label);
  if(r.label==="destination")assert.deepEqual(r.actions[1],["Source · note:2","Copy · note:2"]);
 }
  for(let i=1;i<result.length;i++){
    const delta=result[i].sweeps-result[i-1].sweeps;
    assert.equal(delta,result[i].label.startsWith("summary")?0:1,result[i].label);
  }
});
