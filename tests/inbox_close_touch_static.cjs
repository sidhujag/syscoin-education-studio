// Literal Inbox header only; fictional static body, no app or inbox actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const open=html.match(/<dialog id="chat-inbox"[^>]*>/)[0],row=html.slice(html.indexOf(open)+open.length).match(/<div class="row">[\s\S]*?<\/div>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height] of [[320,240],[390,760],[568,280],[1180,760]])
for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const hasTouch of [true,false])
test("Inbox Close · "+width+"x"+height+" text="+scale+" "+dir+" "+(hasTouch?"coarse":"fine"),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+open+row+'<p>Fictional reading.</p></dialog></html>');
  await p.evaluate(scale=>{
    const modal=document.querySelector("dialog");modal.showModal();
    const nodes=[...modal.querySelector(".row").children],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
    nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));document.activeElement?.blur();
  },scale);
  const b=p.getByRole("button",{name:"Close inbox",exact:true});
  assert.equal(await p.getByRole("heading",{name:"Inbox",exact:true}).count(),1);
  assert.equal(await b.count(),1);
  const result=await b.evaluate(e=>{
    const title=e.parentElement.firstElementChild;
    const rect=n=>{const {x,y,right,bottom,width,height}=n.getBoundingClientRect();return {x,y,right,bottom,width,height};};
    const b=rect(e),h=rect(title),r=rect(e.parentElement),x=b.x+b.width/2,y=b.y+b.height/2;
    // Sample along the horizontal and vertical target axes; rounded
    // diagonal corners are not part of the circular button.
    const sample=[[-1,0],[0,0],[1,0],[0,-1],[0,1]].map(([dx,dy])=>e.contains(document.elementFromPoint(x+dx*(b.width/2-1),y+dy*(b.height/2-1))));
    return {b,h,r,coarse:matchMedia("(any-pointer:coarse)").matches,sample,doc:document.documentElement.scrollWidth};
  });
  assert.equal(result.coarse,hasTouch);
  const size=hasTouch?44:38,inside=(a,z)=>a.x>=z.x-.6&&a.y>=z.y-.6&&a.right<=z.right+.6&&a.bottom<=z.bottom+.6;
  const {b:box,h,r}=result;
  assert.deepEqual([box.width,box.height],[size,size]);
  assert.ok(result.sample.every(Boolean)&&result.doc<=width&&inside(box,r)&&inside(box,{x:0,y:0,right:width,bottom:height})&&
    (h.right<=box.x+.6||box.right<=h.x+.6||h.bottom<=box.y+.6),JSON.stringify(result));
  assert.deepEqual(requests,[]);
});
