
const fs=require("node:fs"),assert=require("node:assert/strict"),test=require("node:test"),vm=require("node:vm");
const source=fs.readFileSync("portal/chat-size.js","utf8"),ui=fs.readFileSync("portal/ui.js","utf8");
const follow=source.slice(source.indexOf("function follow("),source.indexOf("\nfunction compactTools"));
const reader=ui.slice(ui.indexOf("function watchReaderThumb("),ui.indexOf("\n// A current native text selection")).replace("export function watchReaderScroll","function watchReaderScroll");
assert.ok(follow.startsWith("function follow(")&&reader.includes("watchReaderScroll"));
function model(initial=900){
  class Target{
    constructor(){this.handlers=new Map();}
    addEventListener(t,f){const a=this.handlers.get(t)||[];a.push(f);this.handlers.set(t,a);}
    dispatch(t,event={}){for(const f of this.handlers.get(t)||[])f({type:t,target:this,isTrusted:true,...event});}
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
