// Detached owner-facing delivery warning with fictional member identity.
// No application, delivery, requests, data, or control activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal");
const css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const html=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const source=fs.readFileSync(path.join(portal,"app.js"),"utf8");
const alert=html.match(/<div id="alert" role="status"><div id="workspace-notice">[^<]*<\/div><\/div>/)[0]
  .replace("Checking your workspace…","");
const message="Could not confirm the message to Alexandria Konstantinopoulos. Check that conversation before retrying.";
assert.ok(source.includes('"Could not confirm the message to "+name+". Check that conversation before retrying."'));
assert.ok(source.includes('node("div","delivery-notice"),dismiss=node("button","quiet dismiss-notice","Dismiss")'));
assert.ok(source.includes('dismiss.ariaDescription=message;'));
// CSS-scale screenshot pixels cover the unit area [x,x+1) × [y,y+1).
// Round only after intersecting the actual label, scrollport and viewport.
function pixelRegion({left,right,top,bottom}){
  assert.ok(right>left&&bottom>top,"Warning has a nonempty visible intersection");
  return {left:Math.floor(left),right:Math.ceil(right),top:Math.floor(top),bottom:Math.ceil(bottom)};
}
// Linux Chromium 568×300, 1× LTR: x=41 edge pixels legitimately intersect
// left=41.5625, unlike the entirely outside adjacent column x=40.
const fractional=pixelRegion({left:41.5625,right:500.25,top:50.5,bottom:55});
assert.deepEqual(fractional,{left:41,right:501,top:50,bottom:55});
const inside=(x,y)=>x>=fractional.left&&x<fractional.right&&y>=fractional.top&&y<fractional.bottom;
assert.ok([51,52,53,54].every(y=>inside(41,y)&&!inside(40,y)));
assert.ok(inside(500,54)&&!inside(501,54)&&!inside(41,49)&&!inside(41,55));
let browser;before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height] of [[320,180],[320,240],[568,300]])
for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test("Delivery warning · "+width+"x"+height+" text="+scale+" "+dir+" "+forcedColors,async t=>{
  const page=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",forcedColors,colorScheme:"dark",reducedMotion:"reduce"});
  t.after(()=>page.close());const requests=[];
  await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell">'+
    alert.replace(/<\/div>$/,'<div class="delivery-notice"><span>'+message+'</span><button class="quiet dismiss-notice" aria-description="'+message+'">Dismiss</button></div></div>')+
    '<div id="workspace"><h1>Work</h1><p>Fictional reading.</p></div></main></html>');
  const panel=page.locator("#alert"),button=panel.getByRole("button",{name:"Dismiss",exact:true}),text=panel.locator(".delivery-notice>span");
  assert.equal(await text.innerText(),message);
  assert.equal(await panel.getAttribute("role"),"status");
  assert.equal(await button.getAttribute("aria-description"),message);
  const geometry=await panel.evaluate((panel,scale)=>{
    const row=panel.querySelector(".delivery-notice"),text=row.querySelector("span"),button=row.querySelector("button");
    const nodes=[panel,row,text,button],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    const layout=()=>{
      panel.scrollTop=0;const r=row.getBoundingClientRect(),box=e=>{const b=e.getBoundingClientRect();return [b.left-r.left,b.top-r.top,b.width,b.height];};
      return {row:box(row),text:box(text),button:box(button),client:panel.clientHeight,scroll:panel.scrollHeight};
    };
    const after=layout();
    let normalReference;
    // A copy of the pre-change flex defaults checks unchanged ordinary type.
    if(scale===1){
      row.style.flexWrap="nowrap";text.style.flex="0 1 auto";
      normalReference=layout();
      row.style.removeProperty("flex-wrap");text.style.removeProperty("flex");
    }
    const n=text.firstChild,words=[],style=getComputedStyle(text);
    const reference=document.createElement("span");
    Object.assign(reference.style,{position:"fixed",top:"0",left:"0",visibility:"hidden",whiteSpace:"nowrap",display:"inline-block",
      fontFamily:style.fontFamily,fontSize:style.fontSize,fontWeight:style.fontWeight,fontStyle:style.fontStyle,
      fontStretch:style.fontStretch,fontVariant:style.fontVariant,letterSpacing:style.letterSpacing,wordSpacing:style.wordSpacing});
    document.body.append(reference);
    try{
      for(const match of n.data.matchAll(/\S+/g)){
        reference.textContent=match[0];const natural=reference.getBoundingClientRect().width;
        const q=document.createRange();q.setStart(n,match.index);q.setEnd(n,match.index+match[0].length);
        const rects=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);
        words.push({word:match[0],lines:new Set(rects.map(r=>Math.round(r.top*4)/4)).size,natural});
      }
    }finally{reference.remove();}
    let total=0,positive=0,full=0,hit=0;
    for(let i=0;i<n.length;i++){
      if(/\s/.test(n.data[i]))continue;total++;
      const q=document.createRange();q.setStart(n,i);q.setEnd(n,i+1);
      const rects=()=>[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);
      let boxes=rects();if(boxes.length!==1)continue;positive++;
      const b=boxes[0],p=panel.getBoundingClientRect();
      // Preserve the sticky panel and reveal each character using only its
      // own scroller, not an invented outer reader or hidden duplicate.
      panel.scrollTop+=b.top+b.height/2-p.top-p.height/2;
      boxes=rects();if(boxes.length!==1)continue;
      const g=boxes[0],clip=panel.getBoundingClientRect(),owner=text.getBoundingClientRect();
      full+=Number(g.left>=Math.max(0,clip.left,owner.left)-.6&&g.right<=Math.min(innerWidth,clip.right,owner.right)+.6&&
        g.top>=Math.max(0,clip.top,owner.top)-.6&&g.bottom<=Math.min(innerHeight,clip.bottom,owner.bottom)+.6);
      hit+=Number(text.contains(document.elementFromPoint(g.left+g.width/2,g.top+g.height/2)));
    }
    return {after,normalReference,words,total,positive,full,hit,doc:document.documentElement.scrollWidth};
  },scale);
  const count=Array.from(message).filter(c=>/\S/.test(c)).length;
  assert.equal(geometry.total,count);
  assert.ok(geometry.positive===count&&geometry.full===count&&geometry.hit===count&&geometry.doc<=width,JSON.stringify(geometry));
  assert.ok(geometry.words.every(w=>w.lines>=1&&w.natural>0),JSON.stringify(geometry.words));
  const avoidable=geometry.words.filter(w=>w.natural<=geometry.after.row[2]+.5&&w.lines!==1);
  assert.deepEqual(avoidable,[],JSON.stringify(geometry));
  if(scale===1)assert.deepEqual(geometry.after,geometry.normalReference,"Ordinary warning dimensions must stay unchanged");
  if(width===320&&scale>1)assert.ok(geometry.after.text[2]>=geometry.after.row[2]-.5&&geometry.after.button[1]>=geometry.after.text[3],JSON.stringify(geometry));
  // A transparent warning can retain every Range and hit rectangle. Check
  // its actual foreground at the start and later visible part of the sticky
  // reader, without counting a differently painted background or Dismiss.
  // Keep the existing forced-color geometry assertions unchanged.
  if(forcedColors==="none"&&(width===320&&height===180&&scale===3||width===568&&scale===1)){
    const saved=await panel.evaluate(el=>el.scrollTop),original=await text.evaluate(el=>el.style.cssText);
    const shot=()=>page.screenshot({animations:"disabled",caret:"hide",scale:"css"});
    try{
      for(const top of new Set([0,saved])){
        await panel.evaluate((el,y)=>el.scrollTop=y,top);
        const region=await text.evaluate(el=>{
          const t=el.getBoundingClientRect(),p=el.closest("#alert"),r=p.getBoundingClientRect();
          return {left:Math.max(0,t.left,r.left+p.clientLeft),right:Math.min(innerWidth,t.right,r.left+p.clientLeft+p.clientWidth),
            top:Math.max(0,t.top,r.top+p.clientTop),bottom:Math.min(innerHeight,t.bottom,r.top+p.clientTop+p.clientHeight)};
        });
        const painted=await shot();let blank;
        try{
          await text.evaluate(el=>el.style.setProperty("-webkit-text-fill-color","transparent","important"));
          blank=await shot();
        }finally{await text.evaluate((el,style)=>el.style.cssText=style,original);}
        const pixels=pixelRegion(region),ink=await rasterChange(page,painted,blank,pixels);
        assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.insideChanged>20&&ink.insideMaxRGB>32&&ink.outsideMaxRGB<=2,
          "Visible delivery warning foreground: "+JSON.stringify({top,region,pixels,ink}));
        restoredRaster(await rasterChange(page,painted,await shot()));
      }
    }finally{await panel.evaluate((el,y)=>el.scrollTop=y,saved);}
  }
  await page.keyboard.press("Tab");
  const target=await button.evaluate(el=>{
    const panel=el.closest("#alert"),r=el.getBoundingClientRect(),p=panel.getBoundingClientRect();
    panel.scrollTop+=r.top+r.height/2-p.top-p.height/2;
    const b=el.getBoundingClientRect(),c=panel.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
    const hit=(a,b)=>el.contains(document.elementFromPoint(a,b));
    return {focus:el===document.activeElement&&el.matches(":focus-visible"),width:b.width,height:b.height,
      full:b.top>=Math.max(0,c.top)-.6&&b.bottom<=Math.min(innerHeight,c.bottom)+.6&&b.left>=c.left-.6&&b.right<=c.right+.6,
      hit:[[x,y],[x,b.top+1],[x,b.bottom-1],[b.left+1,y],[b.right-1,y]].every(([a,b])=>hit(a,b)),
      scroll:panel.scrollTop,limit:panel.scrollHeight-panel.clientHeight};
  });
  assert.ok(target.focus&&target.full&&target.hit&&target.width>=44&&target.height>=44,JSON.stringify(target));
  assert.deepEqual(requests,[]);
});
