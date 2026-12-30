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

for(const [width,height,scale,dir,lane] of [[320,760,3,"ltr","ready"],[320,760,3,"rtl","attention"],[1180,760,1,"rtl","attention"],[568,300,3,"ltr","attention"]])
test("Board ordinary marks and stock portrait preserve actual paint "+[width,scale,dir,lane].join(" "),async t=>{
  const p=await setup(t,width,height,scale,dir,lane);
  const pairs=[["W Wide","WW"],["👩‍💻 🧑‍🔬","École Reader"],["م مثال","漢 字"],["W Wide","Other Reader","p01"]];
  for(const [a,b,portrait] of pairs){
    await p.evaluate(people=>make(people),[member(a,portrait),member(b)]);const owner=p.locator(".team-owner");
    await owner.scrollIntoViewIfNeeded();await positiveMark(p);if(portrait)await positivePortrait(p);const before=await geometry(p),image=await shot(p);
    if(lane==="attention"){
      const r1=await p.addStyleTag({content:"[data-lane=attention] .team-owner bdi:not(:only-child){-webkit-line-clamp:3}"});
      try{
        assert.deepEqual(await geometry(p),before,"Ordinary R1 Attention name and avatar geometry unchanged");
        const delta=await rasterChange(p,image,await shot(p));
        assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.maxRGB<=2,"Ordinary R1 Attention ink unchanged: "+JSON.stringify({a,b,portrait,delta}));
      }finally{await r1.evaluate(e=>e.remove());}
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
for(const [width,height,scale,dir,lane] of [[320,760,1,"ltr","ready"],[320,760,3,"ltr","ready"],[320,760,3,"rtl","attention"],[1180,760,1,"rtl","ready"],[568,300,3,"ltr","attention"]])
test("Board valid giant marks stay inside their card and leave name space "+[width,scale,dir,lane].join(" "),async t=>{
  const p=await setup(t,width,height,scale,dir,lane);
  for(const [a,b,portrait] of [[giant,"Sam"],[giant,other],[giant,"Sam","p01"]]){
    await p.evaluate(people=>make(people),[member(a,portrait),member(b)]);
    await p.locator(".team-owner").scrollIntoViewIfNeeded();
    const g=await geometry(p);assert.deepEqual(g.names,[a,"& "+b]);
    assert.ok(g.mark[0].length>30&&g.within&&g.faceWithin&&g.scroll<=1&&g.label.width>=40,JSON.stringify(g));
    await positiveMark(p);if(portrait)await positivePortrait(p);
    if(width===320&&scale===3&&lane==="attention"&&portrait){
      const item=p.locator(".team-owner bdi").nth(1),image=await shot(p);
      await item.evaluate(e=>{e.style.overflow="visible";e.style.webkitLineClamp="none";});
      try{
        const delta=await rasterChange(p,image,await shot(p));
        assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.maxRGB<=2,"Short co-owner text matches unclipped paint: "+JSON.stringify(delta));
      }finally{await item.evaluate(e=>{e.style.removeProperty("overflow");e.style.removeProperty("-webkit-line-clamp");});}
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
async function tailRects(p){
 return p.locator(".team-owner bdi").evaluateAll(labels=>labels.map(e=>{
  const n=e.firstChild,start=n.data.indexOf(" Longer")+1,card=e.closest(".team-card");
  const cr=card.getBoundingClientRect(),clip={left:Math.max(cr.left,0),right:Math.min(cr.right,innerWidth),top:Math.max(cr.top,0),bottom:Math.min(cr.bottom,innerHeight)};
  for(let a=e;a&&a!==document.body;a=a.parentElement){
   const s=getComputedStyle(a),r=a.getBoundingClientRect();
   if(s.overflowX!=="visible"){clip.left=Math.max(clip.left,r.left+a.clientLeft);clip.right=Math.min(clip.right,r.left+a.clientLeft+a.clientWidth);}
   if(s.overflowY!=="visible"){clip.top=Math.max(clip.top,r.top+a.clientTop);clip.bottom=Math.min(clip.bottom,r.top+a.clientTop+a.clientHeight);}
  }
  const letters=[];
  for(let i=start;i<n.length;i++){
   if(/\s/u.test(n.data[i]))continue;
   const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const r=q.getBoundingClientRect();
   letters.push({char:n.data[i],rect:r.toJSON(),full:r.width>0&&r.height>0&&r.left>=clip.left-.6&&r.right<=clip.right+.6&&r.top>=clip.top-.6&&r.bottom<=clip.bottom+.6,
    hit:r.width>0&&r.height>0&&card.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});
  }
  return {tail:n.data.slice(start),clip,height:e.clientHeight,scroll:e.scrollHeight,letters};
 }));
}
async function tailInk(p,tails){
 const full=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide",timeout:120000}),before=await full();
 const labels=p.locator(".team-owner bdi"),prior=await labels.evaluateAll(es=>es.map(e=>{const old=e.style.cssText;e.style.setProperty("-webkit-text-fill-color","transparent","important");return old;}));
 let hidden;try{hidden=await full();}finally{await labels.evaluateAll((es,old)=>es.forEach((e,i)=>e.style.cssText=old[i]),prior);}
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
for(const dir of ["ltr","rtl"])for(const withQuestion of [false,true])
test("Attention dual wide complete tail ink "+dir+" "+(withQuestion?"question":"alone"),{timeout:240000},async t=>{
 const p=await setup(t,320,760,3,dir,"attention",true,withQuestion);
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),true);
 await p.evaluate(people=>make(people),longNames.map(n=>member(n)));
 await p.locator(".team-owner").scrollIntoViewIfNeeded();
 const g=await geometry(p),tails=await tailRects(p);
 assert.deepEqual(g.names,[longNames[0],"& "+longNames[1]]);
 assert.ok(g.within&&g.faceWithin&&g.scroll<=1&&g.label.width>=40,JSON.stringify(g));
 assert.deepEqual(tails.map(t=>t.tail),["Longer Name","Longer Other"]);
 assert.ok(tails.every(t=>t.letters.length&&t.letters.every(l=>l.full&&l.hit)),JSON.stringify({g,tails}));
 await tailInk(p,tails);await positiveMark(p);
});
