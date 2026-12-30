// Detached fictional reply-strip presentation using the exact public icon
// construction and composer markup. No app mount, message or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=read("style.css"),html=read("index.html"),chat=read("chat.js"),ui=read("ui.js");
const clear=chat.match(/const clear=node\("button","icon"(?:,"(×)")?\);\s*(?:clear\.append\(pathIcon\("([^"]+)"\)\);\s*)?clear\.ariaLabel="([^"]+)";clear\.type="button";/);
assert.ok(clear&&Boolean(clear[1])!==Boolean(clear[2]));
assert.equal(clear[3],"Cancel reply");
const helper=ui.match(/export function pathIcon\(d\)\{[\s\S]*?\n\}/)[0].replace("export ","");
const head=html.slice(html.indexOf('<div class="chat-head">'),html.indexOf('<div id="chat-body">')).replace(/(<img) src="[^"]+"/g,"$1");
const start=html.indexOf('<form id="send">'),form=html.slice(start,html.indexOf("</form>",start)+7);
assert.ok(form.includes('<div id="quote" class="quote" hidden></div>'));
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const layouts=[[320,320,1],[320,320,2],[320,320,3],[320,180,3],[390,760,3],[1180,640,1],[1180,640,2],[1180,640,3]];
async function render(page,scale,dir){
 const words=dir==="ltr"?["Maya","Fictional excerpt"]:["مريم","نص مقتبس من رسالة"];
 await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="channel-chat">'+head+'<div id="chat-body"><section id="chat"><div id="messages" tabindex="-1">Fictional transcript</div>'+form+'</section></div></dialog></html>');
 await page.evaluate(({scale,words,clear,helper})=>{
  const d=document.querySelector("#detail"),strip=document.querySelector("#quote");
  document.querySelector("#person").textContent="Fictional channel";document.querySelector("#sector").textContent="Studio";
  document.querySelector("#draft").value="Example draft";
  const copy=document.createElement("span");copy.className="quoted";
  for(const [tag,value] of [["strong",words[0]],["span",words[1]]]){const el=document.createElement(tag);el.textContent=value;copy.append(el);}
  const b=document.createElement("button");b.type="button";b.className="icon";b.ariaLabel=clear[3];
  if(clear[2])b.append(Function(helper+"\nreturn pathIcon;")()(clear[2]));else b.textContent=clear[1];
  strip.append(copy,b);strip.hidden=false;d.showModal();document.activeElement?.blur();
  const nodes=[strip,...strip.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
  if(scale!==1)nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },{scale,words,clear,helper});
}
const context=page=>page.evaluate(()=>{
 const q=document.querySelector("#quote"),row=q.getBoundingClientRect(),b=q.querySelector(".icon"),copy=q.querySelector(".quoted");
 const relative=r=>[r.left-row.left,r.top-row.top,r.width,r.height];
 const details=[...copy.children].map(e=>{
  const n=e.firstChild,box=e.getBoundingClientRect(),ranges=[];let visible=0;
  for(let i=0;i<n.length;i++){const range=new Range();range.setStart(n,i);range.setEnd(n,i+1);const r=range.getBoundingClientRect();ranges.push(relative(r));if(r.width&&r.left>=box.left-.6&&r.right<=box.right+.6&&r.top>=box.top-.6&&r.bottom<=box.bottom+.6)visible++;}
  return {text:e.textContent,box:relative(box),ranges,visible};
 });
 return {row:[row.width,row.height],button:relative(b.getBoundingClientRect()),copy:relative(copy.getBoundingClientRect()),details,
  draft:{text:document.querySelector("#draft").value,box:relative(document.querySelector("#draft").getBoundingClientRect())},
  post:relative(document.querySelector("#post").getBoundingClientRect()),access:b.getAttribute("aria-label")};
});
async function hitTarget(button){
 await button.evaluate(e=>e.scrollIntoView({block:"center",inline:"nearest"}));
 return button.evaluate(e=>{const r=e.getBoundingClientRect(),d=document.querySelector("#detail").getBoundingClientRect(),clip=ancestor=>{
  const b=ancestor.getBoundingClientRect();return {left:b.left+ancestor.clientLeft,right:b.left+ancestor.clientLeft+ancestor.clientWidth,top:b.top+ancestor.clientTop,bottom:b.top+ancestor.clientTop+ancestor.clientHeight};
 };
 const p=clip(document.querySelector("#detail")),points=[[r.x+r.width/2,r.y+r.height/2],[r.x+r.width/2,r.top+3],[r.x+r.width/2,r.bottom-3],[r.left+3,r.y+r.height/2],[r.right-3,r.y+r.height/2]];
 return {size:[r.width,r.height],inside:r.left>=Math.max(0,p.left)-.6&&r.right<=Math.min(innerWidth,p.right)+.6&&r.top>=Math.max(0,p.top)-.6&&r.bottom<=Math.min(innerHeight,p.bottom)+.6,hit:points.every(([x,y])=>e.contains(document.elementFromPoint(x,y))),doc:document.documentElement.scrollWidth};
 });
}
async function paint(page,button){
 await button.evaluate(e=>e.scrollIntoView({block:"center",inline:"nearest"}));
 const r=await button.evaluate(e=>e.getBoundingClientRect().toJSON()),shot=()=>page.screenshot({animations:"disabled",caret:"hide",scale:"css"}),before=await shot();
 await button.evaluate(e=>{if(e.firstElementChild)e.firstElementChild.style.visibility="hidden";else e.style.setProperty("-webkit-text-fill-color","transparent","important");});
 const hidden=await shot();
 await button.evaluate(e=>{if(e.firstElementChild)e.firstElementChild.style.removeProperty("visibility");else e.style.removeProperty("-webkit-text-fill-color");});
 const ink=await rasterChange(page,before,hidden,r),restored=await rasterChange(page,await shot(),hidden,r);
 const contained=c=>c.sameSize&&!c.alphaChanged&&c.insideChanged>20&&c.insideMaxRGB>32&&c.outsideMaxRGB<32;
 assert.ok(contained(ink)&&contained(restored),JSON.stringify({ink,restored,r}));
}
for(const touch of [false,true])for(const [width,height,scale,forced] of [...layouts.map(x=>[...x,false]),[320,320,3,true]])
test("Quote cancel vector "+[width,height,scale,touch?"coarse":"fine",forced?"forced":"normal"].join(" "),async t=>{
 const page=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:touch,forcedColors:forced?"active":"none"});
 t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});t.after(()=>assert.deepEqual(requests,[]));
 assert.equal(await page.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),touch);
 for(const dir of ["ltr","rtl"]){
  await render(page,scale,dir);
  const cancel=page.getByRole("button",{name:"Cancel reply",exact:true});assert.equal(await cancel.count(),1);
  const actual=await context(page);assert.equal(actual.access,"Cancel reply");
  if(clear[2]){
   // Compare against the prior literal with the original implicit grid.
   // SVG paint may change, but the user's quote/draft and every rectangle
   // of the surrounding presentation must remain exactly as before.
   const undo=await page.addStyleTag({content:"#detail #quote .icon{grid-template:none}"});
   await cancel.evaluate(e=>{e.dataset.icon=e.innerHTML;e.textContent="×";});
   assert.deepEqual(await context(page),actual);
   await cancel.evaluate(e=>{e.innerHTML=e.dataset.icon;delete e.dataset.icon;});
   await undo.evaluate(e=>e.remove());assert.deepEqual(await context(page),actual);
   assert.equal(await cancel.locator("svg").getAttribute("aria-hidden"),"true");
   assert.equal(await cancel.locator("path").getAttribute("d"),clear[2]);
  }
  const hit=await hitTarget(cancel);
  assert.ok(hit.inside&&hit.hit&&hit.doc<=width&&(!touch||hit.size.every(v=>v>=44)),JSON.stringify({dir,hit}));
  // A native Tab away and back uses the preserved single Cancel reply
  // target. Neither key activates the fixture's inert composer controls.
  await cancel.focus();await page.keyboard.press("Tab");await page.keyboard.press("Shift+Tab");
  assert.ok(await cancel.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
  if(width===320&&height===320||width===320&&height===180&&scale===3||width===1180&&scale===3){
   await paint(page,cancel);
  }
  assert.equal(await page.locator("#draft").inputValue(),"Example draft");
 }
});
