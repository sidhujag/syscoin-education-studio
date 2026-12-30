// Passive native Chats search text only. No application or activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
const markup=fs.readFileSync(path.resolve(__dirname,"../portal/index.html"),"utf8");
const find=markup.slice(markup.indexOf('<div class="rail-find">'),markup.indexOf('<div class="rail-scroll"'));
assert.ok(find.includes('id="rail-search"'));
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test(`Rail search full native text line ${width} ${scale}× ${dir}`,async t=>{
 const p=await browser.newPage({viewport:{width,height:180},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="'+(width<860?'rail-only':'with-rail')+'"><aside id="chat-rail" aria-label="Chats"><button id="previous" type="button">Back</button>'+find+'<div class="rail-scroll"><p>Fictional results</p></div></aside><div class="chat-head"></div><section id="chat-body"></section></dialog>');
 await p.evaluate(scale=>{document.querySelector("dialog").showModal();const e=document.querySelector("#rail-search");e.style.setProperty("font-size",parseFloat(getComputedStyle(e).fontSize)*scale+"px","important");},scale);
 const field=p.locator("#rail-search");
 const geometry=()=>field.evaluate(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e),a=e.closest("#chat-rail"),b=a.getBoundingClientRect();return {w:r.width,h:r.height,line:parseFloat(s.lineHeight),value:e.value,focus:e===document.activeElement,focusVisible:e.matches(":focus-visible"),full:r.top>=Math.max(0,b.top+a.clientTop)-.5&&r.bottom<=Math.min(innerHeight,b.top+a.clientTop+a.clientHeight)+.5&&r.left>=b.left+a.clientLeft-.5&&r.right<=b.left+a.clientLeft+a.clientWidth+.5,hit:document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===e};});
 async function glyphs(){
   await field.evaluate(e=>{e.blur();e.setSelectionRange(0,0);e.scrollLeft=0;e.scrollIntoView({block:"center",behavior:"instant"});});
   const g=await geometry(),shot=()=>field.screenshot({scale:"css",caret:"hide",animations:"disabled"}),paint=await shot();
   await field.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent"));let blank;
   try{blank=await shot();}finally{await field.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"));}
   const mask=await p.evaluate(async urls=>{
     const [a,b]=await Promise.all(urls.map(async url=>{const im=new Image();im.src=url;await im.decode();const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data};}));
     if(a.w!==b.w||a.h!==b.h)return {sameSize:false};
     const delta=i=>Math.max(...[0,1,2].map(j=>Math.abs(a.d[i+j]-b.d[i+j])));let peak=0;for(let i=0;i<a.d.length;i+=4)peak=Math.max(peak,delta(i));
     const pts=[];for(let i=0;i<a.d.length;i+=4)if(peak&&delta(i)>=peak/4)pts.push([i/4%a.w,Math.floor(i/4/a.w)]);
     if(!pts.length)return {sameSize:true,peak,count:0};
     const x=Math.min(...pts.map(v=>v[0])),y=Math.min(...pts.map(v=>v[1])),end=Math.max(...pts.map(v=>v[1]));
     return {sameSize:true,peak,count:pts.length,inkH:end-y+1,minY:y,maxY:end,h:a.h,w:a.w,pixels:pts.map(([u,v])=>`${u-x},${v-y}`)};
   },[paint,blank].map(b=>"data:image/png;base64,"+b.toString("base64")));
   return {g,mask};
 }
 for(const value of ["Åg","عَرَ"]){
   await p.locator("#previous").focus();await p.keyboard.press("Tab");assert.ok(await field.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
   await field.fill("");await p.keyboard.type(value);await field.press("End");await field.press("Space");await field.press("Backspace");assert.equal(await field.inputValue(),value);
   await field.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));const first=await geometry();assert.ok(first.focus&&first.focusVisible&&first.full&&first.hit,JSON.stringify(first));
   if(scale===1)assert.equal(first.h,width<860?44:40,"ordinary native field height unchanged");
   const actual=await glyphs();await field.evaluate(e=>e.style.setProperty("height",Math.max(40,2.25*parseFloat(getComputedStyle(e).fontSize))+"px","important"));let tall;
   try{tall=await glyphs();}finally{await field.evaluate(e=>e.style.removeProperty("height"));}
   assert.ok(actual.g.full&&actual.g.hit&&tall.g.full&&tall.g.hit&&Math.abs(actual.g.w-tall.g.w)<.5,JSON.stringify({actual:actual.g,tall:tall.g}));
   assert.ok(actual.mask.sameSize&&tall.mask.sameSize&&actual.mask.peak>=100&&tall.mask.peak>=100&&actual.mask.count>0&&tall.mask.count>0,"positive native glyphs in both controls");
   const a=new Set(actual.mask.pixels),b=new Set(tall.mask.pixels),difference=[...a].filter(x=>!b.has(x)).length+[...b].filter(x=>!a.has(x)).length;
   const stats=m=>({peak:m.peak,count:m.count,inkH:m.inkH,minY:m.minY,maxY:m.maxY,h:m.h});
   const evidence={width,scale,dir,value,difference,actual:stats(actual.mask),tall:stats(tall.mask)};
   console.log("CHAT_SEARCH_INK",JSON.stringify(evidence));
   assert.equal(actual.mask.inkH,tall.mask.inkH,JSON.stringify(evidence));
   assert.ok(difference<=Math.max(3,Math.ceil(tall.mask.count*.01)),JSON.stringify(evidence));
   assert.ok(actual.mask.minY>=1&&actual.mask.maxY<=actual.mask.h-2&&tall.mask.minY>=1&&tall.mask.maxY<=tall.mask.h-2,"both native ink masks must clear the vertical edges");
   assert.ok(Math.abs((await geometry()).h-actual.g.h)<.5);assert.equal(await field.inputValue(),value);
 }
 assert.deepEqual(requests,[]);
});
