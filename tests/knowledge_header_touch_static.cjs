// Literal Knowledge header and fictional static readers. No app,
// data, refresh, navigation or other action is executed.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
const header=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<div class="kb-top">[\s\S]*?<\/div>/)[0];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height] of [[280,240],[320,240],[375,340],[390,760],[568,300],[1180,760]])
for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const selected of [false,true])for(const hasTouch of [false,true])
test("Knowledge header · "+width+"x"+height+" text="+scale+" "+dir+" "+(selected?"reader":"browse")+" "+(hasTouch?"coarse":"fine"),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  const chrome=selected?header.replace('id="knowledge-back" hidden','id="knowledge-back"'):header;
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="knowledge"'+(selected?' class="kb-selected"':'')+' aria-labelledby="knowledge-title">'+chrome+'<div class="kb-body"><div class="kb-browser"><div id="knowledge-results"><p>Fictional overview.</p></div></div><section id="knowledge-detail" tabindex="-1"><h3>Reference</h3><p class="kb-text">Fictional reading.</p></section></div></dialog></html>');
  await p.evaluate(scale=>{
    const d=document.querySelector("dialog");d.showModal();document.activeElement?.blur();
    const es=[...d.querySelectorAll(".kb-top,.kb-top *,#knowledge-detail,#knowledge-detail *,#knowledge-results,#knowledge-results *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  assert.equal(await p.getByRole("button",{name:"Close knowledge",exact:true}).count(),1);
  assert.equal(await p.getByRole("button",{name:"Refresh",exact:true}).count(),1);
  const result=await p.evaluate(()=>{
    const d=document.querySelector("#knowledge"),top=d.querySelector(".kb-top"),title=d.querySelector("#knowledge-title");
    const box=e=>e.getBoundingClientRect(),tr=box(top),dr=box(d),st=getComputedStyle(title),vp={left:0,right:innerWidth,top:0,bottom:innerHeight};
    const titleHidden=st.position==="absolute"&&st.clipPath!=="none"&&title.clientWidth<=1;
    const inside=(a,b)=>a.left>=b.left-.6&&a.right<=b.right+.6&&a.top>=b.top-.6&&a.bottom<=b.bottom+.6;
    const intersects=(a,b)=>Math.min(a.right,b.right)>Math.max(a.left,b.left)+.6&&Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+.6;
    const glyphs=e=>{
      const gs=[];for(const n of e.childNodes)if(n.nodeType===3&&n.data.trim())for(let i=0;i<n.length;i++){
        if(/\s/.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);gs.push(q.getBoundingClientRect());
      }
      const svg=e.querySelector("svg");if(svg)gs.push(box(svg));return gs;
    };
    const cs=[...top.querySelectorAll("button")].filter(e=>!e.hidden).map(e=>{
      const b=box(e),x=b.x+b.width/2,y=b.y+b.height/2,gs=glyphs(e);
      const hits=[[0,0],[-1,0],[1,0],[0,-1],[0,1]].every(([dx,dy])=>e.contains(document.elementFromPoint(x+dx*(b.width/2-1),y+dy*(b.height/2-1))));
      return {id:e.id,b:b.toJSON(),hits,inside:inside(b,tr)&&inside(b,dr)&&inside(b,vp),
        positiveGlyphs:gs.length>0&&gs.every(g=>g.width>0&&g.height>0),
        glyphsInHeader:gs.every(g=>g.left>=b.left-.6&&g.right<=b.right+.6&&inside(g,tr)&&inside(g,dr)&&inside(g,vp))};
    });
    const tg=titleHidden?[]:glyphs(title),titleOk=titleHidden||tg.length>0&&tg.every(g=>g.width>0&&g.height>0&&inside(g,tr)&&inside(g,vp)&&cs.every(c=>!intersects(g,c.b)));
    const detail=d.querySelector("#knowledge-detail"),results=d.querySelector("#knowledge-results");
    const reader=getComputedStyle(detail).display==="none"?results:detail,rs=getComputedStyle(reader);
    return {cs,titleOk,overlap:cs.some((c,i)=>cs.slice(i+1).some(v=>intersects(c.b,v.b))),coarse:matchMedia("(any-pointer:coarse)").matches,
      reader:reader.clientHeight-parseFloat(rs.paddingTop)-parseFloat(rs.paddingBottom),overflow:top.scrollWidth-top.clientWidth,doc:document.documentElement.scrollWidth};
  });
  assert.equal(result.coarse,hasTouch);
  assert.equal(result.cs.length,selected?3:2);
  assert.ok(result.titleOk&&!result.overlap&&result.overflow<=1&&result.doc<=width&&result.reader>0,JSON.stringify(result));
  for(const c of result.cs){
    assert.ok(c.hits&&c.inside&&c.positiveGlyphs&&c.glyphsInHeader,JSON.stringify(result));
    if(hasTouch)assert.ok(c.b.width>=44&&c.b.height>=44,JSON.stringify(result));
    else if(c.id==="knowledge-refresh")assert.equal(c.b.width,38);
    if(c.id==="knowledge-close"&&scale===2)assert.ok(c.b.height>=55,JSON.stringify(result));
  }
  assert.deepEqual(requests,[]);
});
