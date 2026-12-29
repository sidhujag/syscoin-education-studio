// Detached visual regression with fictional reading labels, no app or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const css=["style","knowledge"].map(n=>fs.readFileSync(path.resolve(__dirname,"../portal/"+n+".css"),"utf8")).join("\n");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});});
after(async()=>{await browser?.close();});
const samples=[["Hello 42!","ltr"],["مرحبا 42!","rtl"],["שלום 42!","rtl"]];
for(const width of [280,320,480,1180])for(const scale of [1,2,3])test(`Reading summary direction at ${width}px, ${scale}x`,async t=>{
 const page=await browser.newPage({viewport:{width,height:500},offline:true,serviceWorkers:"block"});
 t.after(()=>page.close());
 const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 for(const outer of ["ltr","rtl"])for(const forcedColors of ["none","active"]){
  await page.emulateMedia({forcedColors});
  await page.setContent('<!doctype html><html dir="'+outer+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section id="knowledge" style="position:static;display:block;width:100%;max-width:460px;height:auto;max-height:none;padding:12px;overflow:visible"><article class="kb-entry"><button type="button" class="kb-card"><strong>Fictional educational reference</strong><span class="kb-summary"></span><span class="kb-meta">Public guide</span></button></article></section></html>');
  for(const [text,dir] of samples){
   const result=await page.evaluate(({text,dir,scale})=>{
    const e=document.querySelector(".kb-summary"),card=e.closest(".kb-card");
    e.textContent=text;e.style.fontSize=14*scale+"px";
    const box=x=>{const r=x.getBoundingClientRect();return[r.x,r.y,r.width,r.height]};
    const measure=()=>{const n=e.firstChild,a=new Range(),z=new Range();a.setStart(n,0);a.setEnd(n,1);z.setStart(n,n.length-1);z.setEnd(n,n.length);
     const first=a.getBoundingClientRect(),last=z.getBoundingClientRect(),r=e.getBoundingClientRect();
     return {order:Math.sign(last.left+last.right-first.left-first.right),sameLine:Math.abs(first.top-last.top)<1,contained:[first,last].every(x=>x.left>=r.left-.5&&x.right<=r.right+.5),layout:[box(e),box(card),box(card.querySelector("strong")),box(card.querySelector(".kb-meta"))]};};
    const actual=measure();e.dir=dir;e.style.unicodeBidi="normal";const expected=measure();e.removeAttribute("dir");e.style.unicodeBidi="";
    e.textContent=(text+" Introductory reading notes. ").repeat(12);
    const lineHeight=parseFloat(getComputedStyle(e).lineHeight),clamp=getComputedStyle(e).webkitLineClamp,height=e.clientHeight;
    return {actual,expected,clamp,height,lineHeight,scroll:e.scrollHeight};
   },{text,dir,scale});
   assert.ok(result.actual.sameLine&&result.expected.sameLine&&result.actual.contained&&result.expected.contained,JSON.stringify(result));
   assert.equal(result.expected.order,dir==="rtl"?-1:1);
   assert.equal(result.actual.order,result.expected.order, "Terminal punctuation follows authored direction");
   assert.deepEqual(result.actual.layout,result.expected.layout);
   assert.equal(result.clamp,"3");
   assert.ok(result.height<=result.lineHeight*3+1&&result.scroll>result.height);
  }
 }
 assert.deepEqual(requests,[]);
});
