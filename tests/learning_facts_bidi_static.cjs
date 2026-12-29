// Inert offline fictional fact and callout text. No app, data, media, or requests.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const samples=[["مرحبا 42!","rtl"],["שלום 42!","rtl"],["Example 42!","ltr"]];
for(const width of [320,640,1180])for(const scale of [1,2,3])
for(const direction of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test(`Fictional fact and callout bidi ${width} ${scale}x ${direction} ${forcedColors}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:720},offline:true,serviceWorkers:"block",forcedColors});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html lang="en" dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><article class="learn-item"><dl class="learn-facts"></dl><section id="callouts"></section></article></html>');
  const result=await p.evaluate(({samples,scale})=>{
    const facts=document.querySelector(".learn-facts"),notes=document.querySelector("#callouts");
    const outcomes=[];
    const shape=e=>{
      const node=e.firstChild,parts=[];
      for(let i=0;i<node.length;i++){
        if(/\s/.test(node.data[i]))continue;
        const r=new Range();r.setStart(node,i);r.setEnd(node,i+1);
        const boxes=[...r.getClientRects()].filter(b=>b.width>0&&b.height>0);
        if(!boxes.length){parts.push(null);continue;}
        parts.push((boxes[0].left+boxes[0].right)/2);
      }
      const n=parts.length-1,r=e.getBoundingClientRect();
      return {text:e.textContent,box:[r.width,r.height],order:Math.sign(parts[n]-parts[0]),
        present:parts.every(x=>x!==null),within:parts.every(x=>x!==null&&x>=r.left-.5&&x<=r.right+.5)};
    };
    for(const [text,dir] of samples)for(const tag of ["dd","p"]){
      const parent=tag==="dd"?facts:notes;
      if(tag==="dd"){const label=document.createElement("dt");label.textContent="Fact";parent.append(label);}
      const e=document.createElement(tag);if(tag==="p")e.className="learn-message";
      e.textContent=text;parent.append(e);
      e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px";
      const actual=shape(e),bidi=getComputedStyle(e).unicodeBidi;
      // Native explicit paragraph direction is the independent punctuation reference.
      e.dir=dir;e.style.unicodeBidi="normal";
      const reference=shape(e);
      outcomes.push({actual,reference,bidi,expected:dir==="rtl"?-1:1});
      e.removeAttribute("dir");e.style.removeProperty("unicode-bidi");
    }
    return {outcomes,pageSpill:document.documentElement.scrollWidth>innerWidth+1};
  },{samples,scale});
  assert.equal(result.pageSpill,false);
  for(const {actual,reference,bidi,expected} of result.outcomes){
    assert.equal(actual.text,reference.text);
    assert.ok(actual.present&&actual.within&&reference.present&&reference.within,JSON.stringify({actual,reference}));
    assert.equal(reference.order,expected);
    assert.equal(actual.order,reference.order,JSON.stringify({actual,reference}));
    assert.equal(bidi,"plaintext");
  }
  assert.deepEqual(requests,[]);
});
