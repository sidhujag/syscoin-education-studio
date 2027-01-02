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
// The longer accessible names are not the painted captions.
const labels=["Copy","Reply","Quote","Edit","Copy link","Link to task"];
const actions=chat+read("worklog.js");
for(const label of labels)assert.ok(actions.includes(JSON.stringify(label)),"actual static label");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await (useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const cases=[
  ...["Alex Name","Fictional","Fictional A"].map(name=>({width:568,height:118,scale:3,name,near:.35,seam:true})),
  {width:320,height:760,scale:1,name:"Example name",near:.35,horizontal:true},
  {width:320,height:180,scale:1,name:"Example name",near:.35},
  {width:320,height:180,scale:3,name:"Example name",near:.65},
  {width:390,height:240,scale:2,name:"Example name",near:.35},
  {width:568,height:118,scale:1,name:"Example name",near:.65},
  {width:768,height:240,scale:3,name:"Example name",near:.35}
];
async function ink(page,element){
  const info=await element.evaluate(e=>{
    const rect=e.getBoundingClientRect(),s=getComputedStyle(e),text=[...e.childNodes].find(n=>n.nodeType===3),lines=[];
    for(let i=0;i<text.length;i++){
      const r=new Range();r.setStart(text,i);r.setEnd(text,i+1);const q=r.getBoundingClientRect();
      if(q.width&&!lines.some(l=>Math.abs(l.y-(q.y-rect.y))<1))lines.push({y:q.y-rect.y,center:q.y+q.height/2-rect.y});
    }
    return {box:[rect.x,rect.y,rect.width,rect.height],size:s.fontSize,family:s.fontFamily,weight:s.fontWeight,letterSpacing:s.letterSpacing,textAlign:s.textAlign,lines};
  });
  const shot=()=>element.screenshot({scale:"css",animations:"disabled",caret:"hide"});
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
    return {height:a.h,minY,maxY,lines:points.map(xs=>{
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
  if(c.scale!==1)await p.evaluate(scale=>{
    const es=[...document.querySelectorAll("#neutral-log,#neutral-log *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
  },c.scale);
  const trigger=p.locator(".message-more"),menu=p.locator(".message-actions");
  await trigger.focus();await p.keyboard.press("ArrowDown");await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const painted=c.seam&&c.name==="Alex Name";
  const ref=painted?await browser.newPage({viewport:{width:c.width,height:240},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}):null;
  if(ref){t.after(()=>ref.close());await ref.route("**/*",r=>{requests.push(r.request().url());return r.abort()});}
  for(const [i,label] of labels.entries()){
    const button=menu.locator("button").nth(i);
    const g=await button.evaluate(b=>{
      const m=b.closest(".message-actions"),t=document.querySelector(".message-more"),r=b.getBoundingClientRect(),q=m.getBoundingClientRect(),tr=t.getBoundingClientRect();
      const hit=(e,x,y)=>e.contains(document.elementFromPoint(x,y));
      const svg=b.querySelector("svg"),icon=svg.getBoundingClientRect();
      return {focus:b===document.activeElement&&b.matches(":focus-visible"),open:m.matches(":popover-open"),text:b.textContent,
        horizontal:m.getAttribute("aria-orientation")==="horizontal",
        icon:icon.width>=18&&icon.height>=18&&svg.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&hit(b,icon.x+icon.width/2,icon.y+icon.height/2),
        full:r.top>=q.top+m.clientTop-.5&&r.bottom<=q.top+m.clientTop+m.clientHeight+.5&&r.left>=q.left+m.clientLeft-.5&&r.right<=q.left+m.clientLeft+m.clientWidth+.5,
        hit:hit(b,r.x+r.width/2,r.y+r.height/2),triggerHit:hit(t,tr.x+tr.width/2,tr.y+tr.height/2),compact:m.classList.contains("message-actions-compact"),
        row:[r.x,r.y,r.width,r.height],menu:[q.x,q.y,q.width,q.height],trigger:[tr.x,tr.y,tr.width,tr.height]};
    });
    assert.equal(g.text,label);assert.ok(g.focus&&g.open&&g.full&&g.hit&&g.triggerHit,JSON.stringify(g));
    assert.ok(g.icon,JSON.stringify(g));
    if(c.horizontal)assert.ok(g.horizontal&&g.row[2]>=44&&g.row[3]>=44,JSON.stringify(g));
    if(c.seam)assert.ok(g.compact,"centered compact side menu");
    if(painted){
      const a=await ink(p,button),s=a.info;
      // Preserve the icon gutter, font and fractional raster phase in a tall, unclipped reference.
      await ref.setContent('<html dir="'+dir+'"><style>'+css+'\nbody{margin:0;min-height:0}.message-actions{position:absolute;left:'+(s.box[0]%1)+'px;top:'+(s.box[1]%1)+'px;max-height:none;width:'+g.menu[2]+'px}</style><div class="message-actions message-actions-compact"><button type="button"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 4h16v16H4z"/></svg>'+label+'</button></div>');
      const rb=ref.locator("button");await rb.evaluate((e,s)=>{e.style.fontSize=s.size;e.style.fontFamily=s.family;e.style.fontWeight=s.weight;e.style.letterSpacing=s.letterSpacing;e.style.textAlign=s.textAlign},s);
      await rb.focus();const b=await ink(ref,rb);
      assert.ok(a.mask&&b.mask&&a.mask.lines.length&&a.mask.lines.every(line=>line.length>0));
      assert.ok(a.mask.minY>=1&&a.mask.maxY<=a.mask.height-2,"native glyph ink clears the edges");
      assert.deepEqual(a.mask.lines,b.mask.lines,"same strong native glyph masks as tall reference");
    }
    await p.keyboard.press("ArrowDown");await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  }
  assert.ok(await menu.locator("button").first().evaluate(e=>e===document.activeElement),"menu keyboard wrap");
  await p.keyboard.press("Escape");assert.ok(await trigger.evaluate(e=>e===document.activeElement));assert.ok(!await menu.evaluate(e=>e.matches(":popover-open")));
  assert.deepEqual(requests,[]);
});
