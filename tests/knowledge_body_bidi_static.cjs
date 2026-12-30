// Offline native text geometry only, with fictional paragraphs supplied inline.
// No application, sources, requests, or operational code.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const css=["style","knowledge"].map(name=>fs.readFileSync(path.resolve(__dirname,"../portal/"+name+".css"),"utf8")).join("\n");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});
const lines=[{text:"Hello!",rtl:false},{text:"مرحبا!",rtl:true},{text:"שלום!",rtl:true},{text:"Again!",rtl:false}];
for(const width of [320,1180])for(const scale of [1,2])test("Knowledge mixed paragraphs "+width+"px, "+scale+"× text",async()=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  try{
    await page.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><div id="knowledge" class="kb-selected" style="position:static;display:block;width:100%;height:auto;max-height:none;overflow:visible"><section id="knowledge-detail"><h3>Reference</h3><p class="kb-text" id="body"></p><pre class="kb-example">Example!</pre><div class="kb-report"><p class="kb-text" id="report"></p><p class="kb-reason">Report context</p></div></section></div>');
    const result=await page.evaluate(({lines,scale})=>{
      const records=[];
      for(const id of ["body","report"]){
        const p=document.getElementById(id);
        p.textContent=lines.map(x=>x.text).join("\n");
        if(scale!==1)p.style.fontSize=(parseFloat(getComputedStyle(p).fontSize)*scale)+"px";
        const n=p.firstChild;
        function order(node,start,end){
          const a=new Range(),b=new Range();
          a.setStart(node,start);a.setEnd(node,start+1);b.setStart(node,end-1);b.setEnd(node,end);
          const l=a.getBoundingClientRect(),r=b.getBoundingClientRect();
          return {order:Math.sign((r.left+r.right)-(l.left+l.right)),sameLine:Math.min(l.bottom,r.bottom)>Math.max(l.top,r.top)+0.5,top:l.top};
        }
        let offset=0;const samples=[];
        for(const line of lines){
          const actual=order(n,offset,offset+line.text.length);
          const control=p.cloneNode(false);control.removeAttribute("id");control.dir=line.rtl?"rtl":"ltr";
          control.style.unicodeBidi="normal";control.textContent=line.text;p.after(control);
          samples.push({actual,control:order(control.firstChild,0,line.text.length)});
          control.remove();offset+=line.text.length+1;
        }
        records.push({text:p.textContent,whiteSpace:getComputedStyle(p).whiteSpace,samples});
      }
      const [heading,example]=["h3",".kb-example"].map(sel=>{
        const e=document.querySelector(sel);return {text:e.textContent,direction:getComputedStyle(e).direction,bidi:getComputedStyle(e).unicodeBidi};
      });
      return {records,heading,example};
    },{lines,scale});
    for(const record of result.records){
      assert.equal(record.text,lines.map(x=>x.text).join("\n"));
      assert.equal(record.whiteSpace,"pre-wrap");
      for(const [i,sample] of record.samples.entries()){
        assert.ok(sample.actual.sameLine&&sample.control.sameLine);
        if(i>0)assert.ok(sample.actual.top>record.samples[i-1].actual.top,"authored newline retained");
        assert.equal(sample.control.order,lines[i].rtl?-1:1,"independent explicit direction");
        assert.equal(sample.actual.order,sample.control.order,"each paragraph follows its own base direction");
      }
    }
    assert.deepEqual(result.heading,{text:"Reference",direction:"ltr",bidi:"plaintext"});
    assert.equal(result.example.text,"Example!");
    assert.equal(result.example.direction,"ltr");
    assert.notEqual(result.example.bidi,"plaintext");
    assert.deepEqual(requests,[]);
  }finally{await page.close();}
});

// Report titles are separate authored text, including when a report is shown inline.
for(const width of [280,320])for(const scale of [1,2])for(const inline of [false,true])
for(const sample of [{text:"Hello!",rtl:false},{text:"مرحبا!",rtl:true},{text:"שלום!",rtl:true}])
test(`Knowledge report title ${width}px ${scale}x ${inline?"inline":"detail"} ${sample.text}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><div id="knowledge" class="kb-selected" style="position:static;display:block;width:100%;height:auto;max-height:none;overflow:visible"><section id="knowledge-detail"><div id="fixture"><div class="kb-report"><p class="kb-reason" id="title"></p><p class="kb-text">Fictional report text.</p></div></div></section></div>');
  const r=await page.evaluate(({sample,scale,inline})=>{
    if(inline)document.getElementById("fixture").classList.add("kb-inline");
    const p=document.getElementById("title");p.textContent=sample.text;
    if(scale===2)p.style.fontSize=parseFloat(getComputedStyle(p).fontSize)*2+"px";
    function measure(e){const n=e.firstChild,a=new Range(),b=new Range();a.setStart(n,0);a.setEnd(n,1);b.setStart(n,n.length-1);b.setEnd(n,n.length);const first=a.getBoundingClientRect(),last=b.getBoundingClientRect(),box=e.getBoundingClientRect();return {order:Math.sign(last.left+last.right-first.left-first.right),sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,contained:[first,last].every(x=>x.left>=box.left-.5&&x.right<=box.right+.5),text:e.textContent};}
    const actual=measure(p),control=p.cloneNode(true);control.removeAttribute("id");control.dir=sample.rtl?"rtl":"ltr";control.style.unicodeBidi="normal";p.after(control);const expected=measure(control);control.remove();return {actual,expected};
  },{sample,scale,inline});
  assert.equal(r.actual.text,sample.text);assert.equal(r.expected.text,sample.text);
  assert.ok(r.actual.sameLine&&r.expected.sameLine&&r.actual.contained&&r.expected.contained);
  assert.equal(r.expected.order,sample.rtl?-1:1,"explicit native direction control");
  assert.equal(r.actual.order,r.expected.order,"non-mirrored terminal punctuation follows the authored title direction");
  assert.deepEqual(requests,[]);
});
