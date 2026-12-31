// Literal Studio services panel only; no service, app, external data or actions.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const panel=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<section class="panel" id="service-health"[\s\S]*?<\/section>/)[0];
let browser;
before(async()=>{browser=process.env.STUDIO_STATIC_WEBKIT==="1"
  ?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const width of [280,320,480,768,1180])for(const height of [240,760])
for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test("Service heading · "+width+"x"+height+" text="+scale+" "+dir+" "+forcedColors,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell">'+panel+'</main></html>');
  assert.equal(await p.getByRole("heading",{name:"Studio services",exact:true}).count(),1);
  assert.equal(await p.locator("#heartbeat").innerText(),"Checking the Studio coordinator service…");
  const result=await p.evaluate(scale=>{
    const row=document.querySelector("#service-health>.row"),els=[...row.children];
    els.forEach(e=>e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px");
    const rect=e=>{const a=e.getBoundingClientRect();return {x:a.x,y:a.y,r:a.right,b:a.bottom,w:a.width,h:a.height};};
    // Font ascent/descent can extend beyond a short authored line box;
    // this regression checks horizontal word fragmentation, not ink height.
    const rb=rect(row),labels=els.map(e=>{
      const er=rect(e),n=e.firstChild;
      const words=[...n.textContent.matchAll(/\S+/gu)].map(m=>{
        const rs=[];for(let i=m.index;i<m.index+m[0].length;i++){
          const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);
          // At a wrap the preceding line can contribute a zero-width caret.
          // Check every character separately so none can mask a missing one.
          const boxes=[...r.getClientRects()].filter(q=>q.width>0&&q.height>0);
          if(boxes.length!==1)throw Error("Expected one visible character at offset "+i);
          rs.push(boxes[0]);
        }
        const c=e.cloneNode(false);c.removeAttribute("id");c.textContent=m[0];
        Object.assign(c.style,{position:"fixed",visibility:"hidden",width:"max-content",whiteSpace:"nowrap",padding:0,margin:0});
        row.append(c);const intrinsic=c.getBoundingClientRect().width;c.remove();
        return {word:m[0],lines:new Set(rs.map(q=>Math.round(q.y))).size,intrinsic,
          contained:rs.every(q=>q.left>=er.x-.6&&q.right<=er.r+.6&&q.left>=rb.x-.6&&q.right<=rb.r+.6)};
      });return {box:er,words};
    });
    return {row:rb,labels,doc:document.documentElement.scrollWidth-innerWidth,rowOverflow:row.scrollWidth-row.clientWidth};
  },scale);
  assert.ok(result.doc<=1&&result.rowOverflow<=1,JSON.stringify(result));
  for(const label of result.labels)for(const w of label.words)
    assert.ok(w.contained&&(w.lines===1||w.intrinsic>result.row.w+.6),JSON.stringify(result));
  if(scale===1&&width>=768){
    const [a,b]=result.labels.map(l=>l.box);
    assert.ok(Math.min(a.b,b.b)>Math.max(a.y,b.y),JSON.stringify(result));
  }
  assert.deepEqual(requests,[]);
});
