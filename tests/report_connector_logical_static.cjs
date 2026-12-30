// Detached report-tree artwork only; fictional layout labels, no records or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),source=read("app.js");
assert.match(source,/node\("div","report-branch"\)/);
assert.match(source,/node\("div","report-list"\)/);
assert.match(source,/replace\("branches",directReports\(first\.id\)\.map\(p=>reportBranch/);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser,page;const requests=[];
before(async()=>{
  browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH});
  page=await browser.newPage({offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
});
after(()=>browser?.close());
const card=label=>'<div class="person"><span class="copy"><strong>'+label+'</strong><small>Example</small></span></div>';
const markup=operating=>'<main class="shell"><section id="directory" class="'+(operating?"team-operating":"")+'"><section class="map" id="team-map"><div id="root">'+card("Example A")+'</div><div id="branches"><div class="report-branch" id="first">'+card("Example B")+'<details class="report-tree" open><summary class="report-summary">Example group</summary><div class="report-list"><div class="report-branch" id="nested">'+card("Example C")+'</div></div></details></div></div></section></section></main>';
const geometry=()=>page.locator(".report-branch").evaluateAll(es=>es.map(e=>{
  const a=e.getBoundingClientRect(),b=e.parentElement.getBoundingClientRect(),s=getComputedStyle(e,"::before"),p=getComputedStyle(e.parentElement);
  return {id:e.id,branch:[a.left,a.right,a.top,a.bottom],parent:[b.left,b.right,b.top,b.bottom],before:{left:s.left,right:s.right,w:parseFloat(s.width),top:parseFloat(s.top)},border:[parseFloat(p.borderLeftWidth),parseFloat(p.borderRightWidth)]};
}));
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const operating of [false,true])
test("Native report connectors follow logical start "+[width,scale,dir,operating].join(" "),async()=>{
  requests.length=0;await page.setViewportSize({width,height:760});
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'.probe::before{background:transparent!important}</style>'+markup(operating)+'</html>');
  await page.evaluate(scale=>{
    const es=[...document.querySelectorAll("main,main *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
  },scale);
  const g=await geometry();assert.equal(g.length,2);
  const shown=await page.screenshot({scale:"css",animations:"disabled"});
  await page.locator(".report-branch").evaluateAll(es=>es.forEach(e=>e.classList.add("probe")));
  let blank;try{blank=await page.screenshot({scale:"css",animations:"disabled"})}finally{
    await page.locator(".report-branch").evaluateAll(es=>es.forEach(e=>e.classList.remove("probe")));
  }
  // Isolate the native one-pixel connectors, including the actual adjacent
  // vertical border. Only the pseudo-element background is hidden.
  const actual=await page.evaluate(async({urls,geometry,dir,operating})=>{
    const decode=async u=>{const im=new Image();im.src=u;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data}};
    const [a,b]=await Promise.all(urls.map(decode));
    if(a.w!==b.w||a.h!==b.h)return [];
    const rgb=(x,y)=>Array.from(a.d.slice((y*a.w+x)*4,(y*a.w+x)*4+3));
    return geometry.map(g=>{
      const [l,r,top]=g.branch,w=g.before.w,wantedY=top+g.before.top,byRow=new Map();
      // Inspect either edge, so a painted connector on the wrong physical
      // side is explicitly observed rather than assumed from computed CSS.
      for(let y=Math.max(0,Math.floor(wantedY)-1);y<=Math.min(a.h-1,Math.ceil(wantedY)+1);y++){
        const xs=[];
        for(let x=0;x<a.w;x++){
          if(!((x>=l-w-2&&x<=l+w+2)||(x>=r-w-2&&x<=r+w+2)))continue;
          const k=(y*a.w+x)*4;
          if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[k+j]-b.d[k+j])))>=24)xs.push(x);
        }
        if(xs.length)byRow.set(y,xs);
      }
      const best=[...byRow].sort((a,b)=>b[1].length-a[1].length)[0];if(!best)return {count:0};
      const [y,xs]=best,lo=Math.min(...xs),hi=Math.max(...xs),sample=rgb(xs[Math.floor(xs.length/2)],y);
      const root=operating&&g.id==="first",neighbor=dir==="ltr"?lo-1:hi+1;
      return {count:xs.length,x:[lo,hi],y,sample,adjacent:root?null:neighbor>=0&&neighbor<a.w?rgb(neighbor,y):null};
    });
  },{urls:[shown,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),geometry:g,dir,operating});
  assert.equal(actual.length,g.length);
  for(const [i,b] of g.entries()){
    const [left,right,top]=b.branch,w=b.before.w,root=operating&&b.id==="first";
    const expected=dir==="ltr"?(root?left:left-w):(root?right-w:right);
    const a=actual[i];assert.ok(a.count>=w-1&&Math.abs(a.x[0]-expected)<=1&&Math.abs(a.x[1]+1-(expected+w))<=1,JSON.stringify({b,a,expected}));
    assert.ok(Math.abs(a.y-(top+b.before.top))<=1,JSON.stringify({b,a}));
    if(!root){
      assert.ok(a.adjacent&&Math.max(...a.sample.map((v,i)=>Math.abs(v-a.adjacent[i])))<=8,"actual connector joins painted vertical border "+JSON.stringify({b,a}));
    }
  }
  // The operating profile and LTR previously painted correctly. Restore the
  // original physical rules in-place and retain exact unaffected geometry.
  if(operating||dir==="ltr"){
    const old=await page.addStyleTag({content:".report-branch::before{inset-inline-start:auto;left:calc(-1 * var(--tree-indent))} #directory.team-operating .report-branch::before{left:auto;inset-inline-start:calc(-1 * var(--tree-indent));top:28px} #directory.team-operating #branches>.report-branch::before{inset-inline-start:0}"});
    try{assert.deepEqual(await geometry(),g)}finally{await old.evaluate(e=>e.remove())}
  }
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
  assert.deepEqual(requests,[]);
});
