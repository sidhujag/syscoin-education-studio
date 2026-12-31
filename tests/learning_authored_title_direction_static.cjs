// Exact Learning Study/Outcome title call sites in a detached fictional reader.
// No study operations, actual records, or application requests.
const {test,before,after}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core"),portal=path.join(__dirname,"../portal");
const {rasterChange}=require("./support/static_raster.cjs");
const read=name=>fs.readFileSync(path.join(portal,name),"utf8"),source=process.env.STUDIO_LEARNING_PARENT?fs.readFileSync(process.env.STUDIO_LEARNING_PARENT,"utf8"):read("learning.js"),css=read("style.css"),ui=read("ui.js");
const extract=(s,a,b,optional=false)=>{const start=s.indexOf(a),end=s.indexOf(b,start);if(optional&&start<0)return "";assert.ok(start>=0&&end>start);return s.slice(start,end);};
const constructors=extract(source,"function detail(title,subtitle)","function quantityFormatter(");
const study=extract(extract(source,"function study(item,","function progressProjection("),"  const box=","  if(item.simulated)");
const outcome=extract(extract(source,"    for(const outcome of data.outcomes)","  if(history.length)"),"        row=","        if(outcome.detail)");
const node=extract(ui,"export function node(tag, cls, value)","\n}",false).replace("export ","")+"\n}";
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
const sameLine=(a,b)=>Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top);
const close=(a,b)=>Math.abs(a-b)<=.5;
for(const [width,height,scale] of [[568,180,1],[568,180,3],[320,180,2],[1180,640,1]])for(const dir of ["ltr","rtl"])
test(`Learning authored disclosure title direction · ${width}×${height} ${scale}× ${dir}`,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block"});t.after(()=>p.close());let attempted=0;
  await p.route("**/*",r=>{attempted++;return r.abort();});
  await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><main class="shell"><section class="panel" id="work-tools"><details class="learn learn-item" id="experiments" data-work-tool open><summary>Experiments &amp; results</summary></details></section></main>`);
  await p.evaluate(({constructors,study,outcome,node,scale})=>{
    const build=new Function("kind","title",`
      ${node}\nconst note=value=>node("small","",value),label=value=>String(value||"").replaceAll("_"," ");
      ${constructors}
      if(kind==="study"){
        const item={id:17,title,subject:"Fictional cohort"},state="review",needsCost=false,active=false,includes=[];
        ${study}\nreturn box;
      }
      if(kind==="outcome"){const outcome={title,status:"kept",source:"owner"},rowHolder={};let row;
        ${outcome}\nreturn row;
      }
      return detail(kind==="study-reference"?"#17 · "+title:title,kind==="study-reference"?"review · Fictional cohort":"kept · owner");
    `);
    const root=document.querySelector("#experiments");
    for(const [i,title] of ["Example!","اختبار!"].entries())for(const kind of ["study","outcome"]){
      const row=build(kind,title),reference=build(kind+"-reference",title);
      row.dataset.testKey=kind+i;reference.dataset.referenceKey=kind+i;
      root.append(row,reference);
    }
    const els=[root,...root.querySelectorAll("*")].filter(el=>el instanceof HTMLElement),sizes=els.map(el=>parseFloat(getComputedStyle(el).fontSize));
    els.forEach((el,i)=>el.style.fontSize=sizes[i]*scale+"px");
  },{constructors,study,outcome,node,scale});
  const measure=(locator,title,prefix)=>locator.evaluate((summary,{title,prefix})=>{
    const strong=summary.querySelector("strong"),bdi=strong.querySelector("bdi"),text=bdi?bdi.firstChild:strong.firstChild;
    const titleStart=bdi?0:prefix.length,range=new Range(),bounds=summary.getBoundingClientRect();
    const rect=(node,start)=>{range.setStart(node,start);range.setEnd(node,start+1);const r=range.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
    const chars=Array.from({length:title.length},(_,i)=>rect(text,titleStart+i));
    const marker=prefix?[0,1,2,4].map(i=>rect(strong.firstChild,i)):[];
    const r=chars.at(-1),last=chars.at(-2),hit=summary.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    return {title:strong.textContent,subtitle:summary.querySelector("small").textContent,study:summary.parentElement.dataset.studyId||null,
      focused:document.activeElement===summary,keyboard:summary.matches(":focus-visible"),hit,chars,marker,last,punct:r,
      relative:chars.map(q=>[q.x-bounds.x,q.y-bounds.y,q.width,q.height]),bounds:bounds.toJSON()};
  },{title,prefix});
  for(const [i,title] of ["Example!","اختبار!"].entries())for(const kind of ["study","outcome"]){
    const key=kind+i,prefix=kind==="study"?"#17 · ":"",actual=p.locator(`[data-test-key="${key}"] > summary`),ref=p.locator(`[data-reference-key="${key}"] > summary`);
    // Enter the exact disclosure in the real keyboard sequence; do not
    // activate or open a study. Center the measured title for paint/hit only.
    await actual.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
    await actual.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
    const a=await measure(actual,title,prefix),b=await measure(ref,title,prefix);
    assert.equal(a.title,prefix+title);assert.equal(a.subtitle,b.subtitle);assert.equal(a.study,kind==="study"?"17":null);
    assert.ok(a.focused&&a.keyboard&&a.hit&&a.punct.width>0&&a.punct.height>0,JSON.stringify(a));
    const rtl=i===1;
    assert.ok(sameLine(a.last,a.punct)&&(rtl?a.punct.x<a.last.x:a.punct.x>a.last.x),JSON.stringify({key,dir,a,b}));
    if(prefix){
      const [hash,one,seven,dot]=a.marker;
      assert.ok(sameLine(hash,one)&&sameLine(one,seven)&&hash.x<one.x&&one.x<seven.x,JSON.stringify({key,dir,marker:a.marker}));
      if(sameLine(dot,a.chars[0]))assert.ok(dir==="rtl"?dot.x>=Math.max(...a.chars.map(r=>r.right))-.5:dot.right<=Math.min(...a.chars.map(r=>r.left))+.5,JSON.stringify({key,dir,marker:a.marker,chars:a.chars}));
    }
    if((rtl?"rtl":"ltr")===dir){
      assert.equal(a.relative.length,b.relative.length);
      // Keep origins and line heights strict. WebKit may report a different
      // Range width at an isolated run edge even when every painted pixel
      // is identical. In that case compare actual same-position native ink,
      // not a relaxed width tolerance.
      assert.ok(a.relative.every((q,i)=>[0,1,3].every(j=>close(q[j],b.relative[i][j]))),JSON.stringify({key,dir,actual:a.relative,reference:b.relative}));
      if(a.relative.some((q,i)=>!close(q[2],b.relative[i][2]))){
        const paint=await p.screenshot({animations:"disabled",caret:"hide"});
        await actual.evaluate(el=>{const strong=el.querySelector("strong");window.savedTitle=[...strong.childNodes];strong.textContent=strong.textContent;});
        const plain=await p.screenshot({animations:"disabled",caret:"hide"});
        await actual.evaluate(el=>el.querySelector("strong").replaceChildren(...window.savedTitle));
        const diff=await rasterChange(p,paint,plain);
        assert.ok(diff.sameSize&&diff.changed===0&&diff.maxRGB===0&&diff.alphaChanged===0,JSON.stringify({key,dir,diff}));
        const restored=await measure(actual,title,prefix);assert.equal(restored.title,a.title);assert.ok(restored.focused&&restored.hit);
      }
    }
  }
  assert.equal(attempted,0);
});
