// No browser or devices. Exercise the actual local sharing state machine with
// deferred sender acceptance and visibility, distinct source dimensions and real button labels.
const assert=require("node:assert/strict"), {test}=require("node:test");
const path=require("node:path"), fs=require("node:fs");
const code=fs.readFileSync(process.env.MEDIA||path.join(__dirname,"../portal/call-media.js"),"utf8");
const factory=Function("$","node","navigator","IntersectionObserver","elementPlacement","setInterval","clearInterval","pathIcon","document",
  code.replace(/^import .*$/gm,"").replace(/^export /gm,"")+
  "\nreturn sharing;");
const settle=()=>new Promise(r=>setImmediate(r));
function media(name){
  const track={name,muted:false,readyState:"live",stop(){this.readyState="ended";}};
  return {track,getTracks:()=>[track],getVideoTracks:()=>[track]};
}
function fixture(){
  const dom={},observers=new Set(),timers=new Set(),players=[],canvases=[];
  const controls={camera:media("camera"),screen:media("screen"),visible:true,accept:null,wait:null};
  function node(tag){
    const elem={tag,dataset:{},children:[],setAttribute(k,v){this[k]=v;},
      append(...els){this.children.push(...els);for(const el of els){el.parent=this;el.isConnected=true;}},
      prepend(el){this.append(el);dom[el.id]=el;},
      replaceChildren(...els){for(const el of [...this.children])el.remove();this.append(...els);},
      remove(){this.isConnected=false;if(this.parent)this.parent.children=this.parent.children.filter(v=>v!==this);}};
    if(tag==="video"){
      players.push(elem);elem.pause=()=>{elem.paused=true;};
      elem.play=()=>{
        elem.readyState=4;
        const camera=elem.srcObject===controls.camera;
        elem.videoWidth=camera?480:640;elem.videoHeight=camera?640:360;
        return elem.parent===preview&&controls.wait?controls.wait.promise:Promise.resolve();
      };
    }
    if(tag==="canvas"){
      const output=media("mix");
      output.track.canvas=elem;canvases.push(elem);
      const ctx=elem.ctx={draws:[],fillRect(){this.draws=[];},drawImage(v,...args){this.draws.push([v.srcObject.track.name,...args]);}};
      elem.getContext=()=>ctx;elem.captureStream=()=>output;
    }
    return elem;
  }
  for(const id of ["call-screen","share-screen","screen-status","detail"])dom[id]=Object.assign(node("div"),{id});
  dom.detail.open=true;
  const preview=node("div");
  class Observer{
    constructor(wake){this.wake=wake;}
    observe(video){this.video=video;observers.add(this);}
    disconnect(){observers.delete(this);}
  }
  const visible=v=>({visible:v.isConnected&&(v.parent===preview?controls.visible&&!preview.hidden:!controls.scrolled)});
  const devices={getSupportedConstraints:()=>({width:true}),getDisplayMedia:()=>controls.screen,getUserMedia:()=>controls.camera};
  const share=factory(id=>dom[id],node,{mediaDevices:devices},Observer,visible,
    fn=>{timers.add(fn);return fn;},fn=>timers.delete(fn),()=>node("svg"),{});
  const display={track:null,async replaceTrack(track){
    if(track?.canvas&&controls.accept)await controls.accept.promise;
    this.track=track;
  }};
  const call=share({display,member:{name:"Test"},events:{readyState:"closed"}},preview);
  call.connected(true);
  async function flush(){
    for(let i=0;i<4;i++){
      await settle();
      for(const o of [...observers])o.wake();
    }
    await settle();
  }
  async function toggle(kind){await dom["share-"+kind].onclick();await flush();}
  async function close(){
    call.close();await flush();
    assert.equal(display.track,null);assert.equal(preview.children.length,0);
    assert.equal(timers.size,0);assert.equal(observers.size,0);
    assert.ok(players.every(v=>!v.srcObject&&!v.isConnected));
    assert.ok(canvases.every(c=>!c.isConnected));
  }
  function dual(){
    const canvas=display.track.canvas;
    assert.ok(canvas);
    assert.equal(preview.children.length,1);assert.equal(preview.children[0],canvas,"the exact outgoing canvas must be displayed");
    assert.equal(preview.hidden,false);assert.equal(preview["aria-label"],"Your shared screen and camera");
    assert.deepEqual([canvas.width,canvas.height],[1280,720]);assert.equal(timers.size,1);
    assert.deepEqual(canvas.ctx.draws.map(d=>d[0]),["screen","camera"]);
    const [[,left,,w],[,right,,cw]]=canvas.ctx.draws;
    assert.ok(left>=0&&w===1024&&left+w<right&&right+cw===1280);
    assert.equal(players.filter(v=>v.srcObject).length,2);
    for(const [id,label] of [["camera","Stop camera"],["screen","Stop sharing"]]){
      const b=dom["share-"+id];assert.equal(b["aria-label"],label);assert.equal(b["aria-pressed"],"true");
      assert.equal(b.disabled,false);assert.equal(b.hidden,false);assert.ok(b.children.some(c=>c.tag==="svg"));
    }
    return canvas;
  }
  return {preview,toggle,call,display,controls,canvases,flush,close,dual,paint:()=>timers.forEach(fn=>fn())};
}
for(const first of ["camera","screen"])test(first+" first, one outgoing preview even after both stop buttons scroll away",async()=>{
  const f=fixture(),next=first==="screen"?"camera":"screen";
  f.controls.visible=false;
  await f.toggle(first);assert.equal(f.display.track,f.controls[first].track);
  await f.toggle(next);const mix=f.dual();
  f.controls.visible=f.controls.scrolled=true;await f.flush();assert.equal(f.dual(),mix);assert.equal(f.canvases.length,1);
  for(const source of ["screen","camera"]){
    const track=f.controls[source].track;track.muted=true;track.onmute();f.paint();
    assert.equal(f.preview.hidden,false);assert.equal(mix.ctx.draws.length,1);
    assert.notEqual(mix.ctx.draws[0][0],source);
    track.muted=false;track.onunmute();f.paint();f.dual();
  }
  f.controls.scrolled=false;await f.toggle(next);assert.equal(f.display.track,f.controls[first].track);assert.equal(mix.isConnected,false);
  if(first==="camera"){
    assert.equal(f.preview.children[0].srcObject,f.controls.camera);
    assert.equal(f.preview["aria-label"],"Your camera");
  }else{assert.equal(f.preview.hidden,true);assert.equal(f.preview.children.length,0);}
  await f.close();
});
for(const decision of ["accept","decline","cancel"])test("replaceTrack "+decision+" and stale camera playback",async()=>{
  const f=fixture();f.controls.wait=Promise.withResolvers();
  await f.toggle("camera");const solo=f.preview.children[0];assert.equal(solo.srcObject,f.controls.camera);
  const gate=f.controls.accept=Promise.withResolvers();
  await f.toggle("screen");assert.equal(f.display.track,f.controls.camera.track);
  assert.equal(f.preview.children[0],solo);assert.equal(f.canvases.length,1);
  if(decision==="cancel")await f.toggle("screen");
  if(decision==="decline")gate.reject(Error("sender declined"));else gate.resolve();
  await f.flush();
  if(decision==="accept"){
    const canvas=f.dual();assert.ok(solo.paused&&!solo.srcObject);
    f.controls.wait.reject(Error("retired preview"));await f.flush();assert.equal(f.dual(),canvas);
  }else{
    f.controls.wait.resolve();await f.flush();
    assert.equal(f.preview.children[0],solo);assert.equal(f.display.track,f.controls.camera.track);
    assert.equal(f.controls.screen.track.readyState,"ended");
    f.controls.screen=media("screen");f.controls.accept=null;await f.toggle("screen");f.dual();
  }
  await f.close();
});
