// Detached warning capsule: fictional literal text, inert controls, no files or app.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const css=fs.readFileSync(path.join(__dirname,'../portal/style.css'),'utf8');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height] of [[480,800],[1180,800],[320,300]])for(const dir of ['ltr','rtl'])for(const scale of [1,3])for(const coarse of [false,true])
test('Detached warning caption spacing '+[width,height,dir,scale,coarse].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch:coarse,offline:true,serviceWorkers:'block',reducedMotion:'reduce'}),requests=[];
 await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' #detail{width:min(95vw,1000px);height:'+Math.min(700,height-10)+'px;max-height:none;position:static;margin:auto}</style><dialog id="detail" open><div id="chat-main"><div id="chat"><div id="send"><div id="attachments" hidden></div><div class="composer-bar"><span id="failed-file" class="own-row"><span id="file-warning">File failed</span><button type="button" id="remove-failed" aria-label="Inert close"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M6 6l12 12M6 18L18 6"/></svg></button></span><textarea id="draft" placeholder="Sample"></textarea><button type="button" id="emoji">·</button><button type="button" id="post">·</button></div></div></div></div></dialog></html>');
 await p.evaluate(scale=>{const e=document.querySelector('#failed-file'),all=[e,...e.querySelectorAll('*')],s=all.map(x=>parseFloat(getComputedStyle(x).fontSize));all.forEach((x,i)=>x.style.fontSize=s[i]*scale+'px')},scale);
 const state=()=>p.evaluate(()=>{const e=document.querySelector('#failed-file'),text=document.querySelector('#file-warning'),btn=document.querySelector('#remove-failed'),r=new Range();r.selectNodeContents(text);const s=getComputedStyle(e);return{row:e.getBoundingClientRect().toJSON(),text:r.getBoundingClientRect().toJSON(),btn:btn.getBoundingClientRect().toJSON(),start:parseFloat(s.paddingInlineStart),end:parseFloat(s.paddingInlineEnd),raw:text.textContent,coarse:matchMedia('(any-pointer:coarse)').matches}});
 const initial=await state();assert.equal(initial.raw,'File failed');assert.equal(initial.coarse,coarse);assert.equal(initial.btn.width,44);assert.equal(initial.btn.height,44);
 if(height===300){assert.equal(initial.start,0);assert.equal(initial.end,6);return;}
 const leading=dir==='ltr'?initial.text.left-initial.row.left:initial.row.right-initial.text.right;
 // The native glyphs need the existing 7px leading room in either direction.
 const row=initial.row,clip={x:Math.floor(row.left),y:Math.floor(row.top),width:Math.ceil(row.right)-Math.floor(row.left),height:Math.ceil(row.bottom)-Math.floor(row.top)},shot=()=>p.screenshot({clip,scale:'css',animations:'disabled'});
 const on=await shot();const text=p.locator('#file-warning');await text.evaluate(e=>e.style.color='transparent');let off;
 try{off=await shot();assert.deepEqual(await state(),initial)}finally{await text.evaluate(e=>e.style.color='')}
 assert.deepEqual(await state(),initial);
 const ink=await p.evaluate(async({on,off,clip})=>{const decode=async bytes=>{const i=new Image();i.src='data:image/png;base64,'+btoa(bytes.map(x=>String.fromCharCode(x)).join(''));await i.decode();const c=document.createElement('canvas');c.width=i.naturalWidth;c.height=i.naturalHeight;const ctx=c.getContext('2d');ctx.drawImage(i,0,0);return{w:c.width,data:ctx.getImageData(0,0,c.width,c.height).data}};const[a,b]=await Promise.all([on,off].map(decode)),px=[];for(let i=0;i<a.data.length;i+=4)if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])))>20)px.push([clip.x+i/4%a.w,clip.y+Math.floor(i/4/a.w)]);let xs=px.map(x=>x[0]),ys=px.map(x=>x[1]);return{n:px.length,left:Math.min(...xs),right:Math.max(...xs)+1,top:Math.min(...ys),bottom:Math.max(...ys)+1}}, {on:[...on],off:[...off],clip});
 const inkGap=dir==='ltr'?ink.left-row.left:row.right-ink.right;console.log('WARNING_CAPTION_EDGE',JSON.stringify({width,dir,scale,coarse,leading,inkGap,pixels:ink.n}));
 assert.equal(initial.start,7);assert.equal(initial.end,0);assert.ok(leading>=6.5&&leading<=7.5,JSON.stringify({leading,initial}));assert.ok(inkGap>=6&&ink.n>20,JSON.stringify({inkGap,ink}));
 assert.ok(ink.top>=row.top-1&&ink.bottom<=row.bottom+1,JSON.stringify({ink,row}));
});
