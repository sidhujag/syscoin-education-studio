// Detached ordinary menu labels. No application modules, records, handlers,
// activation or navigation; only native focus and scroll geometry.
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8"),focal=".message-actions-compact button{padding:0 4px;gap:0;line-height:1.1}";
assert.equal(css.split(focal).length,2);
const old=css.replace(focal,".message-actions-compact button{padding:0;gap:0;line-height:1.1}");
const labels=["Reply in thread","Quote in chat","Edit message","Link to task…"];
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH})});
after(()=>browser?.close());
const markup=compact=>'<div role="menu" class="message-actions'+(compact?' message-actions-compact':'')+'" style="top:8px;left:8px">'+labels.map((label,i)=>'<button type="button" role="menuitem" data-index="'+i+'"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16"/></svg>'+label+'</button>').join("")+'</div>';
async function render(p,theme,scale,dir,compact){
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+theme+'</style>'+markup(compact)+'</html>');
  await p.evaluate(scale=>{const es=[...document.querySelectorAll(".message-actions,.message-actions *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"))},scale);
}
async function reach(p){
  const result=[];
  for(const e of await p.locator(".message-actions button").all()){
    await e.focus();
    result.push(await e.evaluate(e=>{
      const m=e.closest(".message-actions"),r=e.getBoundingClientRect(),mr=m.getBoundingClientRect(),clip={top:mr.top+m.clientTop,bottom:mr.top+m.clientTop+m.clientHeight},txt=e.lastChild;
      const chars=[...new Intl.Segmenter().segment(txt.data)].filter(x=>x.segment.trim());
      let hits=0;
      for(const g of chars){
        const q=new Range();q.setStart(txt,g.index);q.setEnd(txt,g.index+g.segment.length);
        let f=[...q.getClientRects()].find(x=>x.width>0&&x.height>0);if(!f)continue;
        m.scrollTop+=f.y+f.height/2-(clip.top+clip.bottom)/2;
        f=[...q.getClientRects()].find(x=>x.width>0&&x.height>0);
        if(f&&e.contains(document.elementFromPoint(f.x+f.width/2,f.y+f.height/2)))hits++;
      }
      const b=e.getBoundingClientRect(),x=b.x+b.width/2,y=(Math.max(b.top,clip.top)+Math.min(b.bottom,clip.bottom))/2;
      return {text:txt.data,width:r.width,height:r.height,hits,total:chars.length,focus:e.matches(":focus-visible"),center:e.contains(document.elementFromPoint(x,y)),overflow:Math.max(e.scrollWidth-e.clientWidth,m.scrollWidth-m.clientWidth)};
    }))
  }
  return result;
}
async function ink(p,edge){
  const b=p.locator("[data-index='0']");await p.keyboard.press("Tab");await b.focus();
  await b.evaluate(async(e,edge)=>{e.scrollIntoView({block:edge,inline:"nearest",behavior:"instant"});await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))},edge);
  const shot=async()=> (await p.screenshot({scale:"css",animations:"disabled",caret:"hide"})).toString("base64"),a=await shot(),outline=await p.addStyleTag({content:"[data-index='0']:focus-visible{outline-style:none!important}"}),n=await shot();
  await b.evaluate(e=>{const t=e.lastChild,s=document.createElement("span");s.textContent=t.data;t.replaceWith(s)});
  const w=await shot(),label=await p.addStyleTag({content:"[data-index='0']>span{visibility:hidden!important}"}),h=await shot();
  await label.evaluate(e=>e.remove());await outline.evaluate(e=>e.remove());
  await b.evaluate(e=>{const s=e.lastChild;s.replaceWith(document.createTextNode(s.textContent))});
  return p.evaluate(async shots=>{
    async function decode(s){const im=new Image();im.src="data:image/png;base64,"+s;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const x=c.getContext("2d");x.drawImage(im,0,0);return x.getImageData(0,0,c.width,c.height)}
    const [a,n,w,h]=await Promise.all(shots.map(decode)),diff=(a,b,i)=>Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])));
    let ring=0,overlap=0,wrapper=0,points=[];
    for(let i=0;i<a.data.length;i+=4){const r=diff(a,n,i)>20,t=diff(w,h,i)>20;wrapper=Math.max(wrapper,diff(n,w,i));ring+=r?1:0;if(r&&t)overlap++;if(t)points.push([i/4%a.width,Math.floor(i/4/a.width)])}
    const x0=Math.min(...points.map(p=>p[0])),y0=Math.min(...points.map(p=>p[1]));
    return {ring,overlap,wrapper,points:points.map(([x,y])=>[x-x0,y-y0])}
  },[a,n,w,h])
}
for(const [width,height,scale,compact] of [[568,118,3,true],[320,180,3,true],[390,240,2,true],[768,240,3,true],[320,180,1,false],[568,118,1,false]])for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test("Compact static menu focus ink "+[width,height,scale,compact,dir,forcedColors].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",forcedColors,colorScheme:"dark",reducedMotion:"reduce"});t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await render(p,old,scale,dir,compact);const before=await reach(p),oldInk=[];for(const edge of ["start","end"])oldInk.push(await ink(p,edge));
  await render(p,css,scale,dir,compact);const after=await reach(p),newInk=[];for(const edge of ["start","end"])newInk.push(await ink(p,edge));
  assert.deepEqual(after,before);assert.equal(after.length,4);assert.ok(after.every(x=>x.hits===x.total&&x.focus&&x.center&&x.overflow<=1),JSON.stringify(after));
  for(let i=0;i<2;i++){const a=oldInk[i],b=newInk[i];assert.ok(a.wrapper<=2&&b.wrapper<=2&&a.ring>0&&b.ring>0&&b.points.length>0);assert.equal(b.overlap,0);assert.deepEqual(b.points,a.points);
    if(!W&&compact&&scale===3&&dir==="ltr")assert.ok(a.overlap>0,"native Chromium label/outline collision must reproduce");
    if(!compact){assert.equal(a.overlap,b.overlap);assert.equal(a.ring,b.ring)}
  }
  assert.deepEqual(requests,[]);
});
