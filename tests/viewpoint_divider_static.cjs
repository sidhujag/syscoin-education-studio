// Passive Goals and reflections separator, using fictional reading markup only.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const css=["style","participants","knowledge","portraits","call-media","stage"].map(name=>
  fs.readFileSync(path.join(__dirname,"../portal",name+".css"),"utf8")).join("\n");
const titles=["Fictional first note","Fictional second note"];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,860])for(const scale of [1,2])for(const forcedColors of ["none","active"])
  test(`Learning note divider at ${width}px ${scale}x ${forcedColors}`,async t=>{
    const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",forcedColors});
    t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
    await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section class="panel" id="recent"><details class="learning" open><summary>Goals and reflections</summary>'+titles.map(title=>'<article class="viewpoint"><strong>'+title+'</strong><p>Fictional reading paragraph.</p><small>Fictional source</small></article>').join("")+'</details></section></main>');
    await p.evaluate(scale=>{const nodes=[...document.querySelectorAll(".learning summary,.viewpoint *")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");},scale);
    const rows=await p.locator(".viewpoint").evaluateAll(nodes=>nodes.map(n=>{const s=getComputedStyle(n),ref=document.createElement("div");ref.style.borderBottom="1px solid var(--hair)";n.append(ref);const color=getComputedStyle(ref).borderBottomColor;ref.remove();return {title:n.querySelector("strong").textContent,width:s.borderBottomWidth,style:s.borderBottomStyle,color:s.borderBottomColor,reference:color,fit:n.scrollWidth<=n.clientWidth+1};}));
    assert.deepEqual(rows.map(r=>r.title),titles);
    for(const row of rows){assert.equal(row.width,"1px");assert.equal(row.style,"solid");assert.equal(row.color,row.reference);assert.ok(row.fit);}
    assert.deepEqual(requests,[]);
  });
