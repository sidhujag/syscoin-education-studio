// Detached fictional department labels and real native keyboard/scroll layout.
// Exact static markup, CSS and fresh-Tab binding only; no app or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,".."),source=name=>fs.readFileSync(path.join(root,"portal",name),"utf8");
const index=source("index.html"),css=source("style.css"),app=source("app.js");
const toolbar=index.match(/<div class="row roster-toolbar">[\s\S]+?<\/div><\/div>/)[0];
const binding=app.match(/\/\/ A native Tab may stop on a sliver[\s\S]+?\n\}\);/)[0];
assert.ok(binding.includes('document.addEventListener("keydown"')&&!binding.includes("filterBreakpoint"));
const labels=["Everyone","Research","Learning","Design"];
const markup='<main class="shell"><section id="directory">'+toolbar+
  '<div id="roster-query"><div id="filters" class="segments" role="group" aria-label="Departments">'+
  labels.map((label,i)=>'<button type="button" aria-pressed="'+!i+'" data-group="'+(i?label:"")+'">'+label+'</button>').join("")+
  '</div></div></section></main>';
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function setup(t,width,scale,dir){
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>page.close());
  const requests=[];await page.route("**/*",route=>{requests.push(route.request().url());return route.abort()});
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await page.evaluate(({binding,scale})=>{
    const $=id=>document.getElementById(id);
    const ns=[...document.querySelectorAll("main,main *")],sizes=ns.map(n=>parseFloat(getComputedStyle(n).fontSize));
    ns.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");
    Function("$",binding)($);
    const strip=$("filters");window.sample=()=>{
      const active=document.activeElement,bounds=strip.getBoundingClientRect(),r=active.getBoundingClientRect();
      const range=document.createRange();range.selectNodeContents(active);
      const fragments=[...range.getClientRects()].filter(r=>r.width&&r.height);
      return {name:active.textContent,filter:active.parentElement===strip,
        left:r.left,right:r.right,start:bounds.left,end:bounds.right,raw:strip.scrollLeft,
        vertical:scrollY,visible:active.matches(":focus-visible"),hit:active.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)),
        text:fragments.every(r=>r.left>=bounds.left-.5&&r.right<=bounds.right+.5)};
    };
    $("find").focus({preventScroll:true});
  },{binding,scale});
  t.after(()=>assert.deepEqual(requests,[]));
  return page;
}
for(const [width,scale] of [[280,1],[320,1],[320,2],[480,2],[560,2],[561,2],[1180,1]])for(const dir of ["ltr","rtl"])
test("Native forward and reverse department Tab reveals complete label "+[width,scale,dir].join(" "),async t=>{
  const p=await setup(t,width,scale,dir);
  const observations=[];
  for(let i=0;i<6;i++){await p.keyboard.press("Tab");await p.evaluate(()=>new Promise(requestAnimationFrame));const s=await p.evaluate(()=>sample());if(s.filter)observations.push(s);}
  assert.equal(observations.length,4);
  for(let i=0;i<3;i++){await p.keyboard.press("Shift+Tab");await p.evaluate(()=>new Promise(requestAnimationFrame));observations.push(await p.evaluate(()=>sample()));}
  assert.deepEqual(observations.map(s=>s.name),[...labels,...labels.slice(0,-1).reverse()]);
  // Scrolling offsets and CSSOM scroll limits round independently. A
  // subpixel border clip at a saturated edge is acceptable; text is not.
  for(const s of observations)assert.ok(s.filter&&s.visible&&s.hit&&s.text&&s.left>=s.start-1&&s.right<=s.end+1,JSON.stringify(s));
  assert.ok(observations.every(s=>s.vertical===observations[0].vertical),"only the strip should move");
});
for(const dir of ["ltr","rtl"])test("Passive and synthetic focus do not reveal a deliberately clipped label "+dir,async t=>{
  const p=await setup(t,280,2,dir);
  const result=await p.evaluate(()=>{
    const strip=document.querySelector("#filters"),last=strip.lastElementChild;
    strip.scrollLeft=0;
    // Synthetic Tab before a passive exact-node replacement must not arm reveal.
    document.dispatchEvent(new KeyboardEvent("keydown",{key:"Tab",bubbles:true}));
    last.focus({preventScroll:true});
    const first=sample();
    const clone=last.cloneNode(true);last.replaceWith(clone);clone.focus({preventScroll:true});
    return {first,second:sample(),range:strip.scrollWidth-strip.clientWidth};
  });
  assert.ok(result.range>0&&result.first.filter&&result.second.filter);
  assert.deepEqual([result.first.raw,result.second.raw],[0,0]);
  assert.ok(!result.first.text&&!result.second.text,"the deliberately clipped control must not be automatically revealed");
});
for(const dir of ["ltr","rtl"])test("Newer native horizontal wheel survives passive replacement after Tab "+dir,async t=>{
  const p=await setup(t,320,2,dir);
  for(let i=0;i<6;i++)await p.keyboard.press("Tab");
  const focused=await p.evaluate(()=>sample());
  assert.equal(focused.name,"Design");
  assert.ok(Math.abs(focused.raw)>1&&focused.text,"fresh Tab must first reveal the label");
  const strip=await p.locator("#filters").boundingBox();
  await p.mouse.move(strip.x+strip.width/2,strip.y+strip.height/2);
  await p.mouse.wheel(dir==="rtl"?1000:-1000,0);
  await p.waitForFunction(()=>{
    const raw=sample().raw,now=performance.now();
    if(window.parked?.raw!==raw)window.parked={raw,since:now};
    return Math.abs(raw)<=1&&now-window.parked.since>=120;
  });
  const restored=await p.evaluate(()=>{
    const first=sample(),target=document.activeElement,clone=target.cloneNode(true);
    target.replaceWith(clone);clone.focus({preventScroll:true});
    return {first,second:sample()};
  });
  assert.equal(restored.first.name,"Design");
  assert.equal(restored.second.name,"Design");
  assert.equal(restored.first.raw,restored.second.raw);
  await p.evaluate(()=>new Promise(requestAnimationFrame));
  assert.equal((await p.evaluate(()=>sample())).raw,restored.first.raw);
  assert.ok(!restored.first.text&&!restored.second.text,"newer reader motion must not be undone");
});
