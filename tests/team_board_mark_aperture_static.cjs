// Detached actual Board owner decoration and caption construction only.
// Fictional names, local stock portrait, no app, records or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const root=path.resolve(__dirname,"../portal"),read=f=>fs.readFileSync(path.join(root,f),"utf8");
const css=["style.css","portraits.css","team-board.css"].map(read).join("\n"),board=read("team-board.js"),app=read("app.js"),portraits=read("portraits.js");
const start=board.indexOf('const faces=node("span","team-faces");'),end=board.indexOf('const meta=node("span","team-meta");',start);
assert.ok(start>=0&&end>start);
const block=board.slice(start,end),copy=board.match(/function copy\(tag,cls,value\)\{[\s\S]*?\n}/)[0];
const avatar=app.match(/function avatar\(p\)\{[\s\S]*?\n}/)[0],paint=portraits.match(/export function paintPortrait\(el,key\)\{[\s\S]*?\n}/)[0].replace("export function","function");
const moduleURL=f=>"data:text/javascript;base64,"+fs.readFileSync(path.join(root,f)).toString("base64");
const picture="data:image/png;base64,"+fs.readFileSync(path.join(root,"p01.png")).toString("base64");
const giant=Array(15).fill("👩").join("\u200d")+" Name",other=giant.replace("Name","Other");
assert.equal(giant.length,49);assert.equal([...giant].length,34);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function setup(t,width,height,scale,dir,lane,coarse=false,withQuestion=false){
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:coarse});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(()=>assert.deepEqual(requests,[]));
  const question=withQuestion||height<410&&width>=480&&width<820?'<button class="board-decision"><span class="avatar">AR</span><span class="decision-who"><b><bdi class="decision-name">Alex Reed</bdi> needs your decision</b><span>Example</span></span><strong class="decision-prompt">Fictional prompt</strong><span class="decision-review">Review</span></button>':"";
  const card='<button class="team-card"><strong class="team-objective">Example objective</strong><span class="team-update"><span class="team-progress">Fictional reading</span></span><span class="team-owner"></span><span class="team-meta"><span class="team-place">Example place</span></span></button>';
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><body class="team-overview"><main class="shell"><section id="team"><div id="directory" class="team-operating"><section id="team-board"><div id="board-questions">'+question+'</div><div id="board-lanes">'+['ready','working','attention','review','done'].map(id=>'<section class="team-lane" data-lane="'+id+'"><div class="lane-heading">Fictional lane</div><div class="lane-items">'+(id===lane?card:'<div class="empty-lane">None</div>')+'</div></section>').join("")+'</div></section></div></section></main></body></html>');
  await p.evaluate(async({block,copy,avatar,paint,ui,images,picture,scale,useWebKit})=>{
    const {node,memberDisplayName,avatarInitials,avatarHue}=await import(ui),{portraitStyle}=await import(images);
    // Chromium rejects the large data URI in the --portrait custom
    // property; offline WebKit cannot decode a blob:null URL. Both
    // representations use the very same stock bytes.
    const portraitURL=useWebKit?picture:URL.createObjectURL(new Blob([Uint8Array.from(atob(picture.split(",")[1]),c=>c.charCodeAt(0))],{type:"image/png"}));
    const image=new Image();image.src=portraitURL;await image.decode();
    const localStyle=key=>{const s=portraitStyle(key);if(s&&key==="p01")return {...s,backgroundImage:'url("'+portraitURL+'")'};return null;};
    const makeAvatar=Function("node","avatarInitials","avatarHue","portraitStyle",paint+"\n"+avatar+"\nreturn avatar;")(node,avatarInitials,avatarHue,localStyle);
    const render=Function("node","avatar","memberDisplayName","people","owners","total","assigned",copy+"\n"+block+"\nreturn worker;");
    window.make=people=>{
      const card=document.querySelector(".team-card"),owner=render(node,makeAvatar,memberDisplayName,people,people.map(x=>x.name),people.length,people);
      card.querySelector(".team-owner").replaceWith(owner);
      // Scale from CSS, not the preceding variant's inline values.
      const es=[...document.querySelectorAll("main,main *")].filter(e=>e instanceof HTMLElement);
      es.forEach(e=>e.style.removeProperty("font-size"));
      const sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
      es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
    };
  },{block,copy,avatar,paint,ui:moduleURL("ui.js"),images:moduleURL("portrait-image.js"),picture,scale,useWebKit});
  return p;
}
const member=(name,portrait=null)=>({name,portrait,sector:"studio"});
const geometry=p=>p.locator(".team-card").evaluate(card=>{
  const owner=card.querySelector(".team-owner"),faces=owner.querySelector(".team-faces"),label=owner.querySelector("b"),rect=e=>e.getBoundingClientRect().toJSON(),r=rect(card),f=rect(faces),b=rect(label);
  return {card:r,owner:rect(owner),faces:f,label:b,avatars:[...faces.children].map(rect),within:[f,...[...faces.children].map(rect)].every(a=>a.left>=r.left-.5&&a.right<=r.right+.5),
    faceWithin:[...faces.children].map(rect).every(a=>a.left>=f.left-.5&&a.right<=f.right+.5),
    names:[...label.querySelectorAll("bdi")].map(e=>e.textContent),mark:[...faces.children].map(e=>e.textContent),scroll:document.documentElement.scrollWidth-innerWidth};
});
const shot=p=>p.locator(".team-owner").screenshot({scale:"css",animations:"disabled",caret:"hide"});
function relativeGeometry(g){
 const r=e=>[e.left-g.card.left,e.top-g.card.top,e.width,e.height];
 return {card:[g.card.width,g.card.height],owner:r(g.owner),faces:r(g.faces),label:r(g.label),avatars:g.avatars.map(r),names:g.names,mark:g.mark,within:g.within,faceWithin:g.faceWithin,scroll:g.scroll};
}
async function positiveMark(p){
  const full=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"});
  const region=await p.locator(".team-card").evaluate(e=>{const r=e.getBoundingClientRect();return {left:Math.max(0,r.left),right:Math.min(innerWidth,r.right),top:Math.max(0,r.top),bottom:Math.min(innerHeight,r.bottom)};});
  const marks=p.locator(".team-faces .avatar:not([data-portrait])");
  const before=await full(),old=await marks.evaluateAll(es=>es.map(e=>{const mark=e.querySelector(".team-face-mark")||e,style=mark.style.cssText;mark.style.color="transparent";return style;}));
  let hidden;try{hidden=await full();}finally{await marks.evaluateAll((es,styles)=>es.forEach((e,i)=>(e.querySelector(".team-face-mark")||e).style.cssText=styles[i]),old);}
  const delta=await rasterChange(p,before,hidden,region);
  assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged>20&&delta.insideMaxRGB>32&&delta.outsideMaxRGB<=2,JSON.stringify(delta));
}

async function positivePortrait(p){
  const face=p.locator(".team-faces [data-portrait]");
  const info=await face.evaluate(e=>({portrait:e.dataset.portrait,background:getComputedStyle(e,"::after").backgroundImage.slice(0,80),rect:e.getBoundingClientRect().toJSON()}));
  assert.equal(info.portrait,"p01");assert.ok(info.background.includes(useWebKit?"data:image/png":"blob:"),JSON.stringify(info));
  const full=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"});
  const before=await full(),hide=await p.addStyleTag({content:".team-faces [data-portrait]::after{background-image:none!important}"});
  try{
    const delta=await rasterChange(p,before,await full(),info.rect);
    assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged>40&&delta.insideMaxRGB>32&&delta.outsideMaxRGB<=2,JSON.stringify(delta));
  }finally{await hide.evaluate(e=>e.remove());}
}

for(const [width,height,scale,dir,lane] of [[320,760,3,"ltr","ready"],[320,760,3,"rtl","attention"],[1180,760,1,"rtl","attention"],[568,300,3,"ltr","attention"],...["ready","working","review","done"].flatMap(lane=>["ltr","rtl"].map(dir=>[320,760,1,dir,lane]))])
test("Board ordinary marks and stock portrait preserve actual paint "+[width,scale,dir,lane].join(" "),async t=>{
  const p=await setup(t,width,height,scale,dir,lane);
  // Check the independently painted stock layer first on a fresh card. A
  // later text-hide repaint can change a neighboring avatar's rounded-edge
  // antialiasing even though the photo is physically elsewhere.
  const pairs=[["W Wide","Other Reader","p01"],["W Wide","WW"],["👩‍💻 🧑‍🔬","École Reader"],["م مثال","漢 字"]];
  for(const [a,b,portrait] of pairs){
    await p.evaluate(people=>make(people),[member(a,portrait),member(b)]);const owner=p.locator(".team-owner");
    await owner.scrollIntoViewIfNeeded();if(portrait)await positivePortrait(p);await positiveMark(p);
    // Reference parity is independent of the positive layer mutations.
    // Recreate the very same source-shaped row before both strict
    // comparisons, retaining its actual relative geometry and labels.
    const measured=await geometry(p);
    await p.evaluate(people=>make(people),[member(a,portrait),member(b)]);
    await owner.scrollIntoViewIfNeeded();
    let before=await geometry(p),image=await shot(p);
    assert.deepEqual(relativeGeometry(before),relativeGeometry(measured),"Independent reference has identical ordinary geometry and labels");
    if(await compareR1Ordinary(p,before,image,lane)){
      // Removing the shorter reference may have moved the native outer
      // scroll. Compare the current complete candidate to the old mark
      // cap in the same position, not to an obsolete viewport coordinate.
      before=await geometry(p);image=await shot(p);
    }
    const old=await p.addStyleTag({content:"#team-board .team-owner .team-faces{max-width:none!important} #team-board .team-owner .team-faces .avatar{max-width:none!important;flex:none!important}"});
    await p.locator(".team-face-mark").evaluateAll(es=>es.forEach(e=>e.replaceWith(document.createTextNode(e.textContent))));
    try{
      assert.deepEqual(await geometry(p),before,"Ordinary owner and avatar geometry unchanged");
      const delta=await rasterChange(p,image,await shot(p));
      assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.maxRGB<=2,JSON.stringify({a,b,portrait,delta}));
    }finally{await old.evaluate(e=>e.remove());}
  }
});
for(const dir of ["ltr","rtl"])for(const scale of [1,3])
test("Board upper accents match unclipped ink and stacked marks stay inside "+scale+" "+dir,async t=>{
  const p=await setup(t,320,760,scale,dir,"ready");
  const full=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"});
  for(const name of ["أَ","A"+"\u0301".repeat(36)]){
    await p.evaluate(people=>make(people),[member(name)]);
    await p.locator(".team-owner").scrollIntoViewIfNeeded();
    const g=await geometry(p);
    assert.deepEqual(g.mark,[name]);
    assert.ok(g.within&&g.faceWithin&&g.scroll<=1,JSON.stringify(g));
    await positiveMark(p);
    if(name==="أَ"){
      // Compare the whole card frame, including ink above the line box.
      const before=await full(),unclip=await p.addStyleTag({content:".team-face-mark{clip-path:none!important}"});
      try{
        assert.deepEqual(await geometry(p),g);
        const delta=await rasterChange(p,before,await full());
        assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.maxRGB<=2,JSON.stringify({dir,scale,delta}));
      }finally{await unclip.evaluate(e=>e.remove());}
    }
  }
});

for(const [width,height,scale,dir,lane] of [[320,760,1,"ltr","ready"],[320,760,3,"ltr","ready"],[320,760,3,"rtl","attention"],[1180,760,1,"rtl","ready"],[568,300,3,"ltr","attention"]])
test("Board valid giant marks stay inside their card and leave name space "+[width,scale,dir,lane].join(" "),async t=>{
  const p=await setup(t,width,height,scale,dir,lane);
  // Keep the stock-image assertion independent of preceding text repaints,
  // as above; all previous giant/ordinary cases and strict bounds remain.
  for(const [a,b,portrait] of [[giant,"Sam","p01"],[giant,"Sam"],[giant,other]]){
    await p.evaluate(people=>make(people),[member(a,portrait),member(b)]);
    await p.locator(".team-owner").scrollIntoViewIfNeeded();
    const g=await geometry(p);assert.deepEqual(g.names,[a,"& "+b]);
    assert.ok(g.mark[0].length>30&&g.within&&g.faceWithin&&g.scroll<=1&&g.label.width>=40,JSON.stringify(g));
    if(portrait)await positivePortrait(p);await positiveMark(p);
    if(width===320&&scale===3&&lane==="attention"&&portrait){
      const item=p.locator(".team-owner bdi").nth(1),full=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"});
      const measure=()=>item.evaluate(e=>{
        const range=new Range();range.selectNodeContents(e.firstChild);const r=e.getBoundingClientRect(),owner=e.closest(".team-owner"),q=range.getBoundingClientRect();
        return {text:e.textContent,box:r.toJSON(),owner:owner.getBoundingClientRect().toJSON(),ink:q.toJSON(),
          hit:q.width>0&&q.height>0&&e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)),scroll:scrollY};
      });
      const before=await measure(),card=await geometry(p),r=before.ink;
      assert.ok(before.text==="& Sam"&&before.hit&&r.left>=0&&r.right<=width&&r.top>=0&&r.bottom<=height,JSON.stringify(before));
      // Compare only the exact co-owner's painted glyph aperture. Changing
      // the overflow layer can repaint an adjacent avatar's own rounded edge.
      // Its separate positive portrait/mark and geometry checks stay intact.
      const region={left:Math.max(0,Math.floor(r.left)-2),right:Math.min(width,Math.ceil(r.right)+2),
        top:Math.max(0,Math.floor(r.top)-2),bottom:Math.min(height,Math.ceil(r.bottom)+2)};
      const image=await full();
      await item.evaluate(e=>{e.style.overflow="visible";e.style.webkitLineClamp="none";});
      try{
        assert.deepEqual(await measure(),before,"Unclipped reference retains the exact glyph and owner layout");
        assert.deepEqual(await geometry(p),card);
        const delta=await rasterChange(p,image,await full(),region);
        assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged===0,"Short co-owner text matches unclipped paint: "+JSON.stringify(delta));
      }finally{await item.evaluate(e=>{e.style.removeProperty("overflow");e.style.removeProperty("-webkit-line-clamp");});}
      const tail=(await authoredRects(p,"&"))[1];
      assert.equal(tail.tail," Sam");assert.equal(tail.letters.map(l=>l.char).join(""),"Sam");
      assert.ok(tail.letters.every(l=>l.rect.width>0&&l.rect.height>0&&l.outerFull&&l.hit),JSON.stringify(tail));
      const shown=await full(),fill=await item.evaluate(e=>[e.style.getPropertyValue("-webkit-text-fill-color"),e.style.getPropertyPriority("-webkit-text-fill-color")]);
      try{
        await item.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));
        const hidden=await full(),delta=await rasterChange(p,shown,hidden,region);
        assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged>3&&delta.insideMaxRGB>=24,"Short co-owner has actual independent ink: "+JSON.stringify(delta));
        await compareTailInk(p,[tail],shown,hidden);
      }finally{await item.evaluate((e,[value,priority])=>{if(value)e.style.setProperty("-webkit-text-fill-color",value,priority);else e.style.removeProperty("-webkit-text-fill-color");},fill);}
    }

    // At the compact Attention seam both short name tails must be
    // readable, not merely retained in a hidden text node.
    if(width===320&&scale===3&&lane==="attention"&&b===other){
      const tails=await p.locator(".team-owner bdi").evaluateAll(es=>es.map(e=>{
        const n=e.firstChild,s=n.length-n.data.split(" ").at(-1).length,r=e.getBoundingClientRect(),card=e.closest(".team-card"),c=card.getBoundingClientRect();
        return [...n.data.slice(s)].map((_,i)=>{const q=new Range();q.setStart(n,s+i);q.setEnd(n,s+i+1);const a=q.getBoundingClientRect();
          return a.width>0&&a.height>0&&a.left>=Math.max(r.left,c.left,0)-.5&&a.right<=Math.min(r.right,c.right,innerWidth)+.5&&a.top>=Math.max(r.top,0)-.5&&a.bottom<=Math.min(r.bottom,innerHeight)+.5&&card.contains(document.elementFromPoint(a.x+a.width/2,a.y+a.height/2));});
      }));
      assert.ok(tails.every(xs=>xs.length&&xs.every(Boolean)),JSON.stringify(tails));
    }
  }
});

// Actual source-shaped Attention at the coarse-pointer aperture. Distinct
// exceptionally wide, valid-length fallback names with longer tails.
const longNames=[Array(15).fill("👩").join("\u200d")+" Longer Name",Array(15).fill("👨").join("\u200d")+" Longer Other"];
assert.ok(longNames.every(n=>n.length<=64&&[...n].length<=64));
async function authoredRects(p,marker=""){
 return p.locator(".team-owner bdi").evaluateAll((labels,marker)=>labels.map(e=>{
  const n=e.firstChild,start=marker?n.data.indexOf(marker)+1:0,card=e.closest(".team-card");
  const cr=card.getBoundingClientRect(),r0=e.getBoundingClientRect(),own={left:r0.left+e.clientLeft,right:r0.left+e.clientLeft+e.clientWidth,top:r0.top+e.clientTop,bottom:r0.top+e.clientTop+e.clientHeight};
  const outerClip={left:Math.max(cr.left,0),right:Math.min(cr.right,innerWidth),top:Math.max(cr.top,0),bottom:Math.min(cr.bottom,innerHeight)};
  const full=(r,b)=>r.width>0&&r.height>0&&r.left>=b.left-.6&&r.right<=b.right+.6&&r.top>=b.top-.6&&r.bottom<=b.bottom+.6;
  for(let a=e.parentElement;a&&a!==document.body;a=a.parentElement){
   const s=getComputedStyle(a),r=a.getBoundingClientRect();
   if(s.overflowX!=="visible"){outerClip.left=Math.max(outerClip.left,r.left+a.clientLeft);outerClip.right=Math.min(outerClip.right,r.left+a.clientLeft+a.clientWidth);}
   if(s.overflowY!=="visible"){outerClip.top=Math.max(outerClip.top,r.top+a.clientTop);outerClip.bottom=Math.min(outerClip.bottom,r.top+a.clientTop+a.clientHeight);}
  }
  const clip={...outerClip},style=getComputedStyle(e);
  if(style.overflowX!=="visible"){clip.left=Math.max(clip.left,own.left);clip.right=Math.min(clip.right,own.right);}
  if(style.overflowY!=="visible"){clip.top=Math.max(clip.top,own.top);clip.bottom=Math.min(clip.bottom,own.bottom);}
  const letters=[];
  const segments=new Intl.Segmenter(undefined,{granularity:"grapheme"}).segment(n.data.slice(start));
  for(const {segment,index} of segments){
   if(/^\s+$/u.test(segment))continue;
   const q=new Range();q.setStart(n,start+index);q.setEnd(n,start+index+segment.length);const r=q.getBoundingClientRect();
   letters.push({char:segment,rect:r.toJSON(),full:full(r,clip),outerFull:full(r,outerClip),ownFull:full(r,own),
    ownVerticalIntersection:r.height>0&&Math.max(r.top,own.top)<Math.min(r.bottom,own.bottom),
    ownVerticalCenter:r.y+r.height/2>=own.top&&r.y+r.height/2<=own.bottom,
    hit:r.width>0&&r.height>0&&card.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});
  }
  return {tail:n.data.slice(start),clip,outerClip,height:e.clientHeight,scroll:e.scrollHeight,letters};
 }),marker);
}
const tailRects=p=>authoredRects(p," Longer");
async function compareR1Ordinary(p,before,image,lane="attention"){
  const selector=lane==="attention"?"[data-lane=attention] .team-owner bdi:not(:only-child)":".team-owner bdi";
  const r1=await p.addStyleTag({content:selector+"{-webkit-line-clamp:3}"});
  let clipped;
  try{
    const reference=await geometry(p),oldLetters=await authoredRects(p);
    // A compact line can have typographic metrics outside its own box
    // (e.g. one 53px Range in a 47px line) without losing any ink.
    // Require native scroll overflow plus a missing/vertically displaced
    // grapheme, not a partially intersecting font-metric rectangle.
    const lost=l=>!l.rect.width||!l.rect.height||!l.ownVerticalIntersection||!l.ownVerticalCenter;
    const genuinelyClipped=t=>t.scroll>t.height+1&&t.letters.length>1&&
      t.letters.slice(0,-1).some(l=>!lost(l))&&lost(t.letters.at(-1));
    clipped=oldLetters.some(genuinelyClipped);
    if(!clipped){
      assert.deepEqual(reference,before,"Ordinary previous name and avatar geometry unchanged");
      const delta=await rasterChange(p,image,await shot(p));
      assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.maxRGB<=2,"Ordinary previous name ink unchanged: "+JSON.stringify(delta));
    }else{
      // R1 can really truncate an otherwise ordinary name on a narrower
      // font/viewport. Restore all of it without changing the independent
      // art sizes, authored names or horizontal reading space.
      assert.deepEqual(reference.names,before.names);assert.deepEqual(reference.mark,before.mark);
      const stable=g=>({cardWidth:g.card.width,ownerWidth:g.owner.width,facesWidth:g.faces.width,facesHeight:g.faces.height,labelWidth:g.label.width,avatars:g.avatars.map(a=>[a.left-g.card.left,a.width,a.height])});
      assert.deepEqual(stable(reference),stable(before),"Clipped R1 retains ordinary independent mark/horizontal geometry");
      assert.ok(before.label.height>=reference.label.height,JSON.stringify({reference,before,oldLetters}));
    }
  }finally{await r1.evaluate(e=>e.remove());}
  if(clipped){
    await p.locator(".team-owner").scrollIntoViewIfNeeded();
    const complete=await authoredRects(p);
    assert.ok(complete.every(t=>t.letters.length&&t.letters.every(l=>l.rect.width>0&&l.rect.height>0&&l.outerFull&&l.hit)),JSON.stringify(complete));
    if(complete.some(t=>t.scroll>t.height+1||t.letters.some(l=>!l.full))){
      // A native Range includes font metrics, not only painted ink; emoji
      // and the first-line ampersand can overhang this box by a pixel.
      // Do not allow a larger clip tolerance. Prove an independent
      // unclipped paint produces exactly the same complete ordinary ink.
      const state=await geometry(p),full=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide",timeout:120000}),painted=await full();
      const unclipped=await p.addStyleTag({content:".team-owner bdi{overflow:visible!important}"});
      try{
        assert.deepEqual(await geometry(p),state,"Unclipped ordinary reference has identical layout");
        const delta=await rasterChange(p,painted,await full());
        assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.maxRGB<=2,"Ordinary painted ink equals independent unclipped reference: "+JSON.stringify(delta));
      }finally{await unclipped.evaluate(e=>e.remove());}
    }
    await tailInk(p,complete,true);
  }
  return clipped;
}
async function tailInk(p,tails,includeColor=false){
 const full=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide",timeout:120000}),before=await full();
 const labels=p.locator(".team-owner bdi"),prior=await labels.evaluateAll((es,includeColor)=>es.map(e=>{
  const old=e.style.cssText;
  // Visibility preserves the line boxes while hiding colored emoji too;
  // plain letter-only tails retain the narrower text-fill mutation.
  e.style.setProperty(includeColor?"visibility":"-webkit-text-fill-color",includeColor?"hidden":"transparent","important");return old;
 }),includeColor);
 let hidden;try{hidden=await full();}finally{await labels.evaluateAll((es,old)=>es.forEach((e,i)=>e.style.cssText=old[i]),prior);}
 await compareTailInk(p,tails,before,hidden);
}
async function compareTailInk(p,tails,before,hidden){
 const rects=tails.flatMap(t=>t.letters.map(l=>l.rect));
 const counts=await p.evaluate(async([a,b,rects])=>{
  const load=async src=>{const im=new Image();im.src=src;await im.decode();const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;const x=c.getContext("2d");x.drawImage(im,0,0);return {width:c.width,height:c.height,pixels:x.getImageData(0,0,c.width,c.height).data};};
  const [a0,b0]=await Promise.all([load(a),load(b)]);if(a0.width!==b0.width||a0.height!==b0.height)return [];
  return rects.map(r=>{let ink=0;for(let y=Math.max(0,Math.ceil(r.top));y<Math.min(a0.height,r.bottom);y++)for(let x=Math.max(0,Math.ceil(r.left));x<Math.min(a0.width,r.right);x++){
   const i=(y*a0.width+x)*4;if(Math.max(...[0,1,2].map(j=>Math.abs(a0.pixels[i+j]-b0.pixels[i+j])))>32)ink++;
  }return ink;});
 },["data:image/png;base64,"+before.toString("base64"),"data:image/png;base64,"+hidden.toString("base64"),rects]);
 assert.equal(counts.length,rects.length);assert.ok(counts.every(n=>n>0),JSON.stringify({tails,counts}));
}
for(const lane of ["ready","working","attention","review","done"])for(const dir of ["ltr","rtl"])for(const withQuestion of lane==="attention"?[false,true]:[false])
test("Board dual wide complete tail ink "+[lane,dir,withQuestion?"question":"alone"].join(" "),{timeout:240000},async t=>{
 const p=await setup(t,320,760,3,dir,lane,true,withQuestion);
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),true);
 await p.evaluate(people=>make(people),longNames.map(n=>member(n)));
 await p.locator(".team-owner").scrollIntoViewIfNeeded();
 const g=await geometry(p),tails=await tailRects(p);
 assert.deepEqual(g.names,[longNames[0],"& "+longNames[1]]);
 assert.ok(g.within&&g.faceWithin&&g.scroll<=1&&g.label.width>=40,JSON.stringify(g));
 assert.deepEqual(tails.map(t=>t.tail),["Longer Name","Longer Other"]);
 assert.ok(tails.every(t=>t.letters.length&&t.letters.every(l=>l.full&&l.hit)),JSON.stringify({g,tails}));
 await tailInk(p,tails);await positiveMark(p);
 // Negative control: the previous Ready/Working/Review/Done rule capped
 // identities at three lines, dropping a genuinely painted/hittable tail.
 // The same rule must remain red for every lane if reintroduced.
 const prior=await p.addStyleTag({content:".team-owner bdi{-webkit-line-clamp:3;overflow:hidden}"});
 try{
   await p.locator(".team-owner").scrollIntoViewIfNeeded();
   const clipped=await tailRects(p);
   assert.ok(clipped.some(t=>t.scroll>t.height+1&&t.letters.some(l=>!l.full||!l.hit)),JSON.stringify(clipped));
 }finally{await prior.evaluate(e=>e.remove());}
 await p.locator(".team-owner").scrollIntoViewIfNeeded();
 const recovered=await tailRects(p);
 assert.ok(recovered.every(t=>t.letters.length&&t.letters.every(l=>l.full&&l.hit)),JSON.stringify(recovered));
});

for(const dir of ["ltr","rtl"])
test("Attention ordinary names retain complete ink at coarse aperture "+dir,{timeout:240000},async t=>{
 const p=await setup(t,320,760,3,dir,"attention",true,true);
 for(const second of ["École Reader","École Reader Longer"]){
  const names=["👩‍💻 🧑‍🔬",second];
  await p.evaluate(people=>make(people),names.map(n=>member(n)));
  await p.locator(".team-owner").scrollIntoViewIfNeeded();
  const g=await geometry(p),image=await shot(p);
  assert.deepEqual(g.names,[names[0],"& "+second]);
  assert.ok(g.within&&g.faceWithin&&g.scroll<=1,JSON.stringify(g));
  const clipped=await compareR1Ordinary(p,g,image);
  if(second.endsWith(" Longer"))assert.equal(clipped,true,"Pressure must expose genuinely clipped R1 ordinary name");
 }
});
