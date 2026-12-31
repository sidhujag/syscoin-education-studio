const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const source=fs.readFileSync(path.join(__dirname,"../portal/stage.js"),"utf8");
const a=source.indexOf("function live(container,name,read,retireFocus){"),b=source.indexOf("// WebKit does not implicitly",a);
assert.ok(a>=0&&b>a);
const build=Function("document","performance","setTimeout","clearTimeout","createImageBitmap","view",`
  ${source.slice(a,b)}
  return live;
`);
const micro=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
function fixture(hidden=false){
  let now=0,next=0,decodes=0,draws=0,closed=0,ownedRetirements=0;
  const pending=[],timers=new Map();
  const later=(fn,delay)=>{let id=++next;timers.set(id,{id,fn,at:now+delay});return id;};
  const cancel=id=>timers.delete(id);
  async function advance(ms){
    const end=now+ms;
    for(;;){
      const task=[...timers.values()].filter(x=>x.at<=end).sort((x,y)=>x.at-y.at||x.id-y.id)[0];
      if(!task)break;
      now=task.at;timers.delete(task.id);task.fn();await micro();
    }
    now=end;await micro();
  }
  // Only inert visual elements and deferred fictional frame requests.
  const document=new EventTarget();
  document.hidden=hidden;document.hasFocus=()=>false;
  const container={firstChild:null,replaceChildren(first){this.firstChild=first;}};
  document.createElement=tag=>({tag,textContent:"",setAttribute(){},
    getContext:()=>({drawImage(){draws++;}})});
  const decoded=()=>{decodes++;return Promise.resolve({width:1280,height:720,close(){closed++;}});};
  const view=canvas=>({canvas,contains(){return false;}});
  const live=build(document,{now:()=>now},later,cancel,decoded,view);
  const read=signal=>{
    const result=Promise.withResolvers();
    pending.push({signal,...result});
    return result.promise;
  };
  const close=live(container,"Fictional member",read,()=>{ownedRetirements++;});
  const visibility=value=>{document.hidden=value;document.dispatchEvent(new Event("visibilitychange"));};
  const frame=Buffer.from("synthetic frame","utf8").toString("base64");
  async function settle(index,value={frame}){pending[index].resolve(value);await micro();}
  async function reject(index,error){pending[index].reject(error);await micro();}
  async function finish(){close();for(const p of pending)p.resolve({frame:null});await micro();}
  return {pending,container,advance,jump:ms=>{now+=ms;},visibility,settle,reject,close,finish,stats:()=>({decodes,draws,closed,ownedRetirements})};
}
test("A hidden screen starts no frame queries, resumes visible cadence, and parks again",async()=>{
  const f=fixture(true);
  try{
    let consumed=0;
    for(let i=0;i<10;i++){
      while(consumed<f.pending.length)await f.settle(consumed++);
      await f.advance(200);
    }
    assert.equal(f.pending.length,0,"Opening an invisible canvas cannot justify a remote frame query.");
    f.visibility(false);assert.equal(f.pending.length,1);
    await f.settle(0);assert.deepEqual(f.stats(),{decodes:1,draws:1,closed:1,ownedRetirements:0});
    await f.advance(199);assert.equal(f.pending.length,1);
    await f.advance(1);assert.equal(f.pending.length,2);
    await f.settle(1);f.visibility(true);
    // A suspended tab may resume before its scheduled expiry callback.
    f.jump(3000);f.visibility(false);assert.equal(f.pending.length,3);
    assert.equal(f.container.firstChild.textContent,"Screen paused.");
    await f.settle(2);assert.deepEqual(f.stats(),{decodes:3,draws:3,closed:3,ownedRetirements:0});
  }finally{await f.finish();}
});
test("An in-flight unseen frame is not decoded and returning visibility never starts a duplicate",async()=>{
  const f=fixture(false);
  try{
    assert.equal(f.pending.length,1);
    f.visibility(true);await f.advance(250);
    assert.equal(f.pending[0].signal.aborted,false,"The existing live frame query may settle without replacing the call.");
    await f.settle(0);
    assert.deepEqual(f.stats(),{decodes:0,draws:0,closed:0,ownedRetirements:0});
    await f.advance(2000);assert.equal(f.pending.length,1);
    f.visibility(false);assert.equal(f.pending.length,2);
    f.visibility(true);f.visibility(false);assert.equal(f.pending.length,2,"Returning during the active query does not duplicate it.");
    await f.settle(1);assert.equal(f.stats().draws,1);
    await f.advance(200);assert.equal(f.pending.length,3);
  }finally{await f.finish();}
});
test("A terminal denial or closed screen cannot restart on a later visibility transition",async()=>{
  const f=fixture(false);
  try{
    await f.reject(0,Object.assign(Error("Synthetic denied"),{status:403}));
    assert.equal(f.container.firstChild.textContent,"Screen unavailable.");
    f.visibility(true);f.visibility(false);await f.advance(1000);
    assert.equal(f.pending.length,1);
  }finally{await f.finish();}
  const closed=fixture(false);
  try{
    closed.close();assert.equal(closed.pending[0].signal.aborted,true);
    closed.visibility(true);closed.visibility(false);
    await closed.settle(0);await closed.advance(3000);
    assert.equal(closed.pending.length,1);assert.equal(closed.stats().decodes,0);
  }finally{await closed.finish();}
});

test("Visibility resumes no earlier than the exact transient read deadline",async()=>{
  const f=fixture(false);
  try{
    await f.reject(0,Object.assign(Error("Synthetic rate limit"),{status:429}));
    assert.match(f.container.firstChild.textContent,/Reconnecting/);
    await f.advance(500);f.visibility(true);
    await f.advance(250);f.visibility(false);f.visibility(true);f.visibility(false);
    assert.equal(f.pending.length,1);
    await f.advance(249);assert.equal(f.pending.length,1);
    await f.advance(1);assert.equal(f.pending.length,2);
    f.visibility(true);await f.reject(1,Object.assign(Error("Synthetic unavailable"),{status:503}));
    await f.advance(1000);assert.equal(f.pending.length,2);
    f.visibility(false);await f.advance(999);assert.equal(f.pending.length,2);
    await f.advance(1);assert.equal(f.pending.length,3);
    await f.settle(2);assert.equal(f.stats().draws,1);
    await f.advance(199);assert.equal(f.pending.length,3);
    await f.advance(1);assert.equal(f.pending.length,4);
    await f.reject(3,Object.assign(Error("Synthetic denied"),{status:403}));
    f.visibility(true);await f.advance(6000);f.visibility(false);
    assert.equal(f.pending.length,4);
    assert.equal(f.container.firstChild.textContent,"Screen unavailable.");
  }finally{await f.finish();}
});

test("A hidden late timeout retries once only when its deadline and visibility agree",async()=>{
  const f=fixture(false);
  try{
    f.visibility(true);await f.reject(0,Object.assign(Error("Synthetic timeout"),{status:408}));
    await f.advance(2000);assert.equal(f.pending.length,1);
    f.visibility(false);assert.equal(f.pending.length,2);
    f.visibility(true);f.visibility(false);assert.equal(f.pending.length,2);
    await f.settle(1);assert.equal(f.stats().draws,1);
    await f.advance(200);assert.equal(f.pending.length,3);
    f.close();assert.equal(f.pending[2].signal.aborted,true);
    f.visibility(true);f.visibility(false);await f.advance(6000);assert.equal(f.pending.length,3);
  }finally{await f.finish();}
});
