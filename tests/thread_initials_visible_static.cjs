// Neutral display-only fixture: exact shared glyph helpers and thread-face
// construction, fictional strings and actual CSS; no app, API or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const {chromium}=require("playwright-core");
const root=path.resolve(__dirname,".."),source=name=>fs.readFileSync(path.join(root,"portal",name),"utf8");
const ui=source("ui.js"),chat=source("chat.js");
const helpers=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarHue")).replace(/^export /gm,"")+
  "\n"+ui.slice(ui.indexOf("export const visibleName="),ui.indexOf("// Reserve complete rendered labels")).replace(/^export /gm,"")+
  "\n"+ui.match(/^export const memberDisplayName=.*$/m)[0].replace("export ","")+
  "\n"+(chat.match(/function initials\(name\)\{[\s\S]*?\n}/)?.[0]||"");
const construction=chat.match(/const face=node\("span","thread-face",[^;]+;/)[0];
const projection=helpers+"\nreturn (label,node)=>{const who='fiction',author=()=>label;"+construction+"return face;};";
const cases=[
  ["Amber","A"],["amber","a"],["Amber Birch","AB"],["amber Birch","aB"],["ßa","ß"],["漢字","漢"],
  ["\u200bAmber","A"],["\u2800Amber","A"],["\u200b \u2800 Amber","A"],
  ["\u200bAmber \u2800Birch","AB"],["amber \u200b Birch","aB"],["Amber \u2800","A"],
  ["\u2800amber","a"],["",""],["   ",""],["\u2800","\u2800"],["\u200b \u2800","\u200b\u2800"]
];
for(const fallback of [false,true])test("compact glyphs preserve spelling and skip invisible prefix; fallback="+fallback,()=>{
  const render=Function("Intl",projection)(fallback?{}:Intl);
  for(const [name,expected] of cases)assert.equal(render(name,(tag,cls,text)=>text),expected,JSON.stringify(name));
  for(const [name,expected] of [["E\u0301cole",fallback?"E":"E\u0301"],["👩‍💻 Birch",fallback?"👩B":"👩‍💻B"],["♥️",fallback?"♥":"♥️"]])
    assert.equal(render(name,(tag,cls,text)=>text),expected);
});

test("actual compact face paints the same glyph as its visible spelling",async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROME_PATH});
  try{
    const page=await browser.newPage({viewport:{width:320,height:200},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
    const requests=[];await page.route("**/*",route=>{requests.push(route.request().url());return route.abort()});
    await page.setContent('<!doctype html><style>'+["style.css","portraits.css"].map(source).join("\n")+'</style><div class="thread-faces" aria-hidden="true"></div>');
    await page.evaluate(({projection})=>{
      const root=document.querySelector(".thread-faces"),render=Function("Intl",projection)(Intl);
      window.paint=label=>{root.replaceChildren(render(label,(tag,cls,text)=>{const n=document.createElement(tag);n.className=cls;n.textContent=text;return n;}));};
    },{projection});
    for(const scale of [1,2,3])for(const [literal,plain] of [["\u200bAmber","Amber"],["\u2800amber","amber"],["\u200bAmber \u2800Birch","Amber Birch"]]){
      const capture=async(label,hide=false)=>{
        await page.evaluate(({label,scale,hide})=>{paint(label);const face=document.querySelector(".thread-face");face.style.fontSize=10*scale+"px";if(hide)face.style.color="transparent"},{label,scale,hide});
        return "data:image/png;base64,"+(await page.locator(".thread-face").screenshot({animations:"disabled"})).toString("base64");
      };
      const clean=await capture(plain),blank=await capture(plain,true),actual=await capture(literal);
      const changes=await page.evaluate(async ([clean,blank,actual])=>{
        const decode=async uri=>{const im=new Image();im.src=uri;await im.decode();const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};};
        const [a,b,c]=await Promise.all([clean,blank,actual].map(decode));
        const diff=(x,y)=>{if(x.w!==y.w||x.h!==y.h)return Infinity;let count=0;for(let i=0;i<x.data.length;i+=4)if(Math.max(...[0,1,2].map(j=>Math.abs(x.data[i+j]-y.data[i+j])))>=32)count++;return count;};
        return {ink:diff(a,b),mismatch:diff(a,c)};
      },[clean,blank,actual]);
      assert.ok(changes.ink>0&&Number.isFinite(changes.ink),"visible spelling must paint glyph ink");
      assert.equal(changes.mismatch,0,JSON.stringify({scale,literal,changes}));
    }
    assert.deepEqual(requests,[]);
  }finally{await browser.close();}
});
