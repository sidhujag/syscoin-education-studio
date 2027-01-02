
const fs=require("node:fs"),assert=require("node:assert/strict"),test=require("node:test"),vm=require("node:vm");
const source=fs.readFileSync("portal/chat-size.js","utf8"),ui=fs.readFileSync("portal/ui.js","utf8");
const follow=source.slice(source.indexOf("function follow("),source.indexOf("\nfunction compactTools"));
const reader=ui.slice(ui.indexOf("function watchReaderThumb("),ui.indexOf("\n// A current native text selection")).replace("export function watchReaderScroll","function watchReaderScroll");
assert.ok(follow.startsWith("function follow(")&&reader.includes("watchReaderScroll"));
function model(initial=900){
  class Target{
    constructor(){this.handlers=new Map();}
    addEventListener(t,f){const a=this.handlers.get(t)||[];a.push(f);this.handlers.set(t,a);}
    dispatch(t,event={}){const e={type:t,target:this,isTrusted:true,...event};for(const f of this.handlers.get(t)||[])f(e);return e;}
  }
  const document=new Target(),box=new Target();let actual=initial,resize;
  box.clientWidth=190;box.clientHeight=300;box.scrollHeight=1300;box.clientTop=0;box.clientLeft=0;
  Object.defineProperty(box,"scrollTop",{get:()=>actual,set:v=>actual=Math.max(0,Math.min(v,box.scrollHeight-box.clientHeight))});
  box.getBoundingClientRect=()=>({left:0,right:200,top:0,bottom:box.clientHeight});
  box.contains=e=>e===box||box.children.includes(e);box.matches=()=>false;box.closest=()=>null;
  box.children=Array.from({length:13},(_,i)=>({dataset:{message:String(i+1)},getBoundingClientRect:()=>({top:i*100-actual,bottom:(i+1)*100-actual,height:100})}));
  box.querySelector=()=>box.children[0];document.activeElement=box;
  const context={document,box,AbortController,performance,Math,Array,Map,WeakMap,retainedReaderPosition:new WeakMap(),
    readerClientLeft:e=>e.clientLeft,getComputedStyle:()=>({borderLeftWidth:"0",borderRightWidth:"0"}),elementPlacement:()=>null,
    readablePosts:(e,bounds)=>e.children.map(row=>({id:row.dataset.message,rect:row.getBoundingClientRect()})).filter(x=>x.rect.bottom>bounds.top&&x.rect.top<bounds.bottom),
    ResizeObserver:class{constructor(callback){resize=callback;}observe(){}unobserve(){}},
    requestAnimationFrame(){throw Error("Unexpected timer in model");},cancelAnimationFrame(){}
  };
  vm.runInNewContext(reader+"\n"+follow+"\nfollow(box);",context);
  box.dispatch("focusin");
  return {box,document,resize:()=>resize([{target:box}]),native:y=>{actual=y;},position:()=>actual,
    press:()=>box.dispatch("pointerdown",{pointerId:1,isPrimary:true,button:0,buttons:1,clientX:195,clientY:200}),
    move:(type,clientY)=>document.dispatch(type,{pointerId:1,buttons:1,clientY}),
    release:()=>document.dispatch("pointerup",{pointerId:1,buttons:0,clientY:200}),
    expand:y=>{box.clientHeight=600;actual=y;},shrink:()=>{box.clientHeight=300;resize([{target:box}]);}
  };
}
test("Inert first thumb travel before observer retains actual row",()=>{
 const m=model();m.press();m.move("pointerrawupdate",170);m.expand(500);m.resize();
 assert.equal(m.position(),500);m.release();m.shrink();assert.equal(m.position(),500);
});
test("Inert first thumb scroll event before observer retains actual row",()=>{
 const m=model();m.press();m.move("pointermove",170);m.expand(500);m.box.dispatch("scroll");m.resize();
 assert.equal(m.position(),500);m.release();m.shrink();assert.equal(m.position(),500);
});
test("Inert stationary held thumb passive below clamp stays parked",()=>{
 const m=model();m.press();m.expand(658);m.resize();assert.equal(m.position(),700);
 m.release();m.shrink();assert.equal(m.position(),900);
});
test("Inert opposite pointer direction cannot turn passive clamp into travel",()=>{
 const m=model();m.press();m.move("pointerrawupdate",230);m.expand(658);m.resize();assert.equal(m.position(),700);
 m.release();m.shrink();assert.equal(m.position(),900);
});
test("Inert matching pointer at actual clamp is not new travel",()=>{
 const m=model();m.press();m.move("pointerrawupdate",170);m.expand(700);m.resize();assert.equal(m.position(),700);
 m.release();m.shrink();assert.equal(m.position(),900);
});

test("Inert held thumb raw input at same Y is not travel",()=>{
 const m=model();m.press();m.move("pointerrawupdate",200);m.expand(658);m.resize();
 assert.equal(m.position(),700);m.release();m.shrink();assert.equal(m.position(),900);
});

test("Inert same-Y trusted input must not turn incidental native one-pixel movement into an upward choice",()=>{
 const m=model(1000);m.press();m.move("pointerrawupdate",200);m.native(999);m.box.dispatch("scroll");
 m.expand(700);m.resize();assert.equal(m.position(),700);m.release();m.shrink();assert.equal(m.position(),1000);
});
test("Inert genuine one-pixel upward travel survives identical duplicate pointer events",()=>{
 const m=model(1000);m.press();m.move("pointerrawupdate",199);m.move("pointermove",199);m.native(999);m.box.dispatch("scroll");
 m.expand(700);m.resize();assert.equal(m.position(),700);m.release();m.shrink();assert.equal(m.position(),999);
});

for(const first of ["scrollend","resize"])test("End survives a prior upward scroll settling during reflow, first "+first,()=>{
 const m=model(740);
 m.box.dispatch("keydown",{key:"PageUp"});
 m.native(710);m.box.dispatch("scroll");m.box.dispatch("wheel",{deltaY:-120});
 m.box.clientHeight=200;
 m.box.dispatch("keydown",{key:"End"});m.box.dispatch("keyup",{key:"End"});
 assert.equal(m.position(),710,"Leave the native action alone");
 m.native(688);m.box.dispatch("scroll");
 if(first==="resize")m.resize();
 m.box.dispatch("scrollend");
 if(first==="scrollend")m.resize();
 assert.equal(m.position(),1100);
 // Earlier compositor work can continue after an intermediate scrollend.
 m.native(830);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 m.native(642);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 assert.equal(m.position(),1100);
 // An application correction triggers its own scrollend at the bottom.
 // Older native motion can then resume even when no new input arrived.
 m.box.dispatch("scroll");m.box.dispatch("scrollend");
 m.native(875);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 assert.equal(m.position(),1100,"A correction does not finish older native movement");
 m.box.dispatch("wheel",{deltaY:-225});
 m.native(875);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 assert.equal(m.position(),875,"A newer wheel scroll owns the same position");
});
test("New travel on a held thumb supersedes an interrupted End",()=>{
 const m=model(740);m.press();
 m.box.dispatch("keydown",{key:"End"});
 m.move("pointerrawupdate",200);
 m.native(650);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 assert.equal(m.position(),1000);
 m.box.dispatch("scroll");m.box.dispatch("scrollend");
 m.move("pointerrawupdate",170);
 m.native(805);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 assert.equal(m.position(),805);m.release();
});
test("An interrupted End cannot follow a replacement conversation",()=>{
 const m=model(740);
 m.box.dispatch("keydown",{key:"End"});
 m.native(655);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 assert.equal(m.position(),1000);
 m.box.children=m.box.children.map(row=>({...row}));
 m.native(530);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 assert.equal(m.position(),530);
});
test("End yields to newer input, focus changes and cancellation",()=>{
 for(const [type,args] of [["wheel",{deltaY:-44}],["pointerdown",{}],["touchstart",{touches:[]}],
   ["touchmove",{touches:[]}],["keydown",{key:"PageUp"}],["focusout",{}],["prevent",{}]]){
   const m=model(730),request=m.box.dispatch("keydown",{key:"End"});
   if(type==="prevent")request.defaultPrevented=true;
   else{
     m.native(724);m.box.dispatch("scroll");m.box.dispatch("scrollend");
     m.box.dispatch(type,args);
   }
   m.box.dispatch("keyup",{key:"End"});m.native(686);m.box.dispatch("scroll");m.box.dispatch("scrollend");
   assert.equal(m.position(),686,type);
 }
});
test("Only the focused log's plain End can finish on its own trusted scrollend",()=>{
 for(const args of [{isTrusted:false},{target:{}},{defaultPrevented:true},{isComposing:true},{keyCode:229},
   {repeat:true},{shiftKey:true},{ctrlKey:true},{metaKey:true},{altKey:true}]){
   const m=model(700);m.box.dispatch("keydown",{key:"End",...args});m.box.dispatch("scrollend");
   assert.equal(m.position(),700,JSON.stringify(args));
 }
 const m=model(720);m.box.dispatch("keydown",{key:"End"});
 m.box.dispatch("scrollend",{isTrusted:false});m.box.dispatch("scrollend",{target:{}});
 assert.equal(m.position(),720);
 m.native(1000);m.box.dispatch("scroll");m.box.dispatch("scrollend");
 m.native(910);m.box.dispatch("scroll");m.box.dispatch("scrollend");assert.equal(m.position(),910);
 const tail=model(1000);tail.box.dispatch("keydown",{key:"End"});
 tail.native(730);tail.box.dispatch("scrollend");assert.equal(tail.position(),730);
});

for(const order of ["observer first","scroll first","scrollend first"])
test("Focused scroll continues through a height change, "+order,()=>{
 const m=model(704),b=m.box;
 b.dispatch("keydown",{key:"PageUp"});b.dispatch("keydown",{key:"ArrowUp"});
 m.native(700);b.dispatch("scroll"); // First measured movement in the original layout.
 b.clientHeight=200;m.native(571); // Same row remains visible, now 129px lower.
 if(order!=="observer first")b.dispatch("scroll");
 if(order==="scrollend first")b.dispatch("scrollend");
 m.resize();assert.equal(m.position(),571);
 if(order==="observer first")b.dispatch("scroll");
 if(order!=="scrollend first")b.dispatch("scrollend");
 m.shrink();assert.equal(m.position(),571);
});
test("Settled or unmeasured movement cannot take over passive reflow",()=>{
 for(const mode of ["passive","no motion","settled","new opposite input","changed width","reverse drift","focus lost"]){
   const m=model(mode==="no motion"||mode==="passive"?700:704),b=m.box;
   if(mode!=="passive")b.dispatch("keydown",{key:"PageUp"});
   if(mode!=="passive"&&mode!=="no motion"){m.native(700);b.dispatch("scroll");}
   if(mode==="settled")b.dispatch("scrollend");
   if(mode==="new opposite input")b.dispatch("wheel",{deltaY:70});
   if(mode==="changed width")b.clientWidth=210;
   if(mode==="focus lost")b.dispatch("focusout");
   b.clientHeight=200;m.native(mode==="no motion"?700:mode==="reverse drift"?730:660);
   b.dispatch("scroll");m.resize();assert.equal(m.position(),700,mode);
 }
});
test("Newer opposite travel wins, then holds through passive resizing",()=>{
 const m=model(704),b=m.box;
 b.dispatch("keydown",{key:"PageUp"});m.native(700);b.dispatch("scroll");
 b.dispatch("wheel",{deltaY:120});m.native(710);b.dispatch("scroll");
 b.clientHeight=200;m.native(740);b.dispatch("scroll");m.resize();assert.equal(m.position(),740);
 b.dispatch("scrollend");b.clientHeight=300;m.native(765);m.resize();assert.equal(m.position(),740);
});
test("An earlier row growing during a resize still preserves the chosen offset",()=>{
 const m=model(704),b=m.box;
 b.dispatch("keydown",{key:"ArrowUp"});m.native(700);b.dispatch("scroll");
 for(const row of b.children.slice(7)){
   const read=row.getBoundingClientRect;
   row.getBoundingClientRect=()=>{const r=read();return {...r,top:r.top+40,bottom:r.bottom+40};};
 }
 b.scrollHeight+=40;b.clientHeight=200;m.native(660);b.dispatch("scroll");m.resize();
 assert.equal(m.position(),740);
});
test("A measured upward read survives a forced clamp until it fits again",()=>{
 const m=model(978),b=m.box;
 b.dispatch("wheel",{deltaY:-18});m.native(960);b.dispatch("scroll");
 m.expand(700);m.resize();assert.equal(m.position(),700);
 b.dispatch("scrollend");m.shrink();assert.equal(m.position(),960);
});

test("Corrected End stays at the edge on each resumed scroll before the next scrollend",()=>{
 const m=model(740),b=m.box;
 b.dispatch("keydown",{key:"PageUp"});b.dispatch("wheel",{deltaY:-120});
 b.clientHeight=200;b.dispatch("keydown",{key:"End"});
 m.native(620);b.dispatch("scroll");assert.equal(m.position(),620,"Native End still owns the initial movement");
 b.dispatch("scrollend");b.dispatch("scroll");b.dispatch("scrollend");
 assert.equal(m.position(),1100);
 for(const y of [1069,999,897,823]){
   m.native(y);b.dispatch("scroll");assert.equal(m.position(),1100,"Do not expose an intermediate frame");
 }
 b.dispatch("scrollend");
 b.dispatch("keydown",{key:"ArrowUp"});m.native(1060);b.dispatch("scroll");
 assert.equal(m.position(),1060);b.dispatch("scrollend");assert.equal(m.position(),1060);
});
test("A correction ignores unrelated scroll events and yields on the first frame of a new gesture",()=>{
 for(const [type,args] of [["wheel",{deltaY:-43}],["pointerdown",{}],["touchstart",{touches:[]}],
   ["touchmove",{touches:[]}],["focusout",{}],["keydown",{key:"PageUp"}]]){
   const m=model(740),b=m.box;
   b.dispatch("keydown",{key:"End"});b.dispatch("scrollend");
   m.native(880);b.dispatch("scroll",{isTrusted:false});assert.equal(m.position(),880);
   b.dispatch("scroll",{target:{}});assert.equal(m.position(),880);
   b.dispatch(type,args);m.native(850);b.dispatch("scroll");assert.equal(m.position(),850,type);
   b.dispatch("scrollend");assert.equal(m.position(),850,type);
 }
});

for(const order of ["resize first","scroll first","scrollend first"])
test("An upward read after End may cross the new limit while the pane grows, "+order,()=>{
 for(const mode of ["crossing","clamp only","settled","newer direction","selection gesture","focus lost","untrusted scroll"]){
   const m=model(740),b=m.box;
   b.dispatch("keydown",{key:"End"});m.native(887);b.dispatch("scroll");b.dispatch("scrollend");
   b.dispatch("scroll");b.dispatch("scrollend");assert.equal(m.position(),1000);
   // The scroll has started but its first measured step is smaller than the pending growth.
   b.dispatch("keydown",{key:"PageUp"});m.native(996);b.dispatch("scroll",{isTrusted:mode!=="untrusted scroll"});
   assert.equal(m.position(),996);
   if(mode==="settled")b.dispatch("scrollend");
   if(mode==="newer direction")b.dispatch("wheel",{deltaY:80});
   if(mode==="selection gesture")b.dispatch("pointerdown",{target:b.children[9]});
   if(mode==="focus lost")b.dispatch("focusout");
   b.clientHeight=400;m.native(mode==="clamp only"?900:834);
   if(order!=="resize first")b.dispatch("scroll");
   if(order==="scrollend first")b.dispatch("scrollend");
   m.resize();assert.equal(m.position(),mode==="crossing"?834:900,mode);
   if(order==="resize first")b.dispatch("scroll");
   if(order!=="scrollend first")b.dispatch("scrollend");
   m.shrink();assert.equal(m.position(),mode==="crossing"?834:996,mode);
 }
});

for(const order of ["scroll first","observer first","scrollend first"])
for(const fresh of [false,true])test("Measured travel survives repeated pane heights, "+order+" fresh key "+fresh,()=>{
 const m=model(704),b=m.box;
 b.dispatch("keydown",{key:"PageUp"});b.dispatch("keydown",{key:"ArrowUp"});
 m.native(700);b.dispatch("scroll");
 for(const [i,[h,y]] of [[250,650],[200,610],[220,587],[248,587],[265,562],[230,542]].entries()){
   if(fresh&&i===1)b.dispatch("keydown",{key:"ArrowUp"});
   b.clientHeight=h;m.native(y);
   if(order!=="observer first")b.dispatch("scroll");
   if(i===5&&order==="scrollend first")b.dispatch("scrollend");
   m.resize();
   if(order==="observer first")b.dispatch("scroll");
   assert.equal(m.position(),y,"step "+i);
 }
 if(order!=="scrollend first")b.dispatch("scrollend");
 b.clientHeight=251;m.native(520);b.dispatch("scroll");m.resize();
 assert.equal(m.position(),542,"a later passive displacement does not belong to this gesture");
 m.shrink();assert.equal(m.position(),542);
});
test("A clamped intermediate height can be followed by further measured movement",()=>{
 const m=model(1000),b=m.box;
 b.dispatch("wheel",{deltaY:-200});m.native(995);b.dispatch("scroll");
 b.clientHeight=400;m.native(900);m.resize();b.dispatch("scroll");
 b.clientHeight=450;m.native(820);m.resize();b.dispatch("scroll");
 assert.equal(m.position(),820);b.dispatch("scrollend");m.shrink();assert.equal(m.position(),820);
});
test("A wheel delivered after its own corrected scroll can reclaim just that movement",()=>{
 for(const mode of ["delayed","older","later","different direction","acknowledged","settled","prevented","zoom","another log","resized"]){
   const m=model(740),b=m.box;
   b.dispatch("keydown",{key:"End",timeStamp:1});m.native(904);b.dispatch("scroll");b.dispatch("scrollend");
   b.dispatch("scroll");b.dispatch("scrollend");
   m.native(968);b.dispatch("scroll",{timeStamp:10});assert.equal(m.position(),1000);
   if(mode==="acknowledged")b.dispatch("scroll");
   if(mode==="settled")b.dispatch("scrollend");
   if(mode==="another log")b.children=b.children.map(row=>({...row}));
   if(mode==="resized")b.clientHeight=280;
   b.dispatch("wheel",{deltaY:mode==="different direction"?32:-32,timeStamp:mode==="later"?11:mode==="older"?0:9,
     defaultPrevented:mode==="prevented",ctrlKey:mode==="zoom"});
   assert.equal(m.position(),mode==="delayed"?968:1000,mode);
 }
});
