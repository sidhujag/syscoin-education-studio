// Detached native Community disclosure labels only; no project records or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),source=read("community.js"),ui=read("ui.js");
const section=source.match(/function section\(title(?:,authored=false(?:,marker)?)?\)\{[\s\S]*?\n}/)?.[0];
const projectCall=source.match(/const box=section\(p\.label(?:,true(?:,projectNames\.get\(p\.id\)\?\.marker)?)?\);/)?.[0];
const fixedCall=source.match(/section\(project\?"Invite one more viewer":"Start an opt-in project"\)/)?.[0];
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)?.[0]?.replace(/^export /,"");
assert.ok(section&&projectCall&&fixedCall&&node,"exact neutral label constructors");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser,page;const requests=[];
before(async()=>{
  browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH});
  page=await browser.newPage({offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
});
after(()=>browser?.close());
const titles={
  ar:{short:"مثال قصير!",long:"نص تعليمي مع أمثلة أخرى. ".repeat(3)+"مثال قصير!"},
  en:{short:"Short sample!",long:"Fictional example with neutral notes. ".repeat(3)+"Short sample!"}
};
async function geometry(summary){
  return summary.evaluate(e=>{
    const text=e.firstChild.nodeType===3?e.firstChild:e.firstChild.firstChild,b=e.getBoundingClientRect(),r=new Range(),all=new Range();
    all.selectNodeContents(text);const rects=[...all.getClientRects()].filter(x=>x.width&&x.height);
    const lines=[];for(const q of rects)if(!lines.some(y=>Math.abs(y-q.y)<1))lines.push(q.y);
    function at(i){r.setStart(text,i);r.setEnd(text,i+1);const q=r.getBoundingClientRect();return [q.x,q.y,q.width,q.height]}
    return {text:e.textContent,dir:getComputedStyle(e).direction,box:[b.x,b.y,b.width,b.height],lines:lines.length,
      inside:rects.every(q=>q.left>=Math.max(0,b.left)-.5&&q.right<=Math.min(innerWidth,b.right)+.5),
      punct:at(text.length-1),prior:at(text.length-2),focus:e===document.activeElement&&e.matches(":focus-visible"),
      hit:e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),scroll:document.documentElement.scrollWidth};
  });
}
async function marker(summary){
  const shot=()=>page.screenshot({scale:"css",animations:"disabled"});
  const shown=await shot();await summary.evaluate(e=>e.classList.add("hide-marker"));let blank;
  try{blank=await shot()}finally{await summary.evaluate(e=>e.classList.remove("hide-marker"))}
  return page.evaluate(async urls=>{
    const dec=async u=>{const im=new Image();im.src=u;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data}};
    const [a,b]=await Promise.all(urls.map(dec));if(a.w!==b.w||a.h!==b.h)return [];
    const pixels=[];for(let i=0;i<a.d.length;i+=4)if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[i+j]-b.d[i+j])))>=32)pixels.push([i/4%a.w,Math.floor(i/4/a.w)]);
    return pixels;
  },[shown,blank].map(b=>"data:image/png;base64,"+b.toString("base64")));
}
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const lang of ["ar","en"])for(const length of ["short","long"])
test("Community authored disclosure punctuation "+[width,scale,dir,lang,length].join(" "),async()=>{
  requests.length=0;await page.setViewportSize({width,height:640});
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' .hide-marker::marker{color:transparent!important}</style><main class="shell"><details id="community" class="panel learn" open><summary>Community projects</summary><div id="community-panel" class="initiative"></div></details></main></html>');
  const title=titles[lang][length];
  // Execute only the neutral actual constructor and exact authored call.
  await page.addScriptTag({content:"(()=>{"+node+"\n"+section+"\nconst p={id:\"fictional\",label:"+JSON.stringify(title)+"},projectNames=new Map();"+projectCall+'box.dataset.project="fictional";const panel=document.querySelector("#community-panel");panel.append(box,section("Invite one more viewer"),section("Start an opt-in project"));})();'});
  await page.evaluate(scale=>{
    const es=[document.querySelector("#community"),...document.querySelectorAll("#community *")],sizes=es.map(x=>parseFloat(getComputedStyle(x).fontSize));
    es.forEach((x,i)=>x.style.fontSize=sizes[i]*scale+"px");
  },scale);
  const summary=page.locator("#community-panel>[data-project]>summary");
  await summary.focus();await summary.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  const g=await geometry(summary);
  assert.equal(g.text,title);assert.equal(g.dir,dir);
  assert.ok(g.focus&&g.hit&&g.inside&&g.scroll===width,JSON.stringify(g));
  assert.ok(Math.abs(g.punct[1]-g.prior[1])<=1&&(lang==="ar"?g.punct[0]<g.prior[0]:g.punct[0]>g.prior[0]),"authored terminal punctuation is on its native reading end "+JSON.stringify(g));
  assert.ok(await summary.evaluate((e,lang)=>e.children.length===1&&e.firstElementChild.tagName==="BDI"&&getComputedStyle(e.firstElementChild).direction===(lang==="ar"?"rtl":"ltr"),lang));
  if(width===320&&scale===2&&length==="long")assert.ok(g.lines>1,"actual native wrapping");
  const paint=width===320&&(dir==="ltr"?lang==="ar":lang==="en");
  const isolatedMarker=paint?await marker(summary):null;
  // Restore the previous raw text as a geometry-only control, preserving
  // the native summary and the actual BDI object for the restoration.
  await summary.evaluate(e=>{e._neutralLabel=e.firstElementChild;e.replaceChildren(e.textContent)});
  const raw=await geometry(summary),rawMarker=paint?await marker(summary):null;
  await summary.evaluate(e=>{e.replaceChildren(e._neutralLabel);delete e._neutralLabel});
  assert.deepEqual(g.box,raw.box);assert.equal(g.lines,raw.lines);assert.equal(g.text,raw.text);
  if(paint){
    assert.ok(isolatedMarker.length>0,"positive native disclosure marker");
    assert.deepEqual(isolatedMarker,rawMarker,"native marker artwork stays in the same UI position");
  }
  const fixed=page.locator("#community-panel>details:not([data-project])>summary");
  assert.deepEqual(await fixed.evaluateAll(es=>es.map(e=>({text:e.textContent,raw:e.childNodes.length===1&&e.firstChild.nodeType===3}))),[
    {text:"Invite one more viewer",raw:true},{text:"Start an opt-in project",raw:true}
  ]);
  await page.keyboard.press("Space");assert.ok(await summary.evaluate(e=>e.parentElement.open&&e===document.activeElement));
  await page.keyboard.press("Space");assert.ok(await summary.evaluate(e=>!e.parentElement.open&&e===document.activeElement));
  assert.equal(await summary.textContent(),title);assert.deepEqual(requests,[]);
});
