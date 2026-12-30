// Detached public Team result-count row. Fictional counts, no roster request,
// filtering, action, activation or application runtime.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=["style","team-board"].map(n=>fs.readFileSync(path.join(portal,n+".css"),"utf8")).join("\n");
const row=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<div class="row directory-results">[\s\S]*?<\/div>/)[0].replace('type="button" hidden','type="button"');
const message="26 of 27 members";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,scale] of [[320,1],[320,3],[560,3],[561,3],[568,1],[568,2],[568,3],[768,3],[1180,1]])for(const dir of ["ltr","rtl"])
test("Team fictional member count layout "+[width,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><body class="team-overview"><main class="shell"><section id="workspace"><section id="team"><section id="directory" class="team-operating">'+row+'</section></section></section></main></body></html>');
 const result=await p.evaluate(({message,scale,preserve})=>{
  const count=document.querySelector("#directory-count"),clear=document.querySelector("#directory-clear"),row=count.parentElement;count.textContent=message;
  const es=[...document.querySelectorAll("main,main *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  const rect=e=>{const a=e.getBoundingClientRect(),b=row.getBoundingClientRect();return [a.x-b.x,a.y-b.y,a.width,a.height];};
  const layout=()=>({row:rect(row),count:rect(count),clear:rect(clear)}),geometry=layout();
  let reference;if(preserve){
   const saved=[row.style.cssText,count.style.cssText,clear.style.cssText];
   row.style.flexWrap="nowrap";count.style.flex="0 1 auto";count.style.maxWidth="none";clear.style.marginInlineStart="0";reference=layout();
   [row,count,clear].forEach((e,i)=>e.style.cssText=saved[i]);
  }
  const n=count.firstChild,s=getComputedStyle(count),measure=document.createElement("span");
  Object.assign(measure.style,{position:"fixed",visibility:"hidden",whiteSpace:"nowrap",display:"inline-block",fontFamily:s.fontFamily,fontSize:s.fontSize,fontWeight:s.fontWeight,letterSpacing:s.letterSpacing,wordSpacing:s.wordSpacing});document.body.append(measure);const words=[];
  try{for(const m of n.data.matchAll(/\S+/gu)){measure.textContent=m[0];const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);words.push({word:m[0],natural:measure.getBoundingClientRect().width,lines:new Set(rs.map(r=>Math.round(r.top*4)/4)).size});}}finally{measure.remove();}
  let total=0,full=0,hit=0;for(const el of [count,clear,...clear.children])for(const node of el.childNodes){
   if(node.nodeType!==Node.TEXT_NODE||!el.getClientRects().length)continue;
   for(let i=0;i<node.length;i++){if(/\s/u.test(node.data[i]))continue;const q=new Range();q.setStart(node,i);q.setEnd(node,i+1);let z=q.getBoundingClientRect();scrollBy({top:z.top+z.height/2-innerHeight/2,behavior:"instant"});z=q.getBoundingClientRect();const c=el.getBoundingClientRect();total++;full+=Number(z.width>0&&z.height>0&&z.left>=Math.max(0,c.left)-.6&&z.right<=Math.min(innerWidth,c.right)+.6&&z.top>=-.6&&z.bottom<=innerHeight+.6);hit+=Number(el.contains(document.elementFromPoint(z.left+z.width/2,z.top+z.height/2)));}
  }
  const a=geometry.count,b=geometry.clear,overlap=Math.min(a[0]+a[2],b[0]+b[2])>Math.max(a[0],b[0])+.6&&Math.min(a[1]+a[3],b[1]+b[3])>Math.max(a[1],b[1])+.6;
  return {geometry,reference,words,total,full,hit,overlap,doc:document.documentElement.scrollWidth};
 },{message,scale,preserve:scale===1||width===560||width===768||width===568&&scale===2});
 console.log("TEAM_COUNT_WORDS",JSON.stringify({width,scale,dir,result}));
 assert.ok(result.total>0&&result.total===result.full&&result.total===result.hit&&!result.overlap&&result.doc<=width,JSON.stringify(result));
 assert.deepEqual(result.words.filter(w=>w.natural<=result.geometry.row[2]+.5&&w.lines!==1),[],JSON.stringify(result));
 if(result.reference)assert.deepEqual(result.geometry,result.reference);
 assert.equal(await p.locator("#directory-count").textContent(),message);
 const clear=p.getByRole("button",{name:"Clear search and filters",exact:true});assert.equal(await clear.count(),1);
 assert.equal(await clear.textContent(),"Clear search and filters");
 assert.equal(await clear.locator("span").isVisible(),width>560);
 await p.keyboard.press("Tab");assert.ok(await clear.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 await clear.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 assert.ok(await clear.evaluate(e=>{const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;return r.width>=44&&r.height>=44&&r.left>=-.6&&r.right<=innerWidth+.6&&r.top>=-.6&&r.bottom<=innerHeight+.6&&e.contains(document.elementFromPoint(x,y));}));
 // Hidden Clear keeps the existing live count but not a visible duplicate.
 await clear.evaluate(e=>e.hidden=true);const hidden=await p.locator(".directory-results").evaluate(e=>{const r=e.getBoundingClientRect();return {w:r.width,h:r.height,clip:getComputedStyle(e).clipPath,role:e.firstElementChild.getAttribute("role"),text:e.firstElementChild.textContent};});
 assert.deepEqual(hidden,{w:1,h:1,clip:"inset(50%)",role:"status",text:message});
 assert.equal(await clear.count(),0);assert.deepEqual(requests,[]);
});
