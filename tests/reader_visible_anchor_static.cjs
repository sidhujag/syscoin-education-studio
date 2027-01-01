// Detached fictional reader geometry, no actual history or actions.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const {before,after,test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{chromium,webkit}=require('playwright-core');
const ui=fs.readFileSync(path.join(__dirname,'../portal/ui.js'),'utf8'),fn=n=>ui.match(new RegExp('(?:export )?function[*]? '+n+'\\([\\s\\S]*?\\n}'))[0].replace('export ','');
const source=withReaderClientLeft(ui,'const readerPositions=new WeakMap();\n'+fn('elementPlacement')+'\n'+fn('focusedPostControl')+'\n'+fn('readablePosts')+'\n'+fn('readerAtEnd')+'\n'+fn('rememberPosition'));let browser;
const useW=process.env.STUDIO_STATIC_WEBKIT==='1';
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])test(`Visible reader anchor past trailing padding at ${width}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true});t.after(()=>p.close());
  await p.setContent(`<!doctype html><style>
    #box{height:220px;overflow:auto;overflow-anchor:none}
    article{padding-bottom:13px;border-bottom:2px solid transparent;margin-bottom:8px}
    button{display:block;height:80px}
  </style><div id="box">${Array.from({length:8},(_,i)=>`<article data-message="${i}"><button>Task ${i}</button></article>`).join('')}</div>`);
  for(const remaining of [-4,6,15,16]){
    const r=await p.evaluate(({source,remaining})=>{
      const box=document.querySelector('#box'),[first,second]=box.children,link=first.firstElementChild;
      first.style.paddingTop='0px';
      link.focus({preventScroll:true});
      box.scrollTop=first.offsetHeight-remaining;
      const next=second.firstElementChild,point=next.getBoundingClientRect();
      const hit=()=>document.elementFromPoint(point.left+point.width/2,point.top+point.height/2)===next;
      const before=hit(),scroll=box.scrollTop;
      const restore=new Function('box',source+'\nreturn rememberPosition(box);')(box);
      first.style.paddingTop='135px';
      restore(link);
      return {before,active:document.activeElement===link,hit:hit(),drift:next.getBoundingClientRect().top-point.top,scroll:box.scrollTop-scroll};
    },{source,remaining});
    assert.ok(r.before&&r.active,JSON.stringify(r));
    // Even a single pixel inside the content box still belongs to the first post.
    if(remaining>15)assert.equal(r.scroll,0);
    else assert.ok(r.hit&&Math.abs(r.drift)<=1,JSON.stringify(r));
  }
});
for(const width of [320,1180])for(const dir of ['ltr','rtl'])for(const mode of ['page-clipped','page-clipped-focus','nested-clipped','nested-focus-visible','ordinary','removed'])test(`Visible reader anchor ${width} ${dir} ${mode}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true});t.after(()=>p.close());const page=mode.startsWith('page');
  await p.setContent(`<!doctype html><html dir="${dir}"><style>body{margin:0;overflow-anchor:none}#outer{height:120px;width:260px;overflow:auto;overflow-anchor:none}#box{height:220px;width:260px;overflow:auto;overflow-anchor:none}article{height:50px;box-sizing:border-box}button{height:30px}</style>${page?'':'<div id="outer">'}<div id="box">${Array.from({length:12},(_,i)=>`<article data-message="row${i}"><button>Neutral ${i}</button></article>`).join('')}</div>${page?'':'<div style="height:200px"></div></div>'}<div style="height:700px"></div></html>`);
  const r=await p.evaluate(({source,mode})=>{scrollTo(0,0);const box=document.querySelector('#box'),outer=document.querySelector('#outer');box.scrollTop=100;if(outer)outer.scrollTop=mode==='ordinary'?0:100;else scrollTo(0,100);const rows=[...box.children],visible=mode==='ordinary'?rows[2]:mode==='removed'?rows[5]:rows[4],focus=mode==='page-clipped-focus'?rows[2].firstElementChild:mode==='nested-focus-visible'?rows[4].firstElementChild:null;if(focus)focus.focus({preventScroll:true});const before=visible.getBoundingClientRect().top,oldScroll=box.scrollTop,oldOuter=outer?outer.scrollTop:scrollY,requireAnchor=mode!=='page-clipped-focus'&&mode!=='nested-focus-visible';const restore=new Function('box','requireAnchor',source+'\nreturn rememberPosition(box,{requireAnchor});')(box,requireAnchor);if(mode==='ordinary')rows[1].style.height='90px';else if(mode==='removed')rows[4].remove();else rows[2].style.height='90px';restore();return{before,after:visible.getBoundingClientRect().top,oldScroll,scroll:box.scrollTop,oldOuter,outer:outer?outer.scrollTop:scrollY,focus:!focus||document.activeElement===focus};},{source,mode});
  assert.ok(r.focus&&r.oldOuter===r.outer,JSON.stringify(r));assert.equal(r.after,r.before,JSON.stringify(r));if(!['ordinary','removed','nested-focus-visible'].includes(mode))assert.equal(r.scroll-r.oldScroll,40);
});
