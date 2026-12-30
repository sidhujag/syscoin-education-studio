// Detached fictional Knowledge card geometry and native hit tests; no app or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=["style","knowledge"].map(n=>fs.readFileSync(path.join(__dirname,"../portal",n+".css"),"utf8")).join("\n");
const icon='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5 5L8 8L11 5"></path></svg>';
const markup='<dialog id="knowledge" open><div class="kb-body"><div class="kb-browser"><div id="knowledge-results"><div id="knowledge-list"><article class="kb-entry"><button type="button" class="kb-card"><span class="kb-tags"><span class="kb-status">Reference</span><span class="kb-kind">Guide</span></span><strong>Fictional title</strong><span class="kb-summary">Neutral educational text.</span><span class="kb-meta">Fictional note</span></button><div class="kb-row"><button type="button">'+icon+'Evidence</button><button type="button">'+icon+'Source</button><button type="button" class="kb-cite">'+icon+'Copy</button></div><div class="kb-inline"></div></article></div></div></div></div></dialog>';
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,480,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])
test("Knowledge card logical labels and disjoint controls "+[width,scale,dir].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  if(scale===2)await p.evaluate(()=>{const ns=[...document.querySelectorAll(".kb-entry,.kb-entry *")],sizes=ns.map(e=>parseFloat(getComputedStyle(e).fontSize));ns.forEach((e,i)=>e.style.fontSize=sizes[i]*2+"px");});
  const actual=await p.evaluate(dir=>{
    const row=document.querySelector(".kb-row"),tags=document.querySelector(".kb-tags"),kind=document.querySelector(".kb-kind"),buttons=[...row.querySelectorAll("button")],first=buttons[0],second=buttons[1],last=buttons[2];
    const rect=e=>e.getBoundingClientRect(),r=rect(row),tag=rect(tags),k=rect(kind),boxes=buttons.map(rect);
    const startGap=(outer,inner)=>dir==="rtl"?outer.right-inner.right:inner.left-outer.left;
    const endGap=(outer,inner)=>dir==="rtl"?inner.left-outer.left:outer.right-inner.right;
    const hit=(element,fromEnd)=>{const b=rect(element),x=dir==="rtl"?(fromEnd?b.left+1:b.right-1):(fromEnd?b.right-1:b.left+1);return element.contains(document.elementFromPoint(x,b.top+b.height/2));};
    const overlap=(a,b)=>Math.max(0,Math.min(a.right,b.right)-Math.max(a.left,b.left))*Math.max(0,Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top));
    return {labels:buttons.map(b=>b.textContent),kind:kind.textContent,
      start:startGap(r,boxes[0]),kindEnd:endGap(tag,k),lastEnd:endGap(r,boxes[2]),
      overlaps:[overlap(boxes[0],boxes[1]),overlap(boxes[0],boxes[2]),overlap(boxes[1],boxes[2])],
      hits:[hit(first,true),hit(second,false),hit(last,true)],positive:boxes.every(b=>b.width>2&&b.height>0),
      rects:boxes.map(b=>({left:b.left,right:b.right,top:b.top,bottom:b.bottom}))};
  },dir);
  assert.deepEqual(actual.labels,["Evidence","Source","Copy"]);assert.equal(actual.kind,"Guide");
  assert.ok(actual.positive&&Math.abs(actual.start+5)<=.5&&Math.abs(actual.kindEnd)<=.5&&Math.abs(actual.lastEnd)<=.5,JSON.stringify(actual));
  assert.ok(actual.overlaps.every(n=>n<=.01),JSON.stringify(actual));
  assert.deepEqual(actual.hits,[true,true,true],JSON.stringify(actual));
  assert.deepEqual(requests,[]);
});
