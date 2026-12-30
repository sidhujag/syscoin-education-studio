// Detached native History header/filter controls. Exact markup and CSS;
// no application, conversation data, requests or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const source=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=source("style.css"),markup=source("index.html").match(/<dialog id="chat-history"[\s\S]*?<\/dialog>/)[0];
const expected=["Back to Chats","New channel","All","Direct","Channels","Between agents"];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height,scale] of [[320,180,3],[320,280,1],[480,240,3],[1180,480,1]])
for(const dir of ["ltr","rtl"])for(const coarse of [false,true])
test("History native header and filters "+[width,height,scale,dir,coarse?"coarse":"fine"].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch:coarse,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await p.evaluate(scale=>{
    const d=document.querySelector("#chat-history"),nodes=[d,...d.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    if(scale!==1)nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
    d.showModal();
  },scale);
  assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),coarse);
  const buttons=p.locator("#chat-history button:not([hidden])");
  assert.equal(await buttons.count(),expected.length);
  // Set the actual focusable history heading as the initial reader target.
  // Each subsequent focus is a real native Tab, never a clicked action.
  await p.locator("#work-history-title").focus();
  const measure=()=>p.evaluate(()=>{
    const dialog=document.querySelector("#chat-history"),e=document.activeElement,D=dialog.getBoundingClientRect(),r=e.getBoundingClientRect();
    const clip={left:Math.max(0,D.left+dialog.clientLeft),right:Math.min(innerWidth,D.left+dialog.clientLeft+dialog.clientWidth),top:Math.max(0,D.top+dialog.clientTop),bottom:Math.min(innerHeight,D.top+dialog.clientTop+dialog.clientHeight)};
    const inside=(g,b)=>g.width>0&&g.height>0&&g.left>=b.left-.5&&g.right<=b.right+.5&&g.top>=b.top-.5&&g.bottom<=b.bottom+.5;
    const text=e.firstChild,parts=[],lines=new Range();lines.selectNodeContents(e);
    if(text?.nodeType===Node.TEXT_NODE)for(const m of text.data.matchAll(/\S/gu)){
      const range=new Range();range.setStart(text,m.index);range.setEnd(text,m.index+m[0].length);const g=range.getBoundingClientRect();
      parts.push({rect:g.toJSON(),full:inside(g,r)&&inside(g,clip),hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});
    }
    return {id:e.id,text:e.textContent,focus:e.matches(":focus-visible"),outline:getComputedStyle(e).outlineStyle,
      box:r.toJSON(),clip,scroll:dialog.scrollTop,scrollWidth:dialog.scrollWidth,clientWidth:dialog.clientWidth,parts,
      lines:[...lines.getClientRects()].filter(g=>g.width>0&&g.height>0).map(g=>g.toJSON())};
  });
  for(let i=0;i<expected.length;i++){
    await p.keyboard.press("Tab");await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const state=await measure();
    assert.equal(state.text,expected[i],JSON.stringify(state));
    assert.ok(state.focus&&state.outline!=="none"&&state.parts.length&&state.parts.every(g=>g.full&&g.hit)&&state.scrollWidth<=state.clientWidth+1,JSON.stringify(state));
    if(i!==0)continue;
    // Full Back-to-Chats glyphs must actually paint inside the scroller.
    // Erase only the text color, without moving any geometry or focus.
    const crops=state.lines.map(r=>({x:Math.floor(r.left),y:Math.floor(r.top),width:Math.ceil(r.right)-Math.floor(r.left),height:Math.ceil(r.bottom)-Math.floor(r.top)}));
    assert.ok(crops.length&&crops.every(r=>r.width>0&&r.height>0&&r.x>=0&&r.y>=0&&r.x+r.width<=width&&r.y+r.height<=height));
    const shot=r=>p.screenshot({clip:r,scale:"css",animations:"disabled"});
    const painted=[];for(const r of crops)painted.push(await shot(r));
    const hidden=await p.addStyleTag({content:"#history-close{color:transparent!important}"});
    assert.deepEqual(await measure(),state);
    for(let k=0;k<crops.length;k++){
      const ink=await rasterChange(p,await shot(crops[k]),painted[k]);
      assert.ok(ink.sameSize&&ink.changed>8&&ink.maxRGB>8,JSON.stringify(ink));
    }
    await hidden.evaluate(e=>e.remove());
    assert.deepEqual(await measure(),state);
    for(let k=0;k<crops.length;k++)restoredRaster(await rasterChange(p,painted[k],await shot(crops[k])));
  }
  assert.deepEqual(requests,[]);
});
