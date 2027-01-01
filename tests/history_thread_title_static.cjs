// Detached History label projection only, with fictional member names,
// exact thread keys and visible comparison. No conversations or navigation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const source=read("app.js"),ui=import("data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64"));
const threadTitle=source.slice(source.indexOf("function threadTitle("),source.indexOf("function loadingMessages("));
const begin=source.indexOf("  const channels=new Map();",source.indexOf("if(!historyOpen())return;",source.indexOf("let workProjection,historyProjection;")));
const end=source.indexOf("  // Only the current History projection",begin);
assert.ok(threadTitle.includes("row.thread.split")&&begin>=0&&end>begin);
const project=Function("next","chatKind","maxChats","memberName","channelDisambiguators","channelTitle","identitySuffixes","line","revealChats=false",
 threadTitle+"\n"+source.slice(begin,end)+"\nreturn presented;");
const key=n=>"member-"+n.toString(16).padStart(32,"0");
const dm=n=>"dm:"+key(n),pair=(a,b)=>"pair:"+[key(a),key(b)].sort().join(":");
const row=(thread,title)=>({thread,...(title===undefined?{}:{title}),preview:"Fictional update",created_at:1000});
const display=item=>(item.row.thread.startsWith("pair:")?"↔ ":"")+item.title;
const names=new Map([
 [key(1),"A B"],[key(2),"A\u2800B"],[key(3),"Ada & Bert"],[key(4),"Cleo"],[key(5),"Ada"],[key(6),"Bert & Cleo"],
 [key(7),"Independent"],[key(8),"Other"],[key(9),"# Shared"],[key(10),"A"],[key(11),"A\u115f"],
 [key(12),"A · Conversation "+dm(10)]
]);
async function present(threads,kind="",max=128){
 const {channelDisambiguators,channelTitle,identitySuffixes,line}=await ui;
 return project({threads},kind,max,id=>names.get(id)||"Former member",channelDisambiguators,channelTitle,identitySuffixes,line);
}
test("Legal visible direct and pair title collisions keep exact separate rows",async()=>{
 const {visibleName}=await ui;
 const rows=[row(dm(1)),row(dm(2)),row(pair(3,4)),row(pair(5,6))],out=await present(rows);
 assert.deepEqual(out.map(x=>x.row),rows);
 assert.equal(new Set(out.map(x=>visibleName(display(x)).toLowerCase())).size,rows.length);
 out.forEach(x=>{
  const marker="Conversation "+x.row.thread;
  assert.ok(x.title.includes(marker));
  // Every colliding private reader carries its already-visible History marker.
  assert.equal(x.identity,marker);
 });
 assert.deepEqual((await present(rows,"dm")).map(x=>x.identity),out.slice(0,2).map(x=>x.identity));
 assert.deepEqual((await present(rows,"pair")).map(x=>x.identity),out.slice(2).map(x=>x.identity));
 assert.deepEqual((await present(rows,"dm")).map(x=>x.title),out.slice(0,2).map(x=>x.title));
 assert.deepEqual((await present(rows,"pair")).map(x=>x.title),out.slice(2).map(x=>x.title));
 assert.deepEqual((await present(rows,"",1)).map(x=>x.title),[out[0].title]);
 const reversed=await present(rows.slice().reverse());
 assert.deepEqual(reversed.map(x=>x.title),out.slice().reverse().map(x=>x.title));
 assert.deepEqual(reversed.map(x=>x.identity),out.slice().reverse().map(x=>x.identity));
});
test("Ordinary and group captions retain existing wording and exact group identities",async()=>{
 const {channelDisambiguators,channelTitle,visibleName}=await ui;
 const rows=[row(dm(7)),row(pair(7,8)),row("group:1","Shared"),row(dm(9)),row("group:2","Other room"),row("group:3","Other room")];
 const out=await present(rows),groups=rows.filter(r=>r.thread.startsWith("group:")).map(r=>({id:r.thread.slice(6),title:r.title}));
 const labels=channelDisambiguators(groups);
 assert.equal(out[0].title,"Independent");assert.equal(out[1].title,"Independent & Other");
 assert.equal(out[0].identity,undefined);assert.equal(out[1].identity,undefined);assert.equal(out[3].identity,"Conversation "+dm(9));
 for(const x of out.filter(x=>x.row.thread.startsWith("group:"))){
  const id=x.row.thread.slice(6);
  assert.equal(x.title,channelTitle(x.row.title,id,"# ",labels.get(id)));
  assert.equal(x.identity,labels.get(id));
 }
 assert.ok(out[3].title.includes("Conversation "+dm(9)),"Private title cannot imitate the already visible group caption");
 assert.equal(new Set(out.map(x=>visibleName(display(x)).toLowerCase())).size,out.length);
});
test("Retired fallback and generated exact-marker spoof remain distinguishable",async()=>{
 const {visibleName}=await ui;
 const rows=[row(dm(10)),row(dm(11)),row(dm(12)),row(dm(13)),row(dm(14))],out=await present(rows);
 assert.equal(new Set(out.map(x=>visibleName(display(x)).toLowerCase())).size,rows.length);
 assert.ok(out[2].title.includes("Conversation "+dm(12)));
 assert.deepEqual(out.map(x=>x.identity),rows.map(x=>"Conversation "+x.thread));
 const unique=(await present([row(dm(13))]))[0];assert.equal(unique.title,"Former member");assert.equal(unique.identity,undefined);
});
