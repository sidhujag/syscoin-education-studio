// Exact isolated attachment tab keyboard handler with inert local selection.
// No application, actual conversation, media, source read or action.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const dir=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(dir,"thread-files.js"),"utf8"),css=fs.readFileSync(path.join(dir,"style.css"),"utf8");
const categories=source.match(/^const categories=\{[^\n]+\};$/m)[0];
const handler=source.match(/    tab\.onkeydown=event=>\{[\s\S]*?\n    \};/)[0];
const code=categories+`
const keys=Object.keys(categories),tabs=document.querySelector(".shelf-tabs");
let category="";window.selections=[];
function select(key){
 if(category===key)return;
 category=key;selections.push(key);
 for(const tab of tabs.children){const active=key===tab.dataset.category;tab.tabIndex=active?0:-1;tab.setAttribute("aria-selected",String(active));}
}
for(const key of keys){
 const tab=document.createElement("button");tab.type="button";tab.className="shelf-tab";tab.dataset.category=key;tab.textContent=categories[key];tab.setAttribute("role","tab");
 ${handler}
 tabs.append(tab);
}
select(window.initialCategory);window.selections=[];
document.addEventListener("keydown",e=>{window.lastKey={key:e.key,trusted:e.isTrusted,prevented:e.defaultPrevented,alt:e.altKey,ctrl:e.ctrlKey,meta:e.metaKey,shift:e.shiftKey};});
`;
let browser;before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
const cases=[
 ["ArrowLeft","links","media"],["ArrowRight","media","links"],["Home","links","media"],["End","media","links"],
 ["ArrowLeft","media","links"],["ArrowRight","links","media"],
 ...["Alt+ArrowLeft","Alt+ArrowRight","Control+Home","Control+End","Meta+ArrowLeft","Meta+ArrowRight","Shift+Home","Shift+End"].flatMap(key=>["media","links"].map(tab=>[key,tab,tab]))
];
for(const width of [320,1180])for(const direction of ["ltr","rtl"])for(const [key,initial,ltrExpected] of cases)test("Attachment tabs · native "+key+" from "+initial+" at "+width+" "+direction,async t=>{
 const keys=["media","links"],i=keys.indexOf(initial);
 const expected=direction==="rtl"&&key==="ArrowLeft"?keys[(i+1)%keys.length]:
   direction==="rtl"&&key==="ArrowRight"?keys[(i+keys.length-1)%keys.length]:ltrExpected;
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html lang="en" dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nmain{width:min(90vw,330px);margin:auto}.before,.after{height:450px}</style><div class="before"></div><main><div class="thread-shelf"><div class="shelf-tabs" role="tablist" aria-label="Fictional attachments"></div><div class="shelf-panel" role="tabpanel"><button type="button" id="next">Static next control</button></div></div></main><div class="after"></div></html>');
 await p.evaluate(({code,initial})=>{window.initialCategory=initial;new Function(code)();window.activations=[];document.addEventListener("click",e=>{activations.push(e.type);e.preventDefault();});},{code,initial});
 const tab=p.locator('[data-category="'+initial+'"]');await tab.focus();
 const beforeX=await tab.evaluate(el=>el.getBoundingClientRect().x);
 await p.keyboard.press(key);
 const current=await p.evaluate(()=>({key:lastKey,selected:document.querySelector('.shelf-tab[aria-selected="true"]').dataset.category,
   active:document.activeElement.dataset.category,x:document.activeElement.getBoundingClientRect().x,tabbing:[...document.querySelectorAll(".shelf-tab")].filter(e=>e.tabIndex===0).map(e=>e.dataset.category),selections:[...selections]}));
 const modified=key.includes("+");
 assert.equal(current.key.key,key.split("+").at(-1));assert.ok(current.key.trusted,JSON.stringify(current));
 assert.deepEqual([current.key.alt,current.key.ctrl,current.key.meta,current.key.shift],["Alt","Control","Meta","Shift"].map(mod=>key.startsWith(mod+"+")));
 assert.equal(current.selected,expected,JSON.stringify(current));assert.equal(current.active,expected);
 if(initial===(direction==="rtl"?"media":"links")&&key==="ArrowLeft")assert.ok(current.x<beforeX,"Left must move visually left");
 if(initial===(direction==="rtl"?"links":"media")&&key==="ArrowRight")assert.ok(current.x>beforeX,"Right must move visually right");
 assert.deepEqual(current.tabbing,[expected]);assert.deepEqual(current.selections,modified?[]:[expected]);
 assert.equal(current.key.prevented,!modified,"Only unmodified tab navigation owns the key");
 // Native sequential navigation leaves the one active tab, irrespective of
 // category or browser shortcut; no attachment/category action is mounted.
 await p.keyboard.press("Tab");assert.ok(await p.locator("#next").evaluate(e=>e===document.activeElement));
 assert.deepEqual(await p.evaluate(()=>activations),[]);assert.deepEqual(requests,[]);
});
