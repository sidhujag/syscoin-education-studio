// Exact Settings View team anchor and its adjacent authored row. No navigation,
// invitation actions, account data, requests or application scripts.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const row=html.match(/<div class="buttons">\s*<button type="button" id="invite-agent"[\s\S]*?<\/div>/)?.[0].replace('id="invite-agent" hidden','id="invite-agent"').replace('href="#team" hidden','href="#team"');
const heading=html.match(/<div class="row"><h3 id="assembly-heading"[^>]*>[\s\S]*?<\/div>/)?.[0];
const host=html.match(/<details id="hosting"[^>]*>\s*(<summary[^>]*>[\s\S]*?<\/summary>)/)?.[1];
assert.ok(row&&heading&&host&&row.includes(">View team</a>"));
const oldCss=css.replace(/,#assembly-team(?=\{min-height:44px\})/,"").replace(/,#assembly-team(?=\{display:inline-flex;align-items:center\})/,"");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const nextAction=(p,reverse=false)=>p.keyboard.press((process.platform==="darwin"&&p.context().browser().browserType().name()==="webkit"?"Alt+":"")+(reverse?"Shift+":"")+"Tab");
for(const width of [320,568,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const coarse of [false,true])test("Settings View team native touch "+[width,scale,dir,coarse?"coarse":"fine"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:720},offline:true,serviceWorkers:"block",hasTouch:coarse,isMobile:coarse});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style id="theme">'+oldCss+'</style><main class="shell"><section id="settings"><section class="panel" id="collaboration"><details id="hosting" open>'+host+'<div class="settings-stack"><section id="assembly"><form id="shared-work"><h3>Goal &amp; direction</h3><p>Fictional local goal.</p></form><section id="team-invitations">'+heading+'<p id="assembly-detail">The coordinator reviews new applications.</p>'+row+'</section></section></div></details></section></section></main></html>');
 await p.evaluate(scale=>{const els=[...document.querySelectorAll("#settings,#settings *")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
 const link=p.getByRole("link",{name:"View team",exact:true}),invite=p.locator("#invite-agent");
 const measure=async()=>{await link.scrollIntoViewIfNeeded();return link.evaluate(el=>{
   const r=el.getBoundingClientRect(),neighbor=document.getElementById("invite-agent"),b=neighbor.getBoundingClientRect(),x=r.left+r.width/2;
   const hit=(x,y)=>el.contains(document.elementFromPoint(x,y)),glyphs=[],n=el.firstChild,range=new Range();
   for(const m of n.data.matchAll(/\S/gu)){range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const v=range.getBoundingClientRect();
     glyphs.push({full:v.width>0&&v.height>0&&v.left>=r.left-.5&&v.right<=r.right+.5&&v.top>=r.top-.5&&v.bottom<=r.bottom+.5,hit:hit(v.left+v.width/2,v.top+v.height/2)});}
   let run=0,longest=0;for(let y=Math.floor(r.top)-1;y<=Math.ceil(r.bottom);y++){if(hit(x,y))longest=Math.max(longest,++run);else run=0;}
   return {rect:[r.left,r.top,r.width,r.height],neighbor:[b.left,b.top,b.width,b.height],hit:hit(r.left+1,r.top+r.height/2)&&hit(r.right-1,r.top+r.height/2),continuous:longest,
    overlap:r.left<b.right&&r.right>b.left&&r.top<b.bottom&&r.bottom>b.top,doc:document.documentElement.scrollWidth-innerWidth,glyphs,href:el.getAttribute("href")};
 });};
 const focus=async()=>{await invite.focus();await nextAction(p);assert.ok(await link.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"));await nextAction(p,true);assert.ok(await invite.evaluate(e=>e===document.activeElement));};
 const old=await measure();await focus();
 await p.evaluate(css=>document.getElementById("theme").textContent=css,css);
 const next=await measure();await focus();
 console.log("VIEW_TEAM_TARGET",JSON.stringify({width,scale,dir,coarse,old,next}));
 assert.equal(next.href,"#team");assert.ok(next.glyphs.length===8&&next.glyphs.every(g=>g.full&&g.hit)&&next.hit&&!next.overlap&&next.doc<=1,JSON.stringify(next));
 if(coarse)assert.ok(next.rect[3]>=44&&next.continuous>=44,JSON.stringify(next));
 else assert.deepEqual(next,old);
 if(coarse&&scale===1)assert.ok(old.rect[3]<44,"actual old short hit target");
 assert.deepEqual(requests,[]);
});
