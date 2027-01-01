// Native literal chat rail and ordinary split reader, fictional text only.
// No app initialization, conversation records, queries, actions or requests.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=name=>fs.readFileSync(path.join(portal,name),'utf8');
const index=read('index.html'),css=[...index.matchAll(/href="\/([^"\/]+\.css)"/g)].map(m=>read(m[1])).join('\n');
const rail=index.match(/<aside id="chat-rail"[\s\S]*?<\/aside>/)[0].replace('aria-label="Chats" hidden','aria-label="Chats"').replace('src="/syscoin.svg"','src="data:image/svg+xml;base64,'+Buffer.from(read('syscoin.svg')).toString('base64')+'"');
const head=index.slice(index.indexOf('<div class="chat-head">'),index.indexOf('<div id="chat-body">'));
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,859,860,900,1180])for(const dir of ['ltr','rtl'])test('Chat rail divider '+width+' '+dir,async t=>{
  const p=await browser.newPage({viewport:{width,height:640},deviceScaleFactor:1,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>p.close());const requests=[];
  await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  const wide=width>=860;
  const shell='<dialog id="detail" class="'+(wide?'with-rail':'rail-only')+'">'+rail+head+'<div id="chat-body"><div id="chat-main"><section id="chat"><div id="messages">Fictional note.</div></section></div></div></dialog>';
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+shell+'</html>');
  await p.evaluate(()=>{
    const d=document.querySelector('#detail');d.querySelector('#person').textContent='Reader';d.querySelector('#sector').textContent='Fictional';
    d.showModal();document.activeElement?.blur();
  });
  await p.locator('#rail-search').focus();
  const g=await p.evaluate(()=>{
    const el=id=>document.getElementById(id),box=e=>e.getBoundingClientRect().toJSON(),d=el('detail'),r=el('chat-rail'),b=el('chat-body'),s=getComputedStyle(r),q=el('rail-search'),rect=box(q);
    return {dialog:box(d),rail:box(r),body:box(b),head:box(d.querySelector('.chat-head')),main:box(el('chat-main')),chat:box(el('chat')),display:getComputedStyle(d).display,bodyDisplay:getComputedStyle(b).display,left:s.borderLeftWidth,right:s.borderRightWidth,borderColor:s.borderInlineEndColor,
      railContent:[r.clientWidth,r.clientHeight,r.scrollWidth,r.scrollHeight],query:{size:[rect.width,rect.height],focus:q===document.activeElement,label:q.ariaLabel,hit:q.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)),full:rect.left>=0&&rect.right<=innerWidth&&rect.top>=0&&rect.bottom<=innerHeight}};
  });
  let pixels=null;
  if(wide){
    const shot=await p.screenshot({animations:'disabled',scale:'css'});
    pixels=await p.evaluate(async({bytes,g,dir})=>{
      const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();
      const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);
      const inner=dir==='ltr'?g.rail.right:g.rail.left,outer=dir==='ltr'?g.rail.left:g.rail.right,y=Math.floor(g.rail.y+g.rail.height*.7);
      const sample=x=>Array.from({length:9},(_,i)=>Math.floor(x)-4+i).map(x=>{
        const a=ctx.getImageData(x,y-10,1,21).data;
        return {x,mid:Array.from(a.slice(40,43)),line:Array.from({length:21},(_,i)=>a[i*4]===41&&a[i*4+1]===54&&a[i*4+2]===50).filter(Boolean).length};
      });
      return {inner,outer,y,innerPixels:sample(inner),outerPixels:sample(outer)};
    },{bytes:[...shot],g,dir});
  }
  console.log('RAIL_DIVIDER',JSON.stringify({width,dir,g,pixels}));
  assert.deepEqual(requests,[]);assert.ok(g.query.focus&&g.query.hit&&g.query.full,JSON.stringify(g.query));assert.equal(g.query.label,'Find chats: channels and people');
  if(!wide){
    assert.equal(g.bodyDisplay,'none');assert.deepEqual([g.left,g.right],['0px','0px']);
    assert.ok(Math.abs(g.rail.left-g.dialog.left)<=1.01&&Math.abs(g.rail.right-g.dialog.right)<=1.01,JSON.stringify(g));
    return;
  }
  assert.equal(g.display,'grid');assert.notEqual(g.bodyDisplay,'none');
  assert.ok(Math.abs(dir==='ltr'?g.rail.right-g.body.left:g.rail.left-g.body.right)<.1,'actual adjacent panes');
  assert.equal(g.rail.width,width<=960?182:222);
  const seam=pixels.innerPixels.filter(x=>x.line===21&&Math.abs(x.x-pixels.inner)<=1.5),edge=pixels.outerPixels.filter(x=>x.line===21&&Math.abs(x.x-pixels.outer)<=1.5);
  assert.ok(seam.length>=1&&!edge.length,'painted divider on adjacent inner edge, not exterior: '+JSON.stringify(pixels));
  assert.deepEqual([g.left,g.right],dir==='ltr'?['0px','1px']:['1px','0px']);
});
