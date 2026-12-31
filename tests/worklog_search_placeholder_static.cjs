// Native detached search field paint only. No application handlers or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8"),css=read("style.css"),source=read("worklog.js");
assert.match(source,/taskQuery\.placeholder="Title or ID"/);
assert.match(css,/#detail:not\(\.view-only,\[data-side=knowledge\]\) #chat-side\{min-width:286px;/);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";
let browser;before(async()=>browser=await(useWebKit?webkit.launch():chromium.launch({executablePath:process.env.CHROME_PATH})));after(()=>browser?.close());
async function ink(page,paint,blank,region=null){
  return page.evaluate(async ({urls,region})=>{
    async function decode(url){const image=new Image();image.src=url;await image.decode();const canvas=document.createElement("canvas");canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;const ctx=canvas.getContext("2d");ctx.drawImage(image,0,0);return {w:canvas.width,h:canvas.height,d:ctx.getImageData(0,0,canvas.width,canvas.height).data};}
    const [a,b]=await Promise.all(urls.map(decode));if(a.w!==b.w||a.h!==b.h)return {sameSize:false};
    let left=a.w,right=0,top=a.h,bottom=0,count=0,peak=0;
    for(let i=0;i<a.d.length;i+=4){const x=i/4%a.w,y=Math.floor(i/4/a.w);if(region&&(x<region.left||x>=region.right))continue;
      const delta=Math.max(Math.abs(a.d[i]-b.d[i]),Math.abs(a.d[i+1]-b.d[i+1]),Math.abs(a.d[i+2]-b.d[i+2]));peak=Math.max(peak,delta);
      if(delta>20){left=Math.min(left,x);right=Math.max(right,x+1);top=Math.min(top,y);bottom=Math.max(bottom,y+1);count++;}}
    return {sameSize:true,w:a.w,h:a.h,count,peak,left,right,top,bottom,inkWidth:right-left,inkHeight:bottom-top};
  },{urls:[paint,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),region});
}
for(const dir of ["ltr","rtl"])for(const scale of [1,2,3])test("Work search placeholder at minimum native side width "+dir+" "+scale,async t=>{
  const p=await browser.newPage({viewport:{width:1180,height:640},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[];
  await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><dialog id="detail" class="sized" data-side="work" style="--chat-width:900px;--chat-height:560px;--side-width:286px"><div id="chat-body"><aside id="chat-side" class="sized"><div class="side-head"><h3 id="side-title">Neutral heading</h3><button id="side-close" type="button">×</button></div><div id="side-work"><div class="task-page"><form class="task-search"><input id="field" type="search" placeholder="Title or ID" aria-label="Neutral field" autocomplete="off"><button id="next" type="button" class="task-action">Search</button></form></div></div></aside><div id="chat-main"><p>Neutral content</p></div></div></dialog></html>');
  await p.evaluate(scale=>{const d=document.querySelector("#detail");d.showModal();const nodes=[d,...d.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");document.activeElement.blur();window.localSubmissions=0;document.querySelector("form").addEventListener("submit",e=>{e.preventDefault();localSubmissions++});},scale);
  const field=p.locator("#field"),shot=()=>field.screenshot({scale:"css",caret:"hide",animations:"disabled"});
  async function sample(side){
    await p.evaluate(side=>{document.querySelector("#detail").style.setProperty("--side-width",side+"px");const field=document.querySelector("#field");field.placeholder="Title or ID";field.blur();},side);
    const geom=await field.evaluate(e=>{const r=e.getBoundingClientRect(),row=e.parentElement.getBoundingClientRect(),next=e.nextElementSibling.getBoundingClientRect(),style=getComputedStyle(e);return {side:document.querySelector("#chat-side").getBoundingClientRect().width,w:r.width,h:r.height,padding:[parseFloat(style.paddingInlineStart),parseFloat(style.paddingInlineEnd)],contained:[r,next].every(x=>x.left>=row.left-.5&&x.right<=row.right+.5),next:[next.width,next.height]};});
    const paint=await shot();await field.evaluate(e=>e.placeholder="");let blank;try{blank=await shot();}finally{await field.evaluate(e=>e.placeholder="Title or ID");}
    return {geom,mask:await ink(p,paint,blank)};
  }
  const narrow=await sample(286),wide=await sample(420);
  for(const v of [narrow,wide]){assert.ok(v.geom.contained&&v.geom.h>=43.5&&v.geom.next.every(n=>n>=43.5));assert.ok(v.mask.sameSize&&v.mask.count>80&&v.mask.peak>20,JSON.stringify(v));}
  assert.ok(Math.abs(narrow.geom.side-286)<=.5&&narrow.geom.w<wide.geom.w,JSON.stringify({narrow,wide}));
  // Independent same-engine wide reference: nearly identical ink count and
  // physical width, allowing only ordinary subpixel antialiasing phase.
  assert.ok(narrow.mask.count>=wide.mask.count*.98&&narrow.mask.inkWidth>=wide.mask.inkWidth-1,JSON.stringify({dir,scale,narrow,wide}));
  if(scale===1)assert.deepEqual(narrow.geom.padding,[15,15]);
  await p.evaluate(()=>document.querySelector("#detail").style.setProperty("--side-width","286px"));
  await field.focus();await p.keyboard.type("X");assert.equal(await field.inputValue(),"X");
  const nonempty=await shot();const clearOverride=await p.addStyleTag({content:"#field::-webkit-search-cancel-button{display:none!important}"});let hidden;
  try{hidden=await shot();}finally{await clearOverride.evaluate(e=>e.remove());}
  const w=await field.evaluate(e=>Math.round(e.getBoundingClientRect().width));
  const edge=Math.ceil(46*scale/3+20),region=dir==="ltr"?{left:Math.max(0,w-edge),right:w}:{left:0,right:Math.min(w,edge)};
  const clear=await ink(p,nonempty,hidden,region);
  // The ordinary nonempty native affordance must still paint and clear the
  // neutral local value. No form submission or result lookup is attached.
  assert.ok(clear.sameSize&&clear.count>0&&clear.peak>20,JSON.stringify({dir,scale,clear}));
  const r=await field.boundingBox();await p.mouse.click(r.x+(clear.left+clear.right)/2,r.y+(clear.top+clear.bottom)/2);
  assert.equal(await field.inputValue(),"",JSON.stringify({dir,scale,clear}));
  assert.equal(await p.evaluate(()=>localSubmissions),0);
  console.log("WORK_SEARCH_PLACEHOLDER",JSON.stringify({dir,scale,narrow,wide,clear}));
});
