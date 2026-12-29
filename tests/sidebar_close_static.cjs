// Native offline sidebar chrome only: exact public heading/Close markup
// with fictional static panel content. No app, contacts, media or actions.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const dir=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(dir,"style.css"),"utf8");
const header=fs.readFileSync(path.join(dir,"index.html"),"utf8").match(/<div class="side-head">[\s\S]*?<\/div>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
// Knowledge hides .side-head and uses its own #knowledge-close instead.
const panels={
  profile:["Profile","Close profile","person-more"],
  shared:["Shared","Close shared items","side-shared"],
  discussion:["Thread","Close thread","side-discussion"],
  work:["Tasks","Close tasks","side-work"]
};
for(const [pane,[heading,label,reader]] of Object.entries(panels))
for(const [width,height] of [[320,340],[1180,760],...(
  pane==="profile"?[[568,320],[1180,340]]:pane==="discussion"?[[390,760],[568,300],[840,480],[841,480]]:[])])
for(const scale of [1,2,3])for(const [forcedColors,colorScheme] of [["none","dark"],["active","light"],["active","dark"]])
test("Sidebar Close · accessible name and native icon "+width+"x"+height+" "+pane+" text="+scale+" "+forcedColors+" "+colorScheme,async t=>{
  const back=pane==="discussion"&&width<=840;
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors,colorScheme});
  await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" data-side="'+pane+'"><div class="chat-head"><button type="button">Fictional header</button></div><div id="chat-body"><aside id="chat-side" aria-labelledby="side-title">'+header+'<section id="'+reader+'"><p>Static fictional reading.</p><button type="button" id="reader-next">Read example</button></section></aside><div id="chat-main"><div id="chat"><div id="messages"></div></div></div></div></dialog></html>');
  await p.evaluate(({scale,pane,heading,label})=>{
    const d=document.querySelector("dialog");
    // Keep the original Profile markup. Mirror worklog.js for other panels.
    if(pane!=="profile"){
      d.querySelector("#side-title").textContent=heading;
      const exit=d.querySelector("#side-close");
      exit.ariaLabel=exit.title=label;
    }
    d.showModal();const ns=[...d.querySelectorAll("*")],sizes=ns.map(e=>parseFloat(getComputedStyle(e).fontSize));
    ns.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    window.activations=[];d.addEventListener("click",e=>{activations.push(e.type);e.preventDefault();});
  },{scale,pane,heading,label});
  const close=p.locator("#side-close");
  assert.equal(await p.getByRole("heading",{name:heading,exact:true}).count(),1);
  assert.equal(await p.getByRole("button",{name:label,exact:true}).count(),1);
  assert.equal(await close.getAttribute("title"),label);
  assert.equal(await close.getAttribute("aria-label"),label);
  assert.equal(await close.innerText(),"");
  assert.equal(await close.locator("span").count(),0);
  assert.equal(await close.locator("svg").getAttribute("aria-hidden"),"true");
  assert.ok(await close.locator("svg").isVisible());
  assert.equal(await close.locator("path:first-child").isVisible(),!back);
  assert.equal(await close.locator(".thread-back").isVisible(),back);
  const geometry=()=>close.evaluate(e=>{
    const svg=e.querySelector("svg"),title=e.parentElement.querySelector("h3");
    const rect=node=>{const {x,y,width,height,right,bottom}=node.getBoundingClientRect();return {x,y,width,height,right,bottom};};
    const button=rect(e),head=rect(e.parentElement),s=getComputedStyle(e);
    const hit=[button.x+5,button.x+button.width/2,button.right-5].every(x=>
      [button.y+5,button.y+button.height/2,button.bottom-5].every(y=>e.contains(document.elementFromPoint(x,y))));
    return {button,head,title:rect(title),icon:rect(svg),hit,focused:e===document.activeElement,
      focusVisible:e.matches(":focus-visible"),outline:s.outlineStyle,stroke:parseFloat(s.outlineWidth),ring:parseFloat(s.outlineOffset)+parseFloat(s.outlineWidth),
      titleSize:parseFloat(getComputedStyle(title).fontSize),
      overflow:[e,e.parentElement,title].some(el=>el.scrollWidth>el.clientWidth+1||el.scrollHeight>el.clientHeight+1)};
  });
  const initial=await geometry(),{button,head,icon:g,title:h}=initial;
  assert.equal(initial.titleSize,16*scale);
  assert.ok(!initial.overflow&&initial.hit,JSON.stringify(initial));
  assert.deepEqual([button.width,button.height],[44,44]);
  assert.deepEqual([g.width,g.height],[20,20]);
  assert.ok(Math.abs(g.x-button.x-12)<=.5&&Math.abs(g.y-button.y-12)<=.5,JSON.stringify(initial));
  const inside=(a,b)=>a.x>=b.x-.5&&a.y>=b.y-.5&&a.right<=b.right+.5&&a.bottom<=b.bottom+.5;
  assert.ok(inside(head,{x:0,y:0,right:width,bottom:height})&&inside(h,head)&&inside(button,head)&&inside(g,button)&&
    (back?button.right<=h.x+.5:h.right<=button.x+.5||h.bottom<=button.y+.5),JSON.stringify(initial));

  // Render a second header inside the same dialog. Each component retains its
  // native font or SVG, with generous space around the ink and no line wrapping.
  await p.locator(".chat-head button").focus();
  const shot=()=>p.screenshot({scale:"css",animations:"disabled"});
  const raw=await shot();
  await close.evaluate((e,initial)=>{
    const header=e.parentElement,ref=header.cloneNode(true),panel=e.closest("#chat-side");
    header.hidden=true;
    Object.assign(ref.style,{position:"absolute",left:"8px",top:"8px",width:"292px",height:"225px",padding:"12px",
      background:getComputedStyle(panel).backgroundColor,zIndex:"21",flexDirection:"column",justifyContent:"space-around"});
    const control=ref.querySelector("button");
    Object.assign(control.style,{width:"230px",maxWidth:"none",height:"96px",flex:"none",overflow:"visible"});
    Object.assign(ref.querySelector("h3").style,{whiteSpace:"nowrap",overflow:"visible",width:"max-content",height:"auto"});
    panel.append(ref);window.closeReference=ref;
    // Preserve subpixel glyph origins. Linux Chromium can rasterize a
    // different hinting pattern at a fractional baseline in forced colors.
    for(const [node,original] of [[ref.querySelector("h3"),initial.title],[control,initial.icon]]){
      const r=(node===control?node.querySelector("svg"):node).getBoundingClientRect();
      Object.assign(node.style,{position:"relative",left:(original.x%1-r.x%1)+"px",top:(original.y%1-r.y%1)+"px"});
    }
  },initial);
  const roomy=await p.locator("#side-close:visible").evaluate(e=>{
    const rect=node=>{const {x,y,right,bottom}=node.getBoundingClientRect();return {x:x-1,y:y-1,right:right+1,bottom:bottom+1};};
    return {title:rect(e.parentElement.querySelector("h3")),icon:rect(e.querySelector("svg"))};
  });
  const reference=await shot();
  await p.evaluate(()=>{closeReference.remove();document.querySelector(".side-head").hidden=false;});
  const raster=await p.evaluate(async({images,boxes})=>{
    async function ink(bytes,box){
      const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
      const ctx=new OffscreenCanvas(im.width,im.height).getContext("2d");
      ctx.drawImage(im,0,0);im.close();
      const parts={};
      for(const name of ["title","icon"]){
        const r=box[name],x=Math.floor(r.x),y=Math.floor(r.y),w=Math.ceil(r.right)-x,h=Math.ceil(r.bottom)-y;
        const pixels=ctx.getImageData(x,y,w,h).data,bg=pixels.slice(0,3),points=[];
        for(let j=0;j<h;j++)for(let i=0;i<w;i++){
          const at=(j*w+i)*4;
          if(bg.some((v,k)=>Math.abs(v-pixels[at+k])>64))points.push([i+x,j+y]);
        }
        const xs=points.map(q=>q[0]),ys=points.map(q=>q[1]);
        parts[name]={count:points.length,left:Math.min(...xs),right:Math.max(...xs),top:Math.min(...ys),bottom:Math.max(...ys)};
        if(name==="icon"){
          // The roomy copy would also match a single diagonal or a missing shaft.
          const cx=(r.x+r.right)/2,cy=(r.y+r.bottom)/2;
          const hit=([dx,dy])=>points.some(([x,y])=>Math.abs(x+.5-cx-dx)<=1.5&&Math.abs(y+.5-cy-dy)<=1.5);
          parts.icon.cross=[[0,0],[-4,-4],[4,-4],[-4,4],[4,4]].every(hit);
          parts.icon.arrow=[[-6,0],[-3,0],[0,0],[3,0],[6,0],[-2,-5],[-2,5]].every(hit);
        }
      }
      return parts;
    }
    return Promise.all(images.map((bytes,i)=>ink(bytes,boxes[i])));
  },{images:[[...raw],[...reference]],boxes:[initial,roomy]});
  assert.equal(raster[0].icon.cross,!back,JSON.stringify(raster[0].icon));
  assert.equal(raster[0].icon.arrow,back,JSON.stringify(raster[0].icon));
  for(const [name,a] of Object.entries(raster[0])){
    const b=raster[1][name];
    // Compare the heading and icon separately so one cannot mask clipping of the other.
    assert.ok(a.count>0&&b.count>0&&a.count>=b.count*.85&&a.count<=b.count*1.15&&
      Math.abs((a.right-a.left)-(b.right-b.left))<=1&&Math.abs((a.bottom-a.top)-(b.bottom-b.top))<=1,
      JSON.stringify({name,a,b}));
    if(name!=="title")assert.ok(a.top>=button.y+.5&&a.bottom+1<=button.bottom-.5&&a.left>=button.x+.5&&a.right+1<=button.right-.5,JSON.stringify({button,a}));
  }
  await p.keyboard.press("Tab");const focused=await geometry();
  assert.ok(focused.focused&&focused.focusVisible&&focused.hit&&focused.outline==="solid"&&focused.stroke>=2,JSON.stringify(focused));
  assert.deepEqual(focused.button,button);
  const extra=Math.max(0,focused.ring);
  assert.ok(inside({x:button.x-extra,y:button.y-extra,right:button.right+extra,bottom:button.bottom+extra},head),JSON.stringify(focused));
  // Geometry alone accepts a transparent outline. Compare the focused
  // control with only its outline suppressed, leaving the SVG and focus intact.
  const clip={x:Math.floor(button.x-extra),y:Math.floor(button.y-extra),
    width:Math.ceil(button.right+extra)-Math.floor(button.x-extra),
    height:Math.ceil(button.bottom+extra)-Math.floor(button.y-extra)};
  const focusedInk=await p.screenshot({clip,scale:"css",animations:"disabled"});
  await close.evaluate(e=>e.style.setProperty("outline-style","none","important"));
  const noRing=await p.screenshot({clip,scale:"css",animations:"disabled"});
  await close.evaluate(e=>e.style.removeProperty("outline-style"));
  const ringPaint=await rasterChange(p,noRing,focusedInk);
  assert.ok(ringPaint.sameSize&&ringPaint.changed>3&&ringPaint.maxRGB>=64,
    "Visible focus-ring paint: "+JSON.stringify(ringPaint));
  await p.keyboard.press("Shift+Tab");assert.ok(await p.locator(".chat-head button").evaluate(e=>e===document.activeElement));
  assert.deepEqual(await p.evaluate(()=>activations),[]);assert.deepEqual(requests,[]);
});
