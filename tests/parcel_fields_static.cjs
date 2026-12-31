// Detached ordinary parcel form readability, no app script, I/O or actions.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),{chromium,webkit}=require('playwright-core');
const source=fs.readFileSync(path.join(__dirname,'../ops/apps/parcel-planner/view.html'),'utf8');
const css=source.match(/<style>([\s\S]*?)<\/style>/)[1];
for(const name of ['Length','Width','Height'])assert.ok(source.includes('<label>'+name+'<input'));
assert.ok(source.includes('<h1 tabindex="-1">Measure the box</h1>')&&source.includes('Use the outside dimensions, rounded up to whole centimeters.'));
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height,scale] of [[240,360,1],[320,480,1],[320,480,2],[320,480,3],[240,360,3],[568,320,2],[1180,640,1],[302,480,1.3],[390,540,1.25],[390,540,2]])test('Sample dimension fields readable '+[width,height,scale].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},deviceScaleFactor:1,offline:true,reducedMotion:'reduce',serviceWorkers:'block'});const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 const labels=['Length','Width','Height'].map(x=>'<label>'+x+'<input value="123" inputmode="numeric"><span>cm</span></label>').join('');
 await p.setContent('<!doctype html><html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main><header>Parcel planner <span id="stage"></span></header><div id="entry"><div id="art" aria-hidden="true"><svg viewBox="0 0 270 154"><rect x="10" y="10" width="100" height="60"/></svg></div><fieldset><section><h1>Measure the box</h1><p>Use the outside dimensions, rounded up to whole centimeters.</p><div class="fields">'+labels+'</div><div class="actions"><button type="button" class="primary">Next</button></div></section></fieldset></div></main></html>');
 await p.evaluate(scale=>{for(const [e,s] of [...document.querySelectorAll('main,main *')].map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]))e.style.setProperty('font-size',s*scale+'px','important')},scale);
 const observed=[];
 for(const label of await p.locator('.fields label').all()){
  const input=label.locator('input');await p.keyboard.press('Tab');
  observed.push(await label.evaluate(l=>{
   l.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
   const r=l.getBoundingClientRect(),i=l.querySelector('input'),q=i.getBoundingClientRect(),u=l.querySelector('span').getBoundingClientRect(),s=getComputedStyle(i),range=document.createRange(),n=l.firstChild;
   const hits=[];for(let j=0;j<n.length;j++){range.setStart(n,j);range.setEnd(n,j+1);for(const z of range.getClientRects())if(z.width&&z.height)hits.push(z.left>=r.left-1&&z.right<=r.right+1&&z.left>=-1&&z.right<=innerWidth+1&&l.contains(document.elementFromPoint(z.x+z.width/2,z.y+z.height/2)))}
   const ctx=document.createElement('canvas').getContext('2d');ctx.font=[s.fontWeight,s.fontSize,s.fontFamily].join(' ');const valueWidth=ctx.measureText(i.value).width,contentWidth=q.width-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight)-parseFloat(s.borderLeftWidth)-parseFloat(s.borderRightWidth);
   return {text:n.data,hit:hits.filter(Boolean).length,glyphs:hits.length,focus:document.activeElement===i&&i.matches(':focus-visible'),fieldHit:i===document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)||l.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)),valueWidth,contentWidth,unitInside:u.left>=q.left-1&&u.right<=q.right+1&&u.top>=q.top-1&&u.bottom<=q.bottom+1,unitReserved:q.right-u.left<=parseFloat(s.paddingRight)+1,fieldHeight:q.height,lineHeight:parseFloat(s.lineHeight),width:r.width,top:r.top+scrollY,value:i.value};
  }));
 }
 const horizontal=await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
 console.log('PARCEL_FIELDS',JSON.stringify({width,height,scale,horizontal,observed}));
 assert.equal(horizontal,0);
 assert.ok(observed.every(x=>x.hit===x.glyphs&&x.glyphs>0&&x.focus&&x.fieldHit&&x.unitInside&&x.unitReserved&&x.contentWidth>=x.valueWidth-1&&x.fieldHeight>=x.lineHeight&&x.value==='123'),JSON.stringify(observed));
 if(scale===1){assert.ok(observed.every(x=>Math.abs(x.top-observed[0].top)<1&&x.fieldHeight===46));}
});
