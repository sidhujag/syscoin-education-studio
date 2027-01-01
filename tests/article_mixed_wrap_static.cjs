// Detached fictional article/excerpt prose. No app, actual records, requests or actions.
const {before,after,test}=require("node:test");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const css=["style","apps"].map(f=>fs.readFileSync(path.resolve(__dirname,"../portal",f+".css"),"utf8")).join("\n");
const source=fs.readFileSync(path.resolve(__dirname,"../portal/apps.js"),"utf8"),ui=fs.readFileSync(path.resolve(__dirname,"../portal/ui.js"),"utf8");
const helper=source.match(/  function articleParagraph\(value\)\{[\s\S]*?\n  \}/)[0];
const nodeSource=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n\}/)[0].replace("export ","");

const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const mixed="Fictional  sample begins.\nשלום 42!  مرحبا 27!\n日本語の例と  English text.\nFinal  sample.";
const ordinary="English sample.\nשלום 42!\nمرحبا 27!\n  Final sample.  ";
const noLF="שלום 42!  مرحبا 27!",noLFMixed="English sample: שלום 42!  مرحبا 27!";
const original=[[240,3,"ltr"],[280,3,"ltr"],[320,3,"ltr"],[361,3,"ltr"],[420,3,"ltr"],[480,3,"ltr"],[320,3,"rtl"],[320,1,"ltr"],[320,1,"rtl"],[1180,1,"ltr"],[1180,1,"rtl"]];
const fontCases=[[240,3,"ltr","DejaVu Sans"],[240,3,"rtl","DejaVu Sans"],[320,3,"rtl","DejaVu Sans"],[320,3,"rtl","Liberation Sans"],[320,1,"ltr","DejaVu Sans"],[1180,1,"rtl","DejaVu Sans"],[240,3,"ltr","DejaVu Sans",noLF],[240,3,"rtl","DejaVu Sans",noLFMixed]];
for(const [width,scale,dir,font="",authored] of [...original,...fontCases])for(const variant of ["article","excerpt"])
test("Static mixed paragraph paint "+[width,scale,dir,variant,font,authored?"single":"multi"].filter(Boolean).join(" "),async t=>{
  const height=1000,p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  const content=variant==="article"?'<article class="ap-article"><h4>Fictional title</h4><p id="prose"></p></article>':'<ol class="ap-records ap-articles"><li><h4>Fictional title</h4><p id="prose"></p></li></ol>';
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="ap-panel" style="height:'+height+'px"><div class="ap-scroll" style="grid-row:3"><div class="ap-content"><div class="ap-result">'+content+'</div></div></div></main></html>');
  const text=authored??(scale===3?mixed:ordinary),field=p.locator("#prose");
  await field.evaluate(async(e,{text,scale,font,helper,nodeSource})=>{
    const make=Function(nodeSource+"\n"+helper+"\nreturn articleParagraph;")();
    const paragraph=make(text),size=parseFloat(getComputedStyle(e).fontSize)*scale;
    paragraph.id=e.id;e.replaceWith(paragraph);paragraph.style.fontSize=size+"px";
    if(font)paragraph.style.fontFamily=font;
    await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  },{text,scale,font,helper,nodeSource});
  const measure=()=>field.evaluate(e=>{
    const s=getSelection(),para=e.getBoundingClientRect(),card=e.closest(".ap-result").getBoundingClientRect(),text=e.textContent;
    const map=[],walker=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);let n,offset=0;
    while(n=walker.nextNode()){map.push({n,start:offset,end:offset+n.length});offset+=n.length;}
    const rect=(start,end)=>{
      const a=map.find(x=>start>=x.start&&start<x.end),b=map.find(x=>end>x.start&&end<=x.end);
      const range=new Range();range.setStart(a.n,start-a.start);range.setEnd(b.n,end-b.start);
      const positive=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
      return positive.length===1?positive[0].toJSON():range.getBoundingClientRect().toJSON();
    };
    const marks=[];for(const m of text.matchAll(/\S/gu)){
      const r=rect(m.index,m.index+m[0].length);
      marks.push({glyph:m[0],offset:m.index,r,hit:r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});
    }
    const index=text.indexOf("42!"),bang=rect(index+2,index+3),digits=rect(index,index+2);
    return {text,whiteSpace:getComputedStyle(e).whiteSpace,card:card.toJSON(),para:para.toJSON(),
      marks,bang,digits,scroll:document.documentElement.scrollWidth,selection:s.toString()};
  });
  const g=await measure();assert.equal(g.text,text);assert.equal(g.whiteSpace,"pre-wrap");
  assert.ok(g.marks.every(x=>x.hit)&&g.scroll<=width+1,JSON.stringify(g));
  assert.ok(g.bang.width>0&&g.bang.height>0&&g.bang.right<=g.digits.left+1,JSON.stringify({bang:g.bang,digits:g.digits}));
  const selection=await field.evaluate(e=>{
    const map=[],walker=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);let n,offset=0;
    while(n=walker.nextNode()){map.push({n,start:offset,end:offset+n.length});offset+=n.length;}
    const start=map.find(x=>x.start<=1&&1<x.end),end=map.find(x=>x.start<offset-1&&offset-1<=x.end);
    const s=getSelection();s.setBaseAndExtent(end.n,offset-1-end.start,start.n,1-start.start);
    const result={text:s.toString(),same:s.anchorNode===end.n&&s.focusNode===start.n,anchor:end.start+s.anchorOffset,focus:start.start+s.focusOffset};
    s.removeAllRanges();return result;
  });
  assert.deepEqual(selection,{text:text.slice(1,-1),same:true,anchor:text.length-1,focus:1});
  const shot=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"}),shown=await shot();
  await field.evaluate(e=>e.style.visibility="hidden");
  const hidden=await shot();await field.evaluate(e=>e.style.removeProperty("visibility"));
  const card={left:g.card.left,right:g.card.right,top:g.card.top,bottom:g.card.bottom};
  const delta=await rasterChange(p,shown,hidden,card),bang=await rasterChange(p,shown,hidden,g.bang);
  assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged>40&&delta.insideMaxRGB>32,JSON.stringify(delta));
  assert.ok(bang.sameSize&&!bang.alphaChanged&&bang.insideChanged>3&&bang.insideMaxRGB>24,"The exclamation has independently painted ink: "+JSON.stringify(bang));
  assert.ok(delta.outsideMaxRGB<=2,"No prose ink outside the card: "+JSON.stringify(delta));
  assert.deepEqual(requests,[]);
});
