// Detached Inbox reader geometry and native glyphs only. No data, requests or action handlers.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),index=read("index.html"),source=read("inbox.js");
const markup=index.match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0];
assert.match(source,/node\("button","lineitem"\),copy=node\("span","copy"\)/);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const tab=reverse=>(process.platform==="darwin"&&useWebKit?"Alt+":"")+(reverse?"Shift+":"")+"Tab";
async function setup(t,requests,width,height,scale,dir,old=false){
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+(old?'#inbox-items{max-height:44dvh}':'')+'</style>'+markup+'</html>');
  await p.evaluate(scale=>{
    const modal=document.querySelector("dialog"),list=document.querySelector("#inbox-items");
    list.innerHTML=["Example name","Sample text"].map(s=>'<button type="button" class="lineitem"><span class="copy"><strong>'+s+'</strong><small>Fictional label</small></span><small class="count">9</small></button>').join("");
    const es=[modal,...modal.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");modal.showModal();
  },scale);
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
for(const dir of ["ltr","rtl"])test("Short enlarged Inbox focused reading ink "+dir,async t=>{
  const requests=[],p=await setup(t,requests,568,118,3,dir),a=await geometry(p,0);usable(a);
  assert.equal(a.glyph.length,1,"one authored name line");
  const shown=await ink(p,0);assert.ok(shown.count>0&&shown.miss===0);
  // Unclipped same-font reference; match subpixel raster phase rather than allowing lost strokes.
  const reference=await setup(t,requests,568,640,3,dir);
  await reference.locator("#inbox-items .lineitem strong").first().evaluate((e,prev)=>{
    e.scrollIntoView({block:"center",behavior:"instant"});const r=new Range();r.selectNodeContents(e);const q=r.getBoundingClientRect();
    e.style.transform="translate("+((prev[0]%1)-(q.x%1))+"px,"+((prev[1]%1)-(q.y%1))+"px)";
  },a.glyph[0]);
  const tall=await ink(reference,0);assert.ok(tall.count>0&&tall.miss===0);
  assert.equal(shown.count,tall.count,"full strong native glyph ink at focused compact row");
  assert.deepEqual(shown.mask,tall.mask,"same foreground pixels as unclipped reference");
  assert.ok(a.listH>=83,"reader retains one enlarged line plus the row inset");
  // The cap must not make the next native keyboard row less readable or steal its focus.
  const old=await setup(t,requests,568,118,3,dir,true);
  for(const page of [p,old]){await page.keyboard.press(tab(false));await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));usable(await geometry(page,1));}
  const next=await ink(p,1),prior=await ink(old,1);
  assert.ok(next.count>0&&next.miss===0&&next.count>=prior.count,JSON.stringify({next:next.count,prior:prior.count}));
  await p.keyboard.press(tab(true));usable(await geometry(p,0));
  assert.deepEqual(requests,[]);
});
for(const [width,height,scale] of [[320,180,1],[568,118,1],[768,640,1],[320,180,3],[390,640,2]])for(const dir of ["ltr","rtl"])
test("Inbox reader retains keyboard geometry "+[width,height,scale,dir].join(" "),async t=>{
  const requests=[],p=await setup(t,requests,width,height,scale,dir),first=await geometry(p,0);usable(first);
  if(scale===1){
    const old=await setup(t,requests,width,height,scale,dir,true),baseline=await geometry(old,0);usable(baseline);
    assert.ok(Math.abs(first.cap-height*.44)<.1,"ordinary cap unchanged");
    assert.deepEqual(first,baseline,"ordinary list and outer geometry unchanged");
  }
  await p.keyboard.press(tab(false));usable(await geometry(p,1));
  await p.keyboard.press(tab(true));usable(await geometry(p,0));
  assert.deepEqual(requests,[]);
});
