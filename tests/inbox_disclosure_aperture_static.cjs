// Inert Inbox markup and CSS only: no portal scripts, records, or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const html=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[320,240,3],[320,240,2],[320,340,3],[390,240,3],[568,240,3],[1180,480,1],[320,480,1]])
for(const dir of ["ltr","rtl"])for(const hasTouch of [false,true])
test("Inbox disclosure full keyboard aperture "+[width,height,scale,dir,hasTouch].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+html+'</html>');
  await p.evaluate(scale=>{
    const dialog=document.querySelector("#chat-inbox");dialog.showModal();
    const es=[...document.querySelectorAll("*")].filter(e=>e instanceof HTMLElement);
    const sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  const summary=p.locator("#organize>summary");assert.equal(await summary.textContent(),"Clean up conversations");
  for(let i=0;i<4&&!await summary.evaluate(e=>e===document.activeElement);i++){
    await p.keyboard.press("Tab");
    assert.ok(await p.evaluate(()=>[document.querySelector("#chat-inbox"),document.querySelector("#inbox-close"),document.querySelector("#inbox-notify"),document.querySelector("#organize>summary")].includes(document.activeElement)));
  }
  const g=await summary.evaluate(e=>{
    const dialog=e.closest("dialog"),r=e.getBoundingClientRect(),b=dialog.getBoundingClientRect();
    const inner={left:b.left+dialog.clientLeft,right:b.left+dialog.clientLeft+dialog.clientWidth,top:b.top+dialog.clientTop,bottom:b.top+dialog.clientTop+dialog.clientHeight};
    const within=(rect,outer)=>rect.left>=outer.left-.6&&rect.right<=outer.right+.6&&rect.top>=outer.top-.6&&rect.bottom<=outer.bottom+.6;
    const node=e.firstChild,range=new Range();let glyphs=0,all=true;
    for(let i=0;i<node.length;i++){
      if(/\s/.test(node.textContent[i]))continue;
      range.setStart(node,i);range.setEnd(node,i+1);
      for(const box of range.getClientRects()){
        glyphs++;
        all&&=box.width>0&&box.height>0&&within(box,inner)&&e.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2));
      }
    }
    const x=r.x+r.width/2,y=r.y+r.height/2,hit=(x,y)=>e.contains(document.elementFromPoint(x,y));
    return {w:b.width,rect:r.toJSON(),inner,glyphs,all,focused:e===document.activeElement&&e.matches(":focus-visible"),
      full:within(r,inner),dialogInside:within(b,{left:0,right:innerWidth,top:0,bottom:innerHeight}),
      center:hit(x,y),nominal:hit(x-21,y)&&hit(x+21,y)&&hit(x,y-21)&&hit(x,y+21),coarse:matchMedia("(any-pointer:coarse)").matches,
      overflow:document.documentElement.scrollWidth-innerWidth};
  });
  assert.ok(g.focused&&g.full&&g.all&&g.glyphs===20&&g.dialogInside&&g.center&&g.overflow<=1,JSON.stringify(g));
  assert.equal(g.coarse,hasTouch);
  if((width===320&&height===240&&scale===3)||(!hasTouch&&scale===1&&width===1180))
    assert.equal(g.w,width===320?296:470,JSON.stringify(g));
  if(hasTouch)assert.ok(g.rect.width>=44&&g.rect.height>=44&&g.nominal,JSON.stringify(g));
  await p.keyboard.press("Shift+Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"inbox-notify");
  assert.deepEqual(requests,[]);
});
