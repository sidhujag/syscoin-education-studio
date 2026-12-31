// Detached current member directory presentation, fictional names/roles only.
// Exact display helper and CSS; no mounted workspace, requests or activation.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.resolve(__dirname,"../portal",name),"utf8");
const ui=read("ui.js"),source=read("participants.js"),portraits=read("portraits.js");
const css=["style.css","participants.css","portraits.css"].map(read).join("\n");
const extract=(s,a,b)=>{const start=s.indexOf(a),end=s.indexOf(b,start);assert.ok(start>=0&&end>start,[a,b].join(" "));return s.slice(start,end)};
const fn=(s,name)=>{const m=new RegExp("^(?:export )?function "+name+"\\(", "m").exec(s),end=s.indexOf("\n}",m.index);assert.ok(end>m.index,name);return s.slice(m.index,end+2).replace(/^export /,"");};
const declaration=name=>{const m=new RegExp("^export const "+name+"=[\\s\\S]*?;\\n","m").exec(ui);assert.ok(m,name);return m[0].replace(/^export /,"")};
const fields=[
 declaration("visibleName"),declaration("memberDisplayName"),declaration("line"),
 extract(ui,"const displaySegmenter=","// Roster labels are display text.").replaceAll("export ",""),
 fn(ui,"node"),fn(ui,"setMemberName"),fn(ui,"identitySuffixes"),withReaderClientLeft(ui,fn(ui,"elementPlacement")),
 fn(ui,"button").replace("function button(","function baseButton("),
 fn(source,"button"),fn(source,"face"),fn(portraits,"paintPortrait"),
 extract(source,"  function memberLabels(","  // The default directory labels"),
 extract(source,"  function memberButton(","  function taskButton("),
].join("\n");
const rows=[
 {id:"fictional-a",name:"Alex",role:"Lead Agent"},
 {id:"fictional-b",name:"Alex Lead",role:"Agent"},
 {id:"fictional-c",name:"Avery",role:"Engineer"},
 {id:"fictional-d",name:"École",role:"Writer"},
 {id:"fictional-e",name:"E\u0301cole",role:"Writer"},
];
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const width of [320,1180])for(const dir of ["ltr","rtl"])test("Participant role and name boundary AX witness "+width+" "+dir,async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main id="participant-home"><div class="ph-space"><aside class="ph-sidebar"><div class="ph-list"></div></aside></div></main></html>');
 const script='const owner={id:"owner",name:"Owner"},overview={members:'+JSON.stringify(rows)+'};\n'+
   'window.activations=0;function inspect(){window.activations++;throw Error("Unexpected activation");}'+
   'function info(){throw Error("Unexpected reader action");}function portraitStyle(){throw Error("Unexpected portrait");}\n'+
   fields+'\nconst directoryNames=memberLabels();window.exactLabels=[...directoryNames];window.placement=elementPlacement;for(const person of overview.members)document.querySelector(".ph-list").append(memberButton(person));';
 await p.addScriptTag({content:script});
 const controls=p.locator(".ph-list button");
 const shape=await controls.evaluateAll(es=>es.map(e=>{
   const strong=e.querySelector("strong"),role=e.querySelector("small"),a=strong.getBoundingClientRect(),b=role.getBoundingClientRect();
   const rects=[strong,role].flatMap(el=>{const q=new Range();q.selectNodeContents(el);return [...q.getClientRects()]}).filter(r=>r.width>0&&r.height>0);
   const placement=window.placement(e),clip=placement.clip;
   return {anchor:e.dataset.anchor,tag:e.tagName,type:e.type,explicit:e.getAttribute("aria-label"),name:strong.textContent,role:role.textContent,distinctLines:b.top>=a.bottom-1,
     rendered:rects.length>=2&&rects.every(r=>r.left>=clip.left-.5&&r.right<=clip.right+.5&&r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))};
 }));
 assert.deepEqual(shape.map(r=>[r.anchor,r.name]),rows.map(r=>["member:"+r.id,r.name]));
 for(const [i,r] of rows.entries())assert.equal(shape[i].role,r.role+(i>=3?" · "+r.id:""));
 assert.ok(shape.every(r=>r.tag==="BUTTON"&&r.type==="button"&&r.distinctLines&&r.rendered),JSON.stringify(shape));
 const snapshots=await Promise.all((await controls.all()).map(e=>e.ariaSnapshot()));
 const collision=await p.getByRole("button",{name:"Alex Lead Agent",exact:true}).count();
 const ordinary=await p.getByRole("button",{name:"Avery",exact:true}).count();
 const names=new Map(await p.evaluate(()=>exactLabels));
 const actual=[];
 for(const row of rows){
   const expected=names.get(row.id).label;
   assert.equal(await p.getByRole("button",{name:expected,exact:true}).count(),1);
   assert.equal(await p.locator('[data-anchor="member:'+row.id+'"]').getAttribute("aria-description"),row.role);
 }
 if(!useWebKit){
   const cdp=await p.context().newCDPSession(p);
   try{
     const {root}=await cdp.send("DOM.getDocument");
     const {nodeIds}=await cdp.send("DOM.querySelectorAll",{nodeId:root.nodeId,selector:".ph-list button"});
     for(const [i,nodeId] of nodeIds.entries()){
       const {nodes}=await cdp.send("Accessibility.getPartialAXTree",{nodeId,fetchRelatives:false});
       const ax=nodes.find(n=>n.role?.value==="button");
       actual.push({name:ax?.name?.value,role:ax?.description?.value});
       assert.equal(ax?.name?.value,names.get(rows[i].id).label);
       assert.equal(ax?.description?.value,rows[i].role);
     }
   }finally{await cdp.detach();}
 }
 console.log("PARTICIPANT_ROLE_AX",JSON.stringify({width,dir,shape,snapshots,names:[...names],collision,ordinary,actual}));
 assert.equal(ordinary,1);
 await controls.nth(0).focus();await p.keyboard.press("Tab");
 assert.ok(await controls.nth(1).evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 await p.keyboard.press("Shift+Tab");
 assert.ok(await controls.nth(0).evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 assert.equal(await p.evaluate(()=>activations),0);assert.deepEqual(requests,[]);
 assert.equal(collision,0,"Native member names preserve the name/role boundary");
});
