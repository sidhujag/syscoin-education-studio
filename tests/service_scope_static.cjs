// Static authored Studio services definition list plus fictional long-token
// stress data only; no app, service operation, or external requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const panel=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<section class="panel" id="service-health"[\s\S]*?<\/section>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const cases=[];
for(const width of [320,760,761,800,900,1180])for(const scale of [1,2,3])
for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])cases.push({width,scale,dir,forcedColors,long:false});
for(const width of [761,800,900])for(const scale of [1,3])for(const dir of ["ltr","rtl"])cases.push({width,scale,dir,forcedColors:"none",long:true});
for(const {width,scale,dir,forcedColors,long} of cases)
test("Service definitions · "+width+" text="+scale+" "+dir+" "+forcedColors+(long?" long fictional tokens":""),async t=>{
  const p=await browser.newPage({viewport:{width,height:420},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell">'+panel+'</main></html>');
  assert.deepEqual(await p.locator("#service-health dt").allTextContents(),["Email","Google Calendar · Next 24 hours","Google Meet connector"]);
  assert.deepEqual(await p.locator("#service-health dd").evaluateAll(rows=>rows.map(e=>[e.id,e.innerText])),[
    ["mail-health","Mailboxes are managed privately by each agent."],
    ["invitation-health","Invitation status unavailable."],
    ["calendar-health","Meet connector status unavailable."]
  ]);
  const result=await p.evaluate(({scale,long})=>{
    const row=document.querySelector("#service-health>.scope"),cols=[...row.children],els=[...row.querySelectorAll("dt,dd")];
    const sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
    els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
    if(long)for(const [i,e] of els.entries())e.textContent=i%2?"F".repeat(80):"架空資料".repeat(20);
    const rect=e=>{const a=e.getBoundingClientRect();return {x:a.x,y:a.y,r:a.right,b:a.bottom,w:a.width,h:a.height};};
    const rb=rect(row),labels=els.map(e=>{
      const er=rect(e),n=e.firstChild;
      return [...n.textContent.matchAll(/\S+/gu)].map(m=>{
        const rs=[];for(let i=m.index;i<m.index+m[0].length;i++){
          const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);rs.push(...r.getClientRects());
        }
        const c=e.cloneNode(false);c.removeAttribute("id");c.textContent=m[0];
        Object.assign(c.style,{position:"fixed",visibility:"hidden",width:"max-content",whiteSpace:"nowrap",padding:0,margin:0});
        e.parentElement.append(c);const intrinsic=c.getBoundingClientRect().width;c.remove();
        return {word:m[0],positive:rs.length===m[0].length&&rs.every(q=>q.width>0&&q.height>0),lines:new Set(rs.map(q=>Math.round(q.y))).size,intrinsic,
          contained:rs.every(q=>q.left>=er.x-.6&&q.right<=er.r+.6&&q.left>=rb.x-.6&&q.right<=rb.r+.6)};
      });
    });
    return {row:rb,cols:cols.map(rect),words:labels.flat(),doc:document.documentElement.scrollWidth-innerWidth,overflow:row.scrollWidth-row.clientWidth};
  },{scale,long});
  assert.ok(result.doc<=1&&result.overflow<=1,JSON.stringify(result));
  for(const w of result.words)assert.ok(w.positive&&w.contained&&(long||w.lines===1||w.intrinsic>result.row.w+.6),JSON.stringify(result));
  if(width>=761&&scale===1&&!long){
    const [a,b,c]=result.cols;
    assert.ok(Math.abs(a.y-b.y)<1&&Math.abs(a.y-c.y)<1&&Math.abs(a.w-b.w)<1&&Math.abs(a.w-c.w)<1,JSON.stringify(result));
  }
  assert.deepEqual(requests,[]);
});
