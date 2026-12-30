// Passive native shortcut layout: exact authored markup and styles, no app or data.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
const markup=fs.readFileSync(path.resolve(__dirname,"../portal/index.html"),"utf8");
const begin=markup.indexOf('<div id="rail-shortcuts">'),end=markup.indexOf("</aside>",begin);
assert.ok(begin>=0&&end>begin);
const find=markup.slice(markup.indexOf('<div class="rail-find">'),markup.indexOf('<div class="rail-scroll"'));
const shortcuts=markup.slice(begin,end);
// On macOS, Option-Tab includes buttons in WebKit's keyboard traversal.
const nextAction=(p,reverse=false)=>p.keyboard.press(
  (process.platform==="darwin"&&p.context().browser().browserType().name()==="webkit"?"Alt+":"")+(reverse?"Shift+":"")+"Tab");
const ids=["rail-inbox","rail-tasks","rail-knowledge","rail-history"],names=["Inbox","Tasks","Knowledge","History"];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height] of [[320,760],[568,760],[860,760],[960,760],[1180,760],[320,480],[568,320],[860,480],[960,480],[1180,480]])for(const scale of [1,2])for(const forcedColors of ["none","active"])
  test(`Rail shortcuts ${width}x${height} text ${scale}x ${forcedColors}`,async t=>{
    const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",forcedColors});
    t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
    await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="'+(width<860?"rail-only":"with-rail")+'"><aside id="chat-rail" aria-label="Chats">'+find+shortcuts+'</aside><div class="chat-head"></div><section id="chat-body"></section></dialog>');
    await p.evaluate(scale=>{
      const count=document.querySelector("#rail-count");count.hidden=false;count.textContent="99+";
      const nodes=[...document.querySelectorAll("#rail-shortcuts button,#rail-shortcuts span")];
      for(const [n,size] of nodes.map(n=>[n,parseFloat(getComputedStyle(n).fontSize)]))n.style.setProperty("font-size",size*scale+"px","important");
    },scale);
    // Open Chats at its search field, then reach the shortcuts using the keyboard.
    await p.locator("#detail").evaluate(dialog=>dialog.showModal());
    assert.ok(await p.locator("#rail-search").evaluate(el=>el===document.activeElement));
    const geometry=el=>{
      const box=el.getBoundingClientRect(),rail=el.closest("#chat-rail").getBoundingClientRect(),label=el.querySelector("span"),badge=el.querySelector(".count");
      const glyphs=node=>{const range=new Range();range.selectNodeContents(node);return [...range.getClientRects()].filter(r=>r.width>0&&r.height>0).map(r=>({
        full:r.left>=box.left-.5&&r.right<=box.right+.5&&r.top>=box.top-.5&&r.bottom<=box.bottom+.5,
        hit:el.contains(document.elementFromPoint(Math.min(r.right-1,r.left+r.width/2),r.top+r.height/2))
      }));};
      return {whole:box.left>=rail.left-.5&&box.right<=rail.right+.5&&box.top>=0&&box.bottom<=innerHeight+.5,
        hidden:getComputedStyle(label).clipPath!=="none",label:glyphs(label),badge:badge&&!badge.hidden?glyphs(badge):[],
        focused:el===document.activeElement&&el.matches(":focus-visible"),outline:getComputedStyle(el).outlineStyle};
    };
    for(const [i,id] of ids.entries()){
      const b=p.locator("#"+id);assert.ok(await b.getAttribute("title"));
      assert.ok((await b.ariaSnapshot()).toLowerCase().includes(names[i].toLowerCase()));
      await nextAction(p);const g=await b.evaluate(geometry);
      assert.ok(g.whole&&g.focused&&g.outline!=="none",JSON.stringify({id,g}));
      assert.equal(g.hidden,height<=500);
      if(!g.hidden)assert.ok(g.label.length&&g.label.every(r=>r.full&&r.hit),JSON.stringify({id,g}));
      else{
        // In a short viewport the clipped label is only an accessible name.
        // The painted icon must identify the shortcut, even in system colors.
        const svg=b.locator("svg"),iconGeometry=()=>svg.evaluate(el=>{
          const r=el.getBoundingClientRect(),box=el.closest("button").getBoundingClientRect();
          return {rect:[r.x,r.y,r.width,r.height],full:r.width>0&&r.height>0&&r.left>=box.left-.5&&r.right<=box.right+.5&&r.top>=box.top-.5&&r.bottom<=box.bottom+.5,
            hit:el.closest("button").contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
        });
        const original=await iconGeometry();assert.ok(original.full&&original.hit,JSON.stringify({id,original}));
        const image=()=>svg.screenshot({animations:"disabled",caret:"hide",scale:"css"});
        // Blank the artwork, not its SVG box: an opaque background alone
        // must never satisfy the visible-icon oracle.
        const artwork=svg.locator(":scope > :is(path,rect,circle,ellipse,line,polyline,polygon,g,use,text,image)");
        const visible=await image(),styles=await artwork.evaluateAll(els=>els.map(el=>el.getAttribute("style")));
        assert.ok(styles.length,id+" has drawn SVG children");
        await artwork.evaluateAll((els,styles)=>els.forEach((el,i)=>el.setAttribute("style",(styles[i]||"")+";opacity:0!important")),styles);
        const blank=await image(),blankGeometry=await iconGeometry();
        await artwork.evaluateAll((els,styles)=>els.forEach((el,i)=>{
          if(styles[i]===null)el.removeAttribute("style");else el.setAttribute("style",styles[i]);
        }),styles);
        assert.deepEqual(await artwork.evaluateAll(els=>els.map(el=>el.getAttribute("style"))),styles);
        assert.deepEqual(blankGeometry,original);
        const restored=await image(),ink=await rasterChange(p,visible,blank);
        assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.changed>=8&&ink.maxRGB>=32,JSON.stringify({id,ink}));
        restoredRaster(await rasterChange(p,visible,restored));
        assert.deepEqual(await iconGeometry(),original);assert.deepEqual(await b.evaluate(geometry),g);
      }
      if(id==="rail-inbox")assert.ok(g.badge.length&&g.badge.every(r=>r.full&&r.hit),JSON.stringify({id,g}));
    }
    await nextAction(p,true);assert.ok(await p.locator("#rail-knowledge").evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
    assert.deepEqual(requests,[]);
  });

test("Compact Chats keeps both initial button names before navigation",async t=>{
  const p=await browser.newPage({viewport:{width:320,height:240},offline:true,serviceWorkers:"block"});
  t.after(()=>p.close());
  const head=markup.slice(markup.indexOf('<div class="row rail-head">'),markup.indexOf('<div class="rail-find">'));
  await p.setContent('<!doctype html><style>'+css+'</style><dialog id="detail" class="rail-only" open>'+
    '<aside id="chat-rail" style="font-size:45px">'+head+'</aside></dialog>');
  assert.equal(await p.getByRole("button",{name:"Studio · Back to Team",exact:true}).count(),1);
  const close=p.getByRole("button",{name:"Close chats",exact:true});
  assert.equal(await close.count(),1);
  const box=await close.boundingBox();
  assert.deepEqual([box.width,box.height],[44,44]);
});
