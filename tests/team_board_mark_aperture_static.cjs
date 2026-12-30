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
async function setup(t,width,height,scale,dir,lane){
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(()=>assert.deepEqual(requests,[]));
  const question=height<410&&width>=480&&width<820?'<button class="board-decision"><span class="avatar">AR</span><span class="decision-who"><b><bdi class="decision-name">Alex Reed</bdi> needs your decision</b><span>Example</span></span><strong class="decision-prompt">Fictional prompt</strong><span class="decision-review">Review</span></button>':"";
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
