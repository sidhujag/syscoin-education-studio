// Inert Study fact projection of fictional already-selected aggregate records.
// No app, search, actual study, operations, activated controls or requests.
const {test,before,after}=require("node:test");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {chromium}=require("playwright-core");
const portal=path.join(__dirname,"../portal");
const data=text=>"data:text/javascript;base64,"+Buffer.from(text,"utf8").toString("base64");
const read=name=>fs.readFileSync(path.join(portal,name+".js"),"utf8");
const ui=data(read("ui")),learning=data(read("learning").replace('from "./ui.js"','from "'+ui+'"')+"\nexport {study,quantityFormatter};");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])test("Passive Study distinguishes unassessed target from an actual miss "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});
  t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html lang="en"><main id="report"></main></html>');
  // Current org_learning._report explicitly returns null target judgment for
  // running, proposed, inconclusive and stopped studies. A measured change
  // may still be available before the criterion can be evaluated.
  const now=1800000000,base={id:7,revision:1,title:"Fictional educational comparison",
    lead_id:"fictional",hypothesis:"Compare two local samples",subject:"Reference exercise",
    metric:"question_resolution",unit:"questions",source:"owner",start:now-86400,end:now+86400,
    minimum:10,baseline:{numerator:2,denominator:10,missing:0},threshold:20,direction:"up",verified:false,
    simulated:false,spend_micros:null,cost_per_success_micros:null,stop_rule:"Stop on errors"};
  const rows=[
    ["running",7,10,50,null,"+50 percentage points · target not assessed"],
    ["running",2,10,0,null,"0 percentage points · target not assessed"],
    ["inconclusive",1,2,30,null,"+30 percentage points · target not assessed"],
    ["stopped",6,10,40,null,"+40 percentage points · target not assessed"],
    ["review",7,10,50,true,"+50 percentage points · target met"],
    ["review",1,10,-10,false,"-10 percentage points · target missed"],
    ["review",2,10,0,false,"0 percentage points · target missed"],
    ["proposed",0,0,null,null,null]
  ].map(([status,numerator,denominator,change_pp,meets_threshold,expected],i)=>({
    item:{...base,id:base.id+i,status,observed:{numerator,denominator,missing:0},change_pp,meets_threshold,
      ...(status==="stopped"?{decision:"stop"}:{})},expected
  }));
  const actual=await page.evaluate(async({learning,rows,now})=>{
    const {study,quantityFormatter}=await import(learning),host=document.getElementById("report");
    const never=()=>{throw Error("A static Study control must not be activated.");};
    const quantity=quantityFormatter();
    return rows.map(({item})=>{
      const before=JSON.stringify(item);
      host.replaceChildren(study(item,new Map(),never,never,()=>now,quantity));
      const facts=Object.fromEntries([...host.querySelectorAll("dt")].map(n=>[n.textContent,n.nextElementSibling.textContent]));
      return {change:Object.hasOwn(facts,"Change")?facts.Change:null,baseline:facts.Baseline,
        unchanged:before===JSON.stringify(item)};
    });
  },{learning,rows,now});
  for(const [i,row] of rows.entries()){
    assert.deepEqual(actual[i],{change:row.expected,baseline:"2 of 10 (20%)",unchanged:true},row.item.status);
  }
  assert.deepEqual(requests,[]);
});
