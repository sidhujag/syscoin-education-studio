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

const peerSource=fs.readFileSync(path.resolve(__dirname,"../portal/peers.js"),"utf8");
const peerFacts=[["Publication","Fictional reference available"],["Other operator groups","2 checked · 1 used"],["Assessment","Observable comparison evidence from a fictional exercise"]];
for(const [label] of peerFacts)assert.ok(peerSource.includes('fact("'+label+'",'));
for(const [width,scale] of [[320,3],[568,1],[568,2],[768,3],[1180,1],[1180,3]])for(const direction of ["ltr","rtl"])
test("Peer report fact word wrapping "+[width,scale,direction].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="activity"><section id="work-tools" class="panel"><details id="peers" class="learn-item" open><summary>Peer work &amp; receipts</summary><div id="peer-records"><details class="learn-item" open><summary><strong>Fictional reading record</strong></summary><dl class="learn-facts"></dl></details></div></details></section></section></main></html>');
 const result=await p.evaluate(({peerFacts,scale})=>{
  const dl=document.querySelector(".learn-facts");
  for(const pair of peerFacts)pair.forEach((text,i)=>{const e=document.createElement(i?"dd":"dt");e.textContent=text;dl.append(e);});
  const es=[...document.querySelectorAll("main,main *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  const layout=()=>{const r=dl.getBoundingClientRect();return [...dl.children].map(e=>{const b=e.getBoundingClientRect();return [b.x-r.x,b.y-r.y,b.width,b.height];});};
  const positions=layout(),display=getComputedStyle(dl).display,w=dl.clientWidth;let reference;
  if(scale===1){dl.style.display="grid";dl.style.gridTemplateColumns="minmax(7rem,20%) minmax(0,1fr)";reference=layout();dl.style.removeProperty("display");dl.style.removeProperty("grid-template-columns");}
  const readings=[];
  for(const e of dl.children){
   const n=e.firstChild,st=getComputedStyle(e),measure=document.createElement("span");
   Object.assign(measure.style,{position:"fixed",visibility:"hidden",display:"inline-block",whiteSpace:"nowrap",fontFamily:st.fontFamily,fontSize:st.fontSize,fontWeight:st.fontWeight,letterSpacing:st.letterSpacing,wordSpacing:st.wordSpacing});
   document.body.append(measure);const words=[];
   try{for(const m of n.data.matchAll(/\S+/gu)){measure.textContent=m[0];const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);words.push({word:m[0],natural:measure.getBoundingClientRect().width,lines:new Set(rs.map(r=>Math.round(r.top*4)/4)).size});}}finally{measure.remove();}
   let chars=0,full=0,hit=0;
   for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);let g=q.getBoundingClientRect();scrollBy({top:g.top+g.height/2-innerHeight/2,behavior:"instant"});g=q.getBoundingClientRect();const b=e.getBoundingClientRect();chars++;
    full+=Number(g.width>0&&g.height>0&&g.left>=b.left-.6&&g.right<=b.right+.6&&g.top>=-.6&&g.bottom<=innerHeight+.6);
    hit+=Number(e.contains(document.elementFromPoint(g.left+g.width/2,g.top+g.height/2)));
   }
   readings.push({text:n.data,tag:e.tagName,width:e.clientWidth,chars,full,hit,words});
  }
  return {w,display,positions,reference,readings,doc:document.documentElement.scrollWidth};
 },{peerFacts,scale});
 console.log("PEER_FACT_WORDS",JSON.stringify({width,scale,direction,result}));
 assert.deepEqual(result.readings.map(r=>r.text),peerFacts.flat());
 assert.ok(result.doc<=width&&result.readings.every(r=>r.chars>0&&r.chars===r.full&&r.chars===r.hit),JSON.stringify(result));
 for(const r of result.readings){assert.ok(r.words.every(w=>w.lines>=1&&w.natural>0));assert.deepEqual(r.words.filter(w=>w.natural<=result.w+.5&&w.lines!==1),[],JSON.stringify({width,scale,direction,w:result.w,r}));}
 if(scale===1)assert.deepEqual(result.positions,result.reference);
 assert.deepEqual(requests,[]);
});
