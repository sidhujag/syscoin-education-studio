// Detached fictional participant row labels; no app, data, navigation, or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium}=require("playwright-core");
const css=["style.css","participants.css"].map(f=>fs.readFileSync(path.join(__dirname,"../portal",f),"utf8")).join("\n");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,568,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])test("Participant row logical trailing labels "+[width,scale,dir].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:500},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><main id="participant-home" style="width:calc(100% - 20px);margin:10px"><div class="ph-list"><button class="ph-nav" type="button">Tasks<small class="ph-count">Page 2</small></button><div class="ph-member"><span class="ph-face" aria-hidden="true">F</span><strong>Example</strong><small>Role</small></div></div></main></html>');
  const result=await p.evaluate(({scale,dir})=>{
    const rows=[...document.querySelectorAll(".ph-nav,.ph-member")];
    const sizes=rows.flatMap(r=>[r,...r.children]).map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
    for(const [e,size] of sizes)e.style.fontSize=size*scale+"px";
    return rows.map(row=>{
      const label=row.lastElementChild,r=row.getBoundingClientRect(),l=label.getBoundingClientRect(),s=getComputedStyle(row);
      const expected=parseFloat(s.paddingInlineEnd)+parseFloat(s.borderInlineEndWidth);
      const end=dir==="rtl"?l.left-r.left:r.right-l.right;
      const at=document.elementFromPoint(l.x+l.width/2,l.y+l.height/2);
      return {end,expected,full:l.left>=r.left&&l.right<=r.right&&l.top>=r.top&&l.bottom<=r.bottom,hit:at===label||label.contains(at)};
    });
  },{scale,dir});
  for(const row of result)assert.ok(row.full&&row.hit&&Math.abs(row.end-row.expected)<=1,JSON.stringify(row));
  await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.className),"ph-nav");
  assert.deepEqual(requests,[]);
});
