// Detached ordinary menu-item typography. Literal fictional labels and icon
// geometry only; no app initialization, conversation, actions or requests.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height,scale,compact] of [[320,340,2,false],[568,320,2.5,true],[1180,640,1,false]])
for(const dir of ["ltr","rtl"])test("Menu label logical start "+[width,height,scale,compact,dir].join(" "),async t=>{
  const page=await browser.newPage({viewport:{width,height},deviceScaleFactor:1,offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:true});
  t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const text=dir==="rtl"?"مثال عادي لعنوان طويل":"Fictional example label";
  const short=dir==="rtl"?"مثال قصير":"Example";
  const item=label=>'<button type="button" role="menuitem" tabindex="-1"><svg aria-hidden="true" viewBox="0 0 18 18"><path d="M4 9h10M9 4v10"/></svg>'+label+'</button>';
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><div role="menu" class="message-actions'+(compact?' message-actions-compact':'')+'" style="inset:8px auto auto 8px">'+item(text)+item(short)+'</div></html>');
  await page.evaluate(scale=>{
    const menu=document.querySelector(".message-actions"),nodes=[menu,...menu.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    // Model the space beside the trigger so the compact label must wrap in both directions.
    if(menu.classList.contains("message-actions-compact"))menu.style.width="260px";
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  const controls=page.getByRole("menuitem");
  const measure=control=>control.evaluate(e=>{
    const b=e.getBoundingClientRect(),t=[...e.childNodes].find(n=>n.nodeType===3),range=new Range(),lines=new Map();
    let total=0,reachable=0;
    for(const word of t.data.matchAll(/\S+/gu))for(let i=word.index;i<word.index+word[0].length;i++){
      range.setStart(t,i);range.setEnd(t,i+1);const q=[...range.getClientRects()].find(q=>q.width>.01&&q.height>.01);
      total++;if(!q)continue;
      const y=Math.round(q.top-b.top),line=lines.get(y)||{left:Infinity,right:-Infinity,top:Infinity,bottom:-Infinity};
      line.left=Math.min(line.left,q.left-b.left);line.right=Math.max(line.right,q.right-b.left);
      line.top=Math.min(line.top,q.top-b.top);line.bottom=Math.max(line.bottom,q.bottom-b.top);lines.set(y,line);
      if(q.left>=b.left-.75&&q.right<=b.right+.75&&q.left>=-.75&&q.right<=innerWidth+.75&&q.top>=-.5&&q.bottom<=innerHeight+.5&&e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)))reachable++;
    }
    const s=getComputedStyle(e),icon=e.querySelector("svg"),g=icon.getBoundingClientRect(),menu=e.parentElement;
    const gutter=parseFloat(s.paddingInlineStart)+g.width+parseFloat(s.columnGap);
    const iconVisible=g.width>=18&&g.height>=18&&icon.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2));
    return {total,reachable,box:b.toJSON(),lines:[...lines.values()],gutter,iconVisible,hit:e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),focus:e===document.activeElement,spill:menu.scrollWidth-menu.clientWidth,root:document.documentElement.scrollWidth};
  });
  for(const control of await controls.all()){
    await control.focus();await control.scrollIntoViewIfNeeded();
    const layout=await measure(control);
    assert.ok(layout.iconVisible,JSON.stringify(layout));
    assert.ok(layout.total>0&&layout.reachable===layout.total&&layout.hit&&layout.focus&&layout.spill<=1&&layout.root<=width,JSON.stringify(layout));
    await control.evaluate(e=>e.blur());
  }
  const target=controls.first();await target.scrollIntoViewIfNeeded();const layout=await measure(target);
  const on=await target.screenshot({scale:"css",animations:"disabled"});
  const prior=await target.evaluate(e=>{const value=e.style.cssText;e.style.setProperty("-webkit-text-fill-color","transparent","important");return value});
  let off;try{off=await target.screenshot({scale:"css",animations:"disabled"});assert.deepEqual(await measure(target),layout)}finally{await target.evaluate((e,value)=>e.style.cssText=value,prior)}
  const ink=await page.evaluate(async({on,off,layout})=>{
    const decode=async bytes=>{const im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await im.decode();
      const canvas=document.createElement("canvas");canvas.width=im.naturalWidth;canvas.height=im.naturalHeight;
      const ctx=canvas.getContext("2d");ctx.drawImage(im,0,0);return {w:canvas.width,h:canvas.height,a:ctx.getImageData(0,0,canvas.width,canvas.height).data}};
    const [a,b]=await Promise.all([on,off].map(decode));if(a.w!==b.w||a.h!==b.h)return [];
    return layout.lines.map(line=>{let n=0;
      for(let y=Math.max(0,Math.floor(line.top));y<Math.min(a.h,Math.ceil(line.bottom));y++)
      for(let x=Math.max(0,Math.floor(line.left));x<Math.min(a.w,Math.ceil(line.right));x++){
        const i=(y*a.w+x)*4;if(Math.max(...[0,1,2].map(j=>Math.abs(a.a[i+j]-b.a[i+j])))>20)n++;
      }return n});
  },{on:[...on],off:[...off],layout});
  if(scale>1)assert.ok(layout.lines.length>1,JSON.stringify(layout));
  assert.ok(ink.length===layout.lines.length&&ink.every(n=>n>20),JSON.stringify({layout,ink}));
  const start=line=>dir==="rtl"?layout.box.width-line.right:line.left;
  assert.ok(layout.lines.every(line=>Math.abs(start(line)-layout.gutter)<1),JSON.stringify({layout,ink}));
  assert.deepEqual(requests,[]);
});
