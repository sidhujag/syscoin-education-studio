// Passive Goals and reflections separator, using fictional reading markup only.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const css=["style","participants","knowledge","portraits","call-media","stage"].map(name=>
  fs.readFileSync(path.join(__dirname,"../portal",name+".css"),"utf8")).join("\n");
const titles=["Fictional first note","Fictional second note"];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,860])for(const scale of [1,2])for(const forcedColors of ["none","active"])
  test(`Learning note divider at ${width}px ${scale}x ${forcedColors}`,async t=>{
    const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",forcedColors});
    t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
    await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section class="panel" id="recent"><details class="learning" open><summary>Goals and reflections</summary>'+titles.map(title=>'<article class="viewpoint"><strong>'+title+'</strong><p>Fictional reading paragraph.</p><small>Fictional source</small></article>').join("")+'</details></section></main>');
    await p.evaluate(scale=>{const nodes=[...document.querySelectorAll(".learning summary,.viewpoint *")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");},scale);
    const rows=await p.locator(".viewpoint").evaluateAll(nodes=>nodes.map(n=>{const s=getComputedStyle(n),ref=document.createElement("div");ref.style.borderBottom="1px solid var(--hair)";n.append(ref);const color=getComputedStyle(ref).borderBottomColor;ref.remove();return {title:n.querySelector("strong").textContent,width:s.borderBottomWidth,style:s.borderBottomStyle,color:s.borderBottomColor,reference:color,fit:n.scrollWidth<=n.clientWidth+1};}));
    assert.deepEqual(rows.map(r=>r.title),titles);
    for(const row of rows){assert.equal(row.width,"1px");assert.equal(row.style,"solid");assert.equal(row.color,row.reference);assert.ok(row.fit);}
    // Computed equality to the inherited token alone can accept an invisible
    // divider. Sample the actual border band without changing layout.
    for(const article of await p.locator(".viewpoint").all()){
      await article.evaluate(e=>e.scrollIntoView({block:"end",behavior:"instant"}));
      const rect=await article.boundingBox();
      assert.ok(rect&&rect.y+rect.height<=480+.5&&rect.y+rect.height>=1,"divider lies inside viewport");
      const before=await p.screenshot({animations:"disabled",caret:"hide",scale:"css"});
      const previousStyle=await article.evaluate(e=>{
        const previous=e.getAttribute("style"),s=getComputedStyle(e);
        // Remove only the stroke; preserve its space and the forced palette.
        e.style.paddingBottom=(parseFloat(s.paddingBottom)+parseFloat(s.borderBottomWidth))+"px";
        e.style.borderBottomStyle="none";
        return previous;
      });
      assert.deepEqual(await article.boundingBox(),rect,"stroke-free witness preserves divider geometry");
      const after=await p.screenshot({animations:"disabled",caret:"hide",scale:"css"});
      await article.evaluate((e,previous)=>{if(previous===null)e.removeAttribute("style");else e.setAttribute("style",previous);},previousStyle);
      const paint=await p.evaluate(async({before,after,rect})=>{
        const decode=async bytes=>{const b=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"})),c=new OffscreenCanvas(b.width,b.height),x=c.getContext("2d");x.drawImage(b,0,0);return {w:b.width,h:b.height,data:x.getImageData(0,0,b.width,b.height).data};};
        const a=await decode(before),b=await decode(after),bottom=rect.y+rect.height,l=Math.max(0,Math.ceil(rect.x)),r=Math.min(a.w,Math.floor(rect.x+rect.width)),columns=new Set();
        for(let y=Math.max(0,Math.floor(bottom-2));y<Math.min(a.h,Math.ceil(bottom+1));y++)for(let x=l;x<r;x++){
          const i=(y*a.w+x)*4;if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])))>2)columns.add(x);
        }
        return {painted:columns.size,width:r-l};
      },{before:[...before],after:[...after],rect});
      assert.ok(paint.width>0&&paint.painted>=paint.width*.9,JSON.stringify({divider:"visible stroke",...paint}));
    }
    assert.deepEqual(requests,[]);
  });
