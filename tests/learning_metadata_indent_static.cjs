// Detached native disclosure artwork. The actual title/subtitle constructor
// is isolated from the portal; no records, requests or action handlers.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
const source=fs.readFileSync(path.resolve(__dirname,"../portal/learning.js"),"utf8");
const detail=source.match(/function detail\(title,subtitle\)[\s\S]*?\n}/)?.[0];
assert.ok(detail,"the native disclosure constructor must exist");
const engine=process.env.STUDIO_BROWSER_ENGINE==="webkit"?webkit:chromium;
let browser,page;
before(async()=>{
 browser=await engine.launch(engine===chromium?{executablePath:process.env.CHROME_PATH}:{});
 page=await browser.newPage({offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
});
after(async()=>browser?.close());
for(const width of [320,568,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])
test(`Learning disclosure starts its metadata beside the marker at ${width}px ${scale}× ${dir}`,async()=>{
 await page.setViewportSize({width,height:340});
 await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section class="panel" id="work-tools"><details class="learn learn-item" id="experiments" data-work-tool open><summary>Experiments &amp; results</summary></details></section></main></html>');
 const title="#1 · "+(dir==="rtl"?"مثال":"Example"),subtitle="review · "+(dir==="rtl"?"نص تجريبي":"Fictional text");
 await page.evaluate(({detail,scale,title,subtitle})=>{
   const node=(tag,cls="",text="")=>{const e=document.createElement(tag);e.className=cls;e.textContent=text;return e;};
   const note=copy=>node("small","",copy);
   const row=Function("node","note",detail+";return detail")(node,note)(title,subtitle);
   row.dataset.studyId="1";document.querySelector("#experiments").append(row);
   const nodes=[...document.querySelectorAll("main,main *")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
   nodes.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");
 },{detail,scale,title,subtitle});
 // Native keyboard navigation to the inner disclosure; don't toggle it.
 await page.keyboard.press("Tab");await page.keyboard.press("Tab");
 const actual=await page.evaluate(()=>{
   const summary=document.querySelector("[data-study-id] summary"),small=summary.querySelector("small"),
     strong=summary.querySelector("strong"),r=summary.getBoundingClientRect(),box=small.getBoundingClientRect();
   const range=document.createRange();range.selectNodeContents(small);
   const ink=range.getBoundingClientRect(),rtl=document.documentElement.dir==="rtl",fromStart=rect=>rtl?r.right-rect.right:rect.left-r.left;
   const rfs=parseFloat(getComputedStyle(document.documentElement).fontSize);
   return {title:strong.textContent,subtitle:small.textContent,
     focus:document.activeElement===summary&&summary.matches(":focus-visible"),
     hit:summary.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
     indent:fromStart(box),textIndent:fromStart(ink),expected:1.1*rfs,
     positive:ink.width>0&&ink.height>0,
     contained:ink.left>=box.left-.5&&ink.right<=box.right+.5&&ink.top>=box.top-.5&&ink.bottom<=box.bottom+.5,
     overflow:document.documentElement.scrollWidth-innerWidth};
 });
 assert.equal(actual.title,title);assert.equal(actual.subtitle,subtitle);
 assert.ok(actual.focus&&actual.hit&&actual.positive&&actual.contained&&actual.overflow<=1,JSON.stringify(actual));
 assert.ok(Math.abs(actual.indent-actual.expected)<=.5&&Math.abs(actual.textIndent-actual.expected)<=.5,JSON.stringify(actual));
});
