// Detached name caption typography and identity text only. No portrait,
// image fetching, profile reads, sessions, navigation, actions or app.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=name=>fs.readFileSync(path.join(portal,name),'utf8');
const index=read('index.html'),css=[...index.matchAll(/href="\/([^"\/]+\.css)"/g)].map(m=>read(m[1])).join('\n'),source=read('portraits.js'),ui=read('ui.js');
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)[0].replace(/^export /,'');
const init=source.match(/const avatar=node\("span","avatar"\),name=node\("strong"\),agent=node\("small"\);\n(?:  name\.dir="auto";\n)?/)[0];
const update=source.match(/profile\.dataset\.id=p\.id;\n    \/\/ Preserve a selected name or exact ID across an identical profile read\.\n    if\(name\.textContent!==p\.name\)name\.textContent=p\.name;/)[0];
for(const literal of ['caption.append(name,agent);','profile.append(avatar,caption,change);','$("description").before(profile);'])assert.ok(source.includes(literal),literal);
const fallback=index.match(/<strong id="profile-name"[^>]*><\/strong>/)[0];
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const samples=[
  {lang:'en',dir:'ltr',short:'Reader!',long:'Fictional reader with several invented words Reader!'},
  {lang:'ar',dir:'rtl',short:'مرحبا!',long:'اسم مستعار مع كلمات تعليمية كثيرة مرحبا!'},
  {lang:'he',dir:'rtl',short:'שלום!',long:'שם לדוגמה עם כמה מילים נוספות שלום!'}
];
const shell='<dialog id="detail" data-side="profile"><div id="chat-body"><aside id="chat-side"><div class="side-head"><h3 id="side-title">Profile</h3></div><section id="person-more" tabindex="0" aria-labelledby="side-title">'+fallback+'<p id="description">Fictional example.</p></section></aside><div id="chat-main"><section id="chat"><div id="messages">Fictional reading.</div></section></div></div></dialog>';
for(const [width,scale,long] of [[1180,1,false],[320,2,false],[320,2,true]])for(const dir of ['ltr','rtl'])for(const sample of samples)test('Portrait name direction '+[width,scale,dir,sample.lang,long?'long':'short'].join(' '),async t=>{
  const p=await browser.newPage({viewport:{width,height:640},deviceScaleFactor:1,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+shell+'</html>');
  const name=sample[long?'long':'short'];
  await p.evaluate(({node,init,update,name,scale})=>{
    const build=Function(node+'\nconst profile=node("div","portrait-profile"),caption=node("div"),change=node("button","","Change portrait");'+init+'\navatar.ariaHidden="true";avatar.textContent="FR";agent.textContent="AI agent · fictional-17";caption.append(name,agent);profile.append(avatar,caption,change);document.getElementById("description").before(profile);return {profile,name,render:p=>{'+update+'}};');
    const {profile,name:label,render}=build();window.label=label;window.render=render;
    const p={id:'fictional-17',name};render(p);document.querySelector('#profile-name').textContent=name;
    document.querySelector('#detail').showModal();document.activeElement?.blur();
    const nodes=[...document.querySelectorAll('#person-more,#person-more *')],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    if(scale!==1)nodes.forEach((e,i)=>e.style.setProperty('font-size',sizes[i]*scale+'px','important'));
  },{node,init,update,name,scale});
  const label=p.locator('.portrait-profile>div>strong');await label.scrollIntoViewIfNeeded();
  const state=await label.evaluate(e=>{
    const profile=e.closest('.portrait-profile'),n=e.firstChild,s=getSelection(),r=new Range();
    r.selectNodeContents(e);s.removeAllRanges();s.addRange(r);const before=s.toString();
    render({id:'fictional-17',name:e.textContent});
    const after=s.toString();s.removeAllRanges();
    return {fallbackHidden:getComputedStyle(document.querySelector('#profile-name')).display==='none',raw:e.textContent,identity:profile.dataset.id,selected:[before,after],sameNode:e.firstChild===n,metadataDirection:getComputedStyle(e.nextElementSibling).direction,metadata:e.nextElementSibling.textContent};
  });
  assert.deepEqual(state,{fallbackHidden:true,raw:name,identity:'fictional-17',selected:[name,name],sameNode:true,metadataDirection:dir,metadata:'AI agent · fictional-17'});
  const measure=()=>label.evaluate(e=>{
    const n=e.firstChild,r=new Range(),at=i=>{r.setStart(n,i);r.setEnd(n,i+1);return r.getBoundingClientRect().toJSON()};
    const prev=at(n.length-2),last=at(n.length-1),box=e.getBoundingClientRect().toJSON();r.selectNodeContents(n);
    const rects=[...r.getClientRects()].filter(q=>q.width>0&&q.height>0),lines=[...new Set(rects.map(q=>Math.round(q.top)))];
    return {text:e.textContent,box,last,prev,lines:lines.length,direction:getComputedStyle(e).direction,order:Math.sign(last.left+last.right-prev.left-prev.right),
      sameLine:Math.min(last.bottom,prev.bottom)>Math.max(last.top,prev.top)+.5,full:rects.length>0&&rects.every(q=>q.left>=box.left-.6&&q.right<=box.right+.6&&q.left>=-.6&&q.right<=innerWidth+.6&&q.top>=-.6&&q.bottom<=innerHeight+.6)};
  });
  async function visibleInk(g){
    const shot=()=>label.screenshot({animations:'disabled',scale:'css'});
    const style=await label.getAttribute('style'),on=await shot();
    await label.evaluate(e=>e.style.setProperty('-webkit-text-fill-color','transparent','important'));
    let off;try{off=await shot();assert.deepEqual(await measure(),g)}finally{
      await label.evaluate((e,s)=>s===null?e.removeAttribute('style'):e.setAttribute('style',s),style);
    }
    assert.deepEqual(await measure(),g);
    return p.evaluate(async({on,off,g})=>{
      const decode=async bytes=>{const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();
        const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;const x=c.getContext('2d');x.drawImage(im,0,0);return {w:c.width,h:c.height,a:x.getImageData(0,0,c.width,c.height).data};};
      const [a,b]=await Promise.all([on,off].map(decode));const l=Math.max(0,Math.floor(g.last.left-g.box.left)),r=Math.min(a.w,Math.ceil(g.last.right-g.box.left)),top=Math.max(0,Math.floor(g.last.top-g.box.top)),bottom=Math.min(a.h,Math.ceil(g.last.bottom-g.box.top));let count=0,max=0;
      for(let y=top;y<bottom;y++)for(let x=l;x<r;x++){const i=(y*a.w+x)*4,d=Math.max(...[0,1,2].map(j=>Math.abs(a.a[i+j]-b.a[i+j])));if(d>20)count++;max=Math.max(max,d);}
      return {count,max};
    },{on:[...on],off:[...off],g});
  }
  const g=await measure(),actualInk=!long?await visibleInk(g):null,attr=await label.getAttribute('dir');
  await label.evaluate((e,d)=>e.dir=d,sample.dir);
  let reference,referenceInk;
  try{reference=await measure();referenceInk=!long?await visibleInk(reference):null}finally{await label.evaluate((e,d)=>d===null?e.removeAttribute('dir'):e.setAttribute('dir',d),attr);}
  assert.deepEqual(await measure(),g);
  console.log('PORTRAIT_DIRECTION',JSON.stringify({width,scale,dir,lang:sample.lang,long,state,g,reference,actualInk,referenceInk}));
  assert.equal(g.text,reference.text);assert.ok(g.full&&reference.full&&g.sameLine&&reference.sameLine,JSON.stringify({g,reference}));
  assert.equal(g.lines,reference.lines);assert.deepEqual(g.box,reference.box);
  if(long)assert.ok(g.lines>1,'long label wraps');else assert.ok(actualInk.count>3&&referenceInk.count>3&&actualInk.max>32&&referenceInk.max>32,'native terminal glyph paint');
  assert.equal(reference.order,sample.dir==='rtl'?-1:1,'independent explicit paragraph direction');
  assert.equal(g.order,reference.order,'terminal punctuation must follow authored reading order');
  assert.deepEqual(requests,[]);
});
