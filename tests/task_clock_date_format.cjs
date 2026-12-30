const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");

const source=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
const relative=source.slice(source.indexOf("function relativeTime("),source.indexOf("function time("));
const options=source.match(/^const taskDateOptions=.*$/m)?.[0]||"";
const start=source.indexOf("if(mark===signature&&previous===page){");
const end=source.indexOf("let box=node(",start);
assert.ok(start>=0&&end>start&&relative.includes("toLocaleDateString"));
const loop=source.slice(start,end);
const build=Intl=>Function("Intl",options+"\n"+relative+"\nreturn {relativeTime,refresh(root,observed){const mark=0,signature=0,previous=0,page=0;"+loop+"throw Error('Not the clock-only path');}};")(Intl);
const expected=(at,now)=>{
  const date=new Date(at*1000),s=Math.max(0,now-at);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":
    s<604800?Math.floor(s/86400)+"d ago":date.toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"});
};
function fixture(values,now){
  let writes=0,queries=0;
  const rows=values.map(at=>{
    let label=expected(Number(at),now);
    return {dataset:{taskTime:String(at)},get textContent(){return label;},set textContent(value){writes++;label=value;}};
  });
  return {rows,get writes(){return writes;},get queries(){return queries;},
    root:{querySelectorAll(selector){assert.equal(selector,"time[data-task-time]");queries++;return rows;}}};
}
const defaultLocale=Intl.DateTimeFormat().resolvedOptions().locale;
test("Quiet task clock batches old date formatting, without rewriting current labels",()=>{
  let constructions=0,oldPath=0;
  const Native=Intl.DateTimeFormat,nativeDate=Date.prototype.toLocaleDateString;
  const helpers=build({DateTimeFormat:function(...args){constructions++;return new Native(...args);}});
  const now=Date.UTC(2026,10,2,3,4)/1000,old=Array.from({length:48},(_,i)=>now-86400*(8+i));
  const stamps=fixture(old,now),recent=fixture([now,now-59,now-60,now-3600,now-86400,now-604799],now);
  Date.prototype.toLocaleDateString=function(...args){oldPath++;return nativeDate.apply(this,args);};
  try{
    helpers.refresh(recent.root,now);assert.equal(constructions,0);assert.equal(oldPath,0);
    helpers.refresh(stamps.root,now);assert.deepEqual([constructions,oldPath],[1,0]);
    helpers.refresh(stamps.root,now+30);assert.equal(constructions,2);assert.equal(oldPath,0);
    helpers.refresh(stamps.root,NaN);assert.equal(constructions,2);assert.equal(stamps.queries,2);
    assert.equal(recent.writes,0);assert.equal(stamps.writes,0);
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
