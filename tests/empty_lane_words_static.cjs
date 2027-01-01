// Detached fixed ordinary lane prose only; no app scripts, records or actions.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{chromium,webkit}=require('playwright-core');
const css=['style.css','team-board.css'].map(n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8')).join('\n');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const notes=[['Working','No progress reported'],['Attention','Nothing blocked'],['Ready','Nothing queued'],['Review','Nothing to review'],['Done','Nothing completed yet'],['Sample','ExtraordinarilyLongUnbrokenFictionalSampleWord']];
const lane=([heading,text],shortcut=false)=>'<section class="team-lane"><div class="lane-title"><h2 class="lane-heading">'+heading+'<span class="lane-count">0</span></h2>'+(shortcut?'<button class="ready-jump" type="button">Sample shortcut</button>':'')+'</div><div class="lane-content"><div class="lane-items"><p class="empty-lane">'+text+'</p></div></div></section>';
async function mount(p,{width,height,scale,dir,font,baseline=false}){
 await p.setViewportSize({width,height});await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+(baseline?'\n#board-lanes .team-lane:has(.empty-lane){flex-wrap:nowrap!important}':'')+'</style><body class="team-overview"><main class="shell"><div id="workspace"><section id="team"><div id="directory" class="team-operating"><section id="team-board"><div id="board-lanes">'+notes.map(x=>lane(x)).join('')+(width<820?lane(['Ready','Nothing queued'],true):'')+'</div></section></div></section></div></main></body></html>');
 await p.evaluate(({scale,font})=>{if(font)document.querySelectorAll('.empty-lane,.lane-heading,.ready-jump').forEach(e=>e.style.fontFamily=font);const e=[...document.querySelectorAll('main,main *')],s=e.map(n=>parseFloat(getComputedStyle(n).fontSize));e.forEach((n,i)=>n.style.fontSize=s[i]*scale+'px');},{scale,font});
 return p.evaluate(()=>{
  const out=[];
  for(const el of document.querySelectorAll('.empty-lane,.ready-jump')){
   if(!el.getClientRects().length)continue;
   const text=el.firstChild,lane=el.closest('.team-lane'),measure=document.createElement('span'),s=getComputedStyle(el);
   Object.assign(measure.style,{position:'fixed',visibility:'hidden',whiteSpace:'nowrap',fontFamily:s.fontFamily,fontSize:s.fontSize,fontWeight:s.fontWeight,letterSpacing:s.letterSpacing});document.body.append(measure);
   const words=[];for(const m of text.data.matchAll(/\S+/gu)){measure.textContent=m[0];const natural=measure.getBoundingClientRect().width,r=new Range();r.setStart(text,m.index);r.setEnd(text,m.index+m[0].length);const lines=new Set([...r.getClientRects()].filter(g=>g.width&&g.height).map(g=>Math.round(g.top*4)/4)).size;words.push({word:m[0],natural,lines,avoidable:el.matches('.empty-lane')&&lines>1&&natural<=lane.getBoundingClientRect().width-8});}measure.remove();
   let total=0,full=0,hit=0;for(let i=0;i<text.length;i++){if(/\s/.test(text.data[i]))continue;const r=new Range();r.setStart(text,i);r.setEnd(text,i+1);let g=r.getBoundingClientRect();scrollBy({top:g.top+g.height/2-innerHeight/2,behavior:'instant'});g=r.getBoundingClientRect();const b=el.getBoundingClientRect();total++;if(g.width&&g.height&&g.left>=b.left-.6&&g.right<=b.right+.6&&g.left>=-.6&&g.right<=innerWidth+.6&&g.top>=-.6&&g.bottom<=innerHeight+.6)full++;if(el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)))hit++;}
   let center=true;if(el.matches('button')){el.scrollIntoView({block:'center',inline:'nearest'});const b=el.getBoundingClientRect();center=el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));}
   out.push({text:text.data,total,full,hit,center,words,laneHeight:lane.getBoundingClientRect().height});
  }return {out,overflow:document.documentElement.scrollWidth-innerWidth};
 });
}
for(const [width,height,scale] of [[240,360,1],[240,480,2],[240,480,3],[280,640,3],[312,640,3],[320,640,1],[568,340,3],[819,640,2],[820,640,2],[1180,700,1]])for(const dir of ['ltr','rtl'])for(const font of ['','DejaVu Sans','Georgia'])for(const forcedColors of ['none','active'])
test(`Empty lane full words ${width}/${scale} ${dir} ${font||'default'} ${forcedColors}`,async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',forcedColors,reducedMotion:'reduce'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});const cfg={width,height,scale,dir,font};const current=await mount(p,cfg);
 assert.ok(current.overflow<=1,JSON.stringify(current));for(const row of current.out){assert.ok(row.total>0&&row.full===row.total&&row.hit===row.total&&row.center,JSON.stringify(row));assert.ok(!row.words.some(w=>w.avoidable),JSON.stringify(row));}
 if(width===240&&scale===3&&!font){const baseline=await mount(p,{...cfg,baseline:true});assert.ok(baseline.out.some(r=>r.words.some(w=>w.avoidable)),JSON.stringify(baseline));}
 assert.deepEqual(requests,[]);
});
