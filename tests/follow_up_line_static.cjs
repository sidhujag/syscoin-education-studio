// Detached fictional text: native wrapping and adjacent-control geometry.
// No app code, actual suggestions, network or activation.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core');
const css=fs.readFileSync(path.join(__dirname,'../portal/style.css'),'utf8'),previous=css.replace('font-size:14px;line-height:max(19px,1.35em);border:0;border-radius:18px','font-size:14px;line-height:19px;border:0;border-radius:18px');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const label='Ágyp jolly Ångry glyph Déjà fuzzy Ångry jolly Ágyp';
const extract=s=>{
 const rules=[/^:root\{[^\n]*\}/m,/^\*\{[^\n]*\}/m,/^button,input,textarea,select\{[^\n]*\}/m,/^button\{[^\n]*\}/m,/#follow-up\{display:block;max-width:100%;[\s\S]*?\}/,/^#chat\{[^\n]*\}/m,/^#messages\{[\s\S]*?\}/m,/^#send,.discussion-compose\{[^\n]*\}/m,/\@media\(hover:hover\) and \(min-width:600px\)\{\s*#follow-up::after\{[^\n]*\}\s*\}/];
 const compact=[/#detail #follow-up\{white-space:nowrap;overflow:hidden;text-overflow:ellipsis\}/,/#detail #chat\{gap:3px;padding-block-end:max\(6px,env\(safe-area-inset-bottom\)\)\}/,/#detail #messages\{min-height:0;padding-block:2px\}/,/#detail #chat:has\(#follow-up:not\(\[hidden\]\)\) #messages\{min-height:1lh\}/];
 return rules.map(r=>s.match(r)[0]).join('\n')+'\n@container chat (max-height:540px){'+compact.map(r=>s.match(r)[0]).join('\n')+'}\nbody{margin:0;background:#0c1715} #detail{container:chat / size;display:flex;width:100%;height:var(--h)} #follow-up{font-size:calc(14px * var(--z))} #messages{font-size:calc(15px * var(--z))} #send button{font-size:calc(14px * var(--z))}';
};
async function measure(p,s,width,height,scale,dir){
 await p.setViewportSize({width,height:800});
 await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+extract(s)+'</style><body style="--h:'+height+'px;--z:'+scale+'"><div id="detail"><section id="chat"><div id="messages">Fictional reader text</div><button id="follow-up" type="button">'+(height===520?'Ágyp':label)+'</button><div id="send"><button id="neighbor" type="button">Adjacent control</button></div></section></div>');
 return p.evaluate(()=>{
  const b=document.querySelector('#follow-up'),n=document.querySelector('#neighbor'),p=document.querySelector('#chat'),m=document.querySelector('#messages'),r=b.getBoundingClientRect(),nr=n.getBoundingClientRect(),pr=p.getBoundingClientRect(),style=getComputedStyle(b),lines=[];
  const node=b.firstChild;
  for(let i=0;i<node.length;i++){if(/\s/u.test(node.data[i]))continue;const range=new Range();range.setStart(node,i);range.setEnd(node,i+1);const g=range.getBoundingClientRect();if(!lines.some(y=>Math.abs(y-g.top)<.5))lines.push(g.top);}
  lines.sort((a,b)=>a-b);
  const inside=x=>x.top>=pr.top-.5&&x.bottom<=pr.bottom+.5&&x.left>=pr.left-.5&&x.right<=pr.right+.5;
  const hit=(x,e)=>e.contains(document.elementFromPoint((x.left+x.right)/2,(x.top+x.bottom)/2));
  return {font:parseFloat(style.fontSize),line:parseFloat(style.lineHeight),height:r.height,width:r.width,gap:nr.top-r.bottom,reader:m.getBoundingClientRect().height,inside:inside(r)&&inside(nr),hits:hit(r,b)&&hit(nr,n),spill:p.scrollHeight-p.clientHeight,lines:lines.length,steps:lines.slice(1).map((y,i)=>y-lines[i]),white:style.whiteSpace,text:b.textContent};
 });
}
for(const width of [320,390,640,1180])for(const height of [520,680])for(const scale of [1,1.25,1.5,2,3])for(const dir of ['ltr','rtl'])test('Static enlarged label line spacing '+[width,height,scale,dir].join(' '),async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 const old=await measure(p,previous,width,height,scale,dir),next=await measure(p,css,width,height,scale,dir);
 assert.equal(next.text,old.text);assert.equal(next.lines,old.lines);assert.equal(next.white,old.white);assert.ok(next.inside&&next.hits&&next.spill<=1&&next.gap>=0&&next.reader>0,JSON.stringify(next));
 assert.ok(next.line>=Math.max(19,next.font*1.35)-.05,JSON.stringify(next));
 assert.ok(next.steps.every(step=>step>=next.font*1.35-.1),JSON.stringify(next));
 if(scale===1)assert.deepEqual(next,old,'ordinary geometry unchanged');
 assert.deepEqual(requests,[]);
});
