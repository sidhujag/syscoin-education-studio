// Test the exact pure Team Board day projection without mounting the portal.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../portal/team-board.js"),"utf8");
const helper=source.match(/const localDay=(now=>\{[\s\S]*?\n\});/);
assert.ok(helper,"exact Team Board localDay helper");
const localDay=Function("return "+helper[1])();
const seconds=iso=>Date.parse(iso)/1000;
function bounds(instant){
  const result=new URLSearchParams(localDay(seconds(instant)));
  return [Number(result.get("start")),Number(result.get("end"))];
}
for(const [zone,days] of [
  ["America/Santiago",[
    ["2027-09-04T15:00:00Z","2027-09-04T04:00:00Z","2027-09-05T04:00:00Z"],
    ["2027-09-05T15:00:00Z","2027-09-05T04:00:00Z","2027-09-06T03:00:00Z"],
    ["2027-09-06T15:00:00Z","2027-09-06T03:00:00Z","2027-09-07T03:00:00Z"]
  ]],
  ["America/New_York",[
    ["2027-03-14T15:00:00Z","2027-03-14T05:00:00Z","2027-03-15T04:00:00Z"],
    ["2027-11-07T15:00:00Z","2027-11-07T04:00:00Z","2027-11-08T05:00:00Z"]
  ]],
  ["UTC",[
    ["2027-09-05T15:00:00Z","2027-09-05T00:00:00Z","2027-09-06T00:00:00Z"]
  ]]
])test("Team Board civil-day bounds in "+zone,()=>{
  const prior=process.env.TZ;
  try{
    process.env.TZ=zone;
    for(const [instant,start,end] of days){
      const [actualStart,actualEnd]=bounds(instant);
      assert.equal(actualStart,seconds(start),instant+" local day begins at its first valid instant");
      assert.equal(actualEnd,seconds(end),instant+" local day ends at next date's first valid instant");
      assert.equal(bounds(end)[0],actualEnd,"Consecutive day windows must not overlap or leave a gap");
      assert.equal(bounds(new Date((actualEnd-1)*1000).toISOString())[0],actualStart,"Last second stays inside its own date");
    }
  }finally{if(prior==null)delete process.env.TZ;else process.env.TZ=prior;}
});
