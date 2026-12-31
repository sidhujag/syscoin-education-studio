// Detached thread excerpt typography: literal fictional text, no app, data,
// conversation access, requests or control activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height,scale] of [[320,640,1],[320,180,2],[568,180,2.5],[1180,640,1]])
for(const dir of ["ltr","rtl"])test("Thread excerpt reading stripe "+width+"x"+height+" "+scale+"x "+dir,async t=>{
  const page=await browser.newPage({viewport:{width,height},deviceScaleFactor:1,offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:true});
  t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const text=dir==="rtl"?"مثال عادي لنص توضيحي قصير.":"Ordinary fictional excerpt for example.";
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><article class="thread-origin"><p class="thread-excerpt" dir="auto">'+text+'</p></article><button type="button">Details</button></main></html>');
  const layout=await page.evaluate(scale=>{
    const root=document.querySelector("main"),article=root.querySelector(".thread-origin"),excerpt=article.querySelector(".thread-excerpt"),button=root.querySelector("button");
    const nodes=[root,...root.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    const t=excerpt.firstChild,r=new Range(),lines=new Map(),style=getComputedStyle(article);
    let total=0,reachable=0;
    for(const word of t.data.matchAll(/\S+/gu))for(let i=word.index;i<word.index+word[0].length;i++){
      r.setStart(t,i);r.setEnd(t,i+1);
      const part=()=>[...r.getClientRects()].find(q=>q.width>.01&&q.height>.01);
      let q=part();total++;if(!q)continue;
      const a=article.getBoundingClientRect(),key=Math.round(q.y-a.y),line=lines.get(key)||[Infinity,-Infinity];
      line[0]=Math.min(line[0],q.left-a.left);line[1]=Math.max(line[1],q.right-a.left);lines.set(key,line);
      if(q.left<a.left-.75||q.right>a.right+.75||q.left<-.75||q.right>innerWidth+.75)continue;
      if(q.top<0||q.bottom>innerHeight){scrollBy(0,q.y+q.height/2-innerHeight/2);q=part();}
      if(q&&q.top>=-.5&&q.bottom<=innerHeight+.5&&excerpt.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)))reachable++;
    }
    button.focus();button.scrollIntoView({block:"center"});
    const b=button.getBoundingClientRect(),hit=button.contains(document.elementFromPoint(b.x+b.width/2,(Math.max(0,b.top)+Math.min(innerHeight,b.bottom))/2)),focus=document.activeElement===button;
    article.scrollIntoView({block:"start"});const a=article.getBoundingClientRect();
    return {total,reachable,gaps:[...lines.values()].map(q=>[q[0],a.width-q[1]]),border:[style.borderLeftWidth,style.borderRightWidth],padding:[style.paddingLeft,style.paddingRight],article:a.toJSON(),
      top:Math.max(0,a.top),bottom:Math.min(innerHeight,a.bottom),hit,focus,root:document.documentElement.scrollWidth};
  },scale);
  const pixels=await page.evaluate(async({bytes,layout})=>{
    const im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await im.decode();
    const canvas=document.createElement("canvas");canvas.width=im.naturalWidth;canvas.height=im.naturalHeight;
    const ctx=canvas.getContext("2d");ctx.drawImage(im,0,0);
    const y=Math.ceil(layout.top)+2,h=Math.min(10,Math.floor(layout.bottom)-y-1);
    const x1=Math.floor(layout.article.left)+1,x2=Math.ceil(layout.article.right)-2;
    const count=x=>{let n=0,rgba=ctx.getImageData(x,y,1,h).data;for(let i=0;i<rgba.length;i+=4)if(rgba[i]===84&&rgba[i+1]===121&&rgba[i+2]===106)n++;return n};
    return {left:count(x1),right:count(x2),h};
  },{bytes:[...await page.screenshot({animations:"disabled",scale:"css"})],layout});
  const expected=dir==="rtl"?1:0,other=1-expected;
  assert.ok(layout.total>0&&layout.reachable===layout.total&&layout.hit&&layout.focus&&layout.root<=width,JSON.stringify(layout));
  assert.ok(layout.gaps.length>0&&layout.gaps.every(g=>Math.abs(g[expected]-14)<1),JSON.stringify({layout,pixels}));
  assert.equal(layout.border[expected],"2px");assert.equal(layout.border[other],"0px");
  assert.deepEqual(layout.padding,["12px","12px"]);
  assert.ok(pixels.h>=8&&pixels[dir==="rtl"?"right":"left"]===pixels.h&&pixels[dir==="rtl"?"left":"right"]===0,JSON.stringify({layout,pixels}));
  assert.deepEqual(requests,[]);
});
