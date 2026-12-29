// Literal nested disclosure markup; inert fictional content; no operations.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
function authored(id){
  const tag=html.match(new RegExp('<details[^>]*id="'+id+'"[^>]*>'))[0];
  const summary=html.slice(html.indexOf(tag)+tag.length).match(/<summary>[\s\S]*?<\/summary>/)[0];
  return {tag:tag.replace(" hidden",""),summary};
}
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const width of [320,1180])for(const direction of ["ltr","rtl"])for(const mode of ["fine","coarse","hybrid-query-model"])test("Nested receipt disclosure "+width+" "+direction+" "+mode,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},hasTouch:mode==="coarse",offline:true,serviceWorkers:"block"});
  t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  const parent=authored("peers"),child=authored("peer-uses");
  // Chromium cannot emulate simultaneous pointer classes. Model CSS query
  // truth for fine primary + coarse secondary; real fine and coarse cases
  // above use unmodified CSS and actual browser media queries.
  const style=mode==="hybrid-query-model"?css.replaceAll("(pointer:coarse)","(min-width:99999px)").replaceAll("(any-pointer:coarse)","(min-width:0px)"):css;
  await page.setContent('<!doctype html><html dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+style+'</style><main class="shell"><section id="work-tools" class="panel">'+parent.tag.replace(/>$/," open>")+parent.summary+child.tag+child.summary+'<p>Fictional reading note.</p></details></details></section></main>');
  const r=await page.evaluate(()=>{
    const e=document.querySelector("#peer-uses>summary"),b=e.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2;
    const hit=(xx,yy)=>e.contains(document.elementFromPoint(xx,yy));
    return {display:getComputedStyle(e).display,w:b.width,h:b.height,hit:hit(x,y-21)&&hit(x,y+21),primary:matchMedia("(pointer:coarse)").matches,any:matchMedia("(any-pointer:coarse)").matches,overflow:document.documentElement.scrollWidth>innerWidth};
  });
  assert.equal(r.display,"list-item");assert.equal(r.overflow,false);assert.ok(r.w>=44);
  assert.equal(r.primary,mode==="coarse");assert.equal(r.any,mode==="coarse");
  if(mode==="fine")assert.ok(r.h<44,JSON.stringify(r));
  else assert.ok(r.h>=44&&r.hit,JSON.stringify(r));
  assert.deepEqual(requests,[]);
});
