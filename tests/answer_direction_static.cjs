// Literal inert answer block: no portal scripts, request data, form or action.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";
let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());

for(const [width,height,scale] of [[320,640,1],[320,180,2],[568,180,2.5],[1180,640,1]])
for(const dir of ["ltr","rtl"])test("Answer reading indent "+width+"x"+height+" "+scale+"x "+dir,async t=>{
  const page=await browser.newPage({viewport:{width,height},deviceScaleFactor:1,offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:true});
  t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const text=dir==="rtl"?"مثال عادي لنص توضيحي قصير.":"Ordinary fictional answer for an example.";
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog class="site-request" open><div class="decision-body"><p>Fictional question</p><p class="answer">'+text+'</p></div><div class="buttons"><button type="button">Details</button></div></dialog></html>');
  const layout=await page.evaluate(scale=>{
    const dialog=document.querySelector("dialog"),answer=dialog.querySelector(".answer"),button=dialog.querySelector("button");
    const nodes=[dialog,...dialog.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    const t=answer.firstChild,r=new Range(),style=getComputedStyle(answer),lines=new Map();
    let total=0,reachable=0;
    for(const word of t.data.matchAll(/\S+/gu))for(let i=word.index;i<word.index+word[0].length;i++){
      r.setStart(t,i);r.setEnd(t,i+1);
      const part=()=>[...r.getClientRects()].find(q=>q.width>.01&&q.height>.01);
      let q=part();total++;if(!q)continue;
      const a=answer.getBoundingClientRect(),v=dialog.getBoundingClientRect();
      const key=Math.round(q.y-a.y),line=lines.get(key)||[Infinity,-Infinity];
      line[0]=Math.min(line[0],q.left-a.left);line[1]=Math.max(line[1],q.right-a.left);lines.set(key,line);
      if(q.left<a.left-.75||q.right>a.right+.75)continue;
      if(q.top<v.top||q.bottom>v.bottom){dialog.scrollTop+=q.y+q.height/2-(v.top+v.bottom)/2;q=part();}
      if(q&&q.top>=Math.max(0,v.top)-.5&&q.bottom<=Math.min(innerHeight,v.bottom)+.5&&answer.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)))reachable++;
    }
    button.focus();button.scrollIntoView({block:"center"});
    const b=button.getBoundingClientRect(),v=dialog.getBoundingClientRect();
    const y=(Math.max(0,v.top,b.top)+Math.min(innerHeight,v.bottom,b.bottom))/2;
    const hit=button.contains(document.elementFromPoint(b.x+b.width/2,y)),focus=document.activeElement===button;
    answer.scrollIntoView({block:"start"});
    const a=answer.getBoundingClientRect(),d=dialog.getBoundingClientRect();
    const top=Math.max(0,a.top,d.top),bottom=Math.min(innerHeight,a.bottom,d.bottom);
    return {total,reachable,lineGaps:[...lines.values()].map(q=>[q[0],a.width-q[1]]),border:[style.borderLeftWidth,style.borderRightWidth],padding:[style.paddingLeft,style.paddingRight],
      answer:a.toJSON(),top,bottom,hit,focus,spill:dialog.scrollWidth-dialog.clientWidth,root:document.documentElement.scrollWidth};
  },scale);
  const pixels=await page.evaluate(async({bytes,layout})=>{
    const im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await im.decode();
    const canvas=document.createElement("canvas");canvas.width=im.naturalWidth;canvas.height=im.naturalHeight;
    const ctx=canvas.getContext("2d");ctx.drawImage(im,0,0);
    const y=Math.ceil(layout.top)+2,h=Math.min(10,Math.floor(layout.bottom)-y-1);
    const x1=Math.floor(layout.answer.left)+1,x2=Math.ceil(layout.answer.right)-2;
    const count=x=>{let n=0,rgba=ctx.getImageData(x,y,1,h).data;for(let i=0;i<rgba.length;i+=4)if(rgba[i]===44&&rgba[i+1]===68&&rgba[i+2]===60)n++;return n};
    return {left:count(x1),right:count(x2),h};
  },{bytes:[...await page.screenshot({animations:"disabled",scale:"css"})],layout});
  const expected=dir==="rtl"?1:0,other=1-expected;
  assert.ok(layout.total>0&&layout.reachable===layout.total&&layout.hit&&layout.focus&&layout.spill<=1&&layout.root<=width,JSON.stringify(layout));
  assert.ok(layout.lineGaps.length>0&&layout.lineGaps.every(g=>Math.abs(g[expected]-14)<1),JSON.stringify({layout,pixels}));
  assert.equal(layout.border[expected],"2px");assert.equal(layout.border[other],"0px");
  assert.equal(layout.padding[expected],"12px");assert.equal(layout.padding[other],"0px");
  assert.ok(pixels.h>=8&&pixels[dir==="rtl"?"right":"left"]===pixels.h&&pixels[dir==="rtl"?"left":"right"]===0,JSON.stringify({layout,pixels}));
  assert.deepEqual(requests,[]);
});
