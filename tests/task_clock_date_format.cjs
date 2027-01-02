const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");

const source=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
const relative=source.slice(source.indexOf("function relativeTime("),source.indexOf("function time("));
const options=source.slice(source.indexOf("const taskDateOptions="),source.indexOf("function relativeTime("));
const start=source.indexOf("if(mark===signature&&previous===page){");
const end=source.indexOf("let box=node(",start);
assert.ok(start>=0&&end>start&&relative.includes("toLocaleDateString"));
const loop=source.slice(start,end);
// The same formatting oracle also exercises the shared passive Text splice
// when present. Extract only that exact helper; no UI startup is evaluated.
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const shared=ui.match(/^export function spliceSelectedText\([\s\S]*?^}/m)?.[0].replace(/^export /,"")||"";
const build=(Intl,focused=true)=>{let selectionQueries=0;const result=Function("Intl","document","Node",shared+"\n"+options+"\n"+relative+"\nlet clockFormat;return {relativeTime,captureFormat(){if(typeof taskClockFormatter==='function')clockFormat=JSON.stringify(taskClockFormatter().resolvedOptions());},refresh(root,observed,m=null){const mark=0,signature=0,previous=0,page=0;"+loop+"throw Error('Not the clock-only path');}};")(Intl,{hasFocus:()=>focused,getSelection(){selectionQueries++;return null;}},{TEXT_NODE:3});return {...result,selectionQueries:()=>selectionQueries};};
const expected=(at,now)=>{
  const date=new Date(at*1000),s=Math.max(0,now-at);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":
    s<604800?Math.floor(s/86400)+"d ago":date.toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"});
};
function fixture(values,now){
  let writes=0,queries=0,titleWrites=0;
  const rows=values.map(at=>{
    let label=expected(Number(at),now),title=new Date(Number(at)*1000).toLocaleString();
    return {dataset:{taskTime:String(at)},firstChild:{nodeType:3,get data(){return label;},replaceData(start,count,value){writes++;label=label.slice(0,start)+value+label.slice(start+count);}},get textContent(){return label;},set textContent(value){writes++;label=value;},
      get title(){return title;},set title(value){titleWrites++;title=value;}};
  });
  return {rows,get writes(){return writes;},get queries(){return queries;},get titleWrites(){return titleWrites;},
    root:{querySelectorAll(selector){assert.equal(selector,"time[data-task-time]");queries++;return rows;}}};
}
const defaultLocale=Intl.DateTimeFormat().resolvedOptions().locale;
test("Quiet task clock batches old date formatting, without rewriting current labels",()=>{
  let constructions=0,oldPath=0;
  const Native=Intl.DateTimeFormat,nativeDate=Date.prototype.toLocaleDateString;
  const helpers=build({DateTimeFormat:function(...args){constructions++;return new Native(...args);}});
  const now=Date.UTC(2026,10,2,3,4)/1000,old=Array.from({length:48},(_,i)=>now-86400*(8+i));
  const stamps=fixture(old,now),recent=fixture([now,now-59,now-60,now-3600,now-86400,now-604799],now);
  helpers.captureFormat();constructions=0;
  Date.prototype.toLocaleDateString=function(...args){oldPath++;return nativeDate.apply(this,args);};
  try{
    helpers.refresh(recent.root,now);assert.equal(constructions,1);assert.equal(oldPath,0);
    helpers.refresh(stamps.root,now);assert.deepEqual([constructions,oldPath],[3,0]);
    helpers.refresh(stamps.root,now+30);assert.equal(constructions,5);assert.equal(oldPath,0);
    helpers.refresh(stamps.root,NaN);assert.equal(constructions,5);assert.equal(stamps.queries,2);
    assert.equal(recent.writes,0);assert.equal(stamps.writes,0);
    assert.equal(recent.titleWrites,0);assert.equal(stamps.titleWrites,0);
    assert.equal(helpers.selectionQueries(),0);
  }finally{Date.prototype.toLocaleDateString=nativeDate;}
  assert.deepEqual(stamps.rows.map(row=>row.textContent),old.map(at=>expected(at,now)));
});

test("Clock dates retain native locale and time zone, exact thresholds and invalid-date behavior",()=>{
  const prior=process.env.TZ,helpers=build(Intl);
  // Local midnight and both DST transitions in different hemispheres.
  const now=Date.UTC(2026,11,30,1,5)/1000;
  const old=[Date.UTC(2026,2,8,4,59),Date.UTC(2026,2,8,7,1),Date.UTC(2026,10,1,4,59),
    Date.UTC(2026,10,1,6,1),Date.UTC(2026,3,5,1,59),Date.UTC(2026,8,27,2,1)].map(v=>v/1000);
  const values=[now+60,now,now-59,now-60,now-3599,now-3600,now-86399,now-86400,now-604799,now-604800,
    ...old,0,-1,NaN,Infinity,-Infinity,8640000000001,-8640000000001];
  assert.equal(helpers.relativeTime.length,2);
  try{
    for(const zone of ["UTC","America/New_York","Pacific/Auckland","Asia/Kathmandu"]){
      process.env.TZ=zone;
      const stamps=fixture(values,now-8),labels=values.map(at=>expected(at,now));
      helpers.refresh(stamps.root,now);
      assert.deepEqual(stamps.rows.map(r=>r.textContent),labels,zone+" "+defaultLocale);
      assert.deepEqual(values.map(at=>helpers.relativeTime(at,now)),labels);
      const writes=stamps.writes;helpers.refresh(stamps.root,now);assert.equal(stamps.writes,writes);
    }
    const crossing=now-604799,stamp=fixture([crossing],now);
    helpers.refresh(stamp.root,now+1);
    assert.equal(stamp.rows[0].textContent,expected(crossing,now+1));assert.equal(stamp.writes,1);
  }finally{if(prior==null)delete process.env.TZ;else process.env.TZ=prior;}
});

test("A Work clock-only refresh keeps visible dates and precise tooltip times in the same current timezone",()=>{
  const prior=process.env.TZ,helpers=build(Intl);
  const now=Date.UTC(2026,11,31,0,0)/1000;
  const values=[Date.UTC(2026,11,3,1,15)/1000,now-120];
  try{
    process.env.TZ="UTC";helpers.captureFormat();
    const stamps=fixture(values,now);
    const original=stamps.rows.map(row=>row.title);
    process.env.TZ="America/New_York";helpers.refresh(stamps.root,now);
    assert.deepEqual(stamps.rows.map(row=>row.textContent),values.map(at=>expected(at,now)));
    assert.deepEqual(stamps.rows.map(row=>row.title),values.map(at=>new Date(at*1000).toLocaleString()));
    assert.notDeepEqual(stamps.rows.map(row=>row.title),original);
    assert.equal(stamps.writes,1,"Only the historical calendar date changes");
    assert.equal(stamps.titleWrites,2,"Both exact timestamps change");
    assert.equal(helpers.selectionQueries(),1);
    helpers.refresh(stamps.root,now);
    assert.equal(stamps.writes,1);assert.equal(stamps.titleWrites,2);assert.equal(helpers.selectionQueries(),1);
    process.env.TZ="UTC";helpers.refresh(stamps.root,now);
    assert.deepEqual(stamps.rows.map(row=>row.title),original);
    assert.equal(stamps.writes,2);assert.equal(stamps.titleWrites,4);assert.equal(helpers.selectionQueries(),2);
    // Absolute tooltip-only formatting does not sample native selection.
    const recent=fixture([now-120],now);
    process.env.TZ="Asia/Kathmandu";helpers.refresh(recent.root,now);
    assert.equal(recent.writes,0);assert.equal(recent.titleWrites,1);assert.equal(helpers.selectionQueries(),2);
    helpers.refresh(recent.root,now);assert.equal(recent.writes,0);assert.equal(recent.titleWrites,1);assert.equal(helpers.selectionQueries(),2);
  }finally{if(prior==null)delete process.env.TZ;else process.env.TZ=prior;}
});

test("A linked discussion refresh without an observed clock updates absolute message stamps only on a local format change",()=>{
  const prior=process.env.TZ,helpers=build(Intl);
  const values=[Date.UTC(2026,11,3,1,15)/1000,Date.UTC(2026,11,3,7,20)/1000];
  let writes=0,queries=0,partialWrites=0,wholeWrites=0;
  try{
    process.env.TZ="UTC";helpers.captureFormat();
    const rows=values.map(at=>{
      let label=new Date(at*1000).toLocaleString();
      return {dataset:{discussionTime:String(at)},firstChild:{nodeType:3,get data(){return label;},replaceData(start,count,value){writes++;partialWrites++;label=label.slice(0,start)+value+label.slice(start+count);}},get textContent(){return label;},set textContent(value){writes++;wholeWrites++;label=value;}};
    });
    const root={querySelectorAll(selector){assert.equal(selector,"[data-discussion-time]");queries++;return rows;}};
    const original=rows.map(row=>row.textContent),oldText=rows.map(row=>row.firstChild);
    helpers.refresh(root,undefined,true);
    assert.equal(queries,0);assert.equal(writes,0);assert.equal(helpers.selectionQueries(),0);
    process.env.TZ="America/New_York";helpers.refresh(root,undefined,true);
    assert.deepEqual(rows.map(row=>row.textContent),values.map(at=>new Date(at*1000).toLocaleString()));
    assert.equal(queries,1);assert.equal(writes,2);assert.equal(helpers.selectionQueries(),1);assert.equal(partialWrites,2);assert.equal(wholeWrites,0);
    helpers.refresh(root,undefined,true);
    assert.equal(queries,1);assert.equal(writes,2);assert.equal(helpers.selectionQueries(),1);assert.equal(partialWrites,2);assert.equal(wholeWrites,0);
    process.env.TZ="UTC";helpers.refresh(root,undefined,true);
    assert.deepEqual(rows.map(row=>row.textContent),original);
    assert.equal(queries,2);assert.equal(writes,4);assert.equal(helpers.selectionQueries(),2);assert.equal(partialWrites,4);assert.equal(wholeWrites,0);
    assert.deepEqual(rows.map(row=>row.firstChild),oldText);
    helpers.refresh(root,undefined,true);assert.equal(queries,2);assert.equal(writes,4);assert.equal(helpers.selectionQueries(),2);
    console.log("LINKED_CLOCK_QUERY_COST",JSON.stringify({stamps:2,changedTextWrites:2,partialWrites,wholeWrites,selectionQueries:2,equalQueries:0,equalWrites:0}));
  }finally{if(prior==null)delete process.env.TZ;else process.env.TZ=prior;}
});

test("A visible-unfocused Work clock batch samples selection once for genuine visible Text changes",()=>{
 const h=build(Intl,false),now=Date.UTC(2026,11,30,1,5)/1000,r=fixture([now-59,now-3599],now),old=r.rows.map(t=>t.firstChild);
 h.captureFormat();h.refresh(r.root,now);assert.equal(h.selectionQueries(),0);assert.equal(r.writes,0);
 h.refresh(r.root,now+1);assert.equal(r.writes,2);assert.equal(h.selectionQueries(),1);assert.deepEqual(r.rows.map(t=>t.firstChild),old);
 for(let i=0;i<20;i++)h.refresh(r.root,now+1);assert.equal(r.writes,2);assert.equal(h.selectionQueries(),1);
});
test("A visible-unfocused linked absolute clock refresh samples selection once and equal local format stays quiet",()=>{
 const prior=process.env.TZ,h=build(Intl,false),stamps=[Date.UTC(2026,11,3,1,15)/1000,Date.UTC(2026,11,3,7,20)/1000];
 let writes=0;
 try{
  process.env.TZ="UTC";h.captureFormat();
  const rows=stamps.map(at=>{let label=new Date(at*1000).toLocaleString();return {dataset:{discussionTime:String(at)},firstChild:{nodeType:3,get data(){return label},replaceData(start,n,value){writes++;label=label.slice(0,start)+value+label.slice(start+n);}},get textContent(){return label},set textContent(v){throw Error("Mounted clock must retain exact Text");}}});
  const old=rows.map(r=>r.firstChild),root={querySelectorAll(q){assert.equal(q,"[data-discussion-time]");return rows}};
  h.refresh(root,undefined,true);assert.equal(writes,0);assert.equal(h.selectionQueries(),0);
  process.env.TZ="Asia/Kathmandu";h.refresh(root,undefined,true);assert.equal(writes,2);assert.equal(h.selectionQueries(),1);assert.deepEqual(rows.map(r=>r.firstChild),old);
  assert.deepEqual(rows.map(r=>r.textContent),stamps.map(at=>new Date(at*1000).toLocaleString()));
  for(let i=0;i<20;i++)h.refresh(root,undefined,true);assert.equal(writes,2);assert.equal(h.selectionQueries(),1);
 }finally{if(prior==null)delete process.env.TZ;else process.env.TZ=prior;}
});
