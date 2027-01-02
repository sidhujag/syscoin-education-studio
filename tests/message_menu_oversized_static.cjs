// Detached message menu geometry and paint only. Fictional labels, no action handlers.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),chat=read("chat.js"),ui=read("ui.js");
function extract(source,start,end){
  const a=source.indexOf(start),b=source.indexOf(end,a+1);
  assert.ok(a>=0&&b>a,"exact presentation helper required");
  return source.slice(a,b).replace(/^export /gm,"");
}
const menuSource=[
  extract(chat,"function messageMenu(article){","export function checkChannelButton"),
  withReaderClientLeft(ui,extract(ui,"export function elementPlacement(target){","// Unrounded distance")),
  extract(ui,"export function node(tag, cls, value) {","// Presentation only"),
  extract(ui,"export function pathIcon(d){","export const line=")
].join("\n");
// An oversized unbroken word exercises the fallback even when standard captions fit.
const labels=["Troubleshooting","Reply","Quote","Edit","Copy link","Link to task"];
const actions=chat+read("worklog.js");
for(const label of labels.slice(1))assert.ok(actions.includes(JSON.stringify(label)),"actual static label");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await (useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const cases=["Li","Sam"].map(name=>({width:320,height:118,scale:3,name,near:.35}));
async function ink(page,element){
  const info=await element.evaluate(e=>{
    const rect=e.getBoundingClientRect(),s=getComputedStyle(e),text=[...e.childNodes].find(n=>n.nodeType===3),lines=[];
    for(let i=0;i<text.length;i++){
      const r=new Range();r.setStart(text,i);r.setEnd(text,i+1);const q=r.getBoundingClientRect();
      if(q.width&&!lines.some(l=>Math.abs(l.y-(q.y-rect.y))<1))lines.push({y:q.y-rect.y,center:q.y+q.height/2-rect.y});
    }
    return {box:[rect.x,rect.y,rect.width,rect.height],size:s.fontSize,family:s.fontFamily,weight:s.fontWeight,letterSpacing:s.letterSpacing,textAlign:s.textAlign,lines};
  });
  const shot=()=>element.locator("xpath=..").screenshot({scale:"css",animations:"disabled",caret:"hide"});
  const shown=await shot();await element.evaluate(e=>e.style.webkitTextFillColor="transparent");let blank;
  try{blank=await shot()}finally{await element.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"))}
  const mask=await page.evaluate(async({urls,lines})=>{
    const decode=async url=>{const im=new Image();im.src=url;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data}};
    const [a,b]=await Promise.all(urls.map(decode));if(a.w!==b.w||a.h!==b.h)return null;
    const points=lines.map(()=>[]);let minY=a.h,maxY=-1;
    for(let k=0;k<a.d.length;k+=4){
      if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[k+j]-b.d[k+j])))<48)continue;
      const x=k/4%a.w,y=Math.floor(k/4/a.w);minY=Math.min(minY,y);maxY=Math.max(maxY,y);
      let line=0;for(let j=1;j<lines.length;j++)if(Math.abs(y-lines[j].center)<Math.abs(y-lines[line].center))line=j;
      points[line].push([x,y]);
    }
    return {height:a.h,minY,maxY,all:points.flat(),lines:points.map(xs=>{
      if(!xs.length)return [];
      const x0=Math.min(...xs.map(x=>x[0])),y0=Math.min(...xs.map(x=>x[1]));
      return xs.map(([x,y])=>[x-x0,y-y0]);
    })};
  },{urls:[shown,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),lines:info.lines});
  return {info,mask};
}
for(const c of cases)for(const dir of ["ltr","rtl"])
test("Compact message menu shows full native labels "+[c.width,c.height,c.scale,c.name,dir].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width:c.width,height:c.height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{margin:0;min-height:0} #neutral-log{box-sizing:border-box;height:100dvh;width:100%;overflow:auto;padding-inline:12px} #neutral-log article{width:fit-content;max-width:90%} .spacer{height:'+Math.floor(c.height*c.near)+'px}</style><div id="neutral-log" role="log"><div class="spacer"></div><article data-message="fictional"><div class="message-head"><span class="message-byline"><strong>'+c.name+'</strong><time>12:34</time></span></div><p>Fictional example text.</p></article><div class="spacer"></div></div>');
  // Exact generic menu keyboard/placement helpers; buttons have no callbacks.
  await p.addScriptTag({content:menuSource+'\nwindow.menu=messageMenu(document.querySelector("article")); for(const text of '+JSON.stringify(labels)+'){const b=node("button","",text);b.type="button";b.tabIndex=-1;b.setAttribute("role","menuitem");b.prepend(pathIcon("M4 4h16v16H4z"));menu.append(b)}'});
  await p.evaluate(scale=>{
    const es=[...document.querySelectorAll("#neutral-log,#neutral-log *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
  },c.scale);
  const trigger=p.locator(".message-more"),menu=p.locator(".message-actions");
  await trigger.focus();await p.keyboard.press("ArrowDown");await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const ref=await browser.newPage({viewport:{width:320,height:600},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>ref.close());await ref.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  async function reachableInk(button,menu){
    const info=await button.evaluate(b=>{
      const m=b.closest(".message-actions"),n=[...b.childNodes].find(x=>x.nodeType===3),lines=[];
      for(const x of n.data.matchAll(/\S/gu)){const q=new Range();q.setStart(n,x.index);q.setEnd(n,x.index+x[0].length);const r=q.getBoundingClientRect();if(!lines.some(l=>Math.abs(l-r.y-r.height/2)<1))lines.push(r.y+r.height/2);}
      const r=b.getBoundingClientRect(),s=getComputedStyle(b),box=m.getBoundingClientRect();
      return {lines:lines.map(y=>y-r.top),scroll:m.scrollTop,box:r.toJSON(),menu:box.toJSON(),font:s.fontSize,family:s.fontFamily,weight:s.fontWeight,spacing:s.letterSpacing,align:s.textAlign};
    });
    // Keep the icon's occupied width in the tall reference. Only the label ink changes between shots.
    await ref.setContent('<html dir="'+dir+'"><style>'+css+'\nbody{margin:0;min-height:0}.message-actions{position:absolute;left:'+(info.menu.x%1)+'px;top:'+(info.box.y%1)+'px;max-height:none;width:'+info.menu.width+'px}</style><div class="message-actions message-actions-compact"><button type="button"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 4h16v16H4z"/></svg>'+await button.textContent()+'</button></div>');
    const rb=ref.locator("button");await rb.evaluate((e,g)=>{e.style.fontSize=g.font;e.style.fontFamily=g.family;e.style.fontWeight=g.weight;e.style.letterSpacing=g.spacing;e.style.textAlign=g.align},info);await rb.focus();const tall=await ink(ref,rb);
    const actual=[];
    for(let i=0;i<info.lines.length;i++){
      const geometry=await button.evaluate((b,{offset,lines})=>{const m=b.closest(".message-actions"),q=m.getBoundingClientRect();let r=b.getBoundingClientRect();m.scrollTop+=r.top+offset-(q.top+m.clientTop+m.clientHeight/2);r=b.getBoundingClientRect();return {centers:lines.map(y=>r.top+y-q.top),rect:r.toJSON(),scroll:m.scrollTop};},{offset:info.lines[i],lines:info.lines});
      const shown=await menu.screenshot({scale:"css",animations:"disabled",caret:"hide"});await button.evaluate(e=>e.style.webkitTextFillColor="transparent");let blank;try{blank=await menu.screenshot({scale:"css",animations:"disabled",caret:"hide"})}finally{await button.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"))}
      const mask=await p.evaluate(async({urls,geometry,menu})=>{
        const decode=async url=>{const im=new Image();im.src=url;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data}};
        const [a,b]=await Promise.all(urls.map(decode)),points=[];
        for(let k=0;k<a.d.length;k+=4){if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[k+j]-b.d[k+j])))<48)continue;const x=k/4%a.w,y=Math.floor(k/4/a.w);points.push([x+Math.floor(menu.x)-Math.floor(geometry.rect.x),y+Math.floor(menu.y)-Math.floor(geometry.rect.y)]);}
        return points;
      },{urls:[shown,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),geometry,menu:info.menu});
      actual.push(...mask);
    }
    await menu.evaluate((m,scroll)=>m.scrollTop=scroll,info.scroll);
    const normalized=points=>{const x0=Math.min(...points.map(x=>x[0])),y0=Math.min(...points.map(x=>x[1]));return [...new Set(points.map(([x,y])=>(x-x0)+","+(y-y0)))].sort();};
    const got=normalized(actual),expected=normalized(tall.mask.all);console.log("OVERSIZED_INK",JSON.stringify({label:await button.textContent(),actual:got.length,reference:expected.length}));
    assert.ok(got.length&&expected.length);assert.deepEqual(got,expected);
  }
  let chosen=[];await p.evaluate(()=>{window.chosen=[];for(const [i,b] of [...document.querySelectorAll(".message-actions button")].entries())b.addEventListener("click",()=>window.chosen.push(i));});
  // A genuine local wheel may deliberately move the selected command
  // outside its center hit. The original capture guard must still reject
  // keyboard activation there; reopening restores the exact trigger.
  const prior=await menu.evaluate(m=>({scroll:m.scrollTop,max:m.scrollHeight-m.clientHeight,box:m.getBoundingClientRect().toJSON()}));
  await p.evaluate(()=>{window.localMenuWheel=false;window.localMenuEnd=false;const m=document.querySelector(".message-actions");m.addEventListener("wheel",e=>{window.localMenuWheel=e.isTrusted},{once:true});m.addEventListener("scrollend",()=>{window.localMenuEnd=true},{once:true});});
  await p.mouse.move(prior.box.x+prior.box.width/2,prior.box.y+prior.box.height/2);
  await p.mouse.wheel(0,prior.max);await p.waitForFunction(()=>window.localMenuWheel&&window.localMenuEnd);
  const moved=await menu.evaluate(m=>{const b=m.firstElementChild,r=b.getBoundingClientRect();return {y:m.scrollTop,focus:b===document.activeElement,hit:b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
  assert.ok(moved.focus&&!moved.hit&&moved.y>prior.scroll,JSON.stringify({prior,moved}));
  await p.keyboard.press("Enter");assert.deepEqual(await p.evaluate(()=>window.chosen),[]);assert.ok(await trigger.evaluate(e=>e===document.activeElement));
  await p.keyboard.press("ArrowDown");await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  for(const [i,label] of labels.entries()){
    const button=menu.locator("button").nth(i);
    const g=await button.evaluate(b=>{
      const m=b.closest(".message-actions"),r=b.getBoundingClientRect(),q=m.getBoundingClientRect(),t=document.querySelector(".message-more"),tr=t.getBoundingClientRect();
      const svg=b.querySelector("svg"),icon=svg.getBoundingClientRect();
      return {row:r.toJSON(),menu:q.toJSON(),client:m.clientHeight,compact:m.classList.contains("message-actions-compact"),trigger:tr.toJSON(),focus:b===document.activeElement&&b.matches(":focus-visible"),centerHit:b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),triggerHit:t.contains(document.elementFromPoint(tr.x+tr.width/2,tr.y+tr.height/2)),top:r.top-q.top-m.clientTop,scroll:m.scrollTop,
        icon:icon.width>=18&&icon.height>=18&&svg.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&icon.top>=q.top+m.clientTop-.5&&icon.bottom<=q.top+m.clientTop+m.clientHeight+.5};
    });
    const reach=await button.evaluate(b=>{
      const m=b.closest(".message-actions"),n=[...b.childNodes].find(x=>x.nodeType===3),saved=m.scrollTop,out=[];
      for(const x of n.data.matchAll(/\S/gu)){
        const q=new Range();q.setStart(n,x.index);q.setEnd(n,x.index+x[0].length);
        let r=q.getBoundingClientRect(),box=m.getBoundingClientRect(),top=Math.max(0,box.top+m.clientTop),bottom=Math.min(innerHeight,box.top+m.clientTop+m.clientHeight);
        m.scrollTop+=r.y+r.height/2-(top+bottom)/2;r=q.getBoundingClientRect();
        out.push({c:x[0],h:r.height,full:r.width>0&&r.height>0&&r.top>=top-.5&&r.bottom<=bottom+.5&&r.left>=box.left+m.clientLeft-.5&&r.right<=box.left+m.clientLeft+m.clientWidth+.5,hit:b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});
      }
      m.scrollTop=saved;return out;
    });
    console.log("OVERSIZED_MENU",JSON.stringify({c,dir,label,g,reach}));
    assert.equal(await button.textContent(),label);
    if(i===0)assert.ok(g.row.height>g.client,"the unbroken caption must require scrolling");
    assert.ok(g.focus&&g.triggerHit&&g.compact&&g.client>=57&&g.centerHit&&reach.every(x=>x.hit),JSON.stringify({g,reach}));
    assert.ok(g.icon,JSON.stringify(g));
    await reachableInk(button,menu);await p.keyboard.press("Enter");chosen.push(i);assert.deepEqual(await p.evaluate(()=>window.chosen),chosen);
    assert.ok(await trigger.evaluate(e=>e===document.activeElement));assert.ok(!await menu.evaluate(e=>e.matches(":popover-open")));
    await p.keyboard.press("ArrowDown");await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
    for(let k=0;k<=i;k++)await p.keyboard.press("ArrowDown");
  }
  await p.keyboard.press("Escape");assert.ok(await trigger.evaluate(e=>e===document.activeElement));
  // Pointer repeat of the actual trigger cannot target a command.
  await trigger.click();assert.ok(await menu.evaluate(e=>e.matches(":popover-open")));await trigger.click();assert.ok(!await menu.evaluate(e=>e.matches(":popover-open")));assert.deepEqual(await p.evaluate(()=>window.chosen),chosen);
  assert.deepEqual(requests,[]);
});
