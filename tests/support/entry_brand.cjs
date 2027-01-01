// Detached authored entry-page reading text; no sign-in controls, scripts,
// logo source, network requests, or account/session information.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./static_raster.cjs');
const portal=path.resolve(__dirname,'../../portal'),css=fs.readFileSync(path.join(portal,'style.css'),'utf8');
const source=fs.readFileSync(path.join(portal,'signin.html'),'utf8');
const brand=source.match(/<div class="brand">[\s\S]*?<\/div>/)?.[0]?.replace(/\ssrc="[^"]*"/,'');
const heading=source.match(/<h1 id="welcome"[^>]*>[\s\S]*?<\/h1>/)?.[0];
const help=source.match(/<\/h1>(<p>[\s\S]*?<\/p>)/)?.[1];
assert.ok(brand&&heading&&help,'literal authored passive entry copy must exist');
module.exports=(cases,paint)=>{
  let browser;
  before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
  for(const {width,height,scale,forcedColors,font,dir} of cases)
  test('Entry brand whole words '+width+'×'+height+' '+scale+'× '+forcedColors+' '+font+(dir?' '+dir:''),async t=>{
    const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',forcedColors});
    t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
    await p.setContent('<!doctype html><html lang="en"'+(dir?' dir="'+dir+'"':'')+'><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><body class="login"><main class="gate">'+brand+heading+help+'</main></body></html>');
    const result=await p.evaluate(({scale,font})=>{
      const gate=document.querySelector('.gate'),brand=gate.querySelector('.brand');
      if(font!=='system')brand.style.fontFamily=font;
      const nodes=[...gate.querySelectorAll('*')],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
      const bounds=brand.getBoundingClientRect(),text=[...brand.childNodes].find(n=>n.nodeType===Node.TEXT_NODE&&n.data.trim()),studio=brand.querySelector('b').firstChild;
      const measure=n=>{
        const glyphs=[],bands=new Set(),regions=[];
        for(let i=0;i<n.length;i++)if(!/\s/.test(n.data[i])){
          const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);const g=r.getBoundingClientRect();
          glyphs.push(g.width>0&&g.height>0&&g.left>=bounds.left-.6&&g.right<=bounds.right+.6);
          bands.add(Math.round(g.top*4)/4);
          regions.push(g);
        }
        return {text:n.data.trim(),count:glyphs.length,contained:glyphs.every(Boolean),lines:bands.size,
          region:{left:Math.ceil(Math.min(...regions.map(g=>g.left))+scrollX),right:Math.floor(Math.max(...regions.map(g=>g.right))+scrollX),
            top:Math.ceil(Math.min(...regions.map(g=>g.top))+scrollY),bottom:Math.floor(Math.max(...regions.map(g=>g.bottom))+scrollY)}};
      };
      const h=gate.querySelector('h1').getBoundingClientRect(),info=gate.querySelector('p').getBoundingClientRect(),logo=brand.querySelector('img').getBoundingClientRect();
      return {words:[measure(text),measure(studio)],logo:[logo.width,logo.height],separate:bounds.bottom<=h.top+.6&&h.bottom<=info.top+.6,doc:document.documentElement.scrollWidth,viewport:innerWidth};
    },{scale,font});
    assert.deepEqual(result.words.map(w=>w.text),['Syscoin','Studio']);
    for(const word of result.words)assert.ok(word.count===word.text.length&&word.contained&&word.lines===1,JSON.stringify({word,result}));
    assert.deepEqual(result.logo,[34,34]);assert.ok(result.separate&&result.doc<=result.viewport+1,JSON.stringify(result));
    if(paint({width,height,scale,forcedColors,font,dir})){
      const target=p.locator('.brand'),shot=()=>p.screenshot({fullPage:true,animations:'disabled',scale:'css'}),before=await shot();
      await target.evaluate(e=>e.style.visibility='hidden');
      const hidden=await shot();await target.evaluate(e=>e.style.removeProperty('visibility'));
      const [first,second]=result.words.map(w=>w.region);
      assert.ok(first.right<=second.left||second.right<=first.left||first.bottom<=second.top||second.bottom<=first.top,'Word paint regions must be disjoint');
      for(const word of result.words){
        const delta=await rasterChange(p,before,hidden,word.region);
        assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.insideChanged>30&&delta.insideMaxRGB>32,JSON.stringify({word,delta}));
      }
      restoredRaster(await rasterChange(p,before,await shot()));
    }
    assert.deepEqual(requests,[]);
  });
};
