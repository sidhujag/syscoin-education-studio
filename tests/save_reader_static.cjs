// Listener-level replay only. The event fields describe samples recorded by
// the native browser fixture. No claim of generating trusted browser input.
const {test}=require("node:test"),assert=require("node:assert/strict");
const ui=import("../portal/ui.js");
function surface(){
  const listeners=[];
  return {addEventListener(type,fn,{signal}={}){listeners.push({type,fn,signal});},
    emit(type,event={}){for(const x of listeners)if(!x.signal?.aborted&&x.type===type)
      x.fn({type,isTrusted:true,target:this,pointerId:7,button:0,isPrimary:true,clientX:305,clientY:50,...event});}};
}
test("A delayed handoff respects a focused scrollport after thumb travel",async()=>{
  const {watchFocusedReader}=await ui;
  const prior={document:global.document,getComputedStyle:global.getComputedStyle};
  try{
    for(const kind of ["still","no travel","return","RTL return","growing content","return after growth",
      "script","held script","paused return","released before travel","anchored","content","blur","untrusted"]){
      const port=Object.assign(surface(),{clientLeft:kind==="RTL return"?10:0,clientTop:0,clientHeight:200,clientWidth:300,
        scrollHeight:900,scrollTop:120,offsetWidth:310,getBoundingClientRect:()=>({left:0,right:310,top:0})});
      global.document=Object.assign(surface(),{activeElement:port});
      global.getComputedStyle=()=>({direction:port.clientLeft?"rtl":"ltr",writingMode:"horizontal-tb",borderLeftWidth:"0",borderRightWidth:"0"});
      const reader=watchFocusedReader(port,{port});
      if(kind==="blur")port.emit("blur");
      if(!["still","script","blur"].includes(kind))
        port.emit("pointerdown",{clientX:kind==="content"?100:port.clientLeft?5:305,isTrusted:kind!=="untrusted"});
      if(!["still","no travel","blur"].includes(kind)){
        if(kind==="released before travel")document.emit("pointerup");
        if(["anchored","growing content","return after growth"].includes(kind))port.scrollHeight+=30;
        if(kind==="growing content"){port.scrollTop+=10;port.emit("scroll");}
        port.scrollTop+=30;port.emit("scroll");
        if(kind==="held script"||kind==="paused return")port.emit("scrollend");
        if(kind==="anchored")port.scrollHeight-=30;
        port.scrollTop=120;port.emit("scroll");
        if(kind==="paused return"){
          port.emit("scrollend");
          assert.equal(reader.reveal(),false,"reply while the thumb is still held");
        }
      }
      document.emit("pointerup");port.emit("scrollend");
      assert.equal(reader.reveal(),!["return","RTL return","growing content","return after growth","held script","paused return","blur"].includes(kind),kind);
      reader.close();
    }
  }finally{Object.assign(global,prior);}
});

test("Restoring a reader only corrects movement left after native anchoring",async()=>{
  const {rememberPosition,readerPositions}=await ui;
  for(const change of [-75,40])for(const native of [0,change,Math.trunc(change/2)]){
    let offset=300,shift=0,pending=0;
    const writes=[];
    const row={dataset:{message:"a"},getBoundingClientRect(){
      // Layout can apply the browser's own correction during measurement.
      offset+=pending;pending=0;
      const top=400+shift-offset;
      return {top,bottom:top+40};
    }};
    const box={clientTop:0,clientHeight:200,scrollHeight:900,children:[row],
      getClientRects:()=>[],getBoundingClientRect:()=>({top:0,bottom:200}),
      get scrollTop(){return offset;},set scrollTop(value){writes.push(value);offset=value;}};
    // A resize can clamp the reader before its scroll event arrives.
    // Its owner needs the actual post-redraw position, even without a write.
    let recorded;
    readerPositions.set(box,{save(){recorded=box.scrollTop;}});
    const restore=rememberPosition(box,{requireAnchor:true});
    shift=change;pending=native;
    restore();
    assert.deepEqual(writes,native===change?[]:[300+change],`shift ${change}, native ${native}`);
    assert.equal(row.getBoundingClientRect().top,100);
    assert.equal(recorded,300+change);
  }
});
