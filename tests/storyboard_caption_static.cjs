// Inert offline bidi geometry: fictional supplied captions only. No app JS,
// media, language selection, requests, data, or operational code.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});

const samples=[
  {text:"مرحبا!",rtl:true},
  {text:"שלום!",rtl:true},
  {text:"Hello!",rtl:false}
];
for(const width of [320,1180])for(const scale of [1,2])test("Caption reading direction at "+width+"px, "+scale+"× text",async()=>{
  const page=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"});
  const requests=[];
  await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  try{
    await page.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="storyboard"><ol></ol></section><p id="ordinary">Ordinary text!</p>');
    const actual=await page.evaluate(({samples,scale})=>{
      const list=document.querySelector(".storyboard ol");
      const results=[];
      for(const {text,rtl} of samples){
        const li=document.createElement("li"),meta=document.createElement("small"),p=document.createElement("p");
        meta.textContent="Scene: introduction · Source [1]";
        p.textContent=text;
        li.append(meta,p);list.append(li);
        if(scale!==1)p.style.fontSize=(parseFloat(getComputedStyle(p).fontSize)*scale)+"px";
        // Independent explicit direction control, with no candidate bidi rule.
        const control=p.cloneNode(true);
        control.dir=rtl?"rtl":"ltr";
        control.style.unicodeBidi="normal";
        li.append(control);
        function measure(el){
          const first=new Range(),last=new Range(),n=el.firstChild;
          first.setStart(n,0);first.setEnd(n,1);
          last.setStart(n,n.length-1);last.setEnd(n,n.length);
          const a=first.getBoundingClientRect(),b=last.getBoundingClientRect();
          return {order:Math.sign((b.left+b.right)-(a.left+a.right)),sameLine:Math.abs(a.top-b.top)<0.5,
            text:el.textContent};
        }
        results.push({caption:measure(p),control:measure(control),expected:rtl?-1:1,
          meta:meta.textContent,metaDirection:getComputedStyle(meta).direction});
      }
      return {results,ordinary:document.querySelector("#ordinary").textContent,
        ordinaryBidi:getComputedStyle(document.querySelector("#ordinary")).unicodeBidi,
        listDirection:getComputedStyle(list).direction};
    },{samples,scale});
    assert.equal(actual.ordinary,"Ordinary text!");
    assert.notEqual(actual.ordinaryBidi,"plaintext","caption rule does not spill into ordinary text");
    assert.equal(actual.listDirection,"ltr");
    for(const [i,result] of actual.results.entries()){
      assert.equal(result.caption.text,samples[i].text);
      assert.equal(result.meta,"Scene: introduction · Source [1]");
      assert.equal(result.metaDirection,"ltr");
      assert.ok(result.control.sameLine && result.caption.sameLine,"single-line witness");
      assert.equal(result.control.order,result.expected,"explicit direction reference");
      assert.equal(result.caption.order,result.control.order,"terminal punctuation matches native paragraph direction");
    }
    // Directional Range geometry alone can pass with invisible text. Compare
    // each candidate caption with the same box after suppressing only its text fill.
    // Keep the background painted: a background alone cannot prove glyph visibility.
    const captions=page.locator(".storyboard li > p:first-of-type");
    assert.equal(await captions.count(),samples.length);
    for(const caption of await captions.all()){
      const clip=await caption.evaluate(e=>{
        const r=e.getBoundingClientRect();return {x:Math.floor(r.x),y:Math.floor(r.y),
          width:Math.ceil(r.right)-Math.floor(r.x),height:Math.ceil(r.bottom)-Math.floor(r.y)};
      });
      const painted=await page.screenshot({clip,scale:"css",animations:"disabled"});
      await caption.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));
      const hidden=await page.screenshot({clip,scale:"css",animations:"disabled"});
      await caption.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"));
      const ink=await rasterChange(page,hidden,painted);
      assert.ok(ink.sameSize&&ink.changed>3&&ink.maxRGB>=64,"Visible caption paint: "+JSON.stringify(ink));
    }
    assert.deepEqual(requests,[]);
  }finally{await page.close();}
});
