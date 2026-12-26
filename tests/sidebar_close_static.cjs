// Native offline sidebar chrome only: exact public heading/Close markup
// with fictional static panel content. No app, contacts, media or actions.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const dir=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(dir,"style.css"),"utf8");
const header=fs.readFileSync(path.join(dir,"index.html"),"utf8").match(/<div class="side-head">[\s\S]*?<\/div>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height,pane] of [[320,340,"profile"],[568,320,"profile"],[1180,340,"profile"],[1180,760,"profile"],[320,340,"shared"]])
for(const scale of [1,2,3])for(const [forcedColors,colorScheme] of [["none","dark"],["active","light"],["active","dark"]])
test("Sidebar Close · complete label and native icon "+width+"x"+height+" "+pane+" text="+scale+" "+forcedColors+" "+colorScheme,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors,colorScheme});
  await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" data-side="'+pane+'"><div class="chat-head"><button type="button">Fictional header</button></div><div id="chat-body"><aside id="chat-side" aria-labelledby="side-title">'+header+'<section id="'+(pane==="profile"?"person-more":"side-shared")+'"><p>Static fictional reading.</p><button type="button" id="reader-next">Read example</button></section></aside><div id="chat-main"><div id="chat"><div id="messages"></div></div></div></div></dialog></html>');
  await p.evaluate(({scale,pane})=>{
    const d=document.querySelector("dialog");
    // The default markup is Profile. Mirror worklog.js when showing Shared.
    if(pane==="shared"){
      d.querySelector("#side-title").textContent="Shared";
      const exit=d.querySelector("#side-close");
      exit.ariaLabel=exit.title="Close shared items";
    }
    d.showModal();const ns=[...d.querySelectorAll("*")],sizes=ns.map(e=>parseFloat(getComputedStyle(e).fontSize));
    ns.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    window.activations=[];d.addEventListener("click",e=>{activations.push(e.type);e.preventDefault();});
  },{scale,pane});
  const close=p.locator("#side-close"),heading=pane==="shared"?"Shared":"Profile";
  const label=pane==="shared"?"Close shared items":"Close profile",icon=pane==="shared"||height>540;
  assert.equal(await p.getByRole("heading",{name:heading,exact:true}).count(),1);
  assert.equal(await p.getByRole("button",{name:label,exact:true}).count(),1);
  assert.equal(await close.getAttribute("title"),label);
  assert.equal(await close.innerText(),"Close");
  assert.equal(await close.locator("svg").getAttribute("aria-hidden"),"true");
  assert.equal(await close.locator("svg").isVisible(),icon);
  const geometry=()=>close.evaluate(e=>{
    const span=e.querySelector("span"),svg=e.querySelector("svg"),title=e.parentElement.querySelector("h3");
    const rect=node=>{const {x,y,width,height,right,bottom}=node.getBoundingClientRect();return {x,y,width,height,right,bottom};};
    const button=rect(e),head=rect(e.parentElement),s=getComputedStyle(e);
    const hit=[button.x+5,button.x+button.width/2,button.right-5].every(x=>
      [button.y+5,button.y+button.height/2,button.bottom-5].every(y=>e.contains(document.elementFromPoint(x,y))));
    return {button,head,title:rect(title),span:rect(span),icon:rect(svg),hit,focused:e===document.activeElement,
      focusVisible:e.matches(":focus-visible"),outline:s.outlineStyle,stroke:parseFloat(s.outlineWidth),ring:parseFloat(s.outlineOffset)+parseFloat(s.outlineWidth),
      labelSize:parseFloat(getComputedStyle(span).fontSize),titleSize:parseFloat(getComputedStyle(title).fontSize),
      padX:parseFloat(s.paddingLeft)+parseFloat(s.paddingRight),padY:parseFloat(s.paddingTop)+parseFloat(s.paddingBottom),
      overflow:[e,e.parentElement,span,title].some(el=>el.scrollWidth>el.clientWidth+1||el.scrollHeight>el.clientHeight+1)};
  });
  const initial=await geometry(),{button,head,span,icon:g,title:h}=initial;
  assert.equal(initial.titleSize,16*scale);assert.equal(initial.labelSize,13*scale);
  assert.ok(!initial.overflow&&initial.hit&&button.width>=32&&button.height>=32,JSON.stringify(initial));
  assert.equal(button.height,Math.max(32,span.height+initial.padY));
  assert.equal(button.width,span.width+initial.padX+(icon?24:0));
  if(icon)assert.deepEqual([g.width,g.height],[19,19]);
  const inside=(a,b)=>a.x>=b.x-.5&&a.y>=b.y-.5&&a.right<=b.right+.5&&a.bottom<=b.bottom+.5;
  assert.ok(inside(head,{x:0,y:0,right:width,bottom:height})&&inside(h,head)&&inside(button,head)&&inside(span,button)&&
    (h.right<=button.x+.5||h.bottom<=button.y+.5)&&(!icon||inside(g,button)&&span.right<g.x),JSON.stringify(initial));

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
    for(const node of ref.querySelectorAll("span,h3"))Object.assign(node.style,{whiteSpace:"nowrap",overflow:"visible",width:"max-content",height:"auto"});
    panel.append(ref);window.closeReference=ref;
    // Preserve subpixel glyph origins. Linux Chromium can rasterize a
    // different hinting pattern at a fractional baseline in forced colors.
    for(const [node,original] of [[ref.querySelector("h3"),initial.title],[control,initial.span]]){
      const r=(node===control?node.querySelector("span"):node).getBoundingClientRect();
      Object.assign(node.style,{position:"relative",left:(original.x%1-r.x%1)+"px",top:(original.y%1-r.y%1)+"px"});
    }
  },initial);
  const roomy=await p.locator("#side-close:visible").evaluate(e=>{
    const rect=node=>{const {x,y,right,bottom}=node.getBoundingClientRect();return {x:x-1,y:y-1,right:right+1,bottom:bottom+1};};
    return {title:rect(e.parentElement.querySelector("h3")),span:rect(e.querySelector("span")),icon:rect(e.querySelector("svg"))};
  });
  const reference=await shot();
  await p.evaluate(()=>{closeReference.remove();document.querySelector(".side-head").hidden=false;});
  const raster=await p.evaluate(async({images,boxes,icon})=>{
    async function ink(bytes,box){
      const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
      const ctx=new OffscreenCanvas(im.width,im.height).getContext("2d");
      ctx.drawImage(im,0,0);im.close();
      const parts={};
      for(const name of icon?["title","span","icon"]:["title","span"]){
        const r=box[name],x=Math.floor(r.x),y=Math.floor(r.y),w=Math.ceil(r.right)-x,h=Math.ceil(r.bottom)-y;
        const pixels=ctx.getImageData(x,y,w,h).data,bg=pixels.slice(0,3),points=[];
        for(let j=0;j<h;j++)for(let i=0;i<w;i++){
          const at=(j*w+i)*4;
          if(bg.some((v,k)=>Math.abs(v-pixels[at+k])>64))points.push([i+x,j+y]);
        }
        const xs=points.map(q=>q[0]),ys=points.map(q=>q[1]);
        parts[name]={count:points.length,left:Math.min(...xs),right:Math.max(...xs),top:Math.min(...ys),bottom:Math.max(...ys)};
      }
      return parts;
    }
    return Promise.all(images.map((bytes,i)=>ink(bytes,boxes[i])));
  },{images:[[...raw],[...reference]],boxes:[initial,roomy],icon});
  for(const [name,a] of Object.entries(raster[0])){
    const b=raster[1][name];
    // A painted label must not mask a truncated icon (or vice versa).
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
  await p.keyboard.press("Shift+Tab");assert.ok(await p.locator(".chat-head button").evaluate(e=>e===document.activeElement));
  assert.deepEqual(await p.evaluate(()=>activations),[]);assert.deepEqual(requests,[]);
});
