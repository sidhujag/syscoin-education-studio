// Replay the reader with observed layout coordinates. This does not
// generate native input or measure paint.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),{pathToFileURL}=require("node:url");
const ui=pathToFileURL(require.resolve("../portal/ui.js")).href;
const source=fs.readFileSync(require.resolve("../portal/chat-size.js"),"utf8")
  .replace('"./ui.js"',JSON.stringify(ui));
const reader=import("data:text/javascript;base64,"+Buffer.from(source+"\nexport {follow};").toString("base64"));

async function log(t,[viewport,height,total,y],marker=20){
  const {follow}=await reader,events={};
  const prior={document:global.document,innerHeight:global.innerHeight,ResizeObserver:global.ResizeObserver};
  t.after(()=>Object.assign(global,prior));
  let content=y+marker;
  const row={dataset:{message:"post"},getBoundingClientRect(){
    const top=content-y;return {top,bottom:top+40,height:40};
  }};
  const box={children:[row],clientWidth:320,clientTop:0,clientHeight:height,scrollHeight:total,
    get scrollTop(){return y;},set scrollTop(v){y=Math.max(0,Math.min(v,this.scrollHeight-this.clientHeight));},
    addEventListener(k,f){(events[k]??=[]).push(f);},emit(type,options={}){
      for(const f of events[type]||[])f({type,target:this,isTrusted:true,...options});
    },
    querySelector(){return row;},getClientRects(){return [];},closest(){return null;},
    getBoundingClientRect(){return {top:0,bottom:this.clientHeight};},
    grow(amount){this.scrollHeight+=amount;content+=amount;this.scrollTop+=amount;},
    resize([view,h,all,top],shift=0){
      global.innerHeight=view;this.clientHeight=h;this.scrollHeight=all;
      content+=shift;y=top;this.emit("scroll");this.observeResize();
      return all-h-y;
    }};
  global.document={activeElement:box};global.innerHeight=viewport;
  global.ResizeObserver=class{constructor(fn){box.observeResize=()=>fn([]);}observe(){}};
  follow(box);box.emit("focusin");return box;
}

for(const [name,initial,next] of [
  ["earlier content shrinks",[760,591,3575,2984],[560,391,3489,2898]],
  ["viewport clamp near the end",[520,364,3473,3109],[760,591,3489,2869]],
  ["pane grows before content",[560,391,3489,3098],[760,591,3575,2898]],
  ["pane and viewport differ",[580,360,2400,2040],[760,492,2490,1908]]
]){
  test("Latest message follows a height change · "+name,async t=>{
    const box=await log(t,initial);assert.equal(box.resize(next),0);
  });
  test("A newer scroll wins during resize · "+name,async t=>{
    const box=await log(t,initial);box.emit("keydown",{key:"PageUp"});
    box.resize(next);assert.equal(box.scrollTop,next[3]);
  });
}
test("A scroll to the old end can arrive with the resize",async t=>{
  const box=await log(t,[760,591,3575,2898]);
  box.scrollTop=2984;
  assert.equal(box.resize([520,364,3473,2984],-98),0);
});
test("A parked line stays at the same offset through collapse and return",async t=>{
  const box=await log(t,[760,591,3575,2936],200);
  assert.equal(box.resize([520,364,3473,2936],-98),271);
  assert.equal(box.resize([760,591,3575,2838],98),48);
});
test("A different position before a clamp notification belongs to the reader",async t=>{
  const box=await log(t,[520,364,3473,3109]);
  box.resize([760,591,3489,607]);assert.equal(box.scrollTop,607);
});

for(const mode of ["growth after input","growth before input","paused","partial undo","return to end"])
test("A keyboard reader owns the log through resize · "+mode,async t=>{
  const box=await log(t,[760,500,3000,2500],125);
  const grow=()=>box.grow(96);
  if(mode.startsWith("growth")){global.innerHeight=600;box.clientHeight=340;}
  if(mode==="growth before input"){grow();box.emit("scroll");}
  box.emit("keydown",{key:"ArrowUp"});box.scrollTop-=mode==="paused"?24:40;
  if(mode==="growth after input")grow();
  box.emit("scroll");
  if(mode==="paused")box.emit("scrollend");
  if(mode==="partial undo"||mode==="return to end"){
    box.emit("keydown",{key:"ArrowDown"});
    box.scrollTop+=mode==="partial undo"?16:40;box.emit("scroll");
  }
  if(!mode.startsWith("growth"))grow();
  const y=box.scrollTop;
  box.resize([600,340,3096,y]);
  assert.equal(box.scrollTop,mode==="return to end"?2756:y);
});

// First arrival and replay with supplied native height-only coordinates.
// The key and scroll samples below exercise event order, not native input.
test("First End at the bottom stays pinned across a height-only shrink",async t=>{
  const box=await log(t,[760,591,4771,4180]);
  box.emit("keydown",{key:"End"});
  assert.equal(box.resize([560,391,4771,4180]),0);
});
for(const start of [3707,4160])test("First End reaches the old limit before the resize scroll event from "+start,async t=>{
  const box=await log(t,[760,591,4771,start]);
  box.emit("keydown",{key:"End"});box.scrollTop=4180;
  assert.equal(box.resize([560,391,4771,4180]),0);
});
for(const key of [null,"PageUp"])test("Viewport and content resize together with "+(key||"a pinned keyboard reader"),async t=>{
  const box=await log(t,[560,399,3055,2656]);
  if(key)box.emit("keydown",{key});
  assert.equal(box.resize([760,557,3071,2472],16),key?42:0);
});
test("A keyboard move to a previous limit while the content grows is still a reader choice",async t=>{
  const box=await log(t,[760,591,4771,3707]);
  box.emit("keydown",{key:"PageDown"});box.scrollTop=4180;
  assert.equal(box.resize([560,391,4867,4180]),296);
});
test("Upward travel offset by growth at the previous limit still belongs to the reader",async t=>{
  const box=await log(t,[760,591,4771,4160]);
  box.emit("keydown",{key:"ArrowUp"});box.scrollTop=4084;
  box.grow(96);
  assert.equal(box.resize([560,391,4867,4180]),296);
});

for(const y of [4179,4180,4181])for(const pending of [false,true])
test("ArrowDown after shrink, scroll to "+y+" with resize pending "+pending,async t=>{
  const box=await log(t,[760,591,4771,y-40],90);
  global.innerHeight=560;box.clientHeight=391;
  if(!pending)box.resize([560,391,4771,y-40]);
  box.emit("keydown",{key:"ArrowDown"});box.scrollTop+=40;
  assert.equal(box.resize([560,391,4771,y]),4380-y);
  box.emit("keydown",{key:"End"});box.scrollTop=4380;box.emit("scroll");
  assert.equal(box.resize([760,591,4771,4180]),0);
});

// Movement following PageUp is either a settled reading anchor or still in flight.
for(const [name,settled,nextKey,expected] of [
  ["settled PageUp, then automatic movement",true,false,2056],
  ["settled PageUp and a new ArrowUp",true,true,2064],
  ["PageUp still moving during resize",false,false,2064]
])test(name,async t=>{
  const box=await log(t,[760,557,3071,2514],-430.5);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=2068;box.emit("scroll");
  if(settled)box.emit("scrollend");
  if(nextKey)box.emit("keydown",{key:"ArrowUp"});
  box.resize([560,399,3055,2064],-12);
  assert.equal(box.scrollTop,expected);
});
test("PageUp followed by automatic growth above and a pending scroll event",async t=>{
  const box=await log(t,[760,557,3071,2514],-430.5);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=2068;box.emit("scroll");box.emit("scrollend");
  box.grow(96);
  box.resize([560,399,3151,2164],-12);
  assert.equal(box.scrollTop,2152);
  box.resize([760,557,3167,2152],12);
  assert.equal(box.scrollTop,2164);
});

test("A prior PageUp scrollend arriving after a fresh ArrowUp must not cancel it",async t=>{
  const box=await log(t,[760,557,3071,2514],-430.5);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=2068;box.emit("scroll");
  box.emit("keydown",{key:"ArrowUp"});box.emit("scrollend");
  box.resize([560,399,3055,2064],-12);
  assert.equal(box.scrollTop,2064);
});
test("A prior PageUp scrollend arriving after a fresh End still follows End",async t=>{
  const box=await log(t,[760,591,4771,4180],-380);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=3707;box.emit("scroll");
  box.emit("keydown",{key:"End"});box.emit("scrollend");box.scrollTop=4180;
  assert.equal(box.resize([560,391,4771,4180]),0);
});

for(const delivered of [true,false])test("The final PageUp position is available at scrollend before final scroll "+delivered,async t=>{
  const box=await log(t,[760,557,3071,2514],-430.5);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=2071;box.emit("scroll");
  box.scrollTop=2068;box.emit("scrollend");if(delivered)box.emit("scroll");
  box.grow(96);
  box.resize([560,399,3151,2164],-12);assert.equal(box.scrollTop,2152);
  box.resize([760,557,3167,2152],12);assert.equal(box.scrollTop,2164);
});

for(const delivered of [true,false])test("PageUp settles in history after its first scroll was still near the tail "+delivered,async t=>{
  const box=await log(t,[760,591,4771,4180],-457.5);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=4158;box.emit("scroll");
  box.scrollTop=3707;box.emit("scrollend");if(delivered)box.emit("scroll");
  box.grow(96);
  box.resize([560,391,4851,3803],-12);assert.equal(box.scrollTop,3791);
  box.resize([760,591,4867,3791],12);assert.equal(box.scrollTop,3803);
});

for(const travel of [-4,16])test("A previous scrollend cannot consume pending wheel travel "+travel,async t=>{
  const box=await log(t,[760,557,3071,2514],-426);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=2071;box.emit("scroll");
  box.scrollTop=2068;box.emit("wheel",{deltaY:travel});box.emit("scrollend");
  const next=2068+travel;
  box.resize([560,399,3071,next]);assert.equal(box.scrollTop,next);
  box.resize([760,557,3071,next]);assert.equal(box.scrollTop,next);
});

for(const early of [false,true])test("An isolated wheel settles when movement "+(early?"precedes":"follows")+" the input",async t=>{
  const box=await log(t,[760,557,3071,2072]);
  if(early)box.scrollTop=2068;
  box.emit("wheel",{deltaY:-4});box.scrollTop=2068;box.emit("scrollend");
  box.resize([560,399,3055,2064],-12);assert.equal(box.scrollTop,2056);
});

test("A gesture starting before scrollend uses the settled position when movement begins",async t=>{
  const box=await log(t,[760,557,3071,2514],-426);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=2071;box.emit("scroll");
  box.scrollTop=2068;box.emit("touchstart",{touches:[{clientY:100}]});box.emit("scrollend");
  box.emit("touchmove",{touches:[{clientY:99}]});box.emit("touchend",{touches:[]});
  box.resize([560,399,3071,2069]);assert.equal(box.scrollTop,2069);
});

for(const input of ["wheel","touch"])for(const travel of [-4,16])
test("A reported "+input+" move before scrollend settles even with an earlier gesture pending "+travel,async t=>{
  const box=await log(t,[760,557,3071,2514],-426);
  box.emit("keydown",{key:"PageUp"});box.scrollTop=2068;box.emit("scroll");
  if(input==="touch")box.emit("touchstart",{touches:[{clientY:100}]});
  box.scrollTop+=travel;
  if(input==="wheel")box.emit("wheel",{deltaY:travel});
  else{
    box.emit("touchmove",{touches:[{clientY:100-travel}]});
    box.emit("touchend",{touches:[]});
  }
  box.emit("scroll");box.emit("scrollend");
  const growth=Math.sign(travel)*57,offset=box.children[0].getBoundingClientRect().top;
  box.grow(growth);
  const parked=box.scrollTop;
  box.resize([560,399,3055+growth,parked],-12);
  assert.equal(box.scrollTop,parked-12);assert.equal(box.children[0].getBoundingClientRect().top,offset);
  box.resize([760,557,3071+growth,box.scrollTop],12);assert.equal(box.scrollTop,parked);
});

for(const travel of [-16,16])for(const mode of ["wheel","touch before travel","touch after travel"])
test("A report between gestures uses the position at "+mode+" "+travel,async t=>{
  const box=await log(t,[760,557,3071,2027-travel*4],20+travel*4);
  box.emit("keydown",{key:travel<0?"PageUp":"PageDown"});
  box.scrollTop=2027-travel;box.emit("scroll");
  if(mode!=="touch before travel")box.scrollTop=2027;
  if(mode==="wheel")box.emit("wheel",{deltaY:travel});
  else{
    box.emit("touchstart",{touches:[{clientY:100}]});
    box.scrollTop=2027;box.emit("touchmove",{touches:[{clientY:100-travel}]});
    box.emit("touchend",{touches:[]});
  }
  box.emit("scroll");box.emit("scrollend");
  const settled=mode==="touch before travel";
  if(settled)box.grow(travel);
  box.resize([560,399,3071,2027+travel],settled?-travel:0);
  assert.equal(box.scrollTop,settled?2027:2027+travel);
});

for(const travel of [-11,11])for(const input of ["wheel","touch"])
for(const shift of [Math.sign(travel)*6,-travel,-2*travel,null])
test("Overlapping "+input+" preserves "+(shift===null?"the reported return":"travel through shift "+shift)+" "+travel,async t=>{
  const outAndBack=shift===null;
  const dir=Math.sign(travel),box=await log(t,[760,557,3071,2027-dir*100],50+dir*100);
  box.emit("keydown",{key:dir<0?"PageUp":"PageDown"});
  box.scrollTop=2027-dir*3;box.emit("scroll");
  box.scrollTop=2027;
  if(input==="wheel")box.emit("wheel",{deltaY:travel});
  else{
    box.emit("touchstart",{touches:[{clientY:100}]});
    box.emit("touchmove",{touches:[{clientY:100-travel}]});
    box.emit("touchend",{touches:[]});
  }
  if(outAndBack){box.scrollTop+=travel;box.emit("scroll");box.scrollTop=2027;}
  box.emit("scroll");box.emit("scrollend");
  box.scrollTop+=travel;
  if(!outAndBack)box.grow(shift);
  const expected=outAndBack?2027:box.scrollTop;
  box.resize([560,399,box.scrollHeight,box.scrollTop]);assert.equal(box.scrollTop,expected);
  box.resize([760,557,box.scrollHeight,box.scrollTop]);assert.equal(box.scrollTop,expected);
});
