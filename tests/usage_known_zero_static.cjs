// Inert static usage label projection from fictional already-selected totals.
// Never mount the app, read a record, invoke a control, or contact a service.
const {test,before,after}=require("node:test");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {chromium}=require("playwright-core");
const portal=path.join(__dirname,"../portal");
const data=text=>"data:text/javascript;base64,"+Buffer.from(text,"utf8").toString("base64");
const read=name=>fs.readFileSync(path.join(portal,name+".js"),"utf8");
const ui=data(read("ui"));
const learning=data(read("learning").replace('from "./ui.js"','from "'+ui+'"')+"\nexport {costView};");
const oversight=data(read("oversight").replace('from "./ui.js"','from "'+ui+'"')
  .replace('from "./learning.js"','from "'+learning+'"')+"\nexport {usageCost};");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])test("Passive reports distinguish known free work from unknown prices "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});
  t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!doctype html><html lang="en"><main id="report"></main></html>');
  // Values reflect current org_outcome_costs._finish: for ordinary calls
  // all unknown makes reported_micros null, but a confirmed free subset is 0.
  // An all-pending managed task may still report a raw zero peak.
  const cases=[
    ["free","ordinary",1,0,0,0,0,"$0.00","$0.00"],
    ["mixed free","ordinary",2,1,0,0,0,"$0.00","1 unpriced · $0.00 reported"],
    ["all unpriced","ordinary",2,2,null,0,0,"Unknown","2 unpriced"],
    ["mixed priced","ordinary",2,1,500,0,0,"$0.0005","1 unpriced · $0.0005 reported"],
    ["all pending peak","tasks",2,2,0,2,0,"Unknown","2 unpriced"],
    ["publication unpriced","publication",1,1,0,0,0,"Unknown","1 unpriced"],
    ["all unallocated","publication",2,2,null,0,2,"Unknown","Shared cost split unknown"],
    ["free with unallocated","publication",2,1,0,0,1,"$0.00","Shared cost split unknown · $0.00 reported"],
    ["large exact subtotal","ordinary",2,1,"9007199254740992",0,0,"$9,007,199,254.740992","1 unpriced · $9,007,199,254.740992 reported"]
  ].map(([caseName,kind,attempts,unknown,reported_micros,pending,unallocated_attempts,expected,inspection])=>({
    caseName,kind,row:{attempts,unknown,reported_micros,pending,unallocated_attempts,outcomes:0,members:[]},expected,inspection
  }));
  const actual=await page.evaluate(async({learning,oversight,cases})=>{
    const {costView}=await import(learning),{usageCost}=await import(oversight),host=document.getElementById("report");
    return cases.map(({kind,row})=>{
      const before=JSON.stringify(row);
      host.replaceChildren(costView({[kind]:row},new Map()));
      const facts=Object.fromEntries([...host.querySelectorAll("dt")].map(n=>[n.textContent,n.nextElementSibling.textContent]));
      return {price:facts[["tasks","unscored"].includes(kind)?"Peak reports":"Reported"],attempts:facts.Attempts,
        unpriced:facts["Costs unknown"]||"",unallocated:facts["Attempts with unknown shares"]||"",
        inspection:usageCost(row),unchanged:JSON.stringify(row)===before};
    });
  },{learning,oversight,cases});
  for(const [i,c] of cases.entries())assert.deepEqual(actual[i],{
    price:c.expected,attempts:String(c.row.attempts),unpriced:String(c.row.unknown-c.row.unallocated_attempts||""),
    unallocated:String(c.row.unallocated_attempts||""),inspection:c.inspection,unchanged:true
  },c.caseName);
  assert.deepEqual(requests,[]);
});
