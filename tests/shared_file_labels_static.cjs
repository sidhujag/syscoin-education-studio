// Actual Shared Files component with fictional local metadata and downloads.
// No application mount, real files, provider, or external requests.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const site="https://files.example.invalid";
for(const [width,dir] of [[320,"ltr"],[1180,"rtl"]])test("Shared Files exact download and reader labels at "+width+" "+dir,async t=>{
  const p=await browser.newPage({viewport:{width,height:900},offline:true,serviceWorkers:"block",acceptDownloads:true});
  t.after(()=>p.close());
  const requests=[];
  await p.route("**/*",route=>{
    const u=new URL(route.request().url());
    if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset=utf-8><link rel=stylesheet href="/style.css"><div id="side-shared"></div><dialog id="photo-view"><img id="photo-full"></dialog>'});
    if(u.origin===site&&/^\/(style.css|thread-files.js|media.js|ui.js)$/.test(u.pathname))
      return route.fulfill({path:path.join(__dirname,"../portal",u.pathname)});
    requests.push(u.href);return route.abort();
  });
  const rows=[[81,12,2],[80,12,1],[79,13,1]].map(([id,workId,version])=>
    ({id,member_id:"eng",created_at:1800000001,work:{id:workId,version,title:"Reading notes"}}));
  await p.goto(site+"/");
  await p.evaluate(async({rows,dir})=>{
    document.documentElement.dir=dir;
    const {threadFiles}=await import("/thread-files.js"),root=document.getElementById("side-shared");
    window.calls=[];
    const shelf=threadFiles({root,name:()=>"Sam",jump:()=>{},api:async(op,body,query)=>{
      calls.push([op,query]);
      if(op==="thread_files")return {thread:"dm:eng",category:query.includes("files")?"files":"media",items:query.includes("files")?rows:[],before:0};
      if(op==="briefing"){
        const row=rows.find(r=>query.endsWith(":"+r.id));
        return {message_id:row.id,work:{...row.work,body:("Fictional work "+row.work.id+" revision "+row.work.version+"\n").repeat(100)}};
      }
      throw Error(op);
    }});
    await shelf.open("dm:eng");
  },{rows,dir});
  await p.getByRole("tab",{name:"Files"}).click();
  for(const row of rows){
    const card=p.locator('.shelf-entry[data-event="'+row.id+'"]');
    await card.locator("summary").click();await card.locator(".shelf-save").waitFor();
    await card.locator(".shelf-document[role=region]").waitFor();
  }
  assert.deepEqual(await p.locator(".shelf-save").allTextContents(),rows.map(()=>"Download text"));
  const context=({work:w})=>w.title+" · Work #"+w.id+" · Revision "+w.version;
  assert.deepEqual(await p.locator(".shelf-save").evaluateAll(els=>els.map(e=>e.ariaLabel)),rows.map(row=>"Download text file · "+context(row)));
  assert.deepEqual(await p.locator(".shelf-document").evaluateAll(els=>els.map(e=>e.ariaLabel)),rows.map(row=>"Text for "+context(row)));
  for(const row of [rows[1],rows[2],rows[0]]){
    const button=p.getByRole("button",{name:"Download text file · "+context(row),exact:true}),
      reader=p.getByRole("region",{name:"Text for "+context(row),exact:true});
    assert.equal(await button.count(),1);assert.equal(await reader.count(),1);
    assert.match(await reader.textContent(),new RegExp("Fictional work "+row.work.id+" revision "+row.work.version));
    const downloading=p.waitForEvent("download");
    await button.focus();await p.keyboard.press("Enter");
    assert.equal((await downloading).suggestedFilename(),"work-"+row.work.id+"-v"+row.work.version+".txt");
  }
  assert.deepEqual(await p.evaluate(()=>calls),[
    ["thread_files","&member=dm%3Aeng&category=media"],["thread_files","&member=dm%3Aeng&category=files"],
    ...rows.map(row=>["briefing","&item=update:"+row.id])]);
  assert.deepEqual(requests,[]);
});
