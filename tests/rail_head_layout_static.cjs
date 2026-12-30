// Native passive Chats header: exact authored markup/CSS and local logo, no app or activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8"),markup=fs.readFileSync(path.resolve(__dirname,"../portal/index.html"),"utf8"),logo=fs.readFileSync(path.resolve(__dirname,"../portal/syscoin.svg"));
const head=markup.slice(markup.indexOf('<div class="row rail-head">'),markup.indexOf('<div class="rail-find">'));
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,568,860,960,1180])for(const scale of (width<860?[1,3]:[1,2,3]))for(const dir of ["ltr","rtl"])test("Chats rail header controls "+width+" "+scale+" "+dir,async t=>{
 const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block"});t.after(()=>p.close());const requests=[],url="https://fixture.example.invalid/";
 await p.route("**/*",r=>{if(r.request().url()===url)return r.fulfill({contentType:"text/html",body:'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="'+(width<860?"rail-only":"with-rail")+'"><aside id="chat-rail" aria-label="Chats">'+head+'</aside><div class="chat-head"></div><section id="chat-body"></section></dialog>'});if(r.request().url()===url+"syscoin.svg")return r.fulfill({contentType:"image/svg+xml",body:logo});requests.push(r.request().url());return r.abort();});
 await p.goto(url);await p.evaluate(({dir,scale})=>{document.documentElement.dir=dir;const a=document.querySelector("#chat-rail"),nodes=[a,...a.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));document.querySelector("#detail").showModal();},{dir,scale});
 await p.locator("#rail-home img").evaluate(e=>e.decode());
 const measure=()=>p.evaluate(()=>{
  const rail=document.querySelector("#chat-rail"),box=rail.getBoundingClientRect(),head=document.querySelector(".rail-head");
  const clip={left:box.left+rail.clientLeft,right:box.left+rail.clientLeft+rail.clientWidth,top:box.top+rail.clientTop,bottom:box.top+rail.clientTop+rail.clientHeight};
  const inside=(r,b)=>r.width>0&&r.height>0&&r.left>=b.left-.5&&r.right<=b.right+.5&&r.top>=b.top-.5&&r.bottom<=b.bottom+.5;
  function inspect(id){
   const el=document.getElementById(id),r=el.getBoundingClientRect(),label=el.querySelector("span"),icon=el.querySelector("img,svg"),ir=icon.getBoundingClientRect(),style=getComputedStyle(label);
   const glyphs=[],n=label.firstChild;if(n?.nodeType===Node.TEXT_NODE)for(const m of n.data.matchAll(/\S/gu)){const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const g=range.getBoundingClientRect();glyphs.push({full:inside(g,r)&&inside(g,clip),hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),y:g.top});}
   const hidden=style.display==="none"||style.clipPath!=="none";
   return {rect:r.toJSON(),whole:inside(r,clip),hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),focused:el===document.activeElement,focusVisible:el.matches(":focus-visible"),outline:getComputedStyle(el).outlineStyle,
     hidden,label:glyphs,edges:[[r.left+1,r.y+r.height/2],[r.right-1,r.y+r.height/2],[r.x+r.width/2,r.top+1],[r.x+r.width/2,r.bottom-1]].map(([x,y])=>el.contains(document.elementFromPoint(x,y))),icon:{full:inside(ir,r)&&inside(ir,clip),hit:el.contains(document.elementFromPoint(ir.x+ir.width/2,ir.y+ir.height/2)),rect:ir.toJSON()}};
  }
  const home=inspect("rail-home"),close=inspect("rail-close");
  return {rail:box.toJSON(),clip,scrollWidth:rail.scrollWidth,clientWidth:rail.clientWidth,scrollLeft:rail.scrollLeft,headerWidth:head.clientWidth,font:getComputedStyle(rail).fontSize,line:getComputedStyle(rail).lineHeight,home,close,
    overlap:Math.min(home.rect.right,close.rect.right)>Math.max(home.rect.left,close.rect.left)+.5};
 });
 await p.locator("#rail-home").focus();const first=await measure();await p.keyboard.press("Tab");const last=await measure();
 const home=p.getByRole("button",{name:"Studio · Back to Team",exact:true}),close=p.getByRole("button",{name:"Close chats",exact:true});const names={home:await home.count(),close:await close.count(),ax:await p.locator(".rail-head").ariaSnapshot()};
 const good=g=>g.whole&&g.hit&&g.edges.every(Boolean)&&g.icon.full&&g.icon.hit&&(g.hidden||g.label.length&&g.label.every(x=>x.full&&x.hit)&&new Set(g.label.map(x=>x.y)).size===1);
 const ok=good(first.home)&&good(first.close)&&good(last.home)&&good(last.close)&&first.home.focused&&first.home.focusVisible&&first.home.outline!=="none"&&last.close.focused&&last.close.focusVisible&&last.close.outline!=="none"&&!first.overlap&&!last.overlap&&first.scrollWidth<=first.clientWidth+1&&last.scrollWidth<=last.clientWidth+1;
 console.log("RAIL_HEAD",JSON.stringify({width,scale,dir,ok,names,first,last}));assert.equal(await p.locator("#rail-home img").evaluate(e=>e.naturalWidth>0),true);assert.deepEqual(requests,[]);
 assert.equal(names.home,1,JSON.stringify(names));assert.equal(names.close,1,JSON.stringify(names));assert.ok(ok,JSON.stringify({width,scale,dir,first,last}));
 const homeIcon=width>=860||scale===3,closeIcon=width>=860&&scale>1||width===320&&scale===3;
 for(const g of [first,last]){
  assert.equal(g.home.hidden,homeIcon);assert.equal(g.close.hidden,closeIcon);
  assert.equal(g.home.icon.rect.width,24);assert.equal(g.home.icon.rect.height,24);
  assert.equal(g.close.icon.rect.width,19);assert.equal(g.close.icon.rect.height,19);
 }
});
