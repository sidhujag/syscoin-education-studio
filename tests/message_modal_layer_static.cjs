// Detached native message layer containment regression. No product handlers, requests,
// submission, media or real records; source markup and styles only.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),html=read("index.html"),css=read("style.css");
const extract=id=>{
 const start=html.indexOf('<dialog id="'+id+'"'),end=html.indexOf("</dialog>",start);
 assert.ok(start>=0&&end>start,id);return html.slice(start,end+9);
};
const shell=read("apps-shell.js"),groups=read("groups.js"),edits=read("message-edits.js"),chat=read("chat.js");
for(const [source,literal] of [[shell,'prior.inert=true'],[shell,'prior.inert=false'],[groups,'dialog.showModal();'],[edits,'showLayer(s);field.focus();'],[edits,'showLayer(s);history.scrollTop=0;'],[edits,'active=null;s.historyReader?.close();draft.reset();\n    closeLayer(s);'],[chat,'node("button","edit-action","Edit message")'],[chat,'node("button","correction-reference edit-history","Edited")']])assert.ok(source.includes(literal),literal);
const helperStart=edits.indexOf("  function showLayer(s){"),helperEnd=edits.indexOf("  function close(restore=",helperStart);
assert.ok(helperStart>=0&&helperEnd>helperStart);
const layerSource=edits.slice(helperStart,helperEnd);
const useW=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[320,180,1],[320,180,2],[1180,640,1],[1180,640,2]])for(const dir of ["ltr","rtl"])for(const topId of ["group-picker","message-edit","message-history"])
test("Detached nested modal boundary "+[width,height,scale,dir,topId].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,reducedMotion:"reduce",serviceWorkers:"block"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 const priorId=topId==="group-picker"?"chat-history":"detail";
 // Use only these actual source dialog siblings. No referenced resources.
 const markup=[extract(priorId),extract(topId)].join("").replace(/\s+src="[^"]*"/g,"");
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><body>'+markup+'</body></html>');
 await p.evaluate(({topId,priorId,scale,layerSource})=>{
   const prior=document.getElementById(priorId),top=document.getElementById(topId);
   const make=(tag,text,cls)=>{const e=document.createElement(tag);e.textContent=text;if(cls)e.className=cls;if(tag==="button")e.type="button";return e;};
   let opener,field;
   if(priorId==="detail"){
     prior.dataset.side="";document.getElementById("person").textContent="Fictional conversation";
     document.getElementById("sector").textContent="Neutral sample";
     document.getElementById("chat").hidden=false;
     const log=document.getElementById("messages"),article=make("article","","mine"),head=make("div","","message-head");
     opener=make("button",topId==="message-edit"?"Edit message":"Edited",topId==="message-edit"?"edit-action":"correction-reference edit-history");opener.id="fixture-opener";
     head.append(make("strong","Sample reader"),opener);article.append(head,make("div","Fictional local text.","bubble"));log.append(article);
     field=document.getElementById("draft");field.value="Fictional local draft";field.setSelectionRange(3,9,"backward");
   }else{
     opener=document.getElementById("new-group");
     document.getElementById("conversations").append(make("button","Fictional conversation","lineitem"));
   }
   if(topId==="group-picker"){
     document.getElementById("group-name").value="Fictional name";
     const list=document.getElementById("group-people"),label=make("label","Sample member"),check=document.createElement("input");check.type="checkbox";label.prepend(check);list.append(label);
     document.getElementById("group-save").type="button";
   }else if(topId==="message-edit"){
     document.getElementById("edit-body").value="Fictional edited text";document.getElementById("edit-save").disabled=false;document.getElementById("edit-save").type="button";
   }else{
     document.getElementById("edit-versions").append(make("p","Current fictional version."));
     document.getElementById("versions-more").hidden=false;
   }
   const scales=[...document.querySelectorAll("dialog,dialog *")].filter(e=>e instanceof HTMLElement);
   const sizes=scales.map(e=>parseFloat(getComputedStyle(e).fontSize));
   if(scale!==1)scales.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
   const layer=Function(layerSource+"\nreturn {showLayer,closeLayer};")();
   const visit={log:priorId==="detail"?document.getElementById("messages"):prior,modal:top};
   window.fixture={prior,top,opener,field,actions:[],layer,visit};
   document.addEventListener("click",e=>{fixture.actions.push(e.target.id);e.preventDefault();},true);
   document.addEventListener("submit",e=>{fixture.actions.push("submit");e.preventDefault();},true);
 },{topId,priorId,scale,layerSource});
 const reports=[];
 for(const cover of [false,true]){
   await p.evaluate(({cover,topId})=>{
     const {prior,top,opener,field,layer,visit}=fixture;prior.showModal();opener.focus();
     if(field)field.setSelectionRange(3,9,"backward");
     if(document.activeElement!==opener)throw Error("Underlying opener not focused");
     // Native exact product display helper for Edit and History. Group
     // picker remains the existing unrelated modal control.
     if(topId==="group-picker"){top.showModal();if(cover)prior.inert=true;}
     else{
       if(cover)prior.inert=true;
       layer.showLayer(visit);
       if(!prior.inert)throw Error("Message layer did not cover prior dialog");
       if(cover&&visit.covered)throw Error("Previously inert prior must not be owned");
     }
     if(topId==="group-picker")document.getElementById("group-name").focus();
     if(topId==="message-edit")document.getElementById("edit-body").focus();
   },{cover,topId});
   const sample=()=>p.evaluate(()=>{
     const {prior,top}=fixture,e=document.activeElement;if(e===document.body)return {body:true,top:top.matches(":modal")};
     const r=e.getBoundingClientRect(),d=top.getBoundingClientRect(),layer=e.closest("dialog"),hit=r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
     const aperture=Math.min(innerHeight,d.bottom)-Math.max(0,d.top);
     return {id:e.id||e.className||e.tagName,layer:layer?.id,underlying:prior.contains(e),top:top.matches(":modal"),keyboard:e.matches(":focus-visible"),hit,
       fit:r.height<=aperture+.5,full:r.top>=Math.max(0,d.top)-.5&&r.bottom<=Math.min(innerHeight,d.bottom)+.5&&r.left>=0&&r.right<=innerWidth};
   });
   const first=await sample();assert.equal(first.layer,topId);
   if(!cover)await p.evaluate(()=>{const {top,visit,layer}=fixture;top.oncancel=e=>{e.preventDefault();if(top.id==="group-picker")top.close();else layer.closeLayer(visit);};});
   const visits=[];
   // Start from actual autofocus/explicit field. Reverse and forward enough
   // to traverse each boundary more than once; body/chrome is not a leak.
   for(const key of ["Shift+Tab","Tab"])for(let i=0;i<12;i++){
     await p.keyboard.press(key);
     visits.push({key,...await sample()});
   }
   const topVisits=visits.filter(v=>v.layer===topId);
   const escape=visits.filter(v=>v.underlying||v.layer&&v.layer!==topId);
   if(!cover){await p.keyboard.press("Escape");await p.waitForFunction(()=>!fixture.top.open);}
   const returnState=await p.evaluate(cover=>{
     const {prior,top,opener,field,layer,visit}=fixture;
     if(cover){if(top.id==="group-picker"){prior.inert=false;top.close();}
       else layer.closeLayer(visit);}
     top.oncancel=null;
     const stillInert=prior.inert;
     if(cover&&top.id!=="group-picker")prior.inert=false;
     const result={stillInert,nativeReturn:document.activeElement===opener,active:document.activeElement.id,
       selection:field?[field.value,field.selectionStart,field.selectionEnd,field.selectionDirection]:null};
     prior.close();return result;
   },cover);
   reports.push({cover,first,visits,escape,distinctTop:[...new Set(topVisits.map(v=>v.id))],returnState,
     fittingClipped:topVisits.filter(v=>v.fit&&(!v.full||!v.hit))});
 }
 console.log("NATIVE_MODAL_BOUNDARY",JSON.stringify({width,height,scale,dir,topId,engine:browser.browserType().name(),reports}));
 assert.deepEqual(await p.evaluate(()=>fixture.actions),[]);
 assert.ok(reports.every(r=>r.distinctTop.length>=2),"Native traversal must actually visit multiple top controls");
 for(const r of reports){
   assert.ok(r.visits.every(v=>v.top),"Top modal remained open throughout native traversal");
   assert.deepEqual(r.returnState.selection,priorId==="detail"?["Fictional local draft",3,9,"backward"]:null);
   assert.equal(r.returnState.stillInert,r.cover&&priorId==="detail","Only fixture-owned prior inert state persists");
   if(!r.cover||priorId==="chat-history")assert.ok(r.returnState.nativeReturn,"Native opener return remains intact");
 }
 // Keep comparative evidence before failing. Native restoration is checked
 // separately from confinement: this fixture has no app recovery handlers.
 assert.ok(reports[1].escape.length===0,"Preexisting inert or independent group control must contain native focus");
 assert.ok(reports[0].escape.length===0,"Actual product layer escaped to an underlying modal control");
});
