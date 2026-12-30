// Detached Inbox reader geometry and native glyphs only. No data, requests or action handlers.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),index=read("index.html"),source=read("inbox.js");
const focusBinding=source.match(/  \/\/ A fresh keyboard traversal of an oversized Inbox row[\s\S]*?(?=  \/\/ An offscreen keyboard selection)/)?.[0]||"";
const markup=index.match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0];
assert.match(source,/node\("button","lineitem"\),copy=node\("span","copy"\)/);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const tab=reverse=>(process.platform==="darwin"&&useWebKit?"Alt+":"")+(reverse?"Shift+":"")+"Tab";
async function setup(t,requests,width,height,scale,dir,withoutFocus=false){
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await p.evaluate(scale=>{
    const modal=document.querySelector("dialog"),list=document.querySelector("#inbox-items");
    list.innerHTML=["Example name","Sample text"].map(s=>'<button type="button" class="lineitem"><span class="copy"><strong>'+s+'</strong><small>Fictional label</small></span><small class="count">9</small></button>').join("");
    const es=[modal,...modal.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");modal.showModal();
  },scale);
  if(!withoutFocus&&focusBinding)await p.evaluate(code=>{const dialog=document.querySelector('dialog'),list=document.querySelector('#inbox-items');Function('dialog','list',code)(dialog,list)},source.slice(source.indexOf('  function scrollBounds(box){'),source.indexOf('  function fullyVisible(target){'))+source.slice(source.indexOf('  function readingClip(){'),source.indexOf('  // A fresh keyboard traversal'))+focusBinding);
  const close=p.locator("#inbox-close");
  await close.focus();await close.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  await p.keyboard.press(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  return p;
}
async function geometry(p,nth){
  return p.locator("#inbox-items .lineitem").nth(nth).evaluate(e=>{
    const list=e.closest("#inbox-items"),dialog=list.closest("dialog"),a=list.getBoundingClientRect(),b=dialog.getBoundingClientRect(),r=e.getBoundingClientRect(),strong=e.querySelector("strong"),range=new Range();range.selectNodeContents(strong);
    const port={top:Math.max(a.top+list.clientTop,b.top+dialog.clientTop,0),bottom:Math.min(a.top+list.clientTop+list.clientHeight,b.top+dialog.clientTop+dialog.clientHeight,innerHeight),
      left:Math.max(a.left+list.clientLeft,b.left+dialog.clientLeft,0),right:Math.min(a.left+list.clientLeft+list.clientWidth,b.left+dialog.clientLeft+dialog.clientWidth,innerWidth)};
    const top=Math.max(port.top,r.top),bottom=Math.min(port.bottom,r.bottom),left=Math.max(port.left,r.left),right=Math.min(port.right,r.right);
    return {focus:e===document.activeElement&&e.matches(":focus-visible"),hit:top<bottom&&left<right&&e.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)),
      row:[r.x,r.y,r.width,r.height],glyph:[...range.getClientRects()].filter(x=>x.width&&x.height).map(x=>[x.x,x.y,x.width,x.height]),
      listH:list.clientHeight,dialogH:dialog.clientHeight,cap:parseFloat(getComputedStyle(list).maxHeight),
      scroll:[list.scrollTop,dialog.scrollTop],limit:[Math.max(0,list.scrollHeight-list.clientHeight),Math.max(0,dialog.scrollHeight-dialog.clientHeight)],
      wide:list.scrollWidth>list.clientWidth||dialog.scrollWidth>dialog.clientWidth,port};
  });
}
function usable(g){
  assert.ok(g.focus&&g.hit&&!g.wide,JSON.stringify(g));
  assert.ok(g.scroll.every((x,i)=>x>=-.5&&x<=g.limit[i]+.5),JSON.stringify(g));
}
async function ink(p,nth){
  const strong=p.locator("#inbox-items .lineitem").nth(nth).locator("strong"),shot=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"});
  const shown=await shot();await strong.evaluate(e=>e.style.color="transparent");let blank;
  try{blank=await shot()}finally{await strong.evaluate(e=>e.style.removeProperty("color"))}
  return p.evaluate(async({urls,nth})=>{
    const decode=async u=>{const im=new Image();im.src=u;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data}};
    const [a,b]=await Promise.all(urls.map(decode));if(a.w!==b.w||a.h!==b.h)return {count:0};
    const row=document.querySelectorAll("#inbox-items .lineitem")[nth],pixels=[];let miss=0;
    for(let i=0;i<a.d.length;i+=4)if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[i+j]-b.d[i+j])))>=48){
      const x=i/4%a.w,y=Math.floor(i/4/a.w);pixels.push([x,y]);if(!row.contains(document.elementFromPoint(x+.5,y+.5)))miss++;
    }
    if(!pixels.length)return {count:0,miss,mask:[]};
    const left=Math.min(...pixels.map(x=>x[0])),top=Math.min(...pixels.map(x=>x[1]));
    return {count:pixels.length,miss,mask:pixels.map(([x,y])=>[x-left,y-top])};
  },{urls:[shown,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),nth});
}
for(const dir of ['ltr','rtl'])test('Candidate second focus geometry '+dir,async t=>{
 const requests=[],p=await setup(t,requests,568,118,3,dir),a=await geometry(p,0);usable(a);
 const full=g=>g.glyph[0][1]>=g.port.top-.5&&g.glyph[0][1]+g.glyph[0][3]<=g.port.bottom+.5;
 assert.ok(full(a),JSON.stringify(a));
 await p.keyboard.press(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const b=await geometry(p,1);usable(b);console.log('SECOND_CANDIDATE',JSON.stringify({dir,a,b}));assert.ok(full(b),JSON.stringify(b));
 await p.keyboard.press(tab(true));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const c=await geometry(p,0);usable(c);assert.ok(full(c),JSON.stringify(c));
 await p.keyboard.down(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const before=await geometry(p,1),list=await p.locator('#inbox-items').boundingBox();await p.mouse.move(list.x+list.width/2,Math.max(1,Math.min(117,list.y+list.height/2)));await p.mouse.wheel(0,55);await p.waitForTimeout(200);const parked=await geometry(p,1);await p.keyboard.up(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const after=await geometry(p,1);console.log('PARK_CANDIDATE',JSON.stringify({dir,before,parked,after}));assert.ok(parked.focus&&after.focus);assert.notDeepEqual(parked.scroll,before.scroll);assert.deepEqual(parked.scroll,after.scroll);assert.deepEqual(requests,[]);
});

for(const dir of ['ltr','rtl'])test('Candidate complete second ink '+dir,async t=>{
 const requests=[],p=await setup(t,requests,568,118,3,dir),tall=await setup(t,requests,568,640,3,dir);
 const second=async page=>{await page.keyboard.press(tab(false));await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const g=await geometry(page,1);usable(g);return g};
 const g=await second(p),reference=await second(tall);assert.ok(g.glyph[0][1]>=g.port.top-.5&&g.glyph[0][1]+g.glyph[0][3]<=g.port.bottom+.5,JSON.stringify(g));
 await tall.locator('#inbox-items .lineitem strong').nth(1).evaluate((e,prev)=>{e.scrollIntoView({block:'center',behavior:'instant'});const r=new Range();r.selectNodeContents(e);const q=r.getBoundingClientRect();e.style.transform='translate('+((prev[0]%1)-(q.x%1))+'px,'+((prev[1]%1)-(q.y%1))+'px)'},g.glyph[0]);
 const cur=await ink(p,1),ref=await ink(tall,1);console.log('CANDIDATE_INK',JSON.stringify({dir,g,current:cur.count,ref:ref.count,miss:[cur.miss,ref.miss]}));assert.ok(cur.count>0&&cur.miss===0&&ref.miss===0);assert.deepEqual(cur.mask,ref.mask);assert.deepEqual(requests,[]);
});
for(const dir of ['ltr','rtl'])test('Candidate ordinary focus exact parity '+dir,async t=>{
 const requests=[],old=await setup(t,requests,568,118,1,dir,true),cur=await setup(t,requests,568,118,1,dir);
 for(let i=0;i<3;i++){const nth=i===1?1:0,a=await geometry(old,nth),b=await geometry(cur,nth);usable(a);usable(b);assert.deepEqual(a,b);if(i<2)for(const p of [old,cur]){await p.keyboard.press(tab(i===1));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));}}
 assert.deepEqual(requests,[]);
});

for(const dir of ['ltr','rtl'])test('Candidate newer exact focus retires held Tab '+dir,async t=>{
 const requests=[],p=await setup(t,requests,568,118,3,dir);await p.keyboard.down(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const g=await geometry(p,1);usable(g);
 await p.locator('#inbox-items .lineitem').nth(1).evaluate(e=>{const fresh=e.cloneNode(true);e.replaceWith(fresh);fresh.focus({preventScroll:true});});
 const before=await geometry(p,1);await p.keyboard.up(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const after=await geometry(p,1);assert.ok(before.focus&&after.focus);assert.deepEqual(before.scroll,after.scroll);assert.deepEqual(requests,[]);
});
for(const dir of ['ltr','rtl'])test('Candidate pointer owns a held Tab row '+dir,async t=>{
 const requests=[],p=await setup(t,requests,568,118,3,dir);await p.keyboard.down(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const before=await geometry(p,1);usable(before);
 const pt={x:(Math.max(before.row[0],before.port.left)+Math.min(before.row[0]+before.row[2],before.port.right))/2,y:(Math.max(before.row[1],before.port.top)+Math.min(before.row[1]+before.row[3],before.port.bottom))/2};
 assert.ok(await p.evaluate(pt=>document.querySelectorAll('#inbox-items .lineitem')[1].contains(document.elementFromPoint(pt.x,pt.y)),pt));
 await p.mouse.click(pt.x,pt.y);const parked=await geometry(p,1);
 await p.keyboard.up(tab(false));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const after=await geometry(p,1);
 console.log('POINTER_TAB',JSON.stringify({dir,before,parked,after}));assert.deepEqual(after.scroll,parked.scroll);assert.deepEqual(requests,[]);
});
