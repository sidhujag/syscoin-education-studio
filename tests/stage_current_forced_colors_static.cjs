// Native offline fictional educational text only. No app or media is mounted.
const {before,after,test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const css=['style','stage'].map(f=>fs.readFileSync(path.resolve(__dirname,'../portal',f+'.css'),'utf8')).join('\n');
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,568])for(const scale of [1,2])for(const variant of ['flow','code'])
for(const [forcedColors,colorScheme] of [['none','dark'],['active','light'],['active','dark']])
test(`Stage current step ${width} ${scale}x ${variant} ${forcedColors} ${colorScheme}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block'});t.after(()=>page.close());
  const requests=[];await page.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await page.emulateMedia({forcedColors,colorScheme,reducedMotion:'reduce'});
  await page.setContent(`<!doctype html><html lang="en"><style>${css}\nbody{margin:8px}.studio-stage{max-width:520px}</style><body><section class="studio-stage"><div class="stage-player"><div class="stage-text"><small>Fictional example</small><strong>Reading sequence</strong><ol class="${variant}"><li id="step">Step: inspect the sample diagram.</li><li>Step: inspect the sample diagram.</li></ol></div></div></section></body></html>`);
  if(scale===2)await page.evaluate(()=>{const nodes=[...document.querySelectorAll('.stage-text,.stage-text *')];const sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*2+'px');});
  const step=page.locator('#step'),panel=page.locator('.stage-text');
  const measure=()=>step.evaluate(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect(),range=new Range();range.selectNodeContents(e);const glyphs=[...range.getClientRects()].map(x=>x.toJSON());return {rect:r.toJSON(),glyphs,text:e.textContent,background:s.backgroundColor,outline:s.outlineStyle,width:parseFloat(s.outlineWidth),outlineColor:s.outlineColor,ink:s.color,hit:glyphs.every(x=>x.left>=r.left-.5&&x.right<=r.right+.5&&e.contains(document.elementFromPoint(x.left+x.width/2,x.top+x.height/2)))};});
  const baseline=await measure(),oldPixels=await panel.screenshot({animations:'disabled'});
  await step.evaluate(e=>e.classList.add('current'));
  const current=await measure(),markedPixels=await panel.screenshot({animations:'disabled'});
  assert.deepEqual(current.rect,baseline.rect);assert.deepEqual(current.glyphs,baseline.glyphs);assert.equal(current.text,baseline.text);
  assert.ok(baseline.hit&&current.hit,'text remains in the row and reachable');
  if(forcedColors==='active'){
    assert.equal(baseline.outline,'none');
    assert.equal(current.outline,'solid','forced-color current step needs a visible non-fill marker');
    assert.ok(current.width>=2);assert.notEqual(current.outlineColor,current.background);
  }else{
    assert.notEqual(current.background,baseline.background);assert.equal(current.outline,baseline.outline);
  }
  const marked=await rasterChange(page,oldPixels,markedPixels);
  assert.ok(marked.sameSize&&marked.changed>3&&marked.maxRGB>2,JSON.stringify(marked));
  await step.evaluate(e=>e.classList.remove('current'));
  assert.deepEqual(await measure(),baseline,'marker style and geometry clear when the current class is removed');
  restoredRaster(await rasterChange(page,oldPixels,await panel.screenshot({animations:'disabled'})));
  assert.deepEqual(requests,[]);
});
