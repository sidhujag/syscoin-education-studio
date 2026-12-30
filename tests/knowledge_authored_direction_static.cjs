// Detached authored prose in Knowledge's actual card, detail and report CSS.
// Fictional text only, no application scripts, records, actions or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=["style","knowledge"].map(n=>fs.readFileSync(path.resolve(__dirname,"../portal/"+n+".css"),"utf8")).join("\n");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});
const ar="نص تعليمي قصير",en="Short sample text";
const card=(text)=>'<article class="kb-entry"><button class="kb-card"><span class="kb-tags"><span class="kb-status">Reference</span><span class="kb-kind">Guide</span></span><strong>'+text+'</strong><span class="kb-summary">'+text+'</span><span class="kb-meta">Metadata</span></button><div class="kb-row"><button>Details</button></div></article>';
for(const width of [320,980])for(const scale of [1,2])for(const dir of ["ltr","rtl"])
test(`authored Knowledge prose follows paragraph start ${width}px ${scale}× ${dir}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="knowledge"><div class="kb-top"><h2 id="knowledge-title">Knowledge</h2><button id="knowledge-refresh">Refresh</button><button id="knowledge-close">×</button></div><div class="kb-body"><div class="kb-browser"><div id="knowledge-results"><div id="knowledge-list">'+card(ar)+card(en)+'</div></div></div><section id="knowledge-detail"><div class="kb-intro"><h3>'+ar+'</h3><h3>'+en+'</h3></div><p class="kb-text">'+ar+'\n'+en+'</p><pre class="kb-example">Example code</pre><section class="kb-evidence"><article class="kb-report"><p class="kb-reason">'+ar+'</p><p class="kb-text">'+en+'</p></article></section></section></div></dialog>');
  await page.evaluate(scale=>{
    const box=document.querySelector("#knowledge");box.showModal();
    // Measure all authored styles even before selecting a detail: show it
    // just for font sampling, then restore the results-only layout.
    box.classList.add("kb-selected");const all=[...box.querySelectorAll("*")],sizes=all.map(n=>parseFloat(getComputedStyle(n).fontSize));
    box.classList.remove("kb-selected");
    if(scale!==1)all.forEach((n,i)=>n.style.fontSize=sizes[i]*scale+"px");
  },scale);
  async function measure(selector){
    return page.locator(selector).evaluateAll(els=>els.flatMap(el=>{
      const text=el.firstChild,box=el.getBoundingClientRect(),style=getComputedStyle(el);
      let offset=0;return text.data.split("\n").map(part=>{
        const rg=new Range();rg.setStart(text,offset);rg.setEnd(text,offset+part.length);offset+=part.length+1;
        const lines=[];for(const r of rg.getClientRects()){
          if(!r.width||!r.height)continue;
          const line=lines.find(x=>Math.abs(x.top-r.top)<1);
          if(line){line.left=Math.min(line.left,r.left);line.right=Math.max(line.right,r.right);}
          else lines.push({top:r.top,left:r.left,right:r.right,bottom:r.bottom});
        }
        const bounds=lines.map(l=>({left:l.left-box.left,right:box.right-l.right,width:l.right-l.left,
          inside:l.left>=box.left-.5&&l.right<=box.right+.5&&l.top>=box.top-.5&&l.bottom<=box.bottom+.5}));
        return {part,bounds,display:style.display,visibility:style.visibility,opacity:style.opacity};
      });
    }));
  }
  function anchored(results){
    for(const r of results){
      assert.ok(r.display!=="none"&&r.visibility==="visible"&&r.opacity==="1"&&r.bounds.length>0,JSON.stringify(r));
      const rtl=/\p{Script=Arabic}/u.test(r.part);
      assert.ok(r.bounds.every(l=>l.inside&&l.width>0&&Math.abs(rtl?l.right:l.left)<=1),JSON.stringify(r));
    }
  }
  const cards=await measure(".kb-card strong,.kb-summary");
  assert.deepEqual(cards.map(r=>r.part),[ar,ar,en,en]);anchored(cards);
  // Generic chrome/metadata retain their original fixed alignment.
  assert.deepEqual(await page.locator(".kb-card,.kb-meta").evaluateAll(els=>els.map(e=>getComputedStyle(e).textAlign)),["left","left","left","left"]);
  await page.locator("#knowledge").evaluate(e=>e.classList.add("kb-selected"));
  const detail=await measure("#knowledge-detail h3,.kb-text,.kb-reason");
  assert.deepEqual(detail.map(r=>r.part),[ar,en,ar,en,ar,en]);anchored(detail);
  assert.equal(await page.locator(".kb-example").evaluate(e=>getComputedStyle(e).textAlign),"left");
  assert.deepEqual(requests,[]);
});
