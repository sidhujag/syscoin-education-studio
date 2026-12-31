const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/app.js"),"utf8");
const a=source.indexOf("function portalStream(){"),b=source.indexOf("const stream=portalStream();",a);
assert.ok(a>=0&&b>a);
const build=Function("WebSocket","Date","setTimeout","clearTimeout","dispatch","readOwner","readParticipant",`
  const location={protocol:"https:",host:"fixture.invalid"},document={hidden:false};
  let session={realtime:true,expires_at:3000000000},retired=false,busy=false,tick=true,selected="",channels=false;
  let chatSequence=0,shownSequence=0;
  const owner=()=>!channels,channelsOnly=()=>channels,readJSON=JSON.parse;
  const currentSession=()=>true,useSession=user=>{session=user;},signedOut=()=>{retired=true;};
  const refresh=(user,overview=false)=>dispatch(user,overview),readChat=user=>readOwner(user);
  const participant={refresh:readParticipant};
  ${source.slice(a,b)}
  const stream=portalStream();
  return {stream,set:(key,value)=>{
    switch(key){case "tick":tick=value;break;case "busy":busy=value;break;
    case "selected":selected=value;break;case "channels":channels=value;break;}
  }};
`);
const micro=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
function fixture(){
  let now=1800000000000,next=0,inFlight=0,max=0,ownerReads=0,participantReads=0;
  const timers=new Map(),sockets=[],reads=[];
  function later(fn,delay){const id=++next;timers.set(id,{id,at:now+delay,fn});return id;}
  function cancel(id){timers.delete(id);}
  async function advance(ms){
    const end=now+ms;
    for(;;){
      const task=[...timers.values()].filter(x=>x.at<=end).sort((x,y)=>x.at-y.at||x.id-y.id)[0];
      if(!task)break;
      now=task.at;timers.delete(task.id);task.fn();await micro();
    }
    now=end;await micro();
  }
  class Socket{
    static OPEN=1;
    constructor(url){assert.equal(url,"wss://fixture.invalid/api/studio?op=stream");this.readyState=1;this.sent=[];sockets.push(this);}
    close(){this.readyState=3;}
    send(raw){const packet=JSON.parse(raw);this.sent.push(packet);}
    receive(data){return this.onmessage({data:JSON.stringify(data)});}
  }
  const dispatch=(user,overview)=>{
    if(!overview)return Promise.resolve();
    inFlight++;max=Math.max(inFlight,max);
    const d=Promise.withResolvers();
    const value=d.promise.finally(()=>inFlight--);
    reads.push({settle:()=>d.resolve()});
    return value;
  };
  const {stream,set}=build(Socket,{now:()=>now},later,cancel,dispatch,()=>{ownerReads++;},()=>{participantReads++;});
  async function open(){
    stream.start();const socket=sockets.at(-1),welcoming=socket.receive({type:"ready"});
    const frame=socket.sent.at(-1);assert.equal(frame.op,"session");
    await socket.receive({type:"reply",id:frame.id,status:200,data:{realtime:true,expires_at:3000000000}});
    await welcoming;assert.equal(stream.live(),true);return socket;
  }
  async function settle(i){reads[i].settle();await micro();}
  async function finish(){stream.stop();for(const read of reads)read.settle();await micro();}
  return {stream,set,open,advance,reads,settle,finish,max:()=>max,ownerReads:()=>ownerReads,participantReads:()=>participantReads};
}
test("Live Work hints never overlap a slow snapshot and retain one fresh follow-up",async()=>{
  const f=fixture(),socket=await f.open(),hint=()=>socket.receive({type:"changed",area:"work"});
  try{
    await hint();await f.advance(400);assert.equal(f.reads.length,1);
    for(let i=0;i<5;i++){await hint();await f.advance(700);}
    assert.equal(f.reads.length,1,"The currently authorized overview must settle without being superseded by another hint.");
    assert.equal(f.max(),1);
    await f.settle(0);await f.advance(399);assert.equal(f.reads.length,1);
    await f.advance(1);assert.equal(f.reads.length,2,"One queued refresh retains all newer hints.");
    await hint();await hint();await f.advance(900);assert.equal(f.reads.length,2);
    await f.settle(1);await f.advance(400);assert.equal(f.reads.length,3);
    await f.settle(2);await f.advance(1500);assert.equal(f.reads.length,3);assert.equal(f.max(),1);
  }finally{await f.finish();}
});
test("An accepted full refresh and a replaced socket remain authoritative",async()=>{
  const f=fixture();
  try{
    let socket=await f.open(),hint=()=>socket.receive({type:"changed",area:"work"});
    f.set("tick",false);await hint();await f.advance(1200);assert.equal(f.reads.length,0);
    f.set("tick",true);await f.advance(400);assert.equal(f.reads.length,1);
    await hint();
    f.stream.stop();socket=await f.open();
    await f.settle(0);await f.advance(1200);assert.equal(f.reads.length,1,"A stale socket cannot carry its queued work into the replacement.");
    await hint();await f.advance(400);assert.equal(f.reads.length,2);
    await f.settle(1);await f.advance(800);assert.equal(f.reads.length,2);
  }finally{await f.finish();}
});
test("Current-chat and participant-only hints keep their existing read routes",async()=>{
  const f=fixture();
  try{
    const socket=await f.open();f.set("selected","fictional-member");
    await socket.receive({type:"changed",area:"chat"});await f.advance(60);
    assert.equal(f.ownerReads(),1);assert.equal(f.reads.length,0);
    await socket.receive({type:"changed",area:"work"});await f.advance(400);
    assert.equal(f.ownerReads(),1);assert.equal(f.reads.length,1);await f.settle(0);
    f.set("channels",true);await socket.receive({type:"changed",area:"work"});await f.advance(500);
    assert.equal(f.participantReads(),1);assert.equal(f.reads.length,1);
  }finally{await f.finish();}
});
