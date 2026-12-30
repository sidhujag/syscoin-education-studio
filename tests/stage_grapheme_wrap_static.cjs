// Detached fictional Canvas text fitting only; no app, media, or device use.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium}=require("playwright-core");
const stage=fs.readFileSync(path.join(__dirname,"../portal/stage.js"),"utf8");
const helper=stage.slice(stage.indexOf("const sans="),stage.indexOf("function paragraph("));
const cases=[["क्‍ष",9,6],["नमस्ते",9,4],["िक",9,9],["👨‍👩‍👧‍👦",9,6],["श्रे",11,9],["ඥා",9,6]]
  .map(([atom,n,k])=>"m".repeat(k)+atom.repeat(n));
const ordinary=["Read the examples","A".repeat(64),"testing ".repeat(20).trim(),"漢字".repeat(100),"unspaced".repeat(20),"  a \t b\n c ","🙂".repeat(80),"é".repeat(42)];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
test("Stage wraps unspaced Unicode at actual grapheme boundaries",async t=>{
  const p=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent("<!doctype html><canvas></canvas>");
  const result=await p.evaluate(({helper,cases,ordinary})=>{
    const ctx=document.querySelector("canvas").getContext("2d");
    const native=Function("Intl",helper+"\nreturn measureParagraph")(Intl),fallback=Function("Intl",helper+"\nreturn measureParagraph")({});
    const segmenter=new Intl.Segmenter(undefined,{granularity:"grapheme"});
    const affected=cases.map(text=>{
      const fit=native(ctx,text,550,341.04,34,400);
      const boundaries=new Set([0,text.length,...[...segmenter.segment(text)].map(s=>s.index)]);
      let offset=0;const split=fit.lines.filter(line=>{offset+=line.length;return !boundaries.has(offset);});
      return {text:fit.lines.join(""),split,lines:fit.lines.length,fit:fit.lines.length*fit.spacing<=341.04};
    });
    const parity=[];
    for(const text of ordinary)for(const width of [400,550,1100])for(const start of [34,54]){
      parity.push({native:native(ctx,text,width,341.04,start,400),fallback:fallback(ctx,text,width,341.04,start,400)});
    }
    const oversized=[];
    for(const glyph of ["👩","🧑","🐱","😀","🦄","🦖","🏰"])for(const [n,start,height,weight] of [[32,54,165,650],[120,34,341.04,400]]){
      const text=Array(n).fill(glyph).join("\u200d"),width=550;
      const actualFit=native(ctx,text,width,height,start,weight);
      let expectedSize=12;
      for(let size=start;size>=12;size-=2){
        ctx.font=weight+" "+size+"px "+'"Helvetica Neue", system-ui, sans-serif';
        if(ctx.measureText(text).width<=width){expectedSize=size;break;}
      }
      ctx.font=actualFit.font;
      oversized.push({text,lines:actualFit.lines,spacing:actualFit.spacing,size:parseFloat(actualFit.font.match(/([\d.]+)px/)[1]),expectedSize});
    }
    return {affected,parity,oversized};
  },{helper,cases,ordinary});
  assert.ok(result.affected.some(row=>row.lines>1),"At least one long token must exercise emergency wrapping");
  for(const [i,row] of result.affected.entries()){
    assert.equal(row.text,cases[i]);assert.ok(row.lines>0&&row.fit,JSON.stringify(row));assert.deepEqual(row.split,[],cases[i]);
  }
  for(const sample of result.parity)assert.deepEqual(sample.native,sample.fallback);
  for(const control of result.oversized){
    assert.deepEqual(control.lines,[control.text]);
    assert.equal(control.size,control.expectedSize);
    assert.equal(control.spacing,control.size*1.24);
  }
  assert.deepEqual(requests,[]);
});
