// Literal generic saved-result reading shapes with fictional authored titles.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),css=['style','apps'].map(f=>fs.readFileSync(path.join(portal,f+'.css'),'utf8')).join('\n');
let b;before(async()=>b=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>b?.close());
const samples=[['rtl',false,'English',['Reference guide!','A clear reference guide with sample findings?']],['ltr',true,'Arabic',['مرجع تعليمي!','دليل تعليمي يشرح الملاحظات ومقارنة النتائج 12.5!']],['ltr',true,'Hebrew',['מדריך (2026)?','מדריך לימודי מסביר תצפיות והשוואת תוצאות 10.2!']]];
for(const [width,scale] of [[320,2],[1180,1]])for(const [dir,rtl,lang,titles] of samples)for(const shape of ['list','full'])test([width,scale,lang,shape].join(' '),async t=>{
 const p=await b.newPage({viewport:{width,height:600},offline:true,serviceWorkers:'block'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 const markup=shape==='list'?'<ul class="ap-records ap-articles"><li><h4></h4><p>Fictional summary.</p></li></ul>':'<div class="ap-article"><h4></h4><p>Fictional summary.</p></div>';
 await p.setContent('<html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section class="ap-panel"><div class="ap-result">'+markup+'</div></section></html>');
 const h=p.locator('h4');await h.evaluate((e,s)=>e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*s+'px',scale);
 for(const [i,authored] of titles.entries()){
 const m=await h.evaluate((e,{authored,rtl})=>{e.textContent=authored;const n=e.firstChild;function geom(){const box=e.getBoundingClientRect(),g=[];for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;const r=document.createRange();r.setStart(n,i);r.setEnd(n,i+1);const rs=[...r.getClientRects()].filter(b=>b.width>0&&b.height>0);if(rs.length!==1)return {positive:false};g.push(rs[0]);}
 const last=g.at(-1),same=g.slice(0,-1).filter(x=>Math.min(x.bottom,last.bottom)-Math.max(x.top,last.top)>.5*Math.min(x.height,last.height));const selection=getSelection();selection.setBaseAndExtent(n,n.length,n,0);const backward=selection.anchorNode===n&&selection.anchorOffset===n.length&&selection.focusNode===n&&selection.focusOffset===0,selected=selection.toString();selection.removeAllRanges();return {positive:g.length>0,contained:g.every(x=>x.left>=box.left-.6&&x.right<=box.right+.6&&x.top>=0&&x.bottom<=innerHeight+.6),same:same.length,edge:same.length>0&&(rtl?last.right<=Math.min(...same.map(x=>x.left))+1:last.left>=Math.max(...same.map(x=>x.right))-1),backward,selected,lines:new Set(g.map(x=>Math.round(x.top))).size,leftGap:Math.min(...g.map(x=>x.left))-box.left,rightGap:box.right-Math.max(...g.map(x=>x.right))};}
 const actual=geom();e.dir=rtl?'rtl':'ltr';e.style.unicodeBidi='normal';const reference=geom();e.removeAttribute('dir');e.style.removeProperty('unicode-bidi');return {actual,reference};},{authored,rtl});
 if(i===0)assert.ok(Math.abs(m.actual.leftGap)<=1,JSON.stringify({width,lang,shape,i,m}));
 for(const x of [m.reference,m.actual]){assert.equal(x.selected,authored);assert.ok(x.positive&&x.contained&&x.backward&&x.same>0&&x.edge,JSON.stringify({width,lang,shape,i,m}));if(width===320&&i===1)assert.ok(x.lines>1,JSON.stringify(x))}
 }
 assert.deepEqual(requests,[]);
});
