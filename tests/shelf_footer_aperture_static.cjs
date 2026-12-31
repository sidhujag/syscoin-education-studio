// Detached fictional shelf footer shapes only: no app mount, file contents,
// download, playback, service, or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=read("style.css"),source=read("thread-files.js");
assert.match(source,/button\("shelf-save","↓"\)/);
assert.match(source,/b\.textContent="↓"/);
assert.match(source,/b\.textContent="↻"/);
assert.match(source,/node\("div","shelf-meta"\)/);
assert.match(source,/button\("shelf-jump",category==="media"\?day\(date\):when\)/);
assert.match(source,/dayOptions=\{day:"numeric",month:"short"\}/);
assert.match(source,/node\("div","shelf-list"\)/);
const examples=[["24 Dec","↓"],["24 Dec","↻"],["24. Dez.","↓"],["٢٤ ديسمبر","↻"],["12月24日","↓"],["30 Sep","↻"]];
const cards=examples.map(([date,symbol])=>'<article class="shelf-entry"><button type="button" class="preview" aria-label="Fictional preview"></button><div class="shelf-meta"><button type="button" class="shelf-jump" aria-label="Fictional date">'+date+'</button><button type="button" class="shelf-save" aria-label="Fictional symbol">'+symbol+'</button></div></article>').join("");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function render(page,width,scale,dir){
 await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main style="width:'+width+'px"><div class="thread-shelf"><div class="shelf-list" data-category="media">'+cards+'</div></div></main></html>');
 await page.evaluate(scale=>{
  const nodes=[...document.querySelectorAll(".thread-shelf,.thread-shelf *")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
  if(scale!==1)nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },scale);
}
const geometry=page=>page.evaluate(()=>{
 const list=document.querySelector(".shelf-list"),lb=list.getBoundingClientRect(),within=(r,b)=>r.left>=b.left-.6&&r.right<=b.right+.6&&r.top>=b.top-.6&&r.bottom<=b.bottom+.6;
 const relative=(r,b)=>[r.left-b.left,r.top-b.top,r.width,r.height],ranges=e=>{const q=new Range();q.selectNodeContents(e);return [...q.getClientRects()].filter(r=>r.width&&r.height);};
 return {width:list.clientWidth,scroll:list.scrollWidth,doc:document.documentElement.scrollWidth,tracks:getComputedStyle(list).gridTemplateColumns.split(" ").map(parseFloat),
 rows:[...list.querySelectorAll(".shelf-entry")].map(card=>{
  const b=card.getBoundingClientRect(),preview=card.firstElementChild,d=card.querySelector(".shelf-jump"),a=card.querySelector(".shelf-save"),dr=d.getBoundingClientRect(),ar=a.getBoundingClientRect(),date=ranges(d),glyph=ranges(a);
  return {card:relative(b,lb),preview:relative(preview.getBoundingClientRect(),b),date:relative(dr,b),action:relative(ar,b),text:d.textContent,symbol:a.textContent,
    dateLines:new Set(date.map(r=>Math.round(r.top*4)/4)).size,dateFull:date.length>0&&date.every(r=>within(r,dr)),
    glyphFull:glyph.length>0&&glyph.every(r=>within(r,ar)),inside:within(dr,b)&&within(ar,b)&&within(b,lb),
    separated:Math.min(dr.right,ar.right)<=Math.max(dr.left,ar.left)+.5||Math.min(dr.bottom,ar.bottom)<=Math.max(dr.top,ar.top)+.5};
 })};
});
const baseline=".shelf-list[data-category=media] .shelf-meta{flex-wrap:nowrap}.shelf-list[data-category=media] .shelf-jump{flex-basis:0%}.shelf-list[data-category=media] .shelf-save{width:30px;margin-inline-start:0}";
async function completeHits(page){
 return page.evaluate(()=>{
  let total=0,full=0,hit=0;
  for(const e of document.querySelectorAll(".shelf-jump,.shelf-save")){
   e.scrollIntoView({block:"center",inline:"nearest"});const rect=e.getBoundingClientRect(),q=new Range();q.selectNodeContents(e);
   for(const r of [...q.getClientRects()].filter(r=>r.width>0&&r.height>0)){
    total++;full+=Number(r.left>=Math.max(0,rect.left)-.6&&r.right<=Math.min(innerWidth,rect.right)+.6&&r.top>=Math.max(0,rect.top)-.6&&r.bottom<=Math.min(innerHeight,rect.bottom)+.6);
    hit+=Number(e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   }
  }
  return {total,full,hit};
 });
}
for(const touch of [false,true])for(const [width,scale] of [[240,1],[320,1],[390,1],[240,2],[320,2],[390,2],[240,3],[280,3],[300,3],[320,3],[390,3]])
test("Shelf footer aperture "+[width,scale,touch?"coarse":"fine"].join(" "),async t=>{
 const page=await browser.newPage({viewport:{width:Math.max(width,390),height:1000},offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:touch});
 t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});t.after(()=>assert.deepEqual(requests,[]));
 assert.equal(await page.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),touch);
 for(const dir of ["ltr","rtl"]){
  await render(page,width,scale,dir);
  const actual=await geometry(page),minimum=touch?96:88,columns=Math.max(1,Math.floor((width+6)/(Math.min(width,minimum)+6)));
  assert.deepEqual(actual.rows.map(r=>[r.text,r.symbol]),examples);
  assert.ok(actual.rows.every(r=>r.dateFull&&r.glyphFull&&r.inside&&r.separated),JSON.stringify({dir,actual}));
  assert.equal(actual.tracks.length,columns,JSON.stringify({dir,actual}));
  assert.ok(actual.width===actual.scroll&&actual.doc<=Math.max(width,390),JSON.stringify(actual));
  const previous=await page.addStyleTag({content:baseline}),old=await geometry(page);
  await previous.evaluate(e=>e.remove());
  assert.deepEqual(await geometry(page),actual);
  if(scale<=2)assert.deepEqual(actual,old,"Ordinary card, date and action geometry");
  else{
   assert.deepEqual(actual.tracks,old.tracks,"Text enlargement preserves gallery columns");
   assert.ok(actual.rows.every((r,i)=>r.dateLines<=old.rows[i].dateLines&&r.date[2]>=old.rows[i].date[2]-.5&&r.action[1]>=r.date[1]+r.date[3]-.5),JSON.stringify({dir,actual,old}));
   assert.ok(actual.rows.every(r=>r.action[2]>=48-.5),JSON.stringify(actual));
  }
  const hits=await completeHits(page);
  assert.ok(hits.total>0&&hits.full===hits.total&&hits.hit===hits.total,JSON.stringify({dir,hits}));
  // The native keyboard visit to each of the two symbol shapes is not an
  // activation and must remain inside its own action's visible hit target.
  for(const i of [0,1]){
   await page.locator(".shelf-jump").nth(i).focus();await page.keyboard.press("Tab");
   const focus=await page.locator(".shelf-save").nth(i).evaluate(e=>{const r=e.getBoundingClientRect();return {focus:document.activeElement===e&&e.matches(":focus-visible"),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
   assert.ok(focus.focus&&focus.hit,JSON.stringify({dir,i,focus}));
  }
  if(width===300&&scale===3){
   // Compare actual foreground pixels against the same control with only
   // its text hidden. A glyph can be fully laid out but painted onto the
   // adjacent column. Its own visible hit aperture must contain the ink.
   for(const i of [0,1]){
    const icon=page.locator(".shelf-save").nth(i);await icon.evaluate(e=>e.scrollIntoView({block:"center"}));
    const box=await icon.evaluate(e=>e.getBoundingClientRect().toJSON()),shot=()=>page.screenshot({animations:"disabled",caret:"hide",scale:"css"}),painted=await shot();
    await icon.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));const hidden=await shot();
    await icon.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"));
    const ink=await rasterChange(page,painted,hidden,box),restored=await rasterChange(page,await shot(),hidden,box);
    const contained=c=>c.sameSize&&!c.alphaChanged&&c.insideChanged>20&&c.insideMaxRGB>32&&c.outsideMaxRGB<32;
    assert.ok(contained(ink)&&contained(restored),JSON.stringify({dir,i,ink,restored}));
   }
  }
 }
});
