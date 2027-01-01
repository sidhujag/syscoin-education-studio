// Detached passive page copy and one inert button label. No sign-in script,
// network, account/session information or activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8"),source=fs.readFileSync(path.join(portal,"signin.html"),"utf8");
const brand=source.match(/<div class="brand">[\s\S]*?<\/div>/)[0].replace(/\ssrc="[^"]*"/,""),heading=source.match(/<h1 id="welcome"[^>]*>[\s\S]*?<\/h1>/)[0],help=source.match(/<\/h1>(<p>[\s\S]*?<\/p>)/)[1],status=source.match(/<div role="status" id="feedback">[\s\S]*?<\/div>/)[0],retry=source.match(/<button id="retry"[^>]*>[\s\S]*?<\/button>/)[0].replace(" hidden","").replace("<button ","<button type=\"button\" ");
let browser;before(async()=>browser=process.env.STUDIO_STATIC_WEBKIT==="1"?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale,touch] of [[240,118,1,true],[240,118,3,true],[260,118,3,false],[270,118,3,true],[280,180,3,true],[320,240,1,true],[320,240,2,true],[320,240,3,true],[320,240,1,false],[1180,640,1,false]])for(const dir of ["ltr","rtl"])
test("Inert entry retry label "+[width,height,scale,touch,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch:touch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><body class="login"><main class="gate">'+brand+heading+help+'<div id="google" aria-hidden="true"></div>'+status+retry+'</main></body></html>');
 await p.evaluate(scale=>{const es=[...document.querySelectorAll(".gate,.gate *")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");},scale);
 await p.keyboard.press("Tab");
 const observed=await p.evaluate(()=>{
  const status=document.querySelector("#feedback"),button=document.querySelector("#retry"),r=button.getBoundingClientRect(),scroll=scrollY,ring=5;
  const focus=document.activeElement===button&&button.matches(":focus-visible"),full=r.top>=ring-.5&&r.bottom<=innerHeight-ring+.5&&r.left>=ring-.5&&r.right<=innerWidth-ring+.5;
  const xs=[-21.5,0,21.5].map(d=>r.x+r.width/2+d),ys=[-21.5,0,21.5].map(d=>r.y+r.height/2+d),hit44=xs.every(x=>button.contains(document.elementFromPoint(x,ys[1])))&&ys.every(y=>button.contains(document.elementFromPoint(xs[1],y)));
  let labels=[];
  for(const n of [status.firstChild,button.firstChild]){
   const seen=[];for(let i=0;i<n.length;i++)if(!/\s/.test(n.data[i])){
    const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);let g=q.getBoundingClientRect();if(g.top<0||g.bottom>innerHeight){scrollBy(0,g.top+g.height/2-innerHeight/2);g=q.getBoundingClientRect()}
    seen.push(g.width>0&&g.height>0&&g.left>=-.5&&g.right<=innerWidth+.5&&g.top>=-.5&&g.bottom<=innerHeight+.5&&n.parentElement.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)));
   }labels.push({id:n.parentElement.id,glyphs:seen});
  }
  scrollTo(0,scroll);
  return {coarse:matchMedia("(any-pointer:coarse)").matches,focus,full,hit44,box:r.toJSON(),labels,overflow:document.documentElement.scrollWidth-innerWidth};
 });
 console.log("ENTRY_RETRY_LABEL",JSON.stringify({width,height,scale,touch,dir,observed}));
 assert.equal(observed.coarse,touch);assert.ok(observed.focus&&observed.full&&observed.overflow===0,JSON.stringify(observed));
 assert.deepEqual(observed.labels.map(x=>x.glyphs.length),[20,8]);assert.ok(observed.labels.every(x=>x.glyphs.every(Boolean)));
 if(touch)assert.ok(observed.box.height>=44&&observed.box.width>=44&&observed.hit44,JSON.stringify(observed));
 if(!touch&&scale===1)assert.ok(observed.box.height>=41&&observed.box.height<44,JSON.stringify(observed.box));
});
