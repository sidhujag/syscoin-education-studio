// Detached native Find person row: fictional names and labels only. No app,
// directory retrieval, contact activation, actual member information or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style","apps"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
const source=fs.readFileSync(path.join(portal,"apps.js"),"utf8");
assert.ok(source.includes('div("person-result",result,...contact)'));
assert.ok(source.includes('const forward=icon("next");forward.classList.add("ap-forward");')&&source.includes('b.append(copy,forward)'));
assert.ok(source.includes('title||(profile?"Open profile":"Message")'));
const name="Alexandria Fernández",role="Fictional curriculum reader";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,scale] of [[320,1],[320,2],[320,3],[568,2],[1180,1],[1180,3]])for(const dir of ["ltr","rtl"])
test("Find fictional person identity layout "+[width,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'.ap-panel{height:340px}</style><section class="ap-panel"><div class="ap-top"><h2>Find in Studio</h2></div><div></div><div class="ap-scroll"><div class="ap-content"><div class="ap-list"><div class="ap-person-result"><button type="button" class="ap-btn ap-row"><span class="ap-copy"><span class="ap-kind">Person</span><strong>'+name+'</strong><small>'+role+'</small></span><svg class="ap-forward" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg></button><button class="ap-btn ap-link" type="button">Message</button></div></div></div></div></section></html>');
 await p.evaluate(scale=>{const es=[...document.querySelectorAll(".ap-panel,.ap-panel *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 const result=await p.evaluate(preserve=>{
  const row=document.querySelector(".ap-person-result"),button=row.querySelector(".ap-row"),name=button.querySelector("strong"),message=row.querySelector(".ap-link"),pane=row.closest(".ap-scroll"),n=name.firstChild,s=getComputedStyle(name);
  const measure=document.createElement("span");Object.assign(measure.style,{position:"fixed",visibility:"hidden",whiteSpace:"nowrap",display:"inline-block",fontFamily:s.fontFamily,fontSize:s.fontSize,fontWeight:s.fontWeight,letterSpacing:s.letterSpacing,wordSpacing:s.wordSpacing});document.body.append(measure);
  const words=[];
  const room=row.clientWidth-(button.clientWidth-name.clientWidth);
  try{for(const m of n.data.matchAll(/\S+/gu)){measure.textContent=m[0];const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);words.push({word:m[0],natural:measure.getBoundingClientRect().width,lines:new Set(rs.map(r=>Math.round(r.top*4)/4)).size});}}finally{measure.remove();}
  const rect=e=>{const a=e.getBoundingClientRect(),b=row.getBoundingClientRect();return {x:a.x-b.x,y:a.y-b.y,w:a.width,h:a.height};};
  const layout=()=>({row:rect(row),button:rect(button),name:rect(name),kind:rect(button.querySelector(".ap-kind")),role:rect(button.querySelector("small")),message:rect(message)});
  const rowGeometry=layout();let ordinary;
  if(preserve){const prior=row.style.containerType;row.style.containerType="normal";ordinary=layout();row.style.containerType=prior;}
  let glyphs=0,full=0,hit=0;
  for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);let g=r.getBoundingClientRect(),b=pane.getBoundingClientRect();pane.scrollTop+=g.top+g.height/2-b.top-pane.clientHeight/2;g=r.getBoundingClientRect();b=pane.getBoundingClientRect();const owner=name.getBoundingClientRect();glyphs++;full+=Number(g.width>0&&g.height>0&&g.left>=owner.left-.6&&g.right<=owner.right+.6&&g.top>=Math.max(0,b.top)-.6&&g.bottom<=Math.min(innerHeight,b.bottom)+.6);hit+=Number(name.contains(document.elementFromPoint(g.left+g.width/2,g.top+g.height/2)));}
  let m=message.getBoundingClientRect(),clip=pane.getBoundingClientRect();pane.scrollTop+=m.top+m.height/2-clip.top-pane.clientHeight/2;
  m=message.getBoundingClientRect();clip=pane.getBoundingClientRect();const mx=m.left+m.width/2,my=m.top+m.height/2;
  const messageVisible=m.top>=Math.max(0,clip.top)-.6&&m.bottom<=Math.min(innerHeight,clip.bottom)+.6&&m.left>=clip.left-.6&&m.right<=clip.right+.6&&message.contains(document.elementFromPoint(mx,my));
  const a=rowGeometry.button,b=rowGeometry.message,overlap=Math.min(a.x+a.w,b.x+b.w)>Math.max(a.x,b.x)+.6&&Math.min(a.y+a.h,b.y+b.h)>Math.max(a.y,b.y)+.6;
  return {rowGeometry,ordinary,room,words,glyphs,full,hit,messageVisible,overlap,doc:document.documentElement.scrollWidth};
 },scale===1||width===568);
 console.log("FIND_PERSON_WORDS",JSON.stringify({width,scale,dir,result}));
 assert.ok(result.glyphs>0&&result.glyphs===result.full&&result.glyphs===result.hit&&result.messageVisible&&!result.overlap&&result.doc<=width,JSON.stringify(result));
 assert.ok(result.words.every(w=>w.lines>=1&&w.natural>0));
 assert.deepEqual(result.words.filter(w=>w.natural<=result.room+.5&&w.lines!==1),[],JSON.stringify(result));
 if(scale===1||width===568){assert.deepEqual(result.rowGeometry,result.ordinary);assert.ok(result.rowGeometry.message.x!==result.rowGeometry.button.x&&result.rowGeometry.message.y<result.rowGeometry.button.h,JSON.stringify(result));}
 assert.equal(await p.locator("strong").textContent(),name);assert.equal(await p.locator("small").textContent(),role);
 assert.deepEqual(requests,[]);
});
