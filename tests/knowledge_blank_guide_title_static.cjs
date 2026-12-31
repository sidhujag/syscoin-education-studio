// Detached production card/detail title projection. Fictional records only;
// no app scripts, record reads, callbacks, external assets, or activation.
const fs=require("node:fs"),path=require("node:path"),a=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),r=n=>fs.readFileSync(path.join(root,n),"utf8");
const ui=r("ui.js"),source=r("knowledge.js"),index=r("index.html");
const slice=(s,x,y)=>{const i=s.indexOf(x),j=s.indexOf(y,i);a.ok(i>=0&&j>i,x);return s.slice(i,j);};
const match=(s,re)=>{const m=s.match(re);a.ok(m,String(re));return m[0];};
const html=match(index,/<dialog id="knowledge"[\s\S]*?<\/dialog>/);
const helpers=[
 slice(ui,"export const evidenceLabels =","export function reviewProgress("),
 slice(ui,"export const visibleName=","// Reserve complete rendered labels"),
 slice(ui,"export function identitySuffixes(","// Equivalence is not"),
 match(ui,/^export const authoredDisplayName=.*$/m),
 match(ui,/^export const memberDisplayName=.*$/m),
 slice(ui,"export function node(","// Presentation only:"),
 slice(ui,"export function pathIcon(","export const countLabel="),
 slice(ui,"export const calendarDate=","export const labelPair="),
 match(source,/^const kindName=.*;$/m),
 source.match(/^const visibleGuideTitle=.*;$/m)?.[0]||"",
 slice(source,"const icons=","// A citation is text"),
 slice(source,"function badge(item)","function evidence(item)"),
 slice(source,"  const revision=","  const reference="),
 match(source,/^  const articleLabel=.*;$/m),
 slice(source,"  function distinguishCards(){","  const destinationLabel=")
].join("\n").replace(/\bexport /g,"");
const content=match(source,/^    const content=\[badge\(item\),node\("strong","",[^\n]+;/m);
const partProjection=match(source,/const parts=content\.filter\(el=>!el\.classList\.contains\("kb-summary"\)\)\.map\(el=>el\.textContent\)/);
const heading=match(source,/const title=node\("h3","",[^\n]*?\),intro=node\("div","kb-intro"\);/);
const intro=slice(source,'    const version=item.scope==="Public guide"?',"    const actions=");
const shell=match(source,/const entry=node\("article","kb-entry"\),row=node\("div","kb-row"\),inline=node\("div","kb-inline"\);/);
const binding=match(source,/b\.dataset\.item=item\.key;b\.dataset\.page=page;/);
const populate=helpers+`\nconst list=document.querySelector("#knowledge-list"),cardLabels=new WeakMap();
return (items,selected)=>{
 list.replaceChildren();const detail=document.querySelector("#knowledge-detail");detail.replaceChildren();
 const box=document.querySelector("#knowledge");box.classList.remove("kb-selected");
 for(const item of items){
  ${shell}const b=node("button","kb-card"),page="first";b.type="button";
  ${binding}${content}${partProjection};cardLabels.set(b,parts);b.append(...content);
  const action=node("button","","Details");action.type="button";row.append(action);
  entry.append(b,row,inline);inline.setAttribute("role","status");list.append(entry);
 }
 distinguishCards();
 if(selected!=null){const item=items[selected];${heading}${intro}detail.append(intro);}
};`;
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const row=(id,title)=>Object.freeze({key:"guide:"+id+":1",kind:"guide",title,summary:"Fictional summary",scope:"Studio",byline:"Fictional author",timestamp:1800000000,release:"",status:"reference",version:1});
async function screen(t,width,height,dir,scale){
 const p=await browser.newPage({viewport:{width,height},offline:!W,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[],errors=[];
 await p.route("**/*",q=>{requests.push(q.request().url());return q.abort();});p.on("pageerror",e=>errors.push(e.message));
 t.after(async()=>{await p.close();a.deepEqual(requests,[]);a.deepEqual(errors,[]);});
 const enlarged=scale===2?'#knowledge .kb-card strong{font-size:32px!important}#knowledge-detail h3{font-size:clamp(42px,6cqw,56px)!important}':"";
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+r("style.css")+'\n'+r("knowledge.css")+'\n'+enlarged+'</style><body>'+html+'</body></html>');
 await p.evaluate(()=>document.querySelector("#knowledge").showModal());return p;
}
async function projection(p,items,selected){
 await p.evaluate(({populate,items,selected})=>Function(populate)()(items,selected),{populate,items,selected});
}
async function ink(p,loc){
 await loc.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 const geometry=()=>loc.evaluate(e=>{
  const b=e.getBoundingClientRect(),port=e.closest("#knowledge-results,#knowledge-detail").getBoundingClientRect();
  const rr=new Range();rr.selectNodeContents(e);const ranges=[...rr.getClientRects()].map(q=>q.toJSON());
  const full=ranges.filter(q=>q.width>0&&q.height>0).every(q=>q.left>=Math.max(0,port.left)-.5&&q.top>=Math.max(0,port.top)-.5&&q.right<=Math.min(innerWidth,port.right)+.5&&q.bottom<=Math.min(innerHeight,port.bottom)+.5);
  return {box:b.toJSON(),ranges,full,hit:e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),text:e.textContent};
 });
 const shape=await geometry(),b=shape.box,v=p.viewportSize(),left=Math.max(0,Math.floor(b.left)),top=Math.max(0,Math.floor(b.top));
 const clip={x:left,y:top,width:Math.min(v.width,Math.ceil(b.right))-left,height:Math.min(v.height,Math.ceil(b.bottom))-top};
 if(!(clip.width>0&&clip.height>0))return {...shape,ink:0};
 const previous=await loc.getAttribute("style"),shot=()=>p.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});let A,B;
 try{A=await shot();await loc.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));a.deepEqual(await geometry(),shape);B=await shot();}
 finally{await loc.evaluate((e,s)=>s==null?e.removeAttribute("style"):e.setAttribute("style",s),previous);}
 const pixels=await p.evaluate(async bytes=>{
  async function decode(data){const blob=new Blob([new Uint8Array(data)],{type:"image/png"});let image;
   try{image=await createImageBitmap(blob);}catch{image=new Image();image.src="data:image/png;base64,"+btoa(data.map(b=>String.fromCharCode(b)).join(""));await image.decode();}
   const c=document.createElement("canvas");c.width=image.width;c.height=image.height;const ctx=c.getContext("2d");ctx.drawImage(image,0,0);image.close?.();return ctx.getImageData(0,0,c.width,c.height).data;
  }
  const [u,v]=await Promise.all(bytes.map(decode));if(u.length!==v.length)throw Error("Unequal paint samples");let n=0;
  for(let i=0;i<u.length;i+=4)if(Math.max(Math.abs(u[i]-v[i]),Math.abs(u[i+1]-v[i+1]),Math.abs(u[i+2]-v[i+2]))>16)n++;
  return n;
 },[[...A],[...B]]);
 a.deepEqual(await geometry(),shape,"Ink check restores exact heading geometry");return {...shape,ink:pixels};
}
async function single(p,item){
 await projection(p,[item],0);const entry=p.locator(".kb-entry"),card=entry.locator(".kb-card"),label=await entry.getAttribute("aria-label");
 const title=await ink(p,card.locator("strong"));a.equal(await card.getAttribute("data-item"),item.key);
 a.equal(await card.locator(".kb-identity").count(),0);a.equal(await p.getByRole("article",{name:label,exact:true}).count(),1);
 await card.focus();await p.keyboard.press("Tab");a.ok(await entry.locator(".kb-row button").evaluate(e=>e===document.activeElement));
 await p.keyboard.press("Shift+Tab");a.ok(await card.evaluate(e=>e===document.activeElement));
 await p.evaluate(()=>{document.querySelector("#knowledge").classList.add("kb-selected");document.querySelector("#knowledge-detail").focus();});
 const detail=await ink(p,p.locator("#knowledge-detail h3")),meta=await p.locator("#knowledge-detail .kb-intro > small").textContent();
 a.ok(meta.includes(item.key));return {title,detail,label,meta};
}
const readable=x=>x.ink>0&&x.ranges.some(q=>q.width>0&&q.height>0)&&x.full&&x.hit;
const brief=x=>({text:x.text,ink:x.ink,full:x.full,hit:x.hit,width:x.box.width,height:x.box.height});
const layouts=[[320,640,1,"ltr"],[320,640,2,"rtl"],[1180,820,1,"rtl"],[1180,820,2,"ltr"]];
for(const [width,height,scale,dir] of layouts){
 test("Knowledge guide native blank heading · "+[width,height,scale,dir].join(" "),async t=>{
  const p=await screen(t,width,height,dir,scale),results=[];
  for(const [i,title] of ["\u2800","\u200b","\u115f","\u1160"].entries()){
   const item=row(i+1,title),result=await single(p,item);results.push({source:title,result});
   console.log("GUIDE_BLANK_NATIVE",JSON.stringify({width,height,scale,dir,source:title.codePointAt(0).toString(16),card:brief(result.title),detail:brief(result.detail),label:result.label}));
  }
  for(const {source,result} of results){a.equal(result.title.text,"Guide",JSON.stringify(source));a.equal(result.detail.text,"Guide");a.ok(readable(result.title)&&readable(result.detail),JSON.stringify(result));a.ok(result.label.startsWith("Guide · "));}
 });
 test("Knowledge guide native ordinary heading · "+[width,height,scale,dir].join(" "),async t=>{
  const p=await screen(t,width,height,dir,scale);
  for(const [i,title] of ["Café","\u2800Café\u2800","회의","Guide"].entries()){
   const result=await single(p,row(i+9,title));console.log("GUIDE_ORDINARY_NATIVE",JSON.stringify({width,height,scale,dir,card:brief(result.title),detail:brief(result.detail),label:result.label}));
   a.equal(result.title.text,title);a.equal(result.detail.text,title);a.ok(readable(result.title)&&readable(result.detail),JSON.stringify(result));a.ok(result.label.startsWith(title+" · "));
  }
 });
 test("Knowledge guide native exact collision · "+[width,height,scale,dir].join(" "),async t=>{
  const p=await screen(t,width,height,dir,scale);
  const items=[row(21,"\u2800"),row(22,"Guide"),row(23,"\u200b"),row(24,"Café")];await projection(p,items,null);
  const result=await p.locator(".kb-entry").evaluateAll(es=>es.map(e=>({key:e.querySelector(".kb-card").dataset.item,title:e.querySelector("strong").textContent,label:e.ariaLabel,mark:e.querySelector(".kb-identity")?.textContent||"",details:e.querySelector(".kb-row button").getAttribute("aria-label")})));
  console.log("GUIDE_COLLISION_NATIVE",JSON.stringify({width,height,scale,dir,result}));
  a.deepEqual(result.map(x=>x.key),items.map(x=>x.key));a.deepEqual(result.map(x=>x.title),["Guide","Guide","Guide","Café"]);
  a.deepEqual(result.map(x=>x.mark),[...items.slice(0,3).map(i=>" · "+i.key),""]);a.deepEqual(result.map(x=>x.details),[...items.slice(0,3).map(i=>"Details · "+i.key),null]);a.equal(new Set(result.map(x=>x.label)).size,4);
 });
}
