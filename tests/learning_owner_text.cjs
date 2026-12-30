// Actual Learning forms, offline synthetic records. Every review prompt is
// dismissed; no permission, experiment or other operation is submitted.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),site="https://learning.example.invalid";
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function fixture(t,width,view){
  const p=await browser.newPage({offline:true,viewport:{width,height:760},serviceWorkers:"block"});
  const errors=[],blocked=[],prompts=[];
  p.on("pageerror",e=>errors.push(e.message));
  p.on("dialog",async e=>{prompts.push(e.message());await e.dismiss();});
  t.after(async()=>{try{assert.deepEqual(await p.evaluate(()=>posts),[]);assert.deepEqual(errors,[]);assert.deepEqual(blocked,[]);}finally{await p.close();}});
  await p.route("**/*",r=>{
    const u=new URL(r.request().url());
    if(u.origin===site&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:
      fs.readFileSync(root+"/index.html","utf8").replace('<script type="module" src="/app.js"></script>',"")});
    if(u.origin===site&&/^\/(learning|ui)\.js$|^\/[a-z-]+\.css$|^\/syscoin\.svg$/.test(u.pathname))
      return r.fulfill({path:root+u.pathname});
    blocked.push(u.href);return r.abort();
  });
  await p.goto(site+"/");
  await p.evaluate(async view=>{
    const {learningPanel}=await import("/learning.js"),now=1800000000;
    const roster=[{id:"eng",name:"Fictional researcher",role:"Engineer",rank:"manager",simulated:false}];
    const item={id:7,revision:2,title:"Fictional study",lead_id:"eng",hypothesis:"Compare two cohorts",
      metric:"Complete sample",unit:"attempts",subject:"Synthetic notes",source:"owner",status:"running",
      start:now-86400,end:now+86400,minimum:25,baseline:{numerator:2,denominator:8},observed:{numerator:6,denominator:10,missing:2},
      spend_micros:null,threshold:5,direction:"up",verified:false,stop_rule:"Stop on errors",cost_per_success_micros:null,
      reviewers:[],conflicts:[],simulated:false};
    const data={now,roster,scope:"fiction",actions:["service_read"],service_members:["eng"],
      studies:[item,{...item,id:8,title:"Fictional completed study",status:"kept",decision:"adopt",verified:true}],
      grants:[],targets:[{action:"service_read",target:"fixture",label:"Fictional service",minimum_micros:0}],outcomes:[]};
    window.posts=[];
    window.panel=learningPanel({api:async(op,body)=>{
      if(op!=="learning"||body){posts.push([op,body]);throw Error("Unexpected write");}
      return structuredClone(data);
    },expires:()=>Date.now()+120000,members:()=>new Map(roster.map(r=>[r.id,r])),owner:()=>true,
      ask:()=>{},reviewSharing:()=>{},sharingState:()=>null});
    panel.update(view,{enabled:true,explicit:true});
    document.getElementById("workspace").hidden=false;document.getElementById("team").hidden=true;
    document.getElementById(view).hidden=false;if(view==="activity")document.getElementById("work-tools").hidden=false;
    document.getElementById(view==="activity"?"experiments":"permissions").open=true;
  },view);
  const insert=async(input,value)=>{
    await input.focus();await input.selectText();await p.keyboard.insertText(value);
    return input.inputValue();
  };
  const prompt=async button=>{
    assert.ok(await button.isEnabled());
    const at=prompts.length,event=p.waitForEvent("dialog");
    await button.click();
    const dialog=await event;
    assert.equal(prompts.length,at+1);
    return dialog.message();
  };
  const reject=async(input,button,value,expected)=>{
    assert.equal(await insert(input,value),value,"Never truncate the owner's unsubmitted text");
    const hint=p.locator("#"+await input.getAttribute("aria-describedby"));
    assert.equal(await input.getAttribute("aria-invalid"),"true");
    assert.equal(await hint.textContent(),expected);assert.ok(await hint.isVisible());
    assert.ok(await button.isDisabled());
    const prior=prompts.length;
    await input.press("Enter");
    await button.evaluate(e=>e.click()); // Native disabled controls cannot review.
    assert.equal(prompts.length,prior);
    assert.equal(await input.inputValue(),value);
  };
  return {p,insert,prompt,reject,prompts};
}
const astral=String.fromCodePoint(0x20000);
const bounded=(limit,tail)=>"\ufeff"+astral.repeat(limit-[...tail].length-1)+tail;
const padded=value=>"\u00a0"+value+"\u0085";
for(const width of [320,1180])test("Learning permission preserves exact evidence and correction text "+width,async t=>{
  const {p,insert,prompt,reject,prompts}=await fixture(t,width,"settings"),form=p.locator("#service-permission");
  await form.locator(":scope > summary").click();
  await form.locator("[name=target]").selectOption("0");await form.locator("[name=actor]").fill("eng");
  await form.locator("[data-member=eng]").click();
  const evidence=form.locator("[name=evidence]"),remedy=form.locator("[name=remedy]"),review=form.getByRole("button",{name:"Review permission",exact:true});
  const proof=bounded(240," ONLY after independent review."),correction=bounded(240," Undo the synthetic change only.");
  const proofRaw=padded(proof),correctionRaw=padded(correction);
  const actual=await insert(evidence,proofRaw),fix=await insert(remedy,correctionRaw);
  const preview=await prompt(review);
  console.log("LEARNING_PERMISSION_TEXT",JSON.stringify({width,expected:[...proofRaw].length,evidence:[...actual].length,remedy:[...fix].length,exactEvidence:preview.includes(proof),exactCorrection:preview.includes(correction)}));
  assert.equal(actual,proofRaw);assert.equal(fix,correctionRaw);
  assert.ok(preview.includes("Evidence · "+proof));assert.ok(preview.includes("Correction · "+correction));
  assert.equal(await evidence.getAttribute("aria-invalid"),null);
  assert.equal(await remedy.getAttribute("aria-invalid"),null);
  // A pasted oversized interior whitespace run must be kept and rejected,
  // not scanned by the old quadratic edge expression or silently clipped.
  await reject(evidence,review,"A"+" ".repeat(50000)+"B","Use up to 240 characters.");
  assert.equal(await insert(evidence,proofRaw),proofRaw);
  for(const [field,value] of [[evidence,proof],[remedy,correction]]){
    await reject(field,review,value+"X","Use up to 240 characters.");
    for(const control of ["\u000b","\u000c"])await reject(field,review,control+"Synthetic text","Use plain text.");
    // An unpaired surrogate cannot be generated with ordinary native typing;
    // check the actual input event/validator boundary without URL encoding.
    await field.evaluate(e=>{e.value=String.fromCharCode(0xd800)+"Synthetic";e.dispatchEvent(new Event("input",{bubbles:true}));});
    assert.equal(await field.getAttribute("aria-invalid"),"true");assert.ok(await review.isDisabled());
    assert.equal(await insert(field,padded("Revisión 東京")),"\u00a0Revisión 東京\u0085");
    assert.equal(await field.getAttribute("aria-invalid"),null);
  }
  const ordinary=await prompt(review);
  assert.ok(ordinary.includes("Evidence · Revisión 東京"));assert.ok(ordinary.includes("Correction · Revisión 東京"));
  assert.equal(prompts.length,2);
});
for(const width of [320,1180])for(const kind of ["stop","withdraw"])test("Learning exact "+kind+" reason before review "+width,async t=>{
  const {p,insert,prompt,reject,prompts}=await fixture(t,width,"activity"),scope=p.locator("#experiments");
  const title=kind==="stop"?"Fictional study":"Fictional completed study",action=kind==="stop"?"Stop experiment":"Withdraw result";
  const card=scope.locator('details[data-study-id="'+(kind==="stop"?7:8)+'"]');
  assert.ok((await card.locator(":scope > summary").textContent()).includes(title));
  await card.locator(":scope > summary").click();await card.locator("summary").filter({hasText:action}).click();
  const reason=card.getByLabel(kind==="stop"?"Reason for stopping":"Reason for withdrawal"),review=card.getByRole("button",{name:action,exact:true});
  const value=bounded(500," STOP only the overlapping cohort."),raw=padded(value);
  const actual=await insert(reason,raw),preview=await prompt(review);
  console.log("LEARNING_REASON_TEXT",JSON.stringify({width,kind,expected:[...raw].length,actual:[...actual].length,exact:preview.includes(value)}));
  assert.equal(actual,raw);assert.ok(preview.includes(value));
  assert.equal(await reason.getAttribute("aria-invalid"),null);
  await reject(reason,review,"A"+" ".repeat(50000)+"B","Use up to 500 characters.");
  await reject(reason,review,value+"X","Use up to 500 characters.");
  await reject(reason,review,"Synthetic\u000b reason","Use plain text.");
  await reason.evaluate(e=>{e.value="Synthetic"+String.fromCharCode(0xdc00);e.dispatchEvent(new Event("input",{bubbles:true}));});
  assert.equal(await reason.getAttribute("aria-invalid"),"true");assert.ok(await review.isDisabled());
  await insert(reason,padded("Revisión 東京"));
  assert.equal(await reason.getAttribute("aria-invalid"),null);
  assert.ok((await prompt(review)).includes("Revisión 東京"));assert.equal(prompts.length,2);
});
