// Detached ordinary prose only. Execute the exact pure paragraph helper, not the app.
const {before,after,test}=require("node:test"),fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.resolve(__dirname,"../portal",name),"utf8");
const css=read("style.css")+"\n"+read("apps.css");
const helper=read("apps.js").match(/  function articleParagraph\(value\)\{[\s\S]*?\n  \}/)[0];
const nodeSource=read("ui.js").match(/export function node\(tag, cls, value\) \{[\s\S]*?\n\}/)[0].replace("export ","");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const texts=[
  "Fictional  sample begins.\nשלום 42!  مرحبا 27!\n日本語の例と  English text.\nFinal  sample.",
  "\n  Alpha  \n\nשלום 42!  مرحبا 27!\n\n  Omega  \n",
  "\tIndented sample\n  שלום 42!\tمرحبا 27!\n日本語の例と  English text.\nFinal  sample.",
  "English sample.\nשלום 42!\nمرحبا 27!\n  Final sample.  ",
  "Only one ordinary line.","\n","","A\r\nשלום 42!\r\nB","A\u2028שלום 42!\u2029B","A\n   \nB\n\n"
];
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const font of ["","DejaVu Sans"])
test("Static article literal lines "+[width,dir,font||"default"].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:1100},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><main class="ap-panel" style="height:1100px"><div class="ap-scroll" style="grid-row:3"><div class="ap-content"><div class="ap-result"><article class="ap-article"></article></div></div></div></main></html>');
  const results=await p.evaluate(async({texts,font,helper,nodeSource})=>{
    const make=Function(nodeSource+"\n"+helper+"\nreturn {articleParagraph,node};")(),article=document.querySelector(".ap-article");
    const collect=e=>{
      const map=[],walk=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);let n,offset=0;
      while(n=walk.nextNode())if(n.length){map.push({n,start:offset,end:offset+n.length});offset+=n.length;}
      const point=i=>{const x=map.find(a=>a.end>=i)||map.at(-1);return x&&[x.n,i-x.start];};
      const select=(a,b)=>{const x=point(a),y=point(b),s=getSelection();if(x&&y)s.setBaseAndExtent(y[0],y[1],x[0],x[1]);const copied=s.toString();s.removeAllRanges();return copied;};
      const r=e.getBoundingClientRect();
      return {text:e.textContent,full:select(0,offset),partial:offset>2?select(1,offset-1):"",height:r.height};
    };
    const results=[];
    for(const text of texts){
      const plain=make.node("p","",text),actual=make.articleParagraph(text);
      for(const node of [plain,actual])if(font)node.style.fontFamily=font;
      article.replaceChildren(plain);await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));const base=collect(plain);
      article.replaceChildren(actual);await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));const candidate=collect(actual);
      const spans=[...actual.querySelectorAll(":scope > .ap-prose-line")].map(e=>({text:e.textContent,dir:e.dir}));
      results.push({text,base,candidate,spans});
    }
    return results;
  },{texts,font,helper,nodeSource});
  for(const {text,base,candidate,spans} of results){
    assert.equal(candidate.text,text);assert.equal(candidate.full,base.full);assert.equal(candidate.partial,base.partial);
    assert.equal(candidate.height,base.height,"Keep ordinary authored line height, including empty lines");
    assert.deepEqual(spans,text.split("\n").filter(Boolean).map(text=>({text,dir:"auto"})));
  }
  assert.deepEqual(requests,[]);
});
