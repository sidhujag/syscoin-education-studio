// Pure fictional event transcript of the shared display-only Tab tracker.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const source=ui.match(/export function watchFreshTabLanding\([\s\S]*?\n}/)[0].replace("export ","");
class Target{
  constructor(parent=null){this.parent=parent;this.listeners=[];}
  contains(t){for(;t;t=t.parent)if(t===this)return true;return false;}
  addEventListener(type,fn,opts={}){this.listeners.push({type,fn,capture:typeof opts==="boolean"?opts:!!opts.capture,signal:opts.signal});}
  fire(e,capture){for(const x of this.listeners.slice())if(x.type===e.type&&x.capture===capture&&!x.signal?.aborted)x.fn(e);}
}
function mount({modal=false,trustedMotion=false,allowAlt=false,capture=false,wheelPort=false}={}){
  const document=new Target(),window=new Target(),scope=new Target(document),from=new Target(scope),target=new Target(scope),other=new Target(scope),outside=new Target(document);
  let ready=true,open=true,valid=true,landed=[],down;
  const scroll=ui.match(/export function watchReaderScroll\([\s\S]*?\n}/)[0].replace("export ","");
  const watch=new Function("document","window",scroll+"\n"+source+"\nreturn watchFreshTabLanding;")(document,window);
  Object.assign(scope,{scrollTop:0,scrollHeight:300,clientHeight:100});
  watch(modal?scope:document,{wheelPort:wheelPort&&scope,start:()=>modal||ready,current:()=>modal?open:ready,
    within:t=>modal||scope.contains(t),accept:t=>valid&&t===target,close:modal,trustedMotion,allowAlt,capture},t=>landed.push(t));
  function send(type,t,extra={}){
    const e={type,target:t,key:"Tab",isTrusted:true,defaultPrevented:false,...extra},chain=[];
    for(let x=t;x;x=x.parent)chain.push(x);
    for(const x of chain.slice().reverse())x.fire(e,true);for(const x of chain)x.fire(e,false);return e;
  }
  document.activeElement=from;
  const focus=t=>{const prior=document.activeElement;if(t===prior)return;send("focusout",prior);document.activeElement=t;send("focusin",t);};
  return {scope,target,other,outside,focus,landed,send,ready:v=>ready=v,valid:v=>valid=v,
    key:extra=>down=send("keydown",document.activeElement,extra),up:extra=>send("keyup",document.activeElement,extra),prevent:()=>down.defaultPrevented=true,
    blur:()=>window.fire({type:"blur",target:window},false),close:()=>{open=false;send("close",scope);},reopen:()=>open=true,
    active:()=>[window,document,scope].flatMap(t=>t.listeners).filter(x=>!x.signal?.aborted&&x.signal).length};
}
function trial(config,change,expected){const f=mount(config);f.key();f.focus(f.target);change(f);f.up();assert.deepEqual(f.landed,expected?[f.target]:[]);assert.equal(f.active(),0);}
const configs=[{}, {capture:true,trustedMotion:true}, {modal:true}, {modal:true,allowAlt:true}];
for(const config of configs)test("Fresh Tab accepts exactly one landing and cleans listeners "+JSON.stringify(config),()=>{
  trial(config,()=>{},true);
  for(const change of [f=>f.prevent(),f=>f.focus(f.other),f=>{f.focus(f.other);f.focus(f.target);},f=>f.blur(),f=>f.valid(false),f=>f.send("wheel",f.target),f=>f.send("pointerdown",f.target),f=>f.send("touchstart",f.target)])trial(config,change,false);
  trial(config,f=>f.send("wheel",f.target,{isTrusted:false}),!!config.trustedMotion);
  trial(config,f=>f.send("pointerdown",f.outside),!!config.modal);
  trial(config,f=>{f.close();f.reopen();},!config.modal);
  trial(config,f=>f.ready(false),!!config.modal);
  for(const extra of [{isTrusted:false},{key:"Enter"},{ctrlKey:true},{metaKey:true},{altKey:true}]){
    const f=mount(config);f.key(extra);f.focus(f.target);f.up();assert.deepEqual(f.landed,extra.altKey&&config.allowAlt?[f.target]:[]);assert.equal(f.active(),0);
  }
  const f=mount(config);f.key({shiftKey:true});f.focus(f.target);f.up({isTrusted:false});f.up();assert.deepEqual(f.landed,[]);assert.equal(f.active(),0);
  const g=mount(config);g.key();g.focus(g.target);g.up({key:"Enter"});g.up();g.up();assert.deepEqual(g.landed,[g.target]);assert.equal(g.active(),0);
});

test("Fresh Tab in a pane distinguishes native scroll, boundary wheel and actual travel",()=>{
  const check=(interact,land)=>trial({wheelPort:true},f=>{
    const scroll=(y,timeStamp)=>{f.scope.scrollTop=y;f.send("scroll",f.scope,{timeStamp});};
    const wheel=(dy,timeStamp,extra)=>f.send("wheel",f.target,{timeStamp,deltaY:dy,...extra});
    scroll(180,10); // The browser centers the new row.
    interact(scroll,wheel,f);
  },land);
  check(()=>{},true);
  check((scroll,wheel)=>{scroll(200,15);wheel(30,20);},true); // already at the end
  check((scroll,wheel)=>{wheel(30,20);scroll(200,25);},false);
  check((scroll,wheel)=>{scroll(200,25);wheel(30,20);},false); // same events, delayed wheel
  check((scroll,wheel,f)=>{f.scope.scrollTop=200;wheel(30,20);},false);
  check((scroll,wheel)=>{wheel(30,20);scroll(200,25);scroll(180,30);},false);
  check((scroll,wheel)=>{scroll(0,25);wheel(-30,20);},false);
  check((scroll,wheel)=>{scroll(0,15);wheel(-30,20);},true);
  check((scroll,wheel)=>{scroll(200,25);wheel(30,20,{defaultPrevented:true});},true);
  check((scroll,wheel)=>{scroll(200,25);wheel(30,20).defaultPrevented=true;},true);
  check((scroll,wheel)=>{scroll(200,25);wheel(30,20,{isTrusted:false});},true);
  check((scroll,wheel)=>{scroll(200,650);wheel(30,20);},true);
});
