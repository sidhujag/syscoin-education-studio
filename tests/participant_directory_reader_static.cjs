// Isolate the actual passive presentation function and native fictional rows.
// No participant app, channel/member/contact operation, read or authority.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const dir=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(dir,"participants.js"),"utf8"),ui=fs.readFileSync(path.join(dir,"ui.js"),"utf8"),css=["style","participants"].map(f=>fs.readFileSync(path.join(dir,f+".css"),"utf8")).join("\n");
function extract(src,name){const m=new RegExp("^function "+name+"\\(","m").exec(src),a=m?.index,b=src.indexOf("\n}",a);assert.ok(a>=0&&b>a,name);return src.slice(a,b+2);}
assert.match(source,/readerBounds as visibleBounds,fullyInReader as fullyVisible/);
const visibility=withReaderClientLeft(ui,["readerBounds","fullyInReader","elementPlacement"].map(n=>extract(ui.replaceAll("export function","function"),n)).join("\n"))+"\nconst visibleBounds=readerBounds,fullyVisible=fullyInReader;\n";
const presentation=visibility+["uniqueAnchors","retainActions","updateRows","retainPager","restoreRowFocus",...(source.includes("function preserveTaskSelection(")?["preserveTaskSelection"]:[]),"replaceDirectory",...(source.includes("function watchDirectoryReader(")?["watchDirectoryReader"]:[])].map(n=>extract(source,n)).join("\n");
const reader=extract(ui.replace("export function watchReaderScroll(","function watchReaderScroll("),"watchReaderScroll");
assert.ok(reader.startsWith("function watchReaderScroll(")&&!reader.includes("\nexport "));
const code=reader+presentation+`
// Opening Workspace hides the main pane in the compact layout.
document.querySelector(".ph-main").hidden=matchMedia("(max-width: 750px)").matches;
const list=document.querySelector(".ph-list"),fallback=document.querySelector(".ph-search input"),reader=typeof watchDirectoryReader==="function"?watchDirectoryReader(list):null;
function row(id){const b=document.createElement("button");b.className="ph-nav";b.type="button";b.dataset.anchor="fiction:"+id;b.textContent="Fictional reference "+id;return b;}
let ids=Array.from({length:34},(_,i)=>i+1);list.append(...ids.map(row));
return {same(){const rows=ids.map(row);rows[0].textContent+=" updated";replaceDirectory(list,rows,fallback,reader);},change(){ids=[...ids.filter(id=>id!==15),15];replaceDirectory(list,ids.map(row),fallback,reader);}};
`;
let browser;before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
for(const width of [320,1180])for(const mode of ["stationary","wheel return","repeat same focus","repeat refocus","clipped","newer search"])test("Participant passive directory reader "+width+" "+mode,async t=>{
 const p=await browser.newPage({viewport:{width,height:400},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\n#participant-home{--ph-top:0px}</style><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar"><div class="ph-identity">Fictional workspace</div><label class="ph-search"><input type="search" aria-label="Fictional search"></label><div class="ph-list"></div></aside><div class="ph-main"></div></div></section></main></html>');
 await p.evaluate(code=>{window.fixture=new Function(code)();window.activations=[];document.addEventListener("click",e=>{activations.push(e.type);e.preventDefault();});},code);
 const focused=p.locator('[data-anchor="fiction:15"]'),search=p.locator(".ph-search input"),list=p.locator(".ph-list");
 const geometry=()=>list.evaluate(el=>{const b=el.getBoundingClientRect(),rect=id=>{const row=el.querySelector('[data-anchor="fiction:'+id+'"]'),r=row.getBoundingClientRect();return {top:r.top,bottom:r.bottom,full:r.top>=b.top&&r.bottom<=b.top+el.clientHeight,focused:row===document.activeElement,hit:row.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2))};};
   return {scroll:el.scrollTop,viewport:[b.top,b.top+el.clientHeight],focus:rect(15),marker:rect(16),newer:document.activeElement===document.querySelector(".ph-search input")};});
 await focused.evaluate(e=>{e.scrollIntoView({block:"center",behavior:"instant"});e.focus({preventScroll:true});});
 const before=await geometry();assert.ok(before.focus.focused&&before.focus.full&&before.marker.full,JSON.stringify(before));
 if(["wheel return","repeat same focus","repeat refocus"].includes(mode)){
   const b=await focused.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height/2);
   await p.evaluate(()=>{window.wheels=[];document.querySelector(".ph-list").addEventListener("wheel",e=>wheels.push([e.isTrusted,e.deltaY]),{passive:true});});
   await p.mouse.wheel(0,35);await p.waitForFunction(y=>document.querySelector(".ph-list").scrollTop===y+35,before.scroll);
   await p.mouse.wheel(0,-35);await p.waitForFunction(y=>document.querySelector(".ph-list").scrollTop===y,before.scroll);
   assert.deepEqual(await p.evaluate(()=>wheels),[[true,35],[true,-35]]);
   if(mode.startsWith("repeat")){
     await p.evaluate(()=>fixture.same());const carried=await geometry();
     assert.ok(carried.focus.focused&&carried.focus.full&&Math.abs(carried.marker.top-before.marker.top)<=1,JSON.stringify({before,carried}));
     if(mode==="repeat refocus"){await search.focus();await focused.focus();}
   }
 }else if(mode==="clipped"){
   await list.evaluate(e=>e.scrollTop+=e.clientHeight);assert.equal((await geometry()).focus.full,false);
 }else if(mode==="newer search"){await search.fill("Fictional");await search.focus();await search.evaluate(e=>e.setSelectionRange(1,5));}
 const chosen=await geometry();
 await p.evaluate(()=>{window.reveals=[];const old=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){if(this.matches("[data-anchor]"))reveals.push(this.dataset.anchor);return old.apply(this,args);};fixture.change();});
 const after=await geometry(),reveals=await p.evaluate(()=>window.reveals);
 console.log("PARTICIPANT_READER",JSON.stringify({width,mode,before,chosen,after,reveals}));
 if(mode==="stationary"||mode==="repeat refocus")assert.ok(after.focus.focused&&after.focus.full);
 else if(mode==="newer search"){assert.ok(after.newer);assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd]),["Fictional",1,5]);assert.deepEqual(reveals,[]);}
 else{
   assert.ok(after.focus.focused&&!after.focus.full);
   assert.deepEqual(reveals,[],"Deliberate reader motion cannot be replaced by focus reveal");
   if(mode==="wheel return"||mode==="repeat same focus"){
     const rowHeight=chosen.focus.bottom-chosen.focus.top,delta=after.marker.top-chosen.marker.top;
     assert.ok(after.marker.full&&after.marker.hit&&(Math.abs(delta)<=1||Math.abs(delta+rowHeight)<=1),JSON.stringify({chosen,after}));
   }
 }
 assert.deepEqual(await p.evaluate(()=>activations),[]);assert.deepEqual(requests,[]);
});
