// Exact neutral participant plain-prose constructor and native bidi layout.
// Detached fictional strings only: no Studio session, navigation or requests.
const {test,before,after}=require("node:test"),assert=require("node:assert/strict"),
  fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),read=f=>fs.readFileSync(path.join(root,f),"utf8"),source=read("participants.js");
const copy=source.match(/const copy=node\("p","ph-body"[^\n]+\n\s*copy.dir="auto";text.append\(copy\);/)?.[0];
assert.ok(copy,"Exact plain post presentation");
const css=read("style.css")+"\n"+(process.env.STUDIO_PARTICIPANT_PROSE_PARENT?fs.readFileSync(process.env.STUDIO_PARTICIPANT_PROSE_PARENT,"utf8"):read("participants.css"));
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const english={text:"Hello 42!",rtl:false},arabic={text:"مرحبا 42!",rtl:true},hebrew={text:"שלום 42!",rtl:true};
for(const [width,height,scale] of [[320,180,1],[568,118,2],[320,180,2]])for(const dir of ["ltr","rtl"])
test("Participant prose paragraph direction "+[width,height,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block"});let requests=0;
 t.after(()=>p.close());await p.route("**/*",r=>{requests++;return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main id="participant-home"><div class="ph-space"><div class="ph-main"><div class="ph-panel"><div class="ph-feed"><article class="ph-post"><span class="ph-face">R</span><div class="ph-message"><div class="ph-meta"><strong class="ph-author">Reader</strong></div></div></article></div></div></div></div></main>');
 const cases=await p.evaluate(({copy,english,arabic,hebrew,scale})=>{
   const container=document.querySelector(".ph-message"),meta=container.firstElementChild,results=[];
   const measure=(el,start,end)=>{
     const n=el.firstChild,a=new Range(),b=new Range();a.setStart(n,start);a.setEnd(n,start+1);b.setStart(n,end-1);b.setEnd(n,end);
     const glyph=range=>[...range.getClientRects()].find(r=>r.width>0&&r.height>0);
     const first=glyph(a),last=glyph(b),box=el.getBoundingClientRect();
     return {order:Math.sign(last.left+last.right-first.left-first.right),top:first.top, sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,
       contained:[first,last].every(r=>r.left>=box.left-.5&&r.right<=box.right+.5)};
   };
   for(const lines of [[english,arabic,hebrew,english],[arabic,english,hebrew,arabic],[hebrew,english,arabic],[english],[arabic],[hebrew]]){
     const body=lines.map(x=>x.text).join("\n");
     // Same presentation expression as actual participant row, with inert
     // node construction and only the fictional plain body (no app card).
     new Function("node","item","text",copy)((tag,cls,content)=>{const e=document.createElement(tag);e.className=cls;e.textContent=content;return e;},{body},container);
     const el=container.lastElementChild;el.style.fontSize=parseFloat(getComputedStyle(el).fontSize)*scale+"px";
     let offset=0;const order=[];
     for(const line of lines){
       const actual=measure(el,offset,offset+line.text.length);
       const ref=el.cloneNode(false);ref.dir=line.rtl?"rtl":"ltr";ref.style.unicodeBidi="normal";ref.textContent=line.text;el.after(ref);
       const expected=measure(ref,0,line.text.length);ref.remove();order.push({actual,expected,rtl:line.rtl});offset+=line.text.length+1;
     }
     const selection=new Range();selection.selectNodeContents(el);getSelection().removeAllRanges();getSelection().addRange(selection);
     const copied=getSelection().toString();getSelection().removeAllRanges();
     results.push({body,text:el.textContent,copied,order,style:getComputedStyle(el).whiteSpace,dir:el.dir,meta:meta.textContent});el.remove();
   }
   return results;
 },{copy,english,arabic,hebrew,scale});
 console.log("PARTICIPANT_PROSE",JSON.stringify({width,height,scale,dir,cases}));
 assert.equal(requests,0);
 for(const result of cases){
   assert.equal(result.text,result.body);assert.equal(result.copied,result.body);assert.equal(result.style,"pre-wrap");assert.equal(result.dir,"auto");assert.equal(result.meta,"Reader");
   for(const [i,{actual,expected,rtl}] of result.order.entries()){
     assert.ok(actual.sameLine&&expected.sameLine&&actual.contained&&expected.contained,JSON.stringify(result));
     if(i)assert.ok(actual.top>result.order[i-1].actual.top,JSON.stringify(result));
     assert.equal(expected.order,rtl?-1:1);
     assert.equal(actual.order,expected.order,"terminal punctuation must follow each authored paragraph");
   }
 }
});
