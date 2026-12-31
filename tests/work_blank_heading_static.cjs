// Detached fictional Work item headings; actual presentation and native ink.
// No app, data reads, actual work creation, contacts or activated controls.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{spawnSync}=require("node:child_process");
const {chromium,webkit}=require("playwright-core");
const root=path.join(__dirname,".."),read=f=>fs.readFileSync(path.join(root,f),"utf8");
const work=read("portal/work.js"),css=read("portal/style.css");
const ui="data:text/javascript;base64,"+Buffer.from(read("portal/ui.js")).toString("base64");
const extract=name=>{
  const match=work.match(new RegExp("^function "+name+"\\([^\\n]*\\)\\{[\\s\\S]*?^\\}","m"));
  assert.ok(match,name);return match[0];
};
const statuses=work.match(/^const labels=\{[\s\S]*?^\};/m)?.[0],marks=work.match(/^const decisionSources=new WeakMap\(\),directAskSources=new WeakMap\(\);$/m)?.[0];
assert.ok(statuses&&marks,"actual Work status and source projection definitions");
const source=[statuses,marks,extract("workStatus"),extract("initiative")].join("\n");
const titles=["\u2800","\u200b","\u115f","\u1160","Café","\u2800Café\u2800","회의"];
// Use the exact backend's generic title validator on fictional strings only.
const python=`import ast,json,re,sys,types
from pathlib import Path
root=Path(sys.argv[1])
module=types.ModuleType("title_rules")
exec(compile(ast.parse((root/"studio/text_rules.py").read_text()),"<title rules>","exec"),module.__dict__)
tree=ast.parse((root/"studio/client_dialogue.py").read_text())
defs=[n for n in tree.body if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in {"TextLengthError","clean"}]
ns={"text_rules":module,"re":re}
exec(compile(ast.Module(body=defs,type_ignores=[]),"<generic title validator>","exec"),ns)
titles=json.load(sys.stdin)
print(json.dumps({"Project":[" ".join(ns["clean"](t,125,"project title").split()) for t in titles],
                  "Case":[ns["clean"](t,120,"case title") for t in titles]}))`;
const legal=spawnSync(process.env.PYTHON||"python3",["-c",python,root],{input:JSON.stringify(titles),encoding:"utf8"});
assert.equal(legal.status,0,legal.stderr||String(legal.error||""));
const accepted=JSON.parse(legal.stdout);
test("Work blank heading witnesses pass actual generic title validation",()=>{
  assert.deepEqual(accepted,{Project:titles,Case:titles});
  assert.ok(accepted.Project.every(Boolean)&&accepted.Case.every(Boolean));
});
let browser;const engine=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
before(async()=>browser=await engine.launch(engine===chromium?{executablePath:process.env.CHROME_PATH}:{}));
after(()=>browser?.close());
for(const width of [320,1180])for(const category of ["Project","Case"])
test("Work authored heading · legally blank and ordinary "+category+" at "+width,async t=>{
  const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());
  const requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));
  await p.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+
    '\nbody{display:block;overflow:auto}#initiatives{max-width:680px;padding:0 12px;margin:0 auto}</style><section id="initiatives"></section></html>');
  const rows=accepted[category].map((title,i)=>({category,id:100+i,title,lead_id:"fictional",status:"active",updated_at:100}));
  await p.evaluate(async({ui,source,rows})=>{
    const {node,line,authoredDisplayName}=await import(ui);
    const never=()=>{throw Error("No Work action is permitted in this detached reader.");};
    const {initiative,directAskSources}=Function("node","line","authoredDisplayName","brief","contactAction","identifyAction",
      source+"\nreturn {initiative,directAskSources};")(node,line,authoredDisplayName,never,never,never);
    const list=document.querySelector("#initiatives");window.rawTitles=[];
    for(const item of rows){
      // Render only the actual current item heading and neutral status/byline.
      const card=initiative(item,{memberName:()=>"Fictional reader",elapsed:()=>"Just now",available:()=>false,
        ask:never,details:null,decide:never,coordinator:"fictional"},undefined);
      window.rawTitles.push(JSON.parse(directAskSources.get(card)));list.append(card);
    }
  },{ui,source,rows});
  const actual=await p.locator("#initiatives>.initiative").evaluateAll(cards=>cards.map(card=>({
    key:card.dataset.key,title:card.querySelector(":scope > strong").textContent})));
  assert.deepEqual(await p.evaluate(()=>rawTitles),rows);
  const accessibility=await Promise.all(rows.map((_,i)=>p.locator("#initiatives>.initiative").nth(i).ariaSnapshot()));
  const inks=[];
  // Two independently blank glyphs plus ordinary visible text provide a
  // real paint oracle. Comparing Range width alone mistakes blank cells for ink.
  for(const i of [0,1,4]){
    const target=p.locator("#initiatives>.initiative>strong").nth(i);
    const box=await target.boundingBox();
    if(!box||box.width<1||box.height<1){inks.push({i,count:0});continue;}
    await target.scrollIntoViewIfNeeded();
    const shot=()=>target.screenshot({scale:"css",animations:"disabled"});
    const shown=await shot(),saved=await target.evaluate(el=>{
      const old=el.style.getPropertyValue("-webkit-text-fill-color"),priority=el.style.getPropertyPriority("-webkit-text-fill-color");
      el.style.setProperty("-webkit-text-fill-color","transparent","important");return {old,priority};
    });
    let blank;
    try{blank=await shot();}finally{await target.evaluate((el,style)=>{
      if(style.old)el.style.setProperty("-webkit-text-fill-color",style.old,style.priority);
      else el.style.removeProperty("-webkit-text-fill-color");
    },saved);}
    const ink=await p.evaluate(async urls=>{
      const decode=async src=>{
        const image=new Image();image.src=src;await image.decode();
        const canvas=document.createElement("canvas");canvas.width=image.width;canvas.height=image.height;
        const context=canvas.getContext("2d");context.drawImage(image,0,0);
        return {w:canvas.width,h:canvas.height,p:context.getImageData(0,0,canvas.width,canvas.height).data};
      };
      const [a,b]=await Promise.all(urls.map(decode));if(a.w!==b.w||a.h!==b.h)return {sameSize:false,count:0};
      let count=0;for(let j=0;j<a.p.length;j+=4)
        if(Math.max(Math.abs(a.p[j]-b.p[j]),Math.abs(a.p[j+1]-b.p[j+1]),Math.abs(a.p[j+2]-b.p[j+2]))>=24)count++;
      return {sameSize:true,count};
    },[shown,blank].map(bytes=>"data:image/png;base64,"+bytes.toString("base64")));
    inks.push({i,...ink});
  }
  const expected=rows.map((item,i)=>({key:category+"-"+item.id,title:i<4?category+" #"+item.id:item.title}));
  console.log("WORK_VISIBLE_HEADING",JSON.stringify({width,category,engine:p.context().browser().browserType().name(),actual,accessibility,inks}));
  assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
  assert.deepEqual(actual,expected);
  for(let i=0;i<4;i++)assert.ok(accessibility[i].includes(expected[i].title),JSON.stringify(accessibility[i]));
  assert.ok(accessibility[4].includes("Café")&&accessibility[5].includes("Café")&&accessibility[6].includes("회의"));
  assert.ok(inks.every(ink=>ink.sameSize&&ink.count>0),JSON.stringify(inks));
});
