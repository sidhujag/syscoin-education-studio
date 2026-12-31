const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const read=f=>fs.readFileSync(path.join(__dirname,"../portal",f),"utf8");
const a=read("app.js"),u=read("ui.js");
const watcher=u.match(/export function watchReaderScroll\([\s\S]*?\n}/)[0].replace("export ","");
const visible=a.match(/function directoryFocusVisible\([\s\S]*?\n}/)[0];
const restore=a.match(/if\(anchor\.visible&&!directoryFocusVisible\(target\)\)\{[\s\S]*?\n  }/)[0];
const block=a.slice(a.indexOf("function watchDirectoryReaders(){"),a.indexOf("function teamDirectoryFocus(){"));
const position=block.slice(block.indexOf("scrollEvents:filters")).match(/position:\(\)=>([^\n]+?),limit:/)[1];
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const kind of ["wheel","key"])test(`Horizontal reader owns ${dir} ${kind} ${width}`,async t=>{
 const b=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});const p=await b.newPage({viewport:{width,height:340},offline:true,reducedMotion:"reduce"});t.after(async()=>{await p.close();await b.close();});
 await p.setContent(`<html dir="${dir}"><style>#filters{width:260px;display:flex;gap:8px;overflow-x:auto;overflow-anchor:none}button{flex:none;width:80px;height:48px}</style><div id="filters">${Array.from({length:8},(_,i)=>`<button id="b${i}">Neutral ${i}</button>`).join("")}</div></html>`);
 await p.evaluate(({watcher,position,dir})=>{const filters=document.querySelector("#filters"),focused=document.querySelector("#b2");focused.focus({preventScroll:true});window.ends=[];filters.addEventListener("scrollend",e=>{if(e.isTrusted)ends.push(filters.scrollLeft)});filters.scrollLeft=dir==="rtl"?-80:80;window.watcher=new Function("filters","focused",watcher+"\nconst filterLimit=()=>Math.max(0,filters.scrollWidth-filters.clientWidth);return watchReaderScroll({events:document,scrollEvents:filters,focused:()=>document.activeElement===focused?focused:null,position:()=>"+position+",limit:filterLimit,horizontal:true});")(filters,focused);},{watcher,position,dir});
 await p.waitForFunction(()=>ends.length>0);const before=await p.locator("#filters").evaluate(e=>e.scrollLeft),n=await p.evaluate(()=>ends.length);
 if(kind==="key")await p.keyboard.press(dir==="rtl"?"ArrowLeft":"ArrowRight");else{const pt=await p.locator("#filters").evaluate(e=>{const r=e.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}});await p.mouse.move(pt.x,pt.y);await p.mouse.wheel(dir==="rtl"?-35:35,0);}
 await p.waitForFunction(({before,n})=>ends.slice(n).some(x=>x!==before),{before,n});
 const r=await p.evaluate(({visible,restore})=>{const filters=document.querySelector("#filters"),target=document.querySelector("#b2"),directoryFocusVisible=new Function(visible+"\nreturn directoryFocusVisible;")(),moved=watcher.snapshot()===target,full=directoryFocusVisible(target),anchor={visible:full&&!moved},parked=filters.scrollLeft;
 const extra=document.createElement("button");extra.textContent="Neutral added";extra.style.width="200px";filters.prepend(extra);const clipped=!directoryFocusVisible(target);
 new Function("anchor","target","directoryFocusVisible",restore)(anchor,target,directoryFocusVisible);
 return{moved,full,parked,clipped,after:filters.scrollLeft,focus:document.activeElement===target};},{visible,restore});
 assert.ok(r.full&&r.clipped&&r.focus&&r.moved&&r.parked===r.after,JSON.stringify(r));
});
