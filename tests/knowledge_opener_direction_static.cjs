// Detached exact launcher markup, no app, navigation, or control activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style.css","knowledge.css"].map(f=>fs.readFileSync(path.join(portal,f),"utf8")).join("\n");
const markup=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<button id="open-knowledge"[\s\S]*?<\/button>/)[0].replace(" hidden>",">");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,540,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])test("Knowledge opener logical edges "+[width,scale,dir].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:720},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><main style="padding:10px">'+markup+'</main></html>');
  const actual=await p.evaluate(({scale,dir})=>{
    const row=document.getElementById("open-knowledge"),[icon,label,arrow]=row.children;
    for(const [el,size] of [row,label,label.firstElementChild,arrow].map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]))el.style.setProperty("font-size",size*scale+"px","important");
    const rect=el=>el.getBoundingClientRect(),r=rect(row),i=rect(icon),l=rect(label),a=rect(arrow),style=getComputedStyle(row);
    const startPad=parseFloat(style.paddingInlineStart)+parseFloat(style.borderInlineStartWidth),endPad=parseFloat(style.paddingInlineEnd)+parseFloat(style.borderInlineEndWidth);
    const rtl=dir==="rtl",start=rtl?r.right-i.right:i.left-r.left,end=rtl?a.left-r.left:r.right-a.right;
    const text=label.firstChild,range=new Range();range.selectNode(text);const first=range.getClientRects()[0];
    const anchor=rtl?l.right-first.right:first.left-l.left;
    return {start,end,startPad,endPad,anchor,order:rtl?i.left>=l.right-.6&&l.left>=a.right-.6:i.right<=l.left+.6&&l.right<=a.left+.6,
      full:a.left>=r.left&&a.right<=r.right&&l.left>=r.left&&l.right<=r.right&&document.documentElement.scrollWidth<=innerWidth+1};
  },{scale,dir});
  assert.ok(actual.full&&actual.order&&Math.abs(actual.start-actual.startPad)<=1,JSON.stringify(actual));
  assert.ok(Math.abs(actual.end-actual.endPad)<=1&&Math.abs(actual.anchor)<=1,JSON.stringify(actual));
  await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"open-knowledge");
  assert.deepEqual(requests,[]);
});
