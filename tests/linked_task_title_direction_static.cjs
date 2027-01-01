// Actual detached multi-link presentation only: fictional titles and keys.
// All operation callbacks are removed; no app, records, payloads or activation.
const fs=require("node:fs"),path=require("node:path"),a=require("node:assert/strict"),{createHash}=require("node:crypto"),{before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=f=>fs.readFileSync(path.join(__dirname,"../portal",f),"utf8"),src=read("worklog.js"),ui=read("ui.js");
const slice=(s,x,y)=>{const i=s.indexOf(x),j=s.indexOf(y,i);a.ok(i>=0&&j>i,x);return s.slice(i,j);};
const defs=[slice(ui,"export const visibleName=","// Reserved angle brackets"),slice(ui,"export function node(","export function pathIcon("),ui.match(/^export const line=.*$/m)[0]].join("\n").replace(/\bexport /g,"");
// Run cleanup and focus restoration too. Moving a retained button while
// removing a sibling can temporarily give focus to the document body.
const actual=slice(src,"      const active=document.activeElement;\n      let next=null;\n      const refs=(row.tasks||[])","\n    }\n  }\n  function updateSide(");
const handler="()=>postTask(chip,ref.key)";a.equal(actual.split(handler).length,2);
const links=slice(src,'      const links=new Map([...article.querySelectorAll(":scope > .linked-task")]','\n      if(!links.size');
const create=defs+`\nreturn (row,article)=>{const container=article.parentElement;${links}${actual.replace(handler,"null")} };`;
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const hash=b=>createHash("sha256").update(b).digest("hex");
const configs=[[320,640,1,"ltr","chat"],[320,640,2,"rtl","chat"],[320,640,2,"ltr","discussion"],[320,640,1,"rtl","discussion"],[1180,820,2,"ltr","chat"],[1180,820,2,"rtl","discussion"]];
async function pageFor(t,width,height,scale,dir,surface,refs){
 const p=await browser.newPage({viewport:{width,height},offline:!W,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[],errors=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});p.on("pageerror",e=>errors.push(e.message));
 t.after(async()=>{await p.close();a.deepEqual(requests,[]);a.deepEqual(errors,[]);});
 const area=surface==="chat"?'<div id="messages"><article class="message-post"></article></div>':'<div class="discussion-list"><article></article></div>';
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+read("style.css")+'\n#detail{width:min(94vw,680px);margin:auto}</style><main id="detail">'+area+'</main></html>');
 await p.evaluate(({create,refs,scale})=>{const article=document.querySelector("article");window.drawTitles=Function(create)();drawTitles({id:410,tasks:refs},article);
  if(scale!==1){const rules=document.styleSheets[0];rules.insertRule(':is(#messages,.discussion-list) .linked-task{font-size:'+12*scale+'px!important}',rules.cssRules.length);}
 },{create,refs,scale});return p;
}
async function sample(title){return title.evaluate(e=>{
 const t=e.firstChild,b=e.closest("button"),k=b.querySelector(".linked-task-key"),r=e.getBoundingClientRect(),br=b.getBoundingClientRect(),kr=k.getBoundingClientRect(),range=new Range(),glyphs=[];
 const num=v=>Math.round(v*1000)/1000;
 const full=(q,clip)=>q.width>0&&q.height>0&&q.left>=Math.max(clip.left,br.left,0)-.5&&q.right<=Math.min(clip.right,br.right,innerWidth)+.5&&q.top>=Math.max(clip.top,br.top,0)-.5&&q.bottom<=Math.min(clip.bottom,br.bottom,innerHeight)+.5;
 const hit=q=>b.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2));
 for(let i=0;i<t.length;i++){range.setStart(t,i);range.setEnd(t,i+1);const q=range.getBoundingClientRect();glyphs.push({char:t.data[i],x:num(q.x-r.x),y:num(q.y-r.y),w:num(q.width),h:num(q.height),full:q.width>0&&q.height>0&&q.left>=Math.max(r.left,br.left,0)-.5&&q.right<=Math.min(r.right,br.right,innerWidth)+.5&&q.top<Math.min(r.bottom,br.bottom,innerHeight)&&q.bottom>Math.max(r.top,br.top,0)});}
 const first=glyphs[0],last=glyphs.at(-1),prev=glyphs.at(-2),cx=q=>q.x+q.w/2;
 return {raw:e.textContent,key:k.textContent,ax:b.ariaLabel,tooltip:b.title,trigger:b.dataset.workTrigger,focus:b===document.activeElement,hit:hit(br),keyFull:full(kr,br)&&hit(kr),title:{w:num(r.width),h:num(r.height),x:num(r.x-br.x)},button:{w:num(br.width),h:num(br.height)},keyBox:{x:num(kr.x-br.x),y:num(kr.y-br.y),w:num(kr.width),h:num(kr.height)},direction:getComputedStyle(e).direction,ellipsis:getComputedStyle(e).textOverflow,clipped:e.scrollWidth>e.clientWidth+1,firstFull:first.full,lastFull:last.full,order:Math.sign(cx(last)-cx(prev)),width:document.documentElement.scrollWidth,innerWidth,glyphs};
});}
async function compare(p,refs,expected,mode){
 const rows=p.locator(".linked-task");a.equal(await rows.count(),refs.length);const results=[];
 for(let i=0;i<refs.length;i++){
  const ref=refs[i],row=rows.nth(i),title=row.locator(".linked-task-title");await row.focus();
  if(i+1<refs.length){await p.keyboard.press("Tab");a.ok(await rows.nth(i+1).evaluate(e=>e===document.activeElement));await p.keyboard.press("Shift+Tab");a.ok(await row.evaluate(e=>e===document.activeElement));}
  const label=ref.title+" · "+ref.key;a.equal(await p.getByRole("button",{name:label,exact:true}).count(),1);
  const actual=await sample(title),shown=hash(await title.screenshot({scale:"css",animations:"disabled"}));
  // Prove visible ink independently of Range line metrics. Native font ascent may extend beyond the line box.
  const color=await title.evaluate(e=>{const old=e.style.color;e.style.color="transparent";return old;});
  const blank=hash(await title.screenshot({scale:"css",animations:"disabled"}));await title.evaluate((e,c)=>e.style.color=c,color);a.notEqual(shown,blank,"Positive native title ink");
  const declared=await title.getAttribute("dir");await title.evaluate((e,d)=>e.dir=d,expected);
  const reference=await sample(title),wanted=hash(await title.screenshot({scale:"css",animations:"disabled"}));
  await title.evaluate((e,d)=>{if(d===null)e.removeAttribute("dir");else e.dir=d;},declared);
  // All non-directional identity and passive control facts must remain exact,
  // including duplicate authored titles with distinct keys.
  a.equal(actual.raw,ref.title);a.equal(actual.key,ref.key);a.equal(actual.ax,label);a.equal(actual.tooltip,"Open task · "+label);a.equal(actual.trigger,"410:"+ref.key);
  a.ok(actual.focus&&actual.hit&&actual.keyFull&&actual.width===actual.innerWidth,JSON.stringify(actual));
  a.equal(actual.ellipsis,"ellipsis");
  if(mode==="long")a.ok(reference.clipped&&reference.firstFull&&!reference.lastFull,JSON.stringify(reference));
  else a.ok(!reference.clipped&&reference.glyphs.every(g=>g.full),JSON.stringify(reference));
  results.push({actual,reference,shown,wanted});
 }
 return results;
}
const refsOf=titles=>titles.map((title,i)=>({title,key:["peer:11","project:12","case:13"][i]}));
const short={ltr:["English 78.9?","Café!","English 78.9?"],rtl:["مرحبا 12.5!","שלום 10.2!","مرحبا 12.5!"]};
const long={ltr:"A clear educational title with observations and comparison of results. A second observation with a measured value 78.9?",rtl:"دليل تعليمي يشرح الملاحظات ومقارنة النتائج وتفسير القيم والقراءات. دليل تعليمي يشرح الملاحظات ومقارنة النتائج 12.5!"};
for(const [width,height,scale,dir,surface] of configs)for(const mode of ["opposite","long","ordinary"]){
 test("Linked task title "+[surface,mode,width,scale,dir].join(" "),async t=>{
  const expected=mode==="ordinary"?dir:dir==="ltr"?"rtl":"ltr",titles=mode==="long"?[long[expected],long[expected]]:short[expected],refs=refsOf(titles);
  const p=await pageFor(t,width,height,scale,dir,surface,refs),results=await compare(p,refs,expected,mode);
  console.log("LINKED_TASK_BIDI",JSON.stringify({surface,mode,width,scale,dir,expected,results:results.map(({actual,reference,shown,wanted})=>({actual:{...actual,glyphs:undefined},reference:{...reference,glyphs:undefined},shown,wanted}))}));
  for(const {actual,reference,shown,wanted} of results){a.deepEqual(actual,reference,"Native title matches explicit authored direction without changing surrounding identity/geometry");a.equal(shown,wanted,"Native visible title ink, including partial ellipsis, equals authored-direction reference");if(mode!=="long")a.equal(actual.order,expected==="rtl"?-1:1);}
  // When the title changes on the same exact key, the same attached span and
  // raw key stay current; its own authored direction follows the new title.
  if(mode==="opposite"){
   const result=await p.evaluate(({first,opposite})=>{const article=document.querySelector("article"),b=article.querySelector("button"),span=b.querySelector(".linked-task-title");drawTitles({id:410,tasks:[{...first,title:opposite},{title:"Review notes",key:"project:12"},{title:"Other review",key:"case:13"}]},article);return {same:span===b.querySelector(".linked-task-title"),raw:span.textContent,key:b.querySelector(".linked-task-key").textContent,ax:b.ariaLabel,trigger:b.dataset.workTrigger,dir:getComputedStyle(span).direction};},{first:refs[0],opposite:short[dir][0]});
   // This is deliberately checked separately from unchanged ordinary paint.
   a.deepEqual(result,{same:true,raw:short[dir][0],key:refs[0].key,ax:short[dir][0]+" · "+refs[0].key,trigger:"410:"+refs[0].key,dir});
  }
 });
}

for(const dir of ["ltr","rtl"])test("Linked task direction on a focused two-to-one transition "+dir,async t=>{
 const authored=dir==="ltr"?"rtl":"ltr",refs=refsOf(short[authored]);
 const p=await pageFor(t,320,640,2,dir,"chat",refs.slice(0,2));
 const b=p.locator("button.linked-task").first();
 await b.focus();
 const readings=await b.evaluate((button,{refs,authored})=>{
  const article=button.parentElement,renamed={...refs[0],title:refs[1].title};
  return [[refs[0]],[renamed],[renamed,refs[1]]].map(tasks=>{
   drawTitles({id:410,tasks},article);
   const title=button.querySelector(".linked-task-title")||button;
   const label=tasks.length===1?tasks[0].title:tasks[0].title+" · "+tasks[0].key;
   return button===document.activeElement&&button.dataset.workTrigger==="410:"+tasks[0].key&&
     title.textContent===tasks[0].title&&button.title==="Open task · "+label&&
     getComputedStyle(title).direction===authored&&(!button.firstElementChild||!button.hasAttribute("dir"));
  });
 },{refs,authored});
 a.deepEqual(readings,[true,true,true]);
});

test("Linked task focus belongs to the linked event within an edited message",async t=>{
 const refs=refsOf(short.rtl).slice(0,2);
 refs[0].sourceId=411;
 const p=await pageFor(t,320,640,2,"ltr","chat",refs);
 const first=p.locator("button.linked-task").first();
 await first.focus();
 const state=await first.evaluate((button,refs)=>{
  const article=button.parentElement;
  drawTitles({id:410,tasks:refs},article);
  const retained=button===document.activeElement;
  // Same row, title and task, now linked from the original event.
  refs[0].sourceId=410;
  drawTitles({id:410,tasks:refs},article);
  return {retained,retired:!button.isConnected,parked:document.activeElement===article.parentElement};
 },refs);
 a.deepEqual(state,{retained:true,retired:true,parked:true});
 a.equal(await first.getAttribute("aria-label"),refs[0].title+" · "+refs[0].key);
});
