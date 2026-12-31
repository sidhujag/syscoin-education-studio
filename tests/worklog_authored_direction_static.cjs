// Detached Worklog title layout only: fictional strings, native reading direction.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const source=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=source("style.css"),js=source("worklog.js");
assert.match(js,/item\.append\(title\(card,timestamp,!!page\.search\),node\("strong","",visibleTaskTitle\(card\)\)\)/);
assert.match(js,/node\(team\?"h2":"h4","task-title",visibleTaskTitle\(card\)\)/);
assert.match(js,/function visibleTaskTitle\(card\)\{\s*const key=\/\^\(project\|case\):\(\[1-9\]\\d\*\)\$\/\.exec\(card\.key\);\s*return key\?authoredDisplayName\(card\.title\)\|\|\(key\[1\]==="project"\?"Project":"Case"\)\+" #"\+key\[2\]:card\.title;\s*\}/);
const pairs={
  short:["نص تعليمي قصير","Short sample text"],
  long:["نص تعليمي قصير مع أمثلة أخرى للتوضيح. ".repeat(3)+"النهاية","Short sample text with fictional examples and neutral notes. ".repeat(3)+"End"]
};
let browser;const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";
before(async()=>browser=await (useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,768])for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const length of ["short","long"])
test("Worklog authored title reading start "+[width,scale,dir,length].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const pair=pairs[length];
  const cards=pair.map(text=>'<button type="button" class="task-card"><div class="task-byline"><span>Example</span></div><strong>'+text+'</strong><div class="task-byline"><span>Fictional metadata</span></div></button>').join("");
  const headings=pair.map(text=>'<h4 class="task-title" tabindex="-1">'+text+'</h4>').join("");
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell task-page"><div class="task-cards">'+cards+'</div>'+headings+'</main></html>');
  await p.evaluate(scale=>{const es=[...document.querySelectorAll("main,main *")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px")},scale);
  const titles=p.locator(".task-card>strong,.task-title");
  const measure=()=>titles.evaluateAll(es=>es.map(e=>{
    const b=e.getBoundingClientRect(),r=new Range(),s=getComputedStyle(e),lines=[];r.selectNodeContents(e);
    for(const f of r.getClientRects()){
      if(!f.width||!f.height)continue;
      const old=lines.find(l=>Math.abs(l.top-f.top)<1);
      if(old){old.left=Math.min(old.left,f.left);old.right=Math.max(old.right,f.right);old.bottom=Math.max(old.bottom,f.bottom);}
      else lines.push({left:f.left,right:f.right,top:f.top,bottom:f.bottom});
    }
    return {text:e.textContent,dir:e.getAttribute("dir"),bidi:s.unicodeBidi,visibility:s.visibility,opacity:s.opacity,
      box:[b.x,b.y,b.width,b.height],lines:lines.map(l=>({left:l.left-b.left,right:b.right-l.right,w:l.right-l.left,h:l.bottom-l.top,y:l.top-b.top}))};
  }));
  const actual=await measure();assert.deepEqual(actual.map(x=>x.text),[...pair,...pair]);
  for(const [i,a] of actual.entries()){
    assert.equal(a.dir,null);assert.equal(a.bidi,"plaintext");assert.equal(a.visibility,"visible");assert.equal(a.opacity,"1");
    assert.ok(a.lines.length&&a.lines.every(l=>l.w>0&&l.left>=-.5&&l.right>=-.5&&Math.abs(i%2?l.left:l.right)<=1),JSON.stringify(a));
  }
  // Old physical alignment is a geometry control, not another text representation.
  await titles.evaluateAll(es=>es.forEach(e=>e.style.textAlign=e.matches(".task-card>strong")?"left":e.matches(":dir(rtl)")?"right":"left"));
  const old=await measure();await titles.evaluateAll(es=>es.forEach(e=>e.style.removeProperty("text-align")));
  for(const [i,a] of actual.entries()){
    assert.deepEqual(a.box,old[i].box);
    assert.equal(a.lines.length,old[i].lines.length);
    // WebKit float subtraction can differ by 0.000031 CSS px after mirroring.
    // Keep native line sizes/positions equal at subpixel precision.
    for(const [j,line] of a.lines.entries())for(const key of ["w","h","y"])
      assert.ok(Math.abs(line[key]-old[i].lines[j][key])<.001,JSON.stringify({line,prior:old[i].lines[j],key}));
  }
  assert.deepEqual(await titles.evaluateAll(es=>es.map(e=>getComputedStyle(e).textAlign)),Array(4).fill("start"));
  assert.ok(await p.locator(".task-card,.task-card .task-byline").evaluateAll(es=>es.every(e=>getComputedStyle(e).textAlign==="left")));
  for(let i=0;i<2;i++){
    await p.keyboard.press((process.platform==="darwin"&&useWebKit?"Alt+":"")+"Tab");const card=p.locator(".task-card").nth(i);
    assert.ok(await card.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
    await card.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
    assert.ok(await card.evaluate(e=>{const b=e.getBoundingClientRect();return e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))}));
  }
  // A true ink control on both authored title kinds; Range geometry alone can
  // survive hidden paint. Short strings leave enough room to compare edges.
  if(width===320&&scale===1&&length==="short")for(let i=0;i<4;i++){
    const title=titles.nth(i);await title.scrollIntoViewIfNeeded();const shot=()=>title.screenshot({scale:"css",animations:"disabled"});
    const shown=await shot();await title.evaluate(e=>e.style.color="transparent");let blank;
    try{blank=await shot()}finally{await title.evaluate(e=>e.style.removeProperty("color"))}
    const ink=await p.evaluate(async urls=>{
      const decode=async u=>{const im=new Image();im.src=u;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,p:ctx.getImageData(0,0,c.width,c.height).data}};
      const [a,b]=await Promise.all(urls.map(decode));if(a.w!==b.w||a.h!==b.h)return {count:0};
      let count=0,left=a.w,right=-1;
      for(let k=0;k<a.p.length;k+=4)if(Math.max(...[0,1,2].map(j=>Math.abs(a.p[k+j]-b.p[k+j])))>=32){count++;const x=k/4%a.w;left=Math.min(left,x);right=Math.max(right,x)}
      return {count,left,right:a.w-1-right};
    },[shown,blank].map(b=>"data:image/png;base64,"+b.toString("base64")));
    assert.ok(ink.count>0&&(i%2?ink.left+20<ink.right:ink.right+20<ink.left),JSON.stringify(ink));
  }
  assert.deepEqual(requests,[]);
});
