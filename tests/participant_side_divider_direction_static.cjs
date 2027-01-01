// Detached neutral pane ordering and native decorative border paint only.
// No participant app, records, queries, actions, or requests.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=name=>fs.readFileSync(path.join(portal,name),'utf8');
const index=read('index.html'),css=[...index.matchAll(/href="\/([^"\/]+\.css)"/g)].map(m=>read(m[1])).join('\n'),source=read('participants.js');
for(const literal of ['node("aside","ph-sidebar")','node("div","ph-main")','node("div","ph-side")','node("div","ph-space")','space.append(sidebar,base,side);','node("section","ph-panel")','node("div","ph-content")'])assert.ok(source.includes(literal),literal);
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const shell='<main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar" aria-label="Workspace"><div class="ph-identity">Workspace</div><label class="ph-search"><input type="search" aria-label="Search workspace: channels, members and tasks" placeholder="Search workspace"></label><div class="ph-list"></div></aside><div class="ph-main" role="region" aria-labelledby="ph-current"><section class="ph-panel"><div class="ph-head"><div class="ph-heading"><h2 id="ph-current">Reader</h2></div></div><div class="ph-content"><p>Fictional note.</p></div></section></div><div class="ph-side"><section class="ph-panel"><div class="ph-head"><button class="ph-control" type="button" aria-label="Back">Back</button><div class="ph-heading"><h2>Details</h2></div></div><div class="ph-content"><p>Fictional public reading.</p></div></section></div></div></section></main>';
for(const width of [750,1030,1031,1180,1440])for(const dir of ['ltr','rtl'])test('Participant detail divider '+width+' '+dir,async t=>{
  const p=await browser.newPage({viewport:{width,height:640},deviceScaleFactor:1,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+shell+'</html>');
  await p.getByRole('button',{name:'Back',exact:true}).focus();
  const g=await p.evaluate(()=>{
    const el=s=>document.querySelector(s),box=e=>e.getBoundingClientRect().toJSON();
    const side=el('.ph-side'),main=el('.ph-main'),sidebar=el('.ph-sidebar'),ss=getComputedStyle(side),rs=getComputedStyle(sidebar),panel=el('.ph-side .ph-panel'),content=el('.ph-side .ph-content'),btn=el('.ph-side button'),b=box(btn);
    return {home:box(el('#participant-home')),space:box(el('.ph-space')),sidebar:box(sidebar),main:box(main),side:box(side),display:[rs.display,getComputedStyle(main).display,ss.display],
      left:ss.borderLeftWidth,right:ss.borderRightWidth,sidebarBorder:[rs.borderLeftWidth,rs.borderRightWidth],sizes:[side,panel,content].map(e=>[e.clientWidth,e.clientHeight,e.scrollWidth,e.scrollHeight]),doc:document.documentElement.scrollWidth-innerWidth,
      back:{size:[b.width,b.height],label:btn.ariaLabel,focus:btn===document.activeElement,hit:btn.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),full:b.left>=0&&b.right<=innerWidth&&b.top>=0&&b.bottom<=innerHeight}};
  });
  let pixels=null;
  if(width>1030){
    const shot=await p.screenshot({animations:'disabled',scale:'css'});
    pixels=await p.evaluate(async({bytes,g,dir})=>{
      const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();
      const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);
      const inner=dir==='ltr'?g.side.left:g.side.right,outer=dir==='ltr'?g.side.right:g.side.left,sidebar=dir==='ltr'?g.sidebar.right:g.sidebar.left,y=Math.floor(g.side.y+g.side.height*.7);
      const sample=edge=>Array.from({length:9},(_,i)=>Math.floor(edge)-4+i).filter(x=>x>=0&&x<c.width).map(x=>{
        const a=ctx.getImageData(x,y-10,1,21).data;
        return {x,mid:Array.from(a.slice(40,43)),line:Array.from({length:21},(_,i)=>a[i*4]===41&&a[i*4+1]===54&&a[i*4+2]===50).filter(Boolean).length};
      });
      return {inner,outer,sidebar,y,innerPixels:sample(inner),outerPixels:sample(outer),sidebarPixels:sample(sidebar)};
    },{bytes:[...shot],g,dir});
  }
  console.log('PARTICIPANT_DIVIDER',JSON.stringify({width,dir,g,pixels}));
  assert.deepEqual(requests,[]);assert.equal(g.doc,0);assert.ok(g.back.focus&&g.back.hit&&g.back.full);assert.equal(g.back.label,'Back');
  if(width<=1030){
    assert.equal(g.display[1],'none');assert.deepEqual([g.left,g.right],['0px','0px']);
    if(width<=750){assert.equal(g.display[0],'none');assert.equal(g.side.width,g.space.width);}
    else {assert.equal(g.display[0],'flex');assert.equal(g.sidebar.width+g.side.width,g.space.width);}
    return;
  }
  assert.deepEqual(g.display,['flex','block','block']);
  assert.ok(Math.abs(dir==='ltr'?g.side.left-g.main.right:g.side.right-g.main.left)<.1,'adjacent main and side');
  assert.ok(Math.abs(dir==='ltr'?g.sidebar.right-g.main.left:g.sidebar.left-g.main.right)<.1,'adjacent sidebar and main');
  assert.ok(Math.abs(g.side.width-Math.max(320,Math.min(width*.3,416)))<.1);
  assert.deepEqual(g.sidebarBorder,dir==='ltr'?['0px','1px']:['1px','0px']);
  const line=(a,x)=>a.filter(q=>q.line===21&&Math.abs(q.x-x)<=1.5);
  assert.ok(line(pixels.sidebarPixels,pixels.sidebar).length>=1,'existing logical sidebar divider');
  assert.ok(line(pixels.innerPixels,pixels.inner).length>=1&&!line(pixels.outerPixels,pixels.outer).length,'detail divider painted against main instead of the exterior: '+JSON.stringify(pixels));
  assert.deepEqual([g.left,g.right],dir==='ltr'?['1px','0px']:['0px','1px']);
});
