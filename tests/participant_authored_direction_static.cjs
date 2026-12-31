// Detached participant title layout, fictional strings and native reading
// direction only. No application, requests, task data or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,".."),source=name=>fs.readFileSync(path.join(root,"portal",name),"utf8");
const css=["style.css","participants.css"].map(source).join("\n");
const js=source("participants.js");
assert.match(js,/function taskTitle\(tag,cls,item,mark=taskMarks\.get\(item\.key\)\)\{\s*const label=memberDisplayName\(item\.title\),title=node\(tag,cls,label\);/);
assert.match(js,/taskTitle\("h3","ph-title",item\)/);
assert.match(js,/b\.append\(node\("span","ph-label",row\.state\),taskTitle\("strong","",row,row\.mark\)/);
const pairs={
  short:["نص تعليمي قصير","Short sample text"],
  long:["نص تعليمي قصير مع أمثلة أخرى للتوضيح. ".repeat(3)+"النهاية","Short sample text with fictional examples and neutral notes. ".repeat(3)+"End"]
};
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const markup=([ar,en])=>'<main class="shell"><section id="participant-home"><div class="ph-space"><section class="ph-main"><section class="ph-panel"><div class="ph-content">'+
  [ar,en].map(text=>'<button type="button" class="ph-task"><span class="ph-label">Example</span><strong>'+text+'</strong><small>Fictional label</small></button>').join("")+
  [ar,en].map(text=>'<h3 class="ph-title">'+text+'</h3>').join("")+'</div></section></section></div></section></main>';
for(const width of [320,480,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const length of ["short","long"])
test("Participant authored titles align with their own reading start "+[width,scale,dir,length].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const pair=pairs[length];
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup(pair)+'</html>');
  await p.evaluate(scale=>{const ns=[...document.querySelectorAll("#participant-home,#participant-home *")],sizes=ns.map(n=>parseFloat(getComputedStyle(n).fontSize));ns.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");},scale);
  const actual=await p.locator(".ph-task>strong,.ph-title").evaluateAll(els=>els.map(e=>{
    const box=e.getBoundingClientRect(),style=getComputedStyle(e),range=new Range();range.selectNodeContents(e);const lines=[];
    for(const r of range.getClientRects()){
      if(!r.width||!r.height)continue;
      const line=lines.find(l=>Math.abs(l.top-r.top)<1);
      if(line){line.left=Math.min(line.left,r.left);line.right=Math.max(line.right,r.right);line.bottom=Math.max(line.bottom,r.bottom);}
      else lines.push({top:r.top,bottom:r.bottom,left:r.left,right:r.right});
    }
    return {text:e.textContent,dir:e.getAttribute("dir"),bidi:style.unicodeBidi,opacity:style.opacity,visibility:style.visibility,
      lines:lines.map(l=>({left:l.left-box.left,right:box.right-l.right,width:l.right-l.left,inside:l.left>=box.left-.5&&l.right<=box.right+.5&&l.top>=box.top-.5&&l.bottom<=box.bottom+.5}))};
  }));
  assert.deepEqual(actual.map(x=>x.text),[...pair,...pair]);
  for(const r of actual){
    assert.equal(r.dir,null);assert.equal(r.bidi,"plaintext");assert.equal(r.visibility,"visible");assert.equal(r.opacity,"1");
    const rtl=/\p{Script=Arabic}/u.test(r.text);
    assert.ok(r.lines.length&&r.lines.every(l=>l.width>0&&l.inside&&Math.abs(rtl?l.right:l.left)<=1),JSON.stringify(r));
  }
  // No change to the generic button/metadata alignment or native focus order.
  assert.deepEqual(await p.locator(".ph-task,.ph-task .ph-label,.ph-task small").evaluateAll(es=>es.map(e=>getComputedStyle(e).textAlign)),Array(6).fill("left"));
  for(let i=0;i<2;i++){
    await p.keyboard.press("Tab");const target=p.locator(".ph-task").nth(i);
    assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
    await target.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
    assert.ok(await target.evaluate(e=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
  }
  // Range geometry can survive invisible paint. At a compact short label,
  // independently subtract the same heading with transparent text.
  if(width===320&&scale===1&&length==="short")for(let i=0;i<2;i++){
    const heading=p.locator(".ph-title").nth(i);await heading.scrollIntoViewIfNeeded();
    const shown=(await heading.screenshot({animations:"disabled"})).toString("base64");
    await heading.evaluate(e=>e.style.color="transparent");
    const blank=(await heading.screenshot({animations:"disabled"})).toString("base64");
    await heading.evaluate(e=>e.style.removeProperty("color"));
    const ink=await p.evaluate(async ([shown,blank])=>{
      const decode=async value=>{const image=new Image();image.src="data:image/png;base64,"+value;await image.decode();const c=document.createElement("canvas");c.width=image.width;c.height=image.height;const ctx=c.getContext("2d");ctx.drawImage(image,0,0);return {width:c.width,height:c.height,pixels:ctx.getImageData(0,0,c.width,c.height).data};};
      const [a,b]=await Promise.all([decode(shown),decode(blank)]);let left=a.width,right=-1,count=0;
      if(a.width!==b.width||a.height!==b.height)return {count:0};
      for(let i=0;i<a.pixels.length;i+=4)if(Math.max(...[0,1,2].map(j=>Math.abs(a.pixels[i+j]-b.pixels[i+j])))>=32){
        const x=i/4%a.width;left=Math.min(left,x);right=Math.max(right,x);count++;
      }
      return {count,left,right:a.width-1-right};
    },[shown,blank]);
    // An opposite-direction title must genuinely paint at its own start;
    // the short text leaves enough unused width to distinguish both edges.
    assert.ok(ink.count>0&&(i===0?ink.right+20<ink.left:ink.left+20<ink.right),JSON.stringify(ink));
  }
  assert.deepEqual(requests,[]);
});
