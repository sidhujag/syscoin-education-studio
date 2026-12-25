// Offline fictional label geometry only. No app, media, links, navigation,
// file access, actions or handlers. Use native CSS and inert controls.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const labels=["Sep 1","Sep 2"],accessible=s=>"Fictional date "+s;
const tile=(s,id)=>'<article class="shelf-entry"><div class="shelf-meta"><button type="button" class="shelf-jump" id="'+id+'" aria-label="'+accessible(s)+'" title="'+accessible(s)+'">'+s+'</button><button type="button" class="shelf-save" disabled tabindex="-1" aria-hidden="true">·</button></div></article>';
for(const {width,coarse,scale} of [
  ...[[88,false],[96,true]].flatMap(([width,coarse])=>[1,2].map(scale=>({width,coarse,scale}))),
  {width:130,coarse:false,scale:2},{width:146,coarse:true,scale:2}
])test("Passive media date labels at "+width+"px coarse="+coarse+" text="+scale,async t=>{
  const page=await browser.newPage({viewport:{width:320,height:240},hasTouch:coarse,offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const requests=[];await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><section class="thread-shelf" style="width:'+width+'px;margin:20px"><div class="shelf-list" data-category="media">'+tile(labels[0],"date1")+tile(labels[1],"date2")+'</div></section></body></html>');
  await page.evaluate(scale=>{
    window.fixtureClicks=0;document.addEventListener("click",()=>fixtureClicks++);
    const nodes=[...document.querySelectorAll(".shelf-meta button")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  assert.equal(await page.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
  const one=page.locator("#date1"),two=page.locator("#date2");
  const measure=loc=>loc.evaluate(e=>{
    const r=e.getBoundingClientRect(),sib=e.nextElementSibling.getBoundingClientRect(),range=new Range();
    range.selectNodeContents(e);
    const parts=[...range.getClientRects()].filter(x=>x.width&&x.height);
    return {text:e.textContent,label:e.getAttribute("aria-label"),title:e.title,box:r.toJSON(),sibling:sib.toJSON(),tile:e.closest(".shelf-entry").getBoundingClientRect().toJSON(),lines:parts.length,
      glyphsVisible:parts.length>0&&parts.every(q=>q.left>=r.left-.5&&q.right<=r.right+.5&&q.top>=r.top-.5&&q.bottom<=r.bottom+.5&&e.contains(document.elementFromPoint(q.left+q.width/2,q.top+q.height/2))),
      hit:e===document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)};
  });
  const original=await measure(one),other=await measure(two);
  for(const [m,label] of [[original,labels[0]],[other,labels[1]]]){
    assert.equal(m.label,accessible(label));assert.equal(m.title,accessible(label));assert.equal(m.text,label);assert.ok(m.hit);
    assert.equal(m.tile.width,width);assert.ok(m.box.right<=m.sibling.left);
    if(scale===1)assert.equal(m.lines,1,"ordinary compact date remains one line");
    if(coarse)assert.ok(m.box.width>=44&&m.box.height>=44&&m.sibling.width>=44&&m.sibling.height>=44);
  }
  assert.ok((await one.ariaSnapshot()).includes(accessible(labels[0])));assert.ok((await two.ariaSnapshot()).includes(accessible(labels[1])));
  const image=loc=>loc.screenshot({animations:"disabled",caret:"hide",scale:"css"});
  const a=await image(one);
  // Same native button and location, differing fictional day. A screenshot
  // must not be identical; exact restore is the stability control.
  await one.evaluate((e,{label,name})=>{e.textContent=label;e.setAttribute("aria-label",name);e.title=name;},{label:labels[1],name:accessible(labels[1])});
  const b=await image(one),mutated=await measure(one);
  assert.deepEqual(mutated.box,original.box);assert.equal(mutated.label,accessible(labels[1]));
  assert.ok((await one.ariaSnapshot()).includes(accessible(labels[1])));
  assert.notDeepEqual(a,b,"Different fictional dates must be visibly distinguishable");
  assert.ok(original.glyphsVisible&&other.glyphsVisible&&mutated.glyphsVisible,"Full date glyphs remain visible");
  await one.evaluate((e,{label,name})=>{e.textContent=label;e.setAttribute("aria-label",name);e.title=name;},{label:labels[0],name:accessible(labels[0])});
  assert.deepEqual(await image(one),a,"Restored label must produce identical pixels");
  // Inert fixture verifies natural focus without activating either label.
  await page.keyboard.press("Tab");assert.ok(await one.evaluate(e=>document.activeElement===e));
  await page.keyboard.press("Tab");assert.ok(await two.evaluate(e=>document.activeElement===e));
  assert.equal(await page.evaluate(()=>fixtureClicks),0);assert.deepEqual(requests,[]);
});
