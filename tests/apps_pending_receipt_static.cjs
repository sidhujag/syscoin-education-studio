// Detached source-shaped pending receipt recovery; no operation or confirmation is executed.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),source=read("apps.js"),css=["style.css","participants.css","apps.css","apps-shell.css"].map(read).join("\n");
const renderer=source.slice(source.indexOf('r.state==="not_recorded"'),source.indexOf('async function cancel(){',source.indexOf('r.state==="not_recorded"')));
for(const exact of ['pending.classList.add("ap-pending-receipt")','main.append(pending,hint("The original request may still arrive."))','bar.append(check)','if(direct||!app.enabled||!app.permissions.invoke||!job||job.pending)return;','bar.append(div("actions",button("Review again",()=>{','},"ap-primary"),check))','main.append(hint("Your inputs were cleared. Cancel this request to use the form again."))','main.append(hint("Cancelling won’t undo a request Studio already received."),button("Cancel pending request",cancel))'])assert.ok(renderer.includes(exact),exact);
const useW=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[320,118,1],[320,180,3],[320,640,1]])for(const dir of ["ltr","rtl"])for(const variant of height===118?["review","cleared"]:["review","cleared","check only"])test("Pending receipt recovery reader "+[width,height,scale,dir,variant].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,reducedMotion:"reduce",serviceWorkers:"block"}),requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' .ap-panel{height:100dvh}</style><section class="ap-panel"><div class="ap-top"><button id="back" type="button" class="ap-btn ap-icon" aria-label="Back">←</button><h2 class="ap-heading" tabindex="-1">Inventory</h2><button id="pin" type="button" class="ap-btn ap-icon ap-pin" aria-label="Pin app">◇</button><button id="size" type="button" class="ap-btn ap-icon" aria-label="Expand app">↗</button><button id="close" type="button" class="ap-btn ap-icon" aria-label="Close Apps">×</button></div><div class="ap-tabs"></div><div class="ap-scroll"><div class="ap-content"></div></div><div class="ap-bar"></div></section>');
 await p.evaluate(({variant,scale})=>{
   const node=(tag,cls="",value)=>{const e=document.createElement(tag);e.className=cls;if(value!==undefined)e.textContent=value;return e;};
   const div=(cls,...els)=>{const e=node("div","ap-"+cls);e.append(...els);return e;};
   const hint=text=>node("p","ap-hint",text),heading=text=>node("h3","ap-title",text);
   const button=(text,cls="")=>{const e=node("button","ap-btn "+cls,text);e.type="button";return e;};
   // Only the exact visible hierarchy from apps.js; no implementation of
   // cancel, receipt, app invoke, replay, or other action is mounted.
   const main=document.querySelector(".ap-content"),bar=document.querySelector(".ap-bar");
   const pending=heading("No receipt yet");pending.classList.add("ap-pending-receipt");main.append(pending,hint("The original request may still arrive."));
   const check=button("Check receipt","ap-retry");bar.append(check);
   if(variant==="review")bar.append(div("actions",button("Review again","ap-primary"),check));
   else if(variant==="cleared")main.append(hint("Your inputs were cleared. Cancel this request to use the form again."));
   if(variant!=="check only")main.append(hint("Cancelling won’t undo a request Studio already received."),button("Cancel pending request"));
   const els=[...document.querySelectorAll(".ap-panel,.ap-panel *")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
   window.acts=[];document.addEventListener("click",e=>{acts.push(e.target.textContent);e.preventDefault();},true);
 },{variant,scale});
 await p.setViewportSize({width,height});await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const sample=()=>p.evaluate(()=>{const box=e=>e.getBoundingClientRect().toJSON(),p=document.querySelector(".ap-panel"),s=document.querySelector(".ap-scroll"),b=document.querySelector(".ap-bar");return {panel:box(p),body:box(s),bar:box(b),top:box(document.querySelector(".ap-top")),aperture:s.clientHeight,bodyMax:s.scrollHeight-s.clientHeight,outer:p.scrollTop,outerMax:p.scrollHeight-p.clientHeight,barClient:b.clientHeight,barMax:b.scrollHeight-b.clientHeight,spill:Math.max(p.scrollWidth-p.clientWidth,s.scrollWidth-s.clientWidth,b.scrollWidth-b.clientWidth)}});
 const initial=await sample();
 if(height===640){const heading=p.locator(".ap-title");await heading.evaluate(e=>e.classList.remove("ap-pending-receipt"));assert.deepEqual(await sample(),initial,"Fitting normal receipt geometry must be unchanged");await heading.evaluate(e=>e.classList.add("ap-pending-receipt"));}
 const panel=p.locator(".ap-panel"),body=p.locator(".ap-scroll"),bar=p.locator(".ap-bar");
 const wheel=async(port,delta,scrollPort=port)=>{if(Math.abs(delta)<=1)return false;const a=await port.evaluate(e=>{const r=e.getBoundingClientRect(),top=Math.max(0,r.top+e.clientTop),bottom=Math.min(innerHeight,r.top+e.clientTop+e.clientHeight),x=r.x+r.width/2,y=(top+bottom)/2;return {x,y,hit:top<bottom&&e.contains(document.elementFromPoint(x,y))};});if(!a.hit)return false;await scrollPort.evaluate(e=>{window.wheelTrusted=false;window.wheelEnded=false;e.addEventListener("wheel",ev=>{if(ev.isTrusted)window.wheelTrusted=true},{once:true,passive:true});e.addEventListener("scrollend",ev=>{if(ev.isTrusted&&ev.target===e&&window.wheelTrusted)window.wheelEnded=true});});await p.mouse.move(a.x,a.y);await p.mouse.wheel(0,delta);try{await p.waitForFunction(()=>wheelTrusted&&wheelEnded,undefined,{timeout:1000});return true;}catch{return false;}};
 // The outer reader is not programmatically scrolled. A real header wheel
 // exposes the local reader before its own trusted wheel samples lines.
 let outerWheel=false;if(initial.outerMax>0&&initial.body.y>0)outerWheel=await wheel(p.locator(".ap-top"),Math.min(initial.outerMax,Math.round(initial.body.y)),panel);
 const exposed=await sample();
 const glyphs=(loc,selector)=>loc.evaluate((e,selector)=>{const a=e.closest(selector),r=a.getBoundingClientRect(),n=e.firstChild,out=[];
   const top=Math.max(0,r.top+a.clientTop),bottom=Math.min(innerHeight,r.top+a.clientTop+a.clientHeight),left=Math.max(0,r.left+a.clientLeft),right=Math.min(innerWidth,r.left+a.clientLeft+a.clientWidth);
   for(const m of n.data.matchAll(/\S/gu)){const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const g=q.getBoundingClientRect();out.push({id:m.index,c:m[0],x:g.x,y:g.y,w:g.width,h:g.height,full:g.width>0&&g.height>0&&g.top>=top-.5&&g.bottom<=bottom+.5&&g.left>=left-.5&&g.right<=right+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});}return out;
 },selector);
 async function readTarget(loc,port,selector){
   const first=await glyphs(loc,selector),wanted=new Set(first.map(g=>g.id)),ink=new Set(),attempted=new Set();let nativeWheels=0;
   for(const id of wanted){if(ink.has(id))continue;let geo=await glyphs(loc,selector),g=geo.find(x=>x.id===id);
     if(!g.full||!g.hit){const s=await port.evaluate(e=>{const r=e.getBoundingClientRect();return {y:(Math.max(0,r.top+e.clientTop)+Math.min(innerHeight,r.top+e.clientTop+e.clientHeight))/2,scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight}});
       const delta=Math.max(0,Math.min(s.max,s.scroll+Math.round(g.y+g.h/2-s.y)))-s.scroll;
       const key=JSON.stringify([s.scroll,delta]);if(!attempted.has(key)){attempted.add(key);if(await wheel(port,delta))nativeWheels++;}
       geo=await glyphs(loc,selector);g=geo.find(x=>x.id===id);
     }
     if(!g.full||!g.hit)continue;
     const visible=geo.filter(x=>x.full&&x.hit),clip={x:Math.max(0,Math.floor(Math.min(...visible.map(x=>x.x)))),y:Math.max(0,Math.floor(Math.min(...visible.map(x=>x.y))))};clip.width=Math.min(width,Math.ceil(Math.max(...visible.map(x=>x.x+x.w))))-clip.x;clip.height=Math.min(height,Math.ceil(Math.max(...visible.map(x=>x.y+x.h))))-clip.y;
     const shot=()=>p.screenshot({clip,animations:"disabled",caret:"hide",scale:"css"}),a=await shot();await loc.evaluate(e=>e.style.setProperty("color","transparent","important"));let b;try{b=await shot();}finally{await loc.evaluate(e=>e.style.removeProperty("color"));}assert.deepEqual(await glyphs(loc,selector),geo);
     const painted=await p.evaluate(async({a,b,clip,visible})=>{const decode=async bytes=>{
       let im,c;
       try{
         im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
         c=document.createElement("canvas");c.width=im.width;c.height=im.height;
       }catch{
         im?.close?.();
         // Same ordinary PNG image decode fallback as support/static_raster.cjs.
         // Native WebKit can reject the screenshot PNG Blob in createImageBitmap.
         im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));
         await im.decode();c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;
       }
       const ctx=c.getContext("2d");ctx.drawImage(im,0,0);im.close?.();return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data};
     };const [x,y]=await Promise.all([a,b].map(decode));if(x.w!==y.w||x.h!==y.h||x.w<=0||x.h<=0)throw Error("Raster viewport changed");return visible.filter(g=>{for(let j=Math.max(0,Math.floor(g.y-clip.y));j<Math.min(x.h,Math.ceil(g.y+g.h-clip.y));j++)for(let i=Math.max(0,Math.floor(g.x-clip.x));i<Math.min(x.w,Math.ceil(g.x+g.w-clip.x));i++){const k=4*(j*x.w+i);if(Math.max(...[0,1,2].map(n=>Math.abs(x.d[k+n]-y.d[k+n])))>16)return true;}return false;}).map(g=>g.id);},{a:[...a],b:[...b],clip,visible});painted.forEach(id=>ink.add(id));
   }return {text:await loc.textContent(),total:wanted.size,ink:ink.size,nativeWheels,glyphHeight:first[0]?.h};
 }
 if(variant==="check only"){assert.equal(await body.getByRole("button").count(),0);assert.equal(await bar.getByRole("button").count(),1);}
 const reads=[];for(const loc of [body.locator(".ap-title"),...await body.locator(".ap-hint").all(),...await body.getByRole("button",{name:"Cancel pending request"}).all()])reads.push(await readTarget(loc,body,".ap-scroll"));
 const controls=[],control=loc=>loc.evaluate(e=>{const r=e.getBoundingClientRect(),bar=e.closest(".ap-bar,.ap-scroll"),b=bar?.getBoundingClientRect(),top=Math.max(0,b?b.top+bar.clientTop:0),bottom=Math.min(innerHeight,b?b.top+bar.clientTop+bar.clientHeight:innerHeight),start=Math.max(top,r.top),end=Math.min(bottom,r.bottom),hit=y=>e.contains(document.elementFromPoint(r.x+r.width/2,y));return {text:e.textContent,focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),hit:hit(r.y+r.height/2),partialHit:end>start&&hit((start+end)/2),aperture:bottom-top,full:r.top>=top-.5&&r.bottom<=bottom+.5&&r.left>=0&&r.right<=innerWidth,rect:r.toJSON()};});
 const close=p.locator("#close"),cancel=body.getByRole("button",{name:"Cancel pending request"}),check=bar.getByRole("button",{name:"Check receipt"}),review=bar.getByRole("button",{name:"Review again"});
 const targets=[["close",close],...(variant!=="check only"?[["cancel",cancel]]:[]),...(variant==="review"?[["review",review]]:[]),["check",check]];
 const footer=[];
 await p.locator("#back").focus();for(let i=0;i<12;i++){
   await p.keyboard.press("Tab");
   for(const [key,loc] of targets)if(await loc.evaluate(e=>e===document.activeElement)&&!controls.some(c=>c.key===key)){
     controls.push({key,...await control(loc)});
     if(key==="review"||key==="check")footer.push(await readTarget(loc,bar,".ap-bar"));
   }
   if(controls.length===targets.length)break;
 }
 let reverse;for(let i=0;i<12;i++){if(await close.evaluate(e=>e===document.activeElement)){reverse=await control(close);break;}await p.keyboard.press("Shift+Tab");}
 const final=await sample();console.log("PENDING_RECEIPT_RECOVERY",JSON.stringify({width,height,scale,dir,variant,initial,exposed,outerWheel,reads,controls,footer,reverse,final}));
 if(initial.outerMax>0)assert.ok(outerWheel&&exposed.outer>initial.outer);if(height<300)assert.ok(reads.some(r=>r.nativeWheels>0));
 assert.ok(reads.every(x=>x.total>0&&x.ink===x.total)&&footer.length===(variant==="review"?2:1)&&footer.every(x=>x.total>0&&x.ink===x.total));
 assert.ok(controls.length===targets.length&&controls.every(c=>c.focus&&c.keyboard&&(c.rect.height<=c.aperture+.5?c.hit&&c.full:c.partialHit)));assert.ok(reverse?.focus&&reverse.hit&&reverse.full);assert.ok(final.spill<=1);assert.deepEqual(await p.evaluate(()=>acts),[]);
});
