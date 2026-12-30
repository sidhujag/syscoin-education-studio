// Detached production-shaped invitation receipt buttons; no application,
// invitation data, action activation, navigation, or requests.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const oldCss=css.replace(/\s*#email-invitations button\{min-width:44px;min-height:44px\}/,"");
const html=fs.readFileSync(path.join(portal,"index.html"),"utf8"),region=html.match(/<div id="email-invitations"[^>]*><\/div>/)?.[0].replace(" hidden>"," >");
const hosting=html.match(/<details id="hosting"[^>]*>\s*(<summary[^>]*>[\s\S]*?<\/summary>)/)?.[1];
assert.ok(region&&hosting);
const card=(label,detail,actions=true)=>'<article><div><strong>'+label+'</strong><small>'+detail+'</small></div>'+(actions?'<div class="buttons"><button type="button" aria-label="Reissue invitation for '+label+'">Reissue</button><button class="danger" type="button" aria-label="Revoke invitation for '+label+'">Revoke</button></div>':'')+'</article>';
const cards=card("a•••@b•••.test · 12345678","Invitation sent · Invitation expires 1/12/2027")+card("c•••@d•••.test · 87654321","Invitation delivery unconfirmed")+card("e•••@f•••.test · 00001111","Revoked",false);
const content=region.replace("></div>",">"+cards+"</div>");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const nextAction=(p,reverse=false)=>p.keyboard.press((process.platform==="darwin"&&p.context().browser().browserType().name()==="webkit"?"Alt+":"")+(reverse?"Shift+":"")+"Tab");
for(const width of [320,568,1180])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])for(const coarse of [false,true])if(scale!==3||coarse&&width!==568)test("Invitation receipt touch "+[width,scale,dir,coarse?"coarse":"fine"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",hasTouch:coarse,isMobile:coarse});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style id="theme">'+oldCss+'</style><main class="shell"><section id="settings"><section class="panel" id="collaboration"><details id="hosting" open>'+hosting+'<div class="settings-stack"><section id="assembly"><form id="shared-work"><h3>Goal &amp; direction</h3><p>Fictional local goal.</p></form><section id="team-invitations"><h3 id="assembly-heading">Invitations</h3>'+content+'</section></section></div></details></section></section></main></html>');
 await p.evaluate(scale=>{const els=[...document.querySelectorAll("#settings,#settings *")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
 const reader=p.locator("#email-invitations"),controls=reader.getByRole("button");assert.equal(await controls.count(),4);
 const measure=async()=>{
   const results=[];
   for(const b of await controls.all()){
    await b.scrollIntoViewIfNeeded();results.push(await b.evaluate(e=>{
      const r=e.getBoundingClientRect(),port=e.closest("#email-invitations"),pr=port.getBoundingClientRect(),x=r.left+r.width/2,hit=(x,y)=>e.contains(document.elementFromPoint(x,y)),glyphs=[],n=e.firstChild,q=new Range();
      let run=0,longest=0;for(let y=Math.floor(r.top)-1;y<=Math.ceil(r.bottom);y++){if(hit(x,y))longest=Math.max(longest,++run);else run=0;}
      for(const m of n.data.matchAll(/\S/gu)){q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const a=q.getBoundingClientRect();glyphs.push({full:a.width>0&&a.height>0&&a.left>=r.left-.5&&a.right<=r.right+.5&&a.top>=r.top-.5&&a.bottom<=r.bottom+.5,hit:hit(a.left+a.width/2,a.top+a.height/2)});}
      return {rect:[r.left,r.top,r.width,r.height],scroll:port.scrollTop,port:[pr.left,pr.top,pr.width,pr.height],
       continuous:longest,glyphs,hits:[hit(r.left+1,r.top+r.height/2),hit(r.right-1,r.top+r.height/2)],label:e.getAttribute("aria-label"),text:e.textContent,
       overflow:port.scrollWidth-port.clientWidth,doc:document.documentElement.scrollWidth-innerWidth};
    }));
   }
   return results;
 };
 const focus=async()=>{await reader.focus();for(const b of await controls.all()){await nextAction(p);assert.ok(await b.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"));}for(const b of (await controls.all()).slice(0,-1).reverse()){await nextAction(p,true);assert.ok(await b.evaluate(e=>e===document.activeElement));}await nextAction(p,true);assert.ok(await reader.evaluate(e=>e===document.activeElement));};
 const reset=()=>p.evaluate(()=>{window.scrollTo(0,0);document.getElementById("email-invitations").scrollTop=0;});
 await reset();const old=await measure();await focus();
 await p.evaluate(css=>document.getElementById("theme").textContent=css,css);await reset();const next=await measure();await focus();
 console.log("INVITE_TOUCH",JSON.stringify({width,scale,dir,coarse,old,next}));
 for(const [i,n] of next.entries()){
  assert.ok(n.glyphs.length===n.text.length&&n.glyphs.every(g=>g.full&&g.hit)&&n.hits.every(Boolean)&&n.overflow<=1&&n.doc<=1,JSON.stringify({i,n}));
  assert.equal(n.label,old[i].label);
  if(coarse)assert.ok(n.rect[2]>=44&&n.rect[3]>=44&&n.continuous>=44,JSON.stringify(n));
  else assert.deepEqual(n,old[i]);
 }
 if(coarse&&scale===1)assert.ok(old.every(n=>n.rect[3]<44));
 assert.deepEqual(requests,[]);
});
