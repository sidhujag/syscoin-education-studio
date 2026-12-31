// Native inert disclosure geometry, based on literal production summaries.
// No app scripts, forms, active records, requests or disclosure activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const root=path.join(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(root,name),"utf8");
const css=read("style.css"),html=read("index.html"),source=read("learning.js");
for(const literal of ['detail("Shared invoice or allocation")','editor("Add observation"','detail("Unconfirmed service requests","Shown · "+awaiting+" awaiting local observation · "+reviewed+" recorded locally")','node("details","learn-item")','top.append(node("strong","",title))','area.append(shared)','box.append(observe(item,commit,now))','serviceReviews(next,data.service_reviews,people,commit)'])assert.ok(source.includes(literal),literal);
const outer=(id,body)=>{
 const start=html.match(new RegExp('<details[^>]*id="'+id+'"[^>]*>'))[0],summary=html.slice(html.indexOf(start)+start.length).match(/<summary>[\s\S]*?<\/summary>/)[0];
 return start.replace(" hidden","").replace(/>$/," open>")+summary+body+"</details>";
};
// Compare only the newly scoped coarse rule, reconstructing its exact parent declarations.
const original=css
 .replace('#meet-connection>summary,:is(#experiments,#permissions) .learn-item>summary{min-height:44px;align-content:center}','#meet-connection>summary{min-height:44px;align-content:center}')
 .replace(' #work-tools>details[data-work-tool]:not([open]),:is(#experiments,#permissions) .learn-item{padding-block-start:0}\n #work-tools>details[data-work-tool]:not([open]),:is(#experiments,#permissions) .learn-item:not([open]){padding-block-end:0}\n #work-tools>details[data-work-tool]:not([open])>summary,:is(#experiments,#permissions) .learn-item>summary{padding-block-start:13px}\n #work-tools>details[data-work-tool]:not([open])>summary,:is(#experiments,#permissions) .learn-item:not([open])>summary{padding-block-end:13px}\n :is(#experiments,#permissions) .learn-item:last-child:not([open])>summary{padding-block-end:3px}',' #work-tools>details[data-work-tool]:not([open]){padding-block:0}\n #work-tools>details[data-work-tool]:not([open])>summary{padding-block:13px}');
assert.notEqual(original,css);
const useW=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
function detail(id,label,open,body,subtitle=""){
 return '<details class="learn-item" id="'+id+'"'+(open?' open':'')+'><summary><strong>'+label+'</strong>'+(subtitle?'<small>'+subtitle+'</small>':'')+'</summary>'+body+'</details>';
}
const note='<p>Fictional explanatory text for reading only.</p>';
function markup(opened){
 // Actual detail -> editor -> form/fieldset -> nested invoice relationship.
 const invoice=detail("invoice","Shared invoice or allocation",opened,note);
 const observation=detail("observation","Add observation",true,'<form><fieldset>'+note+invoice+note+'</fieldset></form>');
 const study=detail("study","Fictional study",true,note+observation+detail("study-end","Record final cost",opened,note),"Running · Fictional scope");
 const requests=detail("requests","Unconfirmed service requests",opened,note+detail("request","Request #17 · Docs · read",true,note+detail("local","Record a local observation",false,note),"Mira · Permission #7 · unconfirmed · Needs local observation"),"Shown · 1 awaiting local observation · 0 recorded locally");
 return '<section id="workspace"><section id="activity"><section class="panel" id="work-tools">'+outer("experiments",'<div>'+study+'</div>')+'</section></section><section id="settings"><section class="panel" id="collaboration">'+outer("permissions",'<div>'+detail("permission","Fictional permission",false,note,"Fictional member")+requests+'</div>')+'</section></section></section>';
}
const matrix=[];
for(const [width,height] of [[320,340],[568,300],[1180,640]])for(const dir of ["ltr","rtl"])for(const coarse of [true,false])matrix.push([width,height,1,dir,coarse,dir==="rtl"]);
for(const [width,height] of [[320,340],[568,300]])for(const dir of ["ltr","rtl"])matrix.push([width,height,2,dir,true,dir==="rtl"]);
for(const [width,height,scale,dir,coarse,opened] of matrix)test("Nested native disclosure target "+[width,height,scale,dir,coarse?"coarse":"fine",opened?"open":"closed"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:coarse,isMobile:coarse}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style id="theme">'+original+'</style><main class="shell"><button id="before" type="button">Before</button>'+markup(opened)+'<button id="after" type="button">After</button></main></html>');
 await p.evaluate(scale=>{const els=[...document.querySelectorAll("#workspace,#workspace *")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
 const ids=["experiments","study","observation","invoice","study-end","permissions","permission","requests",...(opened?["request","local"]:[])];
 async function measure(){
   const out={};
   for(const id of ids){
    const s=p.locator("#"+id+">summary");await s.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
    out[id]=await s.evaluate(e=>{
     const r=e.getBoundingClientRect(),d=e.parentElement,b=d.getBoundingClientRect(),style=getComputedStyle(e),ds=getComputedStyle(d),x=r.x+r.width/2,y=r.y+r.height/2;
     const hit=(x,y)=>e.contains(document.elementFromPoint(x,y)),points=[[r.left+1.5,y],[r.right-1.5,y],[x,r.top+1.5],[x,r.bottom-1.5]];
     // Center the complete 44px strip inside the real native rect, allowing
     // fractional edge raster coordinates without borrowing outer padding.
     for(let dy=-21.5;dy<=21.5;dy+=1)points.push([x,y+dy]);
     let count=0,glyphs=0;const walker=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);let n;
     while(n=walker.nextNode())for(const m of n.data.matchAll(/\S/gu)){
       const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const rs=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0);count++;
       if(rs.length===1&&rs[0].left>=r.left-.6&&rs[0].right<=r.right+.6&&rs[0].top>=r.top-.6&&rs[0].bottom<=r.bottom+.6&&hit(rs[0].x+rs[0].width/2,rs[0].y+rs[0].height/2))glyphs++;
     }
     return {text:e.textContent,display:style.display,marker:style.listStyleType,open:d.open,last:!d.nextElementSibling,w:r.width,h:r.height,absolute:[r.x,r.y+scrollY],outer:b.height,
      start:ds.paddingBlockStart,end:ds.paddingBlockEnd,summaryStart:style.paddingBlockStart,summaryEnd:style.paddingBlockEnd,
      full:r.left>=-.6&&r.right<=innerWidth+.6&&r.top>=-.6&&r.bottom<=innerHeight+.6,edges:points.slice(0,4).every(([x,y])=>hit(x,y)),continuous:points.every(([x,y])=>hit(x,y)),count,glyphs,doc:document.documentElement.scrollWidth-innerWidth};
    });
   }return out;
 }
 async function focusOrder(){
   await p.locator("#before").focus();
   for(const id of ids){await p.keyboard.press("Tab");assert.ok(await p.locator("#"+id+">summary").evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"),id);}
   await p.keyboard.press("Tab");assert.ok(await p.locator("#after").evaluate(e=>e===document.activeElement));
   for(const id of ids.slice().reverse()){await p.keyboard.press("Shift+Tab");assert.ok(await p.locator("#"+id+">summary").evaluate(e=>e===document.activeElement),id);}
   await p.keyboard.press("Shift+Tab");assert.ok(await p.locator("#before").evaluate(e=>e===document.activeElement));
 }
 const old=await measure();await focusOrder();
 await p.evaluate(css=>document.getElementById("theme").textContent=css,css);const next=await measure();await focusOrder();
 console.log("NESTED_DISCLOSURE_TOUCH",JSON.stringify({width,height,scale,dir,coarse,opened,old,next}));
 for(const id of ids){
   const a=old[id],b=next[id],nested=!["experiments","permissions"].includes(id);
   assert.deepEqual([b.text,b.display,b.marker,b.open,b.last],[a.text,a.display,a.marker,a.open,a.last]);
   assert.ok(b.full&&b.edges&&b.count>0&&b.glyphs===b.count&&b.doc<=1,JSON.stringify({id,b}));
   if(coarse&&nested){
     assert.ok(b.h>=44-.05&&b.continuous,JSON.stringify({id,b}));
     assert.equal(b.start,"0px");assert.equal(b.summaryStart,"13px");
     if(!b.open){assert.equal(b.end,"0px");assert.equal(b.summaryEnd,b.last?"3px":"13px");assert.ok(b.outer-b.h<=1.5,JSON.stringify({id,b}));}
     else assert.equal(b.end,b.last?"3px":"13px");
   }else if(!coarse)assert.deepEqual(b,a);
 }
 if(coarse&&scale===1)assert.ok(["observation","invoice","study-end","requests","local"].filter(id=>old[id]).some(id=>old[id].h<44&&!old[id].continuous),"Actual previous short disclosure");
});
