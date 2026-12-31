// Actual owner Channel settings titles, no live workspace or writes.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const dialog=html.match(/<dialog id="group-picker"[\s\S]*?<\/dialog>/)[0],origin="https://channel.example.invalid";
let browser;before(async()=>{browser=process.env.STUDIO_STATIC_WEBKIT?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const [authored,title] of [["ltr","Plan 2!"],["rtl","خطة 2؟"],["rtl","תכנון 2?"]])
test("Channel settings authored title direction "+width+" "+dir+" "+title,async t=>{
  const p=await browser.newPage({viewport:{width,height:760},offline:!process.env.STUDIO_STATIC_WEBKIT,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const unexpected=[];
  await p.route("**/*",r=>{
    const u=new URL(r.request().url());
    if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:'<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><button id="new-group">New channel</button>'+dialog+'</html>'});
    if(u.origin===origin&&/^\/(style.css|groups.js|ui.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});
    unexpected.push(u.href);return r.abort();
  });
  await p.goto(origin);
  await p.evaluate(async title=>{
    const {groups}=await import("/groups.js");
    window.calls=[];
    const picker=groups({api:async(...args)=>{calls.push(args);throw Error("Unexpected request");},
      state:()=>({version:1,members:[]}),allowed:()=>true,session:()=>({fresh_until:Date.now()/1000+600}),
      opened:()=>{},refresh:()=>{},confirmPeople:()=>false});
    picker.open({id:42,revision:1,title,members:[],people:[]});
    const close=document.getElementById("group-close");close.focus();
  },title);
  const heading=p.locator("#group-title");
  const result=await heading.evaluate((el,authored)=>{
    const text=el.firstChild,range=new Range();
    function glyphs(){
      const rows=[];
      for(let i=0;i<text.length;i++){
        if(/\s/.test(text.data[i]))continue;
        range.setStart(text,i);range.setEnd(text,i+1);
        const r=range.getBoundingClientRect();
        if(!r.width||!r.height)throw Error("Empty glyph "+i);
        let row=rows.find(row=>Math.abs(row.top-r.top)<1);
        if(!row)rows.push(row={top:r.top,chars:[]});
        row.chars.push({i,x:r.left+r.width/2});
      }
      return rows.sort((a,b)=>a.top-b.top).map(row=>row.chars.sort((a,b)=>a.x-b.x).map(g=>g.i));
    }
    const actual=glyphs(),style=el.getAttribute("style");
    el.style.setProperty("direction",authored,"important");
    el.style.setProperty("unicode-bidi","isolate","important");
    const reference=glyphs();
    if(style===null)el.removeAttribute("style");else el.setAttribute("style",style);
    const close=document.getElementById("group-close"),r=close.getBoundingClientRect();
    return {actual,reference,text:el.textContent,close:document.activeElement===close&&close.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
  },authored);
  assert.equal(result.text,title+" · Channel #42");
  assert.ok(result.close,"Close stays keyboard-focused and hittable");
  assert.deepEqual(result.actual,result.reference,JSON.stringify(result));
  await p.locator("#group-close").press("Enter");
  assert.equal(await p.locator("#group-picker").evaluate(el=>el.open),false);
  assert.deepEqual(await p.evaluate(()=>calls),[]);assert.deepEqual(unexpected,[]);
});
