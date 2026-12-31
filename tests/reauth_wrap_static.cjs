// Inert production Settings notice: never follow the sign-in link.
const fs=require('node:fs'),path=require('node:path'),a=require('node:assert/strict'),{before,after,test}=require('node:test'),{chromium}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8');
const css=read('style.css'),rule='#reauth{flex-wrap:wrap}',old=css.replace(rule,'');
a.notEqual(css,old);
const markup=read('index.html').match(/<div class="row alert" id="reauth" hidden>[\s\S]*?<\/div>/)[0].replace(' hidden>','>');
let b;before(async()=>b=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>b?.close());
for(const [width,height,scale] of [[320,180,1],[320,180,2],[320,180,3],[320,640,3],[390,180,3],[390,640,1],[568,180,2],[1180,640,1],[1180,640,3]])for(const dir of ['ltr','rtl'])test(`Settings sign-in notice ${width}×${height} ${scale}× ${dir}`,async t=>{
 const p=await b.newPage({viewport:{width,height},offline:true,serviceWorkers:'block'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 async function sample(style){
  await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${style}</style><main class="shell"><div id="workspace"><section id="settings">${markup}</section></div></main></html>`);
  await p.evaluate(scale=>{const r=document.querySelector('#reauth'),els=[r,...r.querySelectorAll('*')],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');window.activations=[];document.addEventListener('click',e=>{activations.push('click');e.preventDefault()},true)},scale);
  const q=p.locator('#reauth a');await p.keyboard.press('Tab');a.ok(await q.evaluate(e=>e===document.activeElement&&e.matches(':focus-visible')));
  const out=await p.evaluate(()=>{const r=document.querySelector('#reauth'),link=r.querySelector('a'),box=e=>{const q=e.getBoundingClientRect();return [q.x,q.y+scrollY,q.width,q.height]},alert=box(r),rect=box(link),f=link.getBoundingClientRect(),focusFull=f.top>=-.5&&f.bottom<=innerHeight+.5,labels=[];for(const [label,n] of [['link',link.firstChild],['notice',r.firstChild]]){const glyphs=[],words=[];for(const word of n.data.matchAll(/\S+/gu)){const lines=new Set();for(const [i,c] of [...word[0]].entries()){let range=new Range;range.setStart(n,word.index+i);range.setEnd(n,word.index+i+1);let g=range.getBoundingClientRect();if(g.top<0||g.bottom>innerHeight){scrollBy(0,g.top+g.height/2-innerHeight/2);g=range.getBoundingClientRect()}const hit=document.elementFromPoint(g.x+g.width/2,g.y+g.height/2),line=g.top+scrollY;lines.add(line);glyphs.push({c,line,ok:g.left>=-.5&&g.right<=innerWidth+.5&&g.top>=-.5&&g.bottom<=innerHeight+.5&&g.width>0&&g.height>0&&(label==='link'?link.contains(hit):r.contains(hit)&&!link.contains(hit))});}words.push({word:word[0],lines:lines.size})}labels.push({label,glyphs,words,lines:new Set(glyphs.map(g=>g.line)).size})}return{alert,rect,focusFull,labels,href:link.getAttribute('href'),overflow:document.documentElement.scrollWidth-innerWidth}});
  a.deepEqual(await p.evaluate(()=>activations),[]);return out;
 }
 const parent=await sample(old),next=await sample(css);console.log('REAUTH_WRAP',JSON.stringify({width,height,scale,dir,parent:{rect:parent.rect,focusFull:parent.focusFull,lines:parent.labels.map(q=>q.lines)},next:{rect:next.rect,focusFull:next.focusFull,lines:next.labels.map(q=>q.lines)}}));
 for(const result of [parent,next]){a.equal(result.href,'/signin.html?confirm=1');a.ok(result.overflow<=1);a.deepEqual(result.labels.map(q=>q.glyphs.length),[17,67]);a.ok(result.labels.every(q=>q.glyphs.every(g=>g.ok)),JSON.stringify(result));}
 a.ok(next.focusFull,JSON.stringify(next.rect));a.ok(next.labels[0].words.every(w=>w.lines===1),JSON.stringify(next.labels[0].words));
 if(width<=390){a.ok(next.labels[0].lines<parent.labels[0].lines);a.ok(next.rect[3]<parent.rect[3]);}
 if(scale===3&&width<=390){a.ok(parent.rect[3]>height||parent.labels[0].words.some(w=>w.lines>1));a.equal(next.labels[0].lines,2);a.ok(next.rect[3]<=135.5);}
 if(width===1180&&scale===1)a.deepEqual(next,parent);
 a.deepEqual(requests,[]);
});
