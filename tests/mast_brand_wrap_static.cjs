// Passive public masthead: exact authored markup and CSS, no app or activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const read=f=>fs.readFileSync(path.resolve(__dirname,"../portal",f),"utf8");
const css=["style.css","participants.css","knowledge.css","portraits.css","call-media.css","stage.css","team-board.css"].map(read).join("\n");
const index=read("index.html"),logo=fs.readFileSync(path.resolve(__dirname,"../portal/syscoin.svg")).toString("base64");
const header=index.slice(index.indexOf("<header>"),index.indexOf('<main class="shell">')).replace('src="/syscoin.svg"','src="data:image/svg+xml;base64,'+logo+'"');
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[320,180,3],[320,640,1],[390,760,3],[1180,640,1]])for(const dir of ["ltr","rtl"])for(const coarse of [false,true])test("public mast wordmark "+[width,height,scale,dir,coarse].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch:coarse,offline:true});t.after(()=>p.close());
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+header+'</html>');
 await p.evaluate(scale=>{const h=document.querySelector("header"),ns=[h,...h.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=ns.map(e=>parseFloat(getComputedStyle(e).fontSize));ns.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 await p.locator(".brand img").evaluate(e=>e.decode());
 await p.keyboard.press("Tab");
 const result=await p.locator(".brand").evaluate(b=>{
  const r=b.getBoundingClientRect(),inside=x=>x.width>0&&x.height>0&&x.left>=Math.max(0,r.left)-.5&&x.right<=Math.min(innerWidth,r.right)+.5&&x.top>=r.top-.5&&x.bottom<=r.bottom+.5;
  const hit=x=>b.contains(document.elementFromPoint(x.x+x.width/2,x.y+x.height/2));
  const words=[...b.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE&&n.textContent.trim()||n.nodeName==="B").map(n=>{
   const rr=new Range();rr.selectNodeContents(n);const lines=[...rr.getClientRects()].filter(x=>x.width>0&&x.height>0);
   return {text:n.textContent.trim(),lines:lines.length,full:lines.every(x=>inside(x)&&hit(x))};
  });
  const image=b.querySelector("img"),ir=image.getBoundingClientRect();
  return {words,image:image.naturalWidth>0&&inside(ir)&&hit(ir),focus:document.activeElement===b,ring:b.matches(":focus-visible")&&getComputedStyle(b).outlineStyle!=="none",wide:document.documentElement.scrollWidth>innerWidth,target:r.toJSON(),coarse:matchMedia("(any-pointer:coarse)").matches};
 });
 assert.deepEqual(result.words,[{text:"Syscoin",lines:1,full:true},{text:"Studio",lines:1,full:true}],JSON.stringify(result));
 assert.ok(result.image&&result.focus&&result.ring&&!result.wide,JSON.stringify(result));
 assert.equal(result.coarse,coarse);
 if(coarse)assert.ok(result.target.width>=44&&result.target.height>=44,JSON.stringify(result));
 assert.equal(await p.getByRole("link",{name:"Syscoin Studio",exact:true}).count(),1);
});
