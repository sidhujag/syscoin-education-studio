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
  return (top,thread=false,buttonRow=35)=>{
    const rect=(y,height)=>({top:y,bottom:y+height,height,left:0,right:200});
    const children=Array.from({length:40},(_,i)=>({dataset:{[thread?"threadRoot":"message"]:String(i+1)},
      getBoundingClientRect:()=>rect(45+i*75.5-top,67.5)}));
    const article=children[buttonRow],button={getClientRects:()=>[{}],matches:()=>false,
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
test("A poll before resize observer delivery keeps End across a mobile viewport shrink",async t=>{
  const reader=await readers(t);
  for(const thread of [false,true]){
    const {box,draw,resize}=reader(2514,thread);
    box.clientWidth=288;box.clientHeight=591;box.scrollHeight=4771;resize();
    box.emit("keyup",{key:"End"});
    assert.equal(box.scrollTop,4180);
    box.clientHeight=391;draw(0);resize();
    assert.equal(box.scrollTop,4380);
  }
});
test("Polling before the desktop body cap catches up keeps the latest post visible",async t=>{
  const reader=await readers(t);
  const {box,draw,resize}=reader(2514);
  box.clientHeight=399;box.scrollHeight=3055;resize();
  assert.equal(box.scrollTop,2656);
  box.clientHeight=382;box.scrollHeight=3071;draw(0);resize();
  assert.equal(box.scrollTop,2689);
  box.clientHeight=557;resize();
  assert.equal(box.scrollTop,2514);
});
test("A poll during padding restoration keeps the same row and offset after growth above",async t=>{
  const reader=await readers(t);
  const {box,draw,resize}=reader(2068);
  let shift=0;
  for(const row of box.children.slice(1)){
    const rect=row.getBoundingClientRect;
    row.getBoundingClientRect=()=>{const r=rect();return {...r,top:r.top+shift,bottom:r.bottom+shift};};
  }
  const position=()=>box.children[27].getBoundingClientRect().top;
  assert.equal(position(),15.5);
  const restore=(await ui).rememberPosition(box);
  shift=96;box.scrollHeight+=96;restore();
  assert.equal(box.scrollTop,2164);
  shift-=12;box.clientHeight=399;box.scrollHeight-=16;resize();
  assert.equal(box.scrollTop,2152);
  shift+=12;box.clientHeight=382;box.scrollHeight+=16;draw(0);resize();
  assert.equal(position(),15.5);
  box.clientHeight=557;resize();
  assert.equal(position(),15.5);
});
test("A taller reader needs no scroll write at the native clamp",async t=>{
  const reader=await readers(t);
  for(const thread of [false,true])for(const early of [true,false])for(const gap of [0,1,20,117]){
    const {box,move,resize,draw,writes}=reader(2514,thread);
    if(thread)box.emit("keydown",{key:"PageUp"});else box.emit("wheel",{deltaY:-20});
    if(gap){move(2514-gap);box.emit("scroll");}
    box.clientHeight+=158;move(2356);
    if(early)box.emit("scroll");
    resize();draw(0);
    assert.deepEqual(writes,[]);
    box.clientHeight-=158;resize();
    assert.equal(box.scrollTop,2514-gap);
  }
});
test("A direct scroll after a shrink supersedes latest before a poll",async t=>{
  const reader=await readers(t);
  for(const thread of [false,true])for(const early of [false,true])for(const step of [-20,12]){
    const {box,move,draw,resize}=reader(2514,thread);
    box.clientHeight-=64;move(2514+step);
    if(early)box.emit("scroll");
    draw(90);resize();
    assert.equal(box.scrollTop,2514+step);
  }
});
test("Travel visible at passive input survives a clamp before scroll delivery",async t=>{
  const reader=await readers(t);
  for(const thread of [false,true])for(const early of [true,false])for(const gap of [1,20,117])for(const touch of [false,true]){
    const {box,move,resize,draw}=reader(2514,thread);
    if(touch)box.emit("touchstart",{touches:[{clientY:60}]});
    move(2514-gap);
    if(touch)box.emit("touchmove",{touches:[{clientY:60+gap}]});
    else box.emit("wheel",{deltaY:-gap});
    box.clientHeight+=158;move(2356);
    if(early)box.emit("scroll");
    resize();draw(0);
    box.clientHeight-=158;resize();
    assert.equal(box.scrollTop,2514-gap);
  }
});
test("A resize alone cannot reclaim a scrolled-away action, but a new visible choice can",async t=>{
  const reader=await readers(t);
  for(const thread of [false,true])for(const passive of [false,true])
  for(const poll of [false,true])for(const newer of [false,true]){
    const {box,button,move,focus,draw,resize}=reader(2514,thread,39);
    button.popoverTargetElement={};
    button.matches=s=>s==="button,a[href]";
    const bounds=()=>button.getBoundingClientRect();
    const height=h=>{
      global.innerHeight=box.clientHeight=h;
      move(Math.min(box.scrollTop,box.scrollHeight-h));
      resize();
    };
    height(557);focus(button);
    assert.ok(bounds().bottom<=box.clientHeight);
    if(passive)move(2421);
    box.emit("wheel",{deltaY:-93});
    if(!passive){move(2421);box.emit("scroll");}
    assert.ok(bounds().top>=box.clientHeight);
    height(741);box.emit("scroll");
    assert.ok(bounds().bottom<=box.clientHeight);
    if(poll){draw(130);draw(0);}
    if(newer){
      box.emit("wheel",{deltaY:-1});move(box.scrollTop-1);box.emit("scroll");
      assert.ok(bounds().bottom<=box.clientHeight);
    }
    const minimum=Math.ceil(bounds().bottom+box.scrollTop-557);
    height(557);
    assert.equal(document.activeElement,button);
    assert.equal(box.scrollTop,newer?minimum:2421);
    assert.equal(bounds().bottom<=box.clientHeight,newer);
  }
});
test("Returning focus to a replacement preserves a held row until a new Tab or End",async t=>{
  const reader=await readers(t),{rememberPosition}=await ui;
  document.body={};
  for(const choice of ["passive","Tab before","Tab after","End"]){
    const {box,button,move,focus,resize}=reader(2514,false,39);
    const height=h=>{
      global.innerHeight=box.clientHeight=h;
      move(Math.min(box.scrollTop,box.scrollHeight-h));resize();
    };
    const blur=target=>{box.emit("focusout",{target});document.activeElement=document.body;};
    const tab=target=>{blur(target);focus(target);box.emit("keyup",{key:"Tab",target});};
    height(557);focus(button);
    box.emit("wheel",{deltaY:-93});move(2421);box.emit("scroll");
    assert.ok(button.getBoundingClientRect().top>=box.clientHeight);
    height(741);box.emit("scroll");
    assert.ok(button.getBoundingClientRect().bottom<=box.clientHeight);
    if(choice==="Tab before")tab(button);
    const restore=rememberPosition(box);
    blur(button);
    const next={...button,focus(){focus(next);}};
    box.contains=target=>target===box||target===next;
    restore(next);
    if(document.activeElement===document.body)next.focus({preventScroll:true});
    assert.equal(document.activeElement,next);
    if(choice==="Tab after")tab(next);
    if(choice==="End"){blur(next);focus(box);box.emit("keydown",{key:"End"});box.emit("keyup",{key:"End"});}
    height(557);
    assert.equal(document.activeElement,choice==="End"?box:next);
    if(choice==="passive")assert.equal(box.scrollTop,2421);
    else if(choice==="End")assert.equal(box.scrollTop,2514);
    else assert.ok(next.getBoundingClientRect().bottom<=box.clientHeight);
  }
});

test("End on the focused log chooses latest during earlier travel and a resize",async t=>{
  const reader=await readers(t);
  for(const thread of [false,true])for(const first of [false,true]){
    const {box,move,resize,draw}=reader(2068,thread);
    box.emit("keydown",{key:"PageUp"});move(2057);box.emit("scroll");
    box.emit("wheel",{deltaY:-240});
    const shrink=()=>{box.clientHeight=399;box.scrollHeight=3055;};
    if(first)shrink();
    let handled=false;
    box.emit("keydown",{key:"End",cancelable:true,preventDefault(){handled=true;}});
    assert.ok(handled);
    assert.equal(box.scrollTop,box.scrollHeight-box.clientHeight);
    if(!first)shrink();
    resize();draw(76);
    assert.equal(box.scrollTop,2732);
    // A new wheel gesture wins even if the pane clamps before key release.
    box.emit("wheel",{deltaY:-80});move(2652);box.emit("scroll");
    box.clientHeight+=140;move(2592);box.emit("scroll");resize();
    box.emit("keyup",{key:"End"});
    box.clientHeight-=140;resize();
    assert.equal(box.scrollTop,2652);
  }
});
test("End leaves child controls, newer focus and modified or cancelled input alone",async t=>{
  const reader=await readers(t);
  for(const extra of [{shiftKey:true},{altKey:true},{ctrlKey:true},{metaKey:true},{isComposing:true},
    {keyCode:229},{isTrusted:false},{cancelable:false},{defaultPrevented:true},{key:"Home"},"child","blur"]){
    const {box,button,focus,writes}=reader(2068);
    if(extra==="child")focus(button);
    if(extra==="blur")document.activeElement={};
    box.emit("keydown",{key:"End",cancelable:true,preventDefault(){assert.fail("Consumed another command");},
      ...(extra==="child"?{target:button}:extra==="blur"?{}:extra)});
    assert.deepEqual(writes,[]);
  }
});
