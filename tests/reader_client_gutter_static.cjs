// Neutral native clip geometry only, including a classic RTL scrollbar.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{chromium,webkit}=require('playwright-core');
const ui=fs.readFileSync(path.join(__dirname,'../portal/ui.js'),'utf8'),fn=n=>ui.match(new RegExp('(?:export )?function '+n+'\\([\\s\\S]*?\\n}'))?.[0]?.replace('export ','')||'';
const source=['readerClientLeft','readerBounds','fullyInReader','elementPlacement'].map(fn).join('\n');
let browser;const useW=process.env.STUDIO_STATIC_WEBKIT==='1';
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const dir of ['ltr','rtl'])for(const border of [0,1.5,2])for(const mode of ['default','none','thin','classic'])test(`Reader client edges ${width} ${dir} ${border} ${mode}`,async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true});t.after(()=>p.close());
 const rule=mode==='classic'?'.port::-webkit-scrollbar{width:16px;height:16px}.port::-webkit-scrollbar-thumb{background:#777}':mode==='default'?'':'.port{scrollbar-width:'+mode+'}';
 await p.setContent(`<!doctype html><style>.port{position:relative;width:220.5px;height:180px;margin:20px;overflow:scroll;direction:${dir};border:${border}px solid black}.t{position:absolute;width:18px;height:30px;top:30px;padding:0;border:0;background:red}.left{left:0}.right{right:0}.clipped{left:-8px;top:80px}.fill{height:600px}${rule}</style><div class="port"><div class="fill"></div><button class="t left">L</button><button class="t right">R</button><button class="t clipped">P</button></div>`);
 const result=await p.evaluate(source=>{const get=new Function(source+'\nreturn {readerBounds,fullyInReader,elementPlacement};')(),port=document.querySelector('.port');return [...port.querySelectorAll('button')].map(e=>{const r=e.getBoundingClientRect(),hit=[r.left+1,r.right-1].every(x=>document.elementFromPoint(x,r.top+5)===e);return {full:get.elementPlacement(e).full,reader:get.fullyInReader(e,port),hit};});},source);
 assert.deepEqual(result.map(x=>x.hit),[true,true,false],JSON.stringify(result));
 for(const r of result)assert.ok(r.full===r.hit&&r.reader===r.hit,JSON.stringify(result));
});
