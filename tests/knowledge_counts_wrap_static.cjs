// Detached generic reading metadata; no app, sources, requests or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=["style","knowledge"].map(n=>fs.readFileSync(path.resolve(__dirname,"../portal/"+n+".css"),"utf8")).join("\n");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});});
after(async()=>{await browser?.close();});
for(const width of [280,320,480])for(const scale of [1,2,3])test(`Knowledge count metadata at ${width}px ${scale}x`,async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])for(const sizing of ["local","subtree"]){
  await p.emulateMedia({forcedColors});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="knowledge" open><div id="knowledge-counts"><span id="knowledge-summary">123 results · Studio</span><button id="knowledge-issues" type="button">15 disputed</button></div></dialog></html>');
  const r=await p.evaluate(({scale,sizing})=>{
   const row=document.getElementById("knowledge-counts"),els=[row,document.getElementById("knowledge-summary"),document.getElementById("knowledge-issues")];
   const sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
   if(sizing==="subtree")row.style.fontSize=sizes[0]*scale+"px";
   els.slice(1).forEach((e,i)=>e.style.fontSize=sizes[i+1]*scale+"px");
   const box=row.getBoundingClientRect(),dialog=row.closest("dialog").getBoundingClientRect();
   const labels=els.slice(1).map(e=>{const n=e.firstChild,words=[...n.textContent.matchAll(/\S+/gu)],er=e.getBoundingClientRect();
    const top=Math.max(0,box.top,dialog.top),bottom=Math.min(innerHeight,box.bottom,dialog.bottom);
    return {text:n.textContent,top:er.top,bottom:er.bottom,words:words.map(w=>{const rects=[];for(let i=w.index;i<w.index+w[0].length;i++){const f=new Range();f.setStart(n,i);f.setEnd(n,i+1);rects.push(...f.getClientRects());}
     return {text:w[0],count:rects.length,positive:rects.every(q=>q.width>0&&q.height>0),lines:new Set(rects.map(q=>Math.round((q.top+q.bottom)/2))).size,
      contained:rects.every(q=>q.left>=er.left-.5&&q.right<=er.right+.5&&q.left>=box.left-.5&&q.right<=box.right+.5),
      vertical:rects.every(q=>q.top>=top-.5&&q.bottom<=bottom+.5),hit:rects.every(q=>e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)))};})};
   });
   return {labels,overflow:row.scrollWidth-row.clientWidth,doc:document.documentElement.scrollWidth-innerWidth};
  },{scale,sizing});
  assert.deepEqual(r.labels.map(x=>x.text),["123 results · Studio","15 disputed"]);
  for(const label of r.labels)for(const word of label.words){assert.ok(word.count>0&&word.positive&&word.contained&&word.vertical&&word.hit&&word.lines===1,JSON.stringify({dir,forcedColors,sizing,word,r}));}
  assert.ok(r.overflow<=1&&r.doc<=1,JSON.stringify(r));
  if(scale===1)assert.ok(Math.min(r.labels[0].bottom,r.labels[1].bottom)>Math.max(r.labels[0].top,r.labels[1].top),"ordinary text stays in one row");
 }
 assert.deepEqual(requests,[]);
});
