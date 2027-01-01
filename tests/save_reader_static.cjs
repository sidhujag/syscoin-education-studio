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

// Drive the actual reader listeners with explicit geometry and delivery order.
async function readers(t){
  const {rememberPosition}=await ui;
  const source=require("node:fs").readFileSync(require.resolve("../portal/chat-size.js"),"utf8");
  const follow=new Function("ui","const {elementPlacement,watchReaderScroll,readablePosts,readerAtEnd,readerPositions}=ui;\nreturn "+
    source.match(/^function follow\([\s\S]*?^}/m)[0])(await ui);
  const globals={document:{},window:{},innerHeight:900,innerWidth:1180,
    getComputedStyle:()=>({overflowX:"visible",overflowY:"visible",borderTopWidth:"0",paddingTop:"0",borderBottomWidth:"0",paddingBottom:"9"}),
    ResizeObserver:class{constructor(cb){this.fire=()=>cb([]);}observe(){}unobserve(){}}};
  const prior=Object.fromEntries(Object.keys(globals).map(k=>[k,global[k]]));
  Object.assign(global,globals);t.after(()=>Object.assign(global,prior));
  return (top,thread=false)=>{
    const rect=(y,height)=>({top:y,bottom:y+height,height,left:0,right:200});
    const children=Array.from({length:40},(_,i)=>({dataset:{[thread?"threadRoot":"message"]:String(i+1)},
      getBoundingClientRect:()=>rect(45+i*75.5-top,67.5)}));
    const article=children[35],button={getClientRects:()=>[{}],matches:()=>false,
      closest:s=>s==="article"||s.includes("data-message")?article:null,
      getBoundingClientRect:()=>rect(article.getBoundingClientRect().top+15,25)};
    const writes=[],box=Object.assign(surface(),{children,clientWidth:861,clientHeight:557,clientTop:0,scrollHeight:3071,
      getClientRects:()=>[],getBoundingClientRect:()=>rect(0,box.clientHeight),contains:e=>e===box||e===button,
      closest:()=>null,matches:()=>false,querySelector:()=>children[0]});
    Object.defineProperty(box,"scrollTop",{get:()=>top,set:y=>{writes.push(y);top=Math.max(0,Math.min(y,box.scrollHeight-box.clientHeight));}});
    const observer=follow(box);
    const focus=target=>{document.activeElement=target;box.emit("focusin",{target});};
    focus(box);
    return {box,button,writes,focus,resize:observer.fire,move:y=>{top=y;},draw:delta=>{
      const restore=rememberPosition(box);box.scrollHeight+=delta;restore();
    }};
  };
}
test("Continued Page Up and wheel travel survive a width change, with or without an intervening poll",async t=>{
  const reader=await readers(t);
  for(const [key,mid,travel] of [["PageUp",92,0],["PageUp",97,84],["wheel",84,23]])for(const append of [false,true]){
    const {box,move,draw,resize,writes}=reader(106);
    if(key==="wheel")box.emit("wheel",{deltaY:-83});else box.emit("keydown",{key});
    move(mid);if(append)draw(76);box.emit("scroll");
    move(travel);box.clientWidth-=13;box.emit("scroll");resize();
    assert.equal(box.scrollTop,travel);
    assert.deepEqual(writes,[]);
  }
});
test("A redraw publishes the new end even when the retained action stays still",async t=>{
  const reader=await readers(t);
  for(const thread of [false,true])for(const [delta,step] of [[90,60],[90,150],[-27,700]])for(const early of [false,true]){
    const {box,focus,button,move,draw,resize,writes}=reader(2454,thread);
    focus(button);draw(delta);const redrawWrites=writes.slice();
    box.emit("focusout",{target:button});document.activeElement={};
    box.emit("wheel",{deltaY:step});
    const chosen=Math.min(2454+step,2514+delta);
    move(chosen);box.clientHeight-=87;if(early)box.emit("scroll");resize();
    assert.equal(box.scrollTop,chosen===2514+delta?chosen+87:chosen);
    assert.deepEqual(redrawWrites,[]);
  }
});
test("Confirmed fractional travel across the last pixel follows the tail",async t=>{
  const reader=await readers(t);
  for(const [gap,step] of [[0,-.25],[1,.25],[1.25,.5],[1.25,.25]]){
    const {box,move,draw,resize}=reader(2514-gap);
    draw(0);
    const chosen=box.scrollTop+step;
    if(step)box.emit("wheel",{deltaY:step});
    move(chosen);box.clientHeight-=87;box.emit("scroll");resize();
    assert.equal(box.scrollTop,gap-step<1?box.scrollHeight-box.clientHeight:chosen);
  }
});
test("A restored tail or replacement page becomes the basis of the next resize",async t=>{
  const reader=await readers(t);
  for(const tail of [true,false]){
    const {box,move,draw,resize}=reader(tail?2514:2454);
    if(tail)draw(-42);
    else{
      const restore=(await ui).rememberPosition(box);
      for(const row of box.children)row.dataset.message+="new";
      box.scrollHeight+=90;restore();box.emit("wheel",{deltaY:60});move(2514);
    }
    box.clientHeight-=87;resize();
    assert.equal(box.scrollTop,tail?2559:2514);
  }
});
