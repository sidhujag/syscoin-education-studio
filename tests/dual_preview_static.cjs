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
function fixture(events={readyState:"closed"}){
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
        if(elem.parent===preview&&controls.refuseMirror)return Promise.reject(Error("Playback denied"));
        const camera=elem.srcObject===controls.camera;
        elem.videoWidth=camera?480:640;elem.videoHeight=camera?640:360;
        if(camera&&elem.parent!==preview&&controls.monitor)return controls.monitor.promise;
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
  const visible=v=>({visible:v.isConnected&&!v.hidden&&(v.parent===preview?controls.visible&&!preview.hidden:!controls.scrolled)});
  const devices={getSupportedConstraints:()=>({width:true}),getDisplayMedia:()=>controls.screen,getUserMedia:()=>controls.camera};
  const share=factory(id=>dom[id],node,{mediaDevices:devices},Observer,visible,
    fn=>{timers.add(fn);return fn;},fn=>timers.delete(fn),()=>node("svg"),{});
  const display={track:null,async replaceTrack(track){
    if(track?.canvas&&controls.accept)await controls.accept.promise;
    if(track&&!track.canvas&&controls.single)await controls.single.promise;
    this.track=track;
  }};
  const call=share({display,member:{name:"Test"},events},preview);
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
    const visible=preview.children.filter(el=>!el.hidden);
    assert.equal(visible.length,1);assert.equal(visible[0],canvas,"the exact outgoing canvas must be displayed");
    assert.ok(preview.children.length<=2);
    assert.equal(preview.hidden,false);assert.equal(preview["aria-label"],"Your shared screen and camera");
    assert.deepEqual([canvas.width,canvas.height],[1280,720]);assert.equal(timers.size,1);
    assert.deepEqual(canvas.ctx.draws.map(d=>d[0]),["screen","camera"]);
    const [[,left,,w],[,right,,cw]]=canvas.ctx.draws;
    assert.ok(left>=0&&w===1024&&left+w<right&&right+cw===1280);
    const active=players.filter(v=>v.srcObject);
    assert.equal(active.filter(v=>!v.hidden).length,2);
    assert.ok(active.filter(v=>v.hidden).every(v=>v.parent===preview&&v.srcObject===controls.camera));
    for(const [id,label] of [["camera","Stop camera"],["screen","Stop sharing"]]){
      const b=dom["share-"+id];assert.equal(b["aria-label"],label);assert.equal(b["aria-pressed"],"true");
      assert.equal(b.disabled,false);assert.equal(b.hidden,false);assert.ok(b.children.some(c=>c.tag==="svg"));
    }
    return canvas;
  }
  return {preview,toggle,call,display,controls,canvases,players,flush,close,dual,status:dom["screen-status"],paint:()=>timers.forEach(fn=>fn())};
}

async function pausedStart(first="screen",paused="screen"){
  const f=fixture(),next=first==="screen"?"camera":"screen";
  await f.toggle(first);
  const gate=f.controls.monitor=Promise.withResolvers();
  await f.toggle(next);
  const track=f.controls[paused].track;
  track.muted=true;track.onmute();
  gate.resolve();await f.flush();
  assert.equal(f.display.track,f.controls[first].track);
  assert.equal(f.controls[next].track.readyState,"live");
  assert.match(f.status.textContent,/Starting/);
  assert.equal(f.canvases.length,0);
  return f;
}
for(const first of ["screen","camera"])for(const paused of ["screen","camera"])
test(first+" first, "+paused+" paused while the second player starts",async()=>{
  const f=await pausedStart(first,paused),track=f.controls[paused].track;
  track.muted=false;track.onunmute();await f.flush();
  f.dual();assert.equal(f.canvases.length,1);
  await f.close();
});
for(const first of ["camera","screen"])for(const state of [0,1])
test(first+" first, play resolves before the first decoded frame at "+state,async()=>{
  const f=fixture(),other=first==="camera"?"screen":"camera";
  await f.toggle(first);
  const gate=f.controls.monitor=Promise.withResolvers();
  await f.toggle(other);
  const player=f.players.find(v=>v.srcObject===f.controls[other]&&v.parent!==f.preview);
  player.readyState=state;
  gate.resolve();await f.flush();
  assert.equal(f.display.track,f.controls[first].track);
  assert.equal(f.controls[other].track.readyState,"live");assert.equal(f.canvases.length,0);
  player.readyState=2;player.onloadeddata();await f.flush();
  f.dual();await f.close();
});
for(const stop of ["camera","screen"])test("a pending switch to one sender removes the previous combined view on "+stop+" stop",async()=>{
  const f=fixture();
  await f.toggle("screen");await f.toggle("camera");
  const outgoing=f.dual(),gate=f.controls.single=Promise.withResolvers();
  await f.toggle(stop);
  assert.equal(outgoing.isConnected,false);
  assert.equal(f.display.track.readyState,"ended");
  assert.equal(f.preview.hidden,stop==="camera");
  gate.resolve();await f.flush();
  assert.equal(f.display.track,f.controls[stop==="screen"?"camera":"screen"].track);
  await f.close();
});
test("unmute can precede a usable frame, and either input can pause again",async()=>{
  const f=await pausedStart(),screen=f.controls.screen.track,camera=f.controls.camera.track;
  const video=f.players.find(v=>v.srcObject===f.controls.screen);
  video.readyState=1;
  screen.muted=false;screen.onunmute();await f.flush();
  assert.equal(f.display.track,screen);assert.equal(camera.readyState,"live");
  camera.muted=true;camera.onmute();
  video.readyState=4;video.onloadeddata();await f.flush();
  assert.equal(f.display.track,screen);assert.equal(camera.readyState,"live");
  camera.muted=false;camera.onunmute();await f.flush();
  f.dual();await f.close();
});
for(const stop of ["button","ended","disconnect","close"])test("permanent pause releases on "+stop,async()=>{
  const f=await pausedStart(),track=f.controls.screen.track;
  if(stop==="close")return f.close();
  if(stop==="button")await f.toggle("screen");
  if(stop==="ended"){track.readyState="ended";track.onended();}
  if(stop==="disconnect")f.call.connected(false);
  await f.flush();assert.equal(track.readyState,"ended");
  if(stop==="disconnect")assert.equal(f.display.track,null);
  else{
    assert.equal(f.display.track,f.controls.camera.track);
    f.controls.screen=media("screen");await f.toggle("screen");f.dual();
  }
  await f.close();
});
test("stopping and immediately replacing a paused addition ignores a late unmute",async()=>{
  const f=await pausedStart("screen","camera"),old=f.controls.camera.track,late=old.onunmute;
  const stopped=f.toggle("camera");
  f.controls.camera=media("camera");
  const started=f.toggle("camera");
  await Promise.all([stopped,started]);late();await f.flush();
  assert.equal(old.readyState,"ended");assert.equal(f.canvases.length,1);
  f.dual();await f.close();
});
test("a stalled, muted monitor can recover after the original play resolves",async()=>{
  const f=fixture();await f.toggle("screen");
  const gate=f.controls.monitor=Promise.withResolvers();
  await f.toggle("camera");
  const camera=f.controls.camera.track,video=f.players.find(v=>v.srcObject===f.controls.camera);
  camera.muted=true;video.onstalled();gate.resolve();await f.flush();
  assert.equal(f.display.track,f.controls.screen.track);assert.equal(camera.readyState,"live");
  camera.muted=false;camera.onunmute();await f.flush();f.dual();await f.close();
});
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
    const canvas=f.dual();assert.ok(solo.hidden&&solo.srcObject===f.controls.camera);
    f.controls.wait.reject(Error("retired preview"));await f.flush();assert.equal(f.dual(),canvas);
    assert.ok(solo.paused&&!solo.srcObject);
    f.controls.wait=null;
    await f.toggle("screen");assert.equal(f.display.track,f.controls.camera.track);
    assert.equal(f.preview.children[0].srcObject,f.controls.camera);
  }else{
    f.controls.wait.resolve();await f.flush();
    assert.equal(f.preview.children[0],solo);assert.equal(f.display.track,f.controls.camera.track);
    assert.equal(f.controls.screen.track.readyState,"ended");
    f.controls.screen=media("screen");f.controls.accept=null;await f.toggle("screen");f.dual();
  }
  await f.close();
});
for(const first of ["camera","screen"])for(const stop of ["button","browser"])
test(first+" first: "+stop+" screen stop keeps the camera when a new local play would fail",async()=>{
  const f=fixture();await f.toggle(first);
  const initial=f.preview.children[0];
  await f.toggle(first==="screen"?"camera":"screen");
  const canvas=f.dual(),mirror=f.preview.children.find(v=>v.tag==="video");
  assert.ok(mirror.hidden);
  if(initial)assert.equal(mirror,initial);
  else assert.equal(mirror.srcObject,undefined);
  f.controls.refuseMirror=true;
  if(stop==="button")await f.toggle("screen");
  else{
    const screen=f.controls.screen.track;
    screen.readyState="ended";screen.onended();await f.flush();
  }
  assert.equal(canvas.isConnected,false);
  assert.equal(f.controls.screen.track.readyState,"ended");
  assert.equal(f.display.track,f.controls.camera.track);
  assert.equal(f.display.track.readyState,"live");
  if(initial){
    assert.equal(f.preview.children[0],initial);assert.equal(initial.hidden,false);
    assert.equal(initial.srcObject,f.controls.camera);assert.equal(f.preview.hidden,false);
  }else{
    assert.equal(f.preview.hidden,true);assert.equal(f.preview.children.length,0);
    assert.match(f.status.textContent,/Camera preview unavailable.*Still sharing your camera with Test/);
  }
  await f.toggle("camera");assert.equal(f.display.track,null);await f.close();
});
test("a pending mirror failure and a declined mix preserve the original camera sender",async()=>{
  const f=fixture();f.controls.wait=Promise.withResolvers();
  await f.toggle("camera");const first=f.controls.camera.track;
  const gate=f.controls.accept=Promise.withResolvers();
  await f.toggle("screen");
  f.controls.wait.reject(Error("preview interrupted"));await f.flush();
  assert.equal(f.display.track,first);assert.equal(first.readyState,"live");
  f.controls.wait=null;gate.reject(Error("replacement declined"));await f.flush();
  assert.equal(f.display.track,first);assert.equal(first.readyState,"live");
  assert.equal(f.preview.children[0].srcObject,f.controls.camera);
  assert.equal(f.controls.screen.track.readyState,"ended");await f.close();
});
test("an initial solo preview failure still stops a new camera request",async()=>{
  const f=fixture();f.controls.refuseMirror=true;
  await f.toggle("camera");
  assert.equal(f.display.track,null);assert.equal(f.controls.camera.track.readyState,"ended");
  assert.match(f.status.textContent,/playback interrupted/);await f.close();
});

test("a quick screen restart keeps the camera visible until both views are accepted",async()=>{
  const f=fixture();
  await f.toggle("camera");const mirror=f.preview.children[0];
  await f.toggle("screen");const mix=f.dual();
  const source=f.controls.screen.track;
  source.readyState="ended";source.onended();
  assert.equal(mix.isConnected,false);
  assert.equal(mirror.hidden,false);
  assert.equal(f.preview.hidden,false);
  assert.equal(f.preview["aria-label"],"Your camera");
  const gate=f.controls.accept=Promise.withResolvers();
  f.controls.screen=media("screen");
  await f.toggle("screen");
  assert.equal(f.display.track,f.controls.camera.track);
  assert.equal(mirror.srcObject,f.controls.camera);
  assert.equal(mirror.hidden,false);
  gate.resolve();await f.flush();
  f.dual();await f.close();
});

for(const first of ["screen","camera"])for(const phase of ["pending","current","buffered"])
test("a failed monitor with buffered data cannot supply a frame, "+first+" first, "+phase,async()=>{
  const f=fixture(),next=first==="screen"?"camera":"screen";
  await f.toggle(first);
  const gate=f.controls.monitor=Promise.withResolvers();
  await f.toggle(next);
  const fail=f.players.find(v=>v.parent!==f.preview&&v.srcObject===f.controls.screen);
  if(phase==="current"){gate.resolve();await f.flush();f.dual();}
  fail.error={code:3};
  if(phase!=="buffered")fail.onerror();
  await f.flush();
  if(phase!=="current"){
    if(phase==="pending")assert.equal(f.controls[next].track.readyState,"ended");
    gate.resolve();await f.flush();
    assert.equal(f.display.track,f.controls[first].track);
    assert.equal(f.controls[next].track.readyState,"ended");
    assert.equal(f.canvases.length,0);
  }else{
    f.paint();
    assert.equal(f.display.track,f.controls.camera.track);
    assert.equal(f.controls.screen.track.readyState,"ended");
  }
  await f.close();
});

for(const first of ["camera","screen"])for(const failed of ["camera","screen"])
for(const phase of ["active","accept","decline"])
test(first+" first, "+failed+" monitor error during "+phase,async()=>{
  const f=fixture(),next=first==="camera"?"screen":"camera";
  await f.toggle(first);
  const gate=f.controls.accept=phase==="active"?null:Promise.withResolvers();
  await f.toggle(next);
  const player=f.players.find(v=>v.parent!==f.preview&&v.srcObject===f.controls[failed]);
  const stale=player.onerror;
  if(phase==="active"){
    const output=f.dual();
    player.readyState=1;player.onstalled();f.paint();await f.flush();
    assert.equal(f.controls[failed].track.readyState,"live");
    player.readyState=4;f.paint();assert.equal(f.dual(),output);
  }
  player.error={code:3};player.onerror();await f.flush();
  if(gate){
    if(phase==="decline")gate.reject(Error("switch refused"));else gate.resolve();
    await f.flush();
  }
  const lost=phase==="decline"?next:failed,kept=lost==="screen"?"camera":"screen";
  assert.equal(f.controls[lost].track.readyState,"ended");
  assert.equal(f.display.track,f.controls[kept].track);assert.equal(f.display.track.readyState,"live");
  assert.equal(f.preview.hidden,kept==="screen");
  assert.notEqual(f.preview["aria-label"],"Your shared screen and camera");
  if(phase!=="decline")assert.match(f.status.textContent,lost==="camera"?/Camera sharing stopped/:/Screen sharing stopped/);
  assert.ok(!f.canvases[0].isConnected);
  f.controls.accept=null;f.controls[lost]=media(lost);await f.toggle(lost);
  const restored=f.dual();stale();await f.flush();assert.equal(f.dual(),restored);
  await f.close();
});

for(const first of ["screen","camera"])for(const renew of ["screen","camera"])for(const decision of ["accept","decline"])
test("delayed "+decision+" after "+first+" starts and "+renew+" restarts paused",async()=>{
  const f=fixture(),survivor=renew==="screen"?"camera":"screen";
  await f.toggle(first);
  const pending=f.controls.accept=Promise.withResolvers();
  await f.toggle(first==="screen"?"camera":"screen");
  const retired=f.controls[renew].track;
  await f.toggle(renew);
  f.controls.accept=null;
  const fresh=f.controls[renew]=media(renew);
  fresh.track.muted=true;await f.toggle(renew);
  if(decision==="accept")pending.resolve();else pending.reject(Error("declined"));
  await f.flush();
  assert.equal(retired.readyState,"ended");
  assert.equal(f.display.track,f.controls[survivor].track);
  assert.equal(f.display.track.readyState,"live");
  assert.equal(fresh.track.readyState,"live");
  if(survivor==="camera")assert.equal(f.preview.children[0].srcObject,f.controls.camera);
  fresh.track.muted=false;fresh.track.onunmute();await f.flush();
  f.dual();await f.close();
});

for(const phase of ["screen fails","switch declined","camera only"])for(const retry of [false,true])
test("a settled camera mirror fails, "+phase+", retry "+retry,async()=>{
  const f=fixture();await f.toggle("camera");
  const old=f.preview.children[0],stale=old.onerror,track=f.controls.camera.track;
  const gate=f.controls.accept=phase==="switch declined"?Promise.withResolvers():null;
  if(phase!=="camera only")await f.toggle("screen");
  f.controls.refuseMirror=!retry;
  old.error={code:3};old.onerror();await f.flush();
  if(gate)gate.reject(Error("switch declined"));
  else if(phase==="screen fails"){
    f.dual();
    const screen=f.players.find(v=>v.srcObject===f.controls.screen);
    screen.error={code:3};screen.onerror();
  }
  await f.flush();stale();await f.flush();
  assert.equal(f.display.track,track);assert.equal(track.readyState,"live");
  assert.ok(old.paused&&!old.isConnected&&!old.srcObject);
  if(retry&&phase!=="camera only"){
    assert.equal(f.preview.children[0].srcObject,f.controls.camera);assert.equal(f.preview.hidden,false);
  }else{
    assert.equal(f.preview.hidden,true);
    assert.match(f.status.textContent,/Camera preview unavailable.*Still sharing your camera/);
  }
  await f.close();
});

// A local camera mirror can outlive the outgoing canvas. A resumed session
// must see the sender's current state, including a gap between replacements.
function observedSharing(){
  const notices=[];
  const f=fixture({readyState:"open",send(raw){notices.push(JSON.parse(raw));}});
  function resume(active){
    const start=notices.length;
    f.call.resume();
    assert.deepEqual(notices.slice(start),[{type:"session.input_video",active}]);
  }
  function pending(){
    assert.equal(f.display.track.readyState,"ended");
    assert.doesNotMatch(f.status.textContent,/sharing (?:your camera )?with|Mute only stops audio/i);
    resume(false);
  }
  return {...f,notices,resume,pending};
}
for(const keep of ["screen","camera"])for(const outcome of ["accept","decline"])
test("return to "+keep+" alone, delayed "+outcome+" follows the accepted sender",async()=>{
  const f=observedSharing(),stop=keep==="camera"?"screen":"camera";
  await f.toggle("camera");await f.toggle("screen");
  const canvas=f.dual(),track=f.controls[keep].track;
  const gate=f.controls.single=Promise.withResolvers(),before=f.notices.length;
  await f.toggle(stop);
  assert.ok(!canvas.isConnected);assert.equal(f.preview.hidden,keep==="screen");
  if(keep==="camera")assert.equal(f.preview.children[0].srcObject,f.controls.camera);
  f.pending();
  track.muted=true;track.onmute();f.pending();
  track.muted=false;track.onunmute();f.pending();
  assert.ok(f.notices.slice(before).every(e=>!e.active));
  f.controls.single=null;
  if(outcome==="accept")gate.resolve();else gate.reject(Error("declined"));
  await f.flush();
  if(outcome==="accept"){
    assert.equal(f.display.track,track);assert.equal(track.readyState,"live");f.resume(true);
    assert.match(f.status.textContent,/Sharing with Test/);
    track.muted=true;track.onmute();f.resume(false);assert.match(f.status.textContent,/paused/);
    track.muted=false;track.onunmute();f.resume(true);
  }else{
    assert.equal(f.display.track,null);assert.equal(track.readyState,"ended");f.resume(false);
    assert.equal(f.preview.hidden,true);assert.equal(f.preview.children.length,0);
    assert.match(f.status.textContent,/Couldn’t share/);
    f.controls[keep]=media(keep);await f.toggle(keep);f.resume(true);
  }
  assert.doesNotMatch(f.status.textContent,/Starting|paused|Couldn’t share/);
  await f.close();
});

for(const renew of ["camera","screen"])for(const outcome of ["accept","decline"])
test("rapid "+renew+" restart while a single sender awaits "+outcome,async()=>{
  const f=observedSharing(),keep=renew==="camera"?"screen":"camera";
  await f.toggle("camera");await f.toggle("screen");f.dual();
  const gate=f.controls.single=Promise.withResolvers();
  await f.toggle(renew);f.pending();
  f.controls[renew]=media(renew);await f.toggle(renew);
  const retired=f.controls[renew].track,late=retired.onunmute;
  const stopping=f.toggle(renew);
  f.controls[renew]=media(renew);
  const restarting=f.toggle(renew);
  await Promise.all([stopping,restarting]);late();await f.flush();
  assert.equal(retired.readyState,"ended");f.pending();
  const next=f.controls.accept=Promise.withResolvers();f.controls.single=null;
  if(outcome==="accept")gate.resolve();else gate.reject(Error("obsolete switch refused"));
  await f.flush();
  // The surviving source is live before the new composite is accepted.
  assert.equal(f.display.track,f.controls[keep].track);f.resume(true);
  assert.match(f.status.textContent,/Sharing with Test/);
  assert.match(f.status.textContent,new RegExp("Starting "+renew));
  assert.doesNotMatch(f.status.textContent,new RegExp("Starting "+keep));
  assert.equal(f.preview.hidden,keep==="screen");
  if(keep==="camera")assert.equal(f.preview.children[0].srcObject,f.controls.camera);
  next.resolve();await f.flush();f.dual();f.resume(true);
  assert.doesNotMatch(f.status.textContent,/Starting|paused|declined/);
  await f.close();
});

test("a failed local mirror cannot report camera sharing until replacement succeeds",async()=>{
  const f=observedSharing();await f.toggle("camera");
  const old=f.preview.children[0];await f.toggle("screen");f.dual();
  const gate=f.controls.single=Promise.withResolvers();
  await f.toggle("screen");
  f.controls.refuseMirror=true;
  old.error={code:3};old.onerror();await f.flush();
  assert.equal(f.preview.hidden,true);f.pending();
  gate.resolve();await f.flush();
  assert.equal(f.display.track,f.controls.camera.track);f.resume(true);
  assert.match(f.status.textContent,/Camera preview unavailable.*Still sharing your camera with Test/);
  await f.close();
});

for(const keep of ["camera","screen"])
test("a retired "+keep+" replacement resolves while its successor is still waiting",async()=>{
  const f=observedSharing();
  await f.toggle("camera");await f.toggle("screen");f.dual();
  const gate=f.controls.single=Promise.withResolvers(),old=f.controls[keep].track;
  await f.toggle(keep==="camera"?"screen":"camera");
  const stopping=f.toggle(keep);
  const fresh=f.controls[keep]=media(keep);
  await Promise.all([stopping,f.toggle(keep)]);
  assert.equal(old.readyState,"ended");assert.equal(f.preview.hidden,true);
  const next=f.controls.single=Promise.withResolvers();
  gate.resolve();await f.flush();
  assert.equal(f.display.track,old);f.pending();
  assert.equal(f.preview.hidden,true);
  next.resolve();await f.flush();
  assert.equal(f.display.track,fresh.track);f.resume(true);
  assert.match(f.status.textContent,/Sharing with Test/);
  assert.equal(f.preview.hidden,keep==="screen");
  if(keep==="camera")assert.equal(f.preview.children[0].srcObject,fresh);
  await f.close();
});

for(const first of ["camera","screen"])for(const result of ["restore","refuse","restart"])
test("late mix after cancel leaves "+first+" waiting to "+result,async()=>{
  const f=observedSharing(),second=first==="camera"?"screen":"camera";
  await f.toggle(first);
  const original=f.display.track,mixed=f.controls.accept=Promise.withResolvers();
  await f.toggle(second);
  const single=f.controls.single=Promise.withResolvers();
  await f.toggle(second);
  if(result==="restart"){
    f.controls[second]=media(second);await f.toggle(second);
  }
  assert.equal(f.display.track,original);assert.equal(f.notices.at(-1).active,true);
  f.controls.accept=null;mixed.resolve();await f.flush();
  // Check before any resume, mute or other action can refresh the notice.
  assert.equal(f.display.track.readyState,"ended");assert.equal(original.readyState,"live");
  assert.equal(f.notices.at(-1).active,false);
  assert.doesNotMatch(f.status.textContent,/sharing (?:your camera )?with|Mute only stops audio/i);
  f.controls.single=null;
  if(result==="refuse")single.reject(Error("rejected"));else single.resolve();
  await f.flush();
  if(result==="refuse"){
    assert.equal(f.display.track,null);assert.equal(original.readyState,"ended");
    assert.equal(f.notices.at(-1).active,false);
    f.controls[first]=media(first);await f.toggle(first);
  }
  if(result==="restart")f.dual();else assert.equal(f.display.track,f.controls[first].track);
  assert.equal(f.notices.at(-1).active,true);assert.match(f.status.textContent,/Sharing with Test/);
  await f.close();
});
