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
  const measure=()=>step.evaluate(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect(),range=new Range();range.selectNodeContents(e);const glyphs=[...range.getClientRects()].map(x=>x.toJSON());return {rect:r.toJSON(),glyphs,text:e.textContent,background:s.backgroundColor,outline:s.outlineStyle,width:parseFloat(s.outlineWidth),outlineColor:s.outlineColor,ink:s.color,hit:glyphs.some(x=>x.width>0&&x.height>0)&&glyphs.every(x=>x.left>=r.left-.5&&x.right<=r.right+.5&&e.contains(document.elementFromPoint(x.left+x.width/2,x.top+x.height/2)))};});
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
  if(forcedColors==='active'){
    const original=await step.evaluate(e=>{const css=e.style.cssText;e.style.setProperty('outline-style','none','important');return css;});
    let bare;
    try{
      const suppressed=await measure(),withoutMarker=({outline,width,outlineColor,...state})=>state;
      assert.equal(suppressed.outline,'none');
      assert.deepEqual(withoutMarker(suppressed),withoutMarker(current));
      bare=await panel.screenshot({animations:'disabled'});
    }finally{await step.evaluate((e,css)=>e.style.cssText=css,original);}
    const outlinePaint=await rasterChange(page,bare,markedPixels);
    assert.ok(outlinePaint.sameSize&&!outlinePaint.alphaChanged&&outlinePaint.changed>3&&outlinePaint.maxRGB>2,'Visible forced-color step outline: '+JSON.stringify(outlinePaint));
    assert.deepEqual(await measure(),current);
    restoredRaster(await rasterChange(page,markedPixels,await panel.screenshot({animations:'disabled'})));
  }
  await step.evaluate(e=>e.classList.remove('current'));
  assert.deepEqual(await measure(),baseline,'marker style and geometry clear when the current class is removed');
  restoredRaster(await rasterChange(page,oldPixels,await panel.screenshot({animations:'disabled'})));
  if(width===320&&scale===1&&variant==='flow'&&forcedColors==='none'){
    await step.evaluate(e=>{const hidden=document.createElement('span');hidden.style.display='none';hidden.textContent=e.textContent;e.replaceChildren(hidden);});
    const hidden=await measure();
    assert.equal(hidden.text,baseline.text,'negative control preserves authored text');
    assert.equal(hidden.glyphs.length,0,'hidden text has no glyph geometry');
    assert.equal(hidden.hit,false,'missing glyph geometry must fail reachability');
  }
  assert.deepEqual(requests,[]);
});

// The expanded picture is larger than its scrolling viewport. A focus
// outline on the picture alone can be entirely outside the visible region.
for(const width of [320,500,800])for(const dir of ['ltr','rtl'])
for(const forcedColors of ['none','active'])for(const expanded of [false,true])
test(`Stage picture focus remains painted ${width} ${dir} ${forcedColors} expanded=${expanded}`,async t=>{
  const page=await browser.newPage({viewport:{width:width+40,height:700},offline:true,serviceWorkers:'block'});t.after(()=>page.close());
  const requests=[];await page.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  await page.emulateMedia({forcedColors,reducedMotion:'reduce'});
  await page.setContent(`<!doctype html><html dir="${dir}"><style>${css}\nbody{padding:12px}.fixture{width:${width}px}</style><body><div class="fixture"><button type="button" id="prior">Before</button><section class="studio-stage"><div class="stage-viewport"><button id="picture" type="button" aria-label="Picture view" aria-pressed="${expanded}"><img width="1280" height="720" alt="" src="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%221280%22 height=%22720%22%3E%3Crect width=%221280%22 height=%22720%22 fill=%22%2317261f%22/%3E%3C/svg%3E"></button></div></section><button type="button" id="after">After</button></div></body></html>`);
  const viewport=page.locator('.stage-viewport'),picture=page.locator('#picture');
  await page.keyboard.press('Tab');await page.keyboard.press('Tab');
  assert.ok(await picture.evaluate(e=>e===document.activeElement&&e.matches(':focus-visible')));
  if(expanded)await viewport.evaluate((e,dir)=>e.scrollTo(dir==='rtl'?-320:320,180),dir);
  const measure=()=>viewport.evaluate(e=>{
    const r=e.getBoundingClientRect(),b=e.firstElementChild.getBoundingClientRect();
    return {scroll:[e.scrollLeft,e.scrollTop],viewport:[r.left,r.top,r.width,r.height],picture:[b.left,b.top,b.width,b.height],focused:e.firstElementChild===document.activeElement,hit:e.firstElementChild.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))};
  });
  const focused=await measure();
  assert.ok(focused.focused&&focused.hit);
  if(expanded)assert.ok(Math.abs(focused.scroll[0])>5&&focused.scroll[1]>5);
  const ring=await viewport.screenshot({animations:'disabled'});
  // Suppress just the outlines, not the focus or scroll position.
  await viewport.evaluate(e=>[e,e.firstElementChild].forEach(x=>x.style.setProperty('outline-style','none','important')));
  const noRing=await viewport.screenshot({animations:'disabled'});
  assert.deepEqual(await measure(),focused);
  const paint=await rasterChange(page,noRing,ring);
  assert.ok(paint.sameSize&&paint.changed>3&&paint.maxRGB>2,'Visible picture focus ring: '+JSON.stringify(paint));
  await viewport.evaluate(e=>[e,e.firstElementChild].forEach(x=>x.style.removeProperty('outline-style')));
  await page.keyboard.press('Tab');
  assert.ok(await page.locator('#after').evaluate(e=>e===document.activeElement));
  assert.deepEqual(requests,[]);
});
