// Static fictional prose only: no actual messages, people, links or app
// initialization; exercise pure text presentation and native bidi order.
const {before,after,test}=require("node:test"),fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),read=f=>fs.readFileSync(path.join(root,f),"utf8"),css=read("style.css"),ui=read("ui.js");
function extract(src,name){const a=src.indexOf("export function "+name+"("),b=src.indexOf("\n}",a);assert.ok(a>=0&&b>a);return src.slice(a,b+2).replace("export function","function");}
const presentation=extract(ui,"node")+"\nconst citation=()=>{throw Error('No link');},linkEnd=()=>{throw Error('No link');};"+extract(ui,"answerWithSources")+"\nreturn {node,answerWithSources};";
const lines=[{text:"Hello 42!",rtl:false},{text:"مرحبا 42!",rtl:true},{text:"שלום 42!",rtl:true},{text:"Again 42!",rtl:false},{text:"```js",rtl:false},{text:"x=\"ع!\"",rtl:false},{text:"```",rtl:false},{text:"> Quoted!",rtl:false},{text:"> שלום!",rtl:true}];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const variant of ["plain","excerpt"])test("Fictional conversation paragraph "+width+" "+scale+" "+variant,async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><section id="detail"><div id="messages" role="log"><article class="message-post"><div class="message-head"><strong>Fictional label</strong></div><div class="bubble"><span class="quote" id="quoted-label">Fictional quote</span></div></article></div></section><div class="trace"><p class="answer" id="trace-text">Fictional trace.</p></div><pre id="code">x=42;</pre></html>');
 // The unrelated code block must keep the browser's native bidi mode.
 const codeBidi=await p.locator("#code").evaluate(el=>getComputedStyle(el).unicodeBidi);
 await p.addStyleTag({content:css});
 const result=await p.evaluate(({presentation,lines,scale,variant})=>{
   const {node,answerWithSources}=new Function(presentation)(),text=lines.map(l=>l.text).join("\n");
   const article=document.querySelector("article"),bubble=article.querySelector(".bubble");
   const el=variant==="plain"?answerWithSources(text):node("p","thread-excerpt",text);
   if(variant==="plain")bubble.append(el);else{bubble.remove();article.className="thread-origin";article.append(el);}
   if(scale===2)el.style.fontSize=parseFloat(getComputedStyle(el).fontSize)*2+"px";
   // A range at a paragraph boundary can include the previous line's
   // zero-width caret. Compare only the boxes occupied by the glyphs.
   function glyph(text,offset){
     const range=new Range();
     range.setStart(text,offset);
     range.setEnd(text,offset+1);
     const boxes=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
     if(boxes.length!==1)throw Error("Expected one visible character at offset "+offset);
     return boxes[0];
   }
   function measure(e,start,end){
     const first=glyph(e.firstChild,start),last=glyph(e.firstChild,end-1),box=e.getBoundingClientRect();
     return {order:Math.sign(last.left+last.right-first.left-first.right),top:first.top,
       sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,
       contained:[first,last].every(x=>x.left>=box.left-.5&&x.right<=box.right+.5)};
   }
   let offset=0;const results=[];
   for(const {text,rtl} of lines){const actual=measure(el,offset,offset+text.length),control=el.cloneNode(false);control.dir=rtl?"rtl":"ltr";control.style.unicodeBidi="normal";control.textContent=text;el.after(control);const expected=measure(control,0,text.length);control.remove();results.push({actual,expected});offset+=text.length+1;}
   const selection=new Range();selection.selectNodeContents(el);getSelection().removeAllRanges();getSelection().addRange(selection);const copied=getSelection().toString();getSelection().removeAllRanges();
   const untouched=["trace-text","code"].map(id=>{const e=document.getElementById(id);return {text:e.textContent,bidi:getComputedStyle(e).unicodeBidi};});
   const header=article.querySelector(".message-head strong"),quote=article.querySelector("#quoted-label");
   return {text:el.textContent,copied,untouched,whiteSpace:getComputedStyle(el).whiteSpace,results,header:{text:header.textContent,bidi:getComputedStyle(header).unicodeBidi,dir:getComputedStyle(header).direction},quote:quote&&{text:quote.textContent,bidi:getComputedStyle(quote).unicodeBidi}};
 },{presentation,lines,scale,variant});
 console.log("PLAIN",JSON.stringify({width,scale,variant,result}));
 assert.equal(result.text,lines.map(l=>l.text).join("\n"));assert.equal(result.copied,result.text);assert.deepEqual(result.untouched,[{text:"Fictional trace.",bidi:"plaintext"},{text:"x=42;",bidi:codeBidi}]);assert.equal(result.whiteSpace,"pre-wrap");assert.deepEqual(result.header.text,"Fictional label");assert.ok(result.header.bidi!=="plaintext"&&result.header.dir==="ltr");if(variant==="plain")assert.deepEqual(result.quote,{text:"Fictional quote",bidi:"normal"});
 for(const [i,{actual,expected}] of result.results.entries()){assert.ok(actual.sameLine&&expected.sameLine&&actual.contained&&expected.contained);if(i)assert.ok(actual.top>result.results[i-1].actual.top);assert.equal(expected.order,lines[i].rtl?-1:1);assert.equal(actual.order,expected.order,"terminal punctuation follows each authored paragraph");}
 assert.deepEqual(requests,[]);
});
