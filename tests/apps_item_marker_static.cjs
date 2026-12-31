// Detached native list marker paint with fictional labels only.
// No application, result retrieval, real records, actions or requests.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core');
const css=['style','apps'].map(n=>fs.readFileSync(path.resolve(__dirname,'../portal/'+n+'.css'),'utf8')).join('\n');
const useW=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function geometry(page){return page.evaluate(()=>{
  const panel=document.querySelector('.ap-panel').getBoundingClientRect(),list=document.querySelector('.ap-items');
  const box=r=>[r.x-panel.x,r.y-panel.y,r.width,r.height];
  const boxes=[list,...list.children].map(e=>box(e.getBoundingClientRect())),glyphs=[];
  for(const item of list.children){const n=(item.querySelector(':scope > .ap-item-text')||item).firstChild,b=item.getBoundingClientRect(),q=new Range();
    for(let i=0;i<n.length;i++)if(!/\s/.test(n.data[i])){q.setStart(n,i);q.setEnd(n,i+1);const g=q.getBoundingClientRect();glyphs.push({box:box(g),contained:g.width>0&&g.height>0&&g.left>=b.left-.6&&g.right<=b.right+.6&&g.left>=0&&g.right<=innerWidth});}
  }
  return {boxes,glyphs,documentWidth:document.documentElement.scrollWidth,viewport:innerWidth};
});}
async function mask(page){
  const list=page.locator('.ap-items'),style=await list.getAttribute('style'),before=await geometry(page),shot=()=>page.screenshot({animations:'disabled',scale:'css',caret:'hide'});
  const active=await shot();let blank;
  try{await list.evaluate(e=>e.style.setProperty('list-style-type','none','important'));assert.deepEqual(await geometry(page),before,'Marker removal must not move the item glyphs');blank=await shot();}
  finally{await list.evaluate((e,s)=>s===null?e.removeAttribute('style'):e.setAttribute('style',s),style);}
  assert.deepEqual(await geometry(page),before,'Marker style restored');
  return page.evaluate(async([A,B])=>{
    const decode=async bytes=>{let i;try{i=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:'image/png'}));}catch{i=new Image();i.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await i.decode();}
      const c=document.createElement('canvas');c.width=i.width;c.height=i.height;const x=c.getContext('2d');x.drawImage(i,0,0);i.close?.();return {w:c.width,h:c.height,d:x.getImageData(0,0,c.width,c.height).data};};
    const [a,b]=await Promise.all([A,B].map(decode));if(a.w!==b.w||a.h!==b.h||!a.w||!a.h)throw Error('Raster viewport changed');
    const pixels=[];for(let i=0;i<a.d.length;i+=4){if(Math.max(...[0,1,2].map(k=>Math.abs(a.d[i+k]-b.d[i+k])))>16)pixels.push([i/4%a.w,Math.floor(i/4/a.w)]);}
    return pixels;
  },[[...active],[...blank]]);
}
for(const width of [240,320,480,1180])for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])
test('Visible native item markers '+width+'px '+scale+'× '+dir,async t=>{
  const page=await browser.newPage({viewport:{width,height:420},offline:true,serviceWorkers:'block'});
  const requests=[];await page.route('**/*',r=>{requests.push(r.request().url());return r.abort();});t.after(()=>page.close());
  for(const tag of ['ul','ol']){
    await page.setViewportSize({width,height:420});
    await page.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="ap-panel" style="position:absolute;left:0;top:0;width:'+width+'px"><div class="ap-result"><'+tag+' class="ap-items"><li>'+ (tag==='ul'?'<span class="ap-item-text">Example item</span>':'Example item') +'</li><li>'+ (tag==='ul'?'<span class="ap-item-text">Another item</span>':'Another item') +'</li></'+tag+'></div></section>');
    await page.locator('.ap-items').evaluate((e,s)=>e.style.fontSize=14*s+'px',scale);
    const initial=await geometry(page),actual=await mask(page);
    assert.ok(initial.glyphs.length>0&&initial.glyphs.every(g=>g.contained)&&initial.documentWidth<=width+1,'All item text remains contained');
    // Same physical panel width, displaced by an integer 40px into a larger
    // viewport: exposes markers beyond either viewport edge without changing
    // a single list or item rectangle (verified below).
    await page.setViewportSize({width:width+80,height:420});
    await page.locator('.ap-panel').evaluate(e=>e.style.left='40px');
    const referenceGeometry=await geometry(page),reference=await mask(page);
    assert.deepEqual(referenceGeometry.boxes,initial.boxes,'Reference must preserve exact panel-local list geometry');
    assert.deepEqual(referenceGeometry.glyphs,initial.glyphs,'Reference must preserve exact panel-local text geometry');
    assert.ok(reference.length>0,'Reference marker must have visible ink');
    assert.equal(actual.length,reference.length,tag+' missing marker pixels: '+(reference.length-actual.length));
    assert.deepEqual(actual,reference.map(([x,y])=>[x-40,y]),'Every painted marker pixel is in the same physical location');
  }
  assert.deepEqual(requests,[]);
});
