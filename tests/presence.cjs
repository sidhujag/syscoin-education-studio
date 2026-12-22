// Actual offline Chromium decoder and canvas. No camera, microphone or provider.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const {headers}=require("../vercel.json");
const origin="https://studio.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

async function mount(t){
  const page=await browser.newPage({viewport:{width:1320,height:780},offline:true,serviceWorkers:"block"}),unexpected=[];
  page.on("pageerror",error=>unexpected.push(error.message));
  t.after(async()=>{await page.close();assert.deepEqual(unexpected,[]);});
  await page.route("**/*",route=>{
    const {origin:host,pathname}=new URL(route.request().url());
    if(host===origin){
      if(pathname==="/")return route.fulfill({contentType:"text/html",body:"<!doctype html><body>",
        headers:Object.fromEntries(headers.filter(r=>new RegExp(r.source).test("/"))
          .flatMap(r=>r.headers.map(h=>[h.key,h.value])))});
      if(["/presence.js","/storyboard.js","/ui.js","/portrait-image.js"].includes(pathname))
        return route.fulfill({path:path.join(__dirname,"../portal",pathname),contentType:"text/javascript"});
      if(["/p01.png","/team.png"].includes(pathname))
        return route.fulfill({path:path.join(__dirname,"../portal",pathname),contentType:"image/png"});
    }
    unexpected.push(route.request().url());
    return route.abort();
  });
  await page.goto(origin);
  page.setDefaultTimeout(4500);
  await page.evaluate(async()=>{
    const {createPresence}=await import("./presence.js");
    const {video}=await import("./storyboard.js");
    window.clip=async (color,bytes=false)=>{
      const frames=[color,color].map((fill,i)=>({start_ms:i*400,end_ms:(i+1)*400,
        svg:'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="1280" height="720" fill="'+fill+'"/>'+
          '<rect x="'+(i*70)+'" width="40" height="720" fill="white"/></svg>'}));
      const data=await video({frames,duration_ms:800},()=>true,()=>{});
      return bytes?[...new Uint8Array(await data.arrayBuffer())]:URL.createObjectURL(data);
    };
    const still=document.createElement("canvas"),ctx=still.getContext("2d");
    still.width=still.height=32;
    ctx.fillStyle="#0c604c";ctx.fillRect(0,0,32,32);
    const image=URL.createObjectURL(await new Promise(resolve=>still.toBlob(resolve)));
    window.start=(source,override={})=>{
      window.states=[];
      window.view=createPresence({portrait:"fern",image,source,onChange:s=>states.push(s),...override});
      document.body.replaceChildren(view.canvas);
      window.pixel=(x=640)=>Array.from(view.canvas.getContext("2d").getImageData(x,360,1,1).data).slice(0,3);
      return view.ready;
    };
  });
  return page;
}

test("No registered performance · keep the full portrait stationary and clear on stop",async t=>{
  const p=await mount(t);
  assert.equal(await p.evaluate(()=>start()),"portrait");
  assert.deepEqual(await p.evaluate(()=>{
    view.speaking(true);
    const frame=[view.canvas.width,view.canvas.height,pixel(),pixel(0),view.hasPortrait];
    view.stop();view.speaking(true);view.stop();
    return [...frame,pixel(),view.hasPortrait,states];
  }),[1280,720,[12,96,76],[22,30,37],true,[22,30,37],false,["portrait","stopped"]]);
});

test("Reject a mismatched portrait or non-local asset before making a request",async t=>{
  const p=await mount(t);
  for(const source of [{portrait:"else",speaking:"/no.webm",listening:"/no.webm"},
    {portrait:"fern",listening:"/no.webm",speaking:"https://example.invalid/no.webm"}]){
    assert.equal(await p.evaluate(source=>start(source),source),"error");
    assert.deepEqual(await p.evaluate(()=>[states,pixel(),view.hasPortrait]),[["error"],[12,96,76],true]);
    await p.evaluate(()=>view.stop());
  }
  assert.equal(await p.evaluate(()=>start(null,{image:"https://example.invalid/no.jpg"})),"error");
  assert.equal(await p.evaluate(()=>view.hasPortrait),false);
});

test("Silent performances · respond to actual playout and interruption, across loop boundaries",async t=>{
  const p=await mount(t);
  const result=await p.evaluate(async()=>{
    const listening=await clip("blue"),speaking=await clip("red");
    return start({portrait:"fern",listening,speaking});
  });
  assert.equal(result,"ready");
  const color=i=>p.waitForFunction(i=>pixel()[i]>220&&pixel()[2-i]<35,i,{timeout:3000});
  await color(2);
  const transition=async(state,i)=>{
    await p.evaluate(state=>{
      view.canvas.hidden=state;
      window.changed=performance.now();
      view.speaking(state);
    },state);
    await color(i);
    return p.evaluate(()=>Math.round(performance.now()-changed));
  };
  const speaking=await transition(true,0),listening=await transition(false,2);
  t.diagnostic("From playout signal to changed frame, synthetic 10 fps · "+speaking+" ms speaking, "+listening+" ms listening");
  await p.waitForFunction(()=>pixel(20)[0]>200);
  await p.waitForFunction(()=>pixel(20)[0]<50);
  assert.deepEqual(await p.evaluate(()=>{view.stop();return states;}),["ready","stopped"]);
});

test("Dedicated synthetic track · render new pixels, revert on loss, stop owns the track",async t=>{
  const p=await mount(t);
  assert.equal(await p.evaluate(()=>{
    const c=document.createElement("canvas"),ctx=c.getContext("2d");
    c.width=160;c.height=90;
    window.color="yellow";
    window.draw=setInterval(()=>{ctx.fillStyle=color;ctx.fillRect(0,0,160,90);},40);
    window.track=c.captureStream(25).getVideoTracks()[0];
    return start({portrait:"fern",track});
  }),"ready");
  await p.waitForFunction(()=>pixel()[0]>210&&pixel()[1]>210);
  await p.evaluate(()=>{window.color="magenta";});
  await p.waitForFunction(()=>pixel()[0]>210&&pixel()[2]>210);
  assert.deepEqual(await p.evaluate(()=>{
    clearInterval(draw);track.dispatchEvent(new Event("ended"));
    return [view.state,states,pixel(),track.readyState];
  }),["error",["ready","error"],[12,96,76],"ended"]);
  assert.equal(await p.evaluate(()=>start()),"portrait");
});

test("Cancel before image decode · a late completion cannot relight the camera",async t=>{
  const p=await mount(t);
  assert.deepEqual(await p.evaluate(async()=>{
    const [track]=document.createElement("canvas").captureStream(1).getVideoTracks();
    const ready=start({portrait:"fern",track});
    view.stop();
    await new Promise(resolve=>requestAnimationFrame(resolve));
    return [await ready,states,view.hasPortrait,track.readyState];
  }),["stopped",["stopped"],false,"ended"]);
});

test("A broken local video is not a live participant",async t=>{
  const p=await mount(t);
  assert.deepEqual(await p.evaluate(async()=>{
    const clip=URL.createObjectURL(new Blob(["damaged"],{type:"video/webm"}));
    await start({portrait:"fern",listening:clip,speaking:clip});
    return [states,view.hasPortrait,pixel()];
  }),[["error"],true,[12,96,76]]);
});

test("Team portrait sheet · display only the selected person's tile and retain it after a failure",async t=>{
  const p=await mount(t);
  const result=await p.evaluate(async()=>{
    const sheet=document.createElement("canvas"),ctx=sheet.getContext("2d");
    sheet.width=sheet.height=400;
    ctx.fillStyle="#ff0000";ctx.fillRect(0,0,400,400);
    ctx.fillStyle="#00ff00";ctx.fillRect(200,100,100,100);
    const image={url:URL.createObjectURL(await new Promise(resolve=>sheet.toBlob(resolve))),grid:4,x:2,y:1};
    await start({portrait:"wrong"},{image});
    const actual=[states.slice(),pixel(),pixel(280),pixel(999)];
    view.stop();
    await start(null,{image:{...image,x:4}});
    return [...actual,states,view.hasPortrait];
  });
  assert.deepEqual(result,[["error"],[0,255,0],[0,255,0],[0,255,0],["error"],false]);
});

test("Camera on with stalled source · return to approved portrait, do not reopen by itself",async t=>{
  const p=await mount(t);
  await p.clock.install();
  await p.evaluate(()=>{
    const canvas=document.createElement("canvas");
    window.track=canvas.captureStream(0).getVideoTracks()[0];
    start({portrait:"fern",track});
  });
  await p.waitForFunction(()=>view.hasPortrait);
  await p.clock.fastForward(9100);
  assert.deepEqual(await p.evaluate(()=>[view.state,view.hasPortrait,pixel(),track.readyState]),
    ["error",true,[12,96,76],"ended"]);
});

test("Shipped portraits · predictably recover the correct image with motion disabled",async t=>{
  const p=await mount(t);
  for(const portrait of ["p01","p02","p10","p16"]){
    const outcome=await p.evaluate(async portrait=>{
      const {portraitImage}=await import("./portrait-image.js");
      const image=portraitImage(portrait);
      await start(null,{image,portrait});
      const before=pixel();
      view.speaking(true);
      await new Promise(resolve=>requestAnimationFrame(resolve));
      return [view.state,before,pixel()];
    },portrait);
    assert.equal(outcome[0],"portrait");
    assert.notDeepEqual(outcome[1],[22,30,37]);
    assert.deepEqual(outcome[1],outcome[2]);
    if(process.env.STUDIO_TEST_SHOTS)await p.locator("canvas").screenshot(
      {path:path.join(process.env.STUDIO_TEST_SHOTS,"presence-"+portrait+".png")});
    await p.evaluate(()=>view.stop());
  }
});

test("A synthetic audio track stays entirely outside the visual adapter",async t=>{
  const p=await mount(t);
  assert.deepEqual(await p.evaluate(async()=>{
    const audio=new AudioContext();
    const [track]=audio.createMediaStreamDestination().stream.getAudioTracks();
    const result=await start({portrait:"fern",track});
    view.stop();
    const actual=[result,track.enabled,track.readyState];
    track.stop();
    await audio.close();
    return actual;
  }),["error",true,"live"]);
});


test("Late matching performance after camera-off cannot replace a subsequent portrait",async t=>{
  const p=await mount(t);
  let release;
  const held=new Promise(resolve=>{release=resolve;});
  const requests=[];
  const bytes=Buffer.from(await p.evaluate(()=>clip("blue",true)));
  await p.route(origin+"/motion/*",async route=>{
    const path=new URL(route.request().url()).pathname;
    requests.push(path);
    if(path.endsWith("talk.webm"))await held;
    await route.fulfill({body:bytes,contentType:"video/webm"});
  });
  const received=Promise.all(["talk","listen"].map(name=>p.waitForRequest(origin+"/motion/"+name+".webm")));
  await p.evaluate(()=>{
    window.first=start({portrait:"fern",listening:"/motion/listen.webm",speaking:"/motion/talk.webm"});
  });
  await received;
  assert.deepEqual(await p.evaluate(async()=>{
    const before=[view.state,view.hasPortrait,pixel()];
    view.stop();
    return [...before,await first,await start()];
  }),["loading",true,[12,96,76],"stopped","portrait"]);
  release();
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.deepEqual(await p.evaluate(()=>[states,pixel()]),[["portrait"],[12,96,76]]);
  assert.deepEqual(requests.sort(),["/motion/listen.webm","/motion/talk.webm"]);
});

// A single decode stream with four colors in place of the four jaw poses.
// The moving bar marks the same instant in every quadrant.
async function sheet(t){
  const page=await mount(t);
  const bytes=await page.evaluate(async()=>{
    const {video}=await import("./storyboard.js");
    const frames=[0,1].map(i=>({start_ms:i*400,end_ms:(i+1)*400,
      svg:'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720">'+
        ["#0000ff","#00ff00","#ff0000","#ffff00"].map((fill,j)=>
          '<g transform="translate('+(j%2*640)+' '+(j>1?360:0)+')">'+
          '<rect width="640" height="360" fill="'+fill+'"/>'+
          '<rect x="'+(10+i*100)+'" width="45" height="360" fill="white"/></g>').join("")+'</svg>'}));
    const data=await video({frames,duration_ms:800},()=>true,()=>{});
    window.source={portrait:"p01",articulation:"/motion/p01-articulation.webm"};
    window.pose=()=>{
      const [r,g,b]=pixel().map(v=>v>180);
      return b?0:(r?g?3:2:g?1:-1);
    };
    return [...new Uint8Array(await data.arrayBuffer())];
  });
  await page.route(origin+"/motion/p01-articulation.webm",route=>
    route.fulfill({body:Buffer.from(bytes),contentType:"video/webm"}));
  return page;
}

test("Meet · select synchronized poses locally without audio or a second playback",async t=>{
  const p=await sheet(t);
  const requests=[];
  p.on("request",r=>requests.push(new URL(r.url()).pathname));
  assert.equal(await p.evaluate(()=>{
    window.AudioContext=class {constructor(){throw Error("No playout in Meet");}};
    return start(source,{portrait:"p01"});
  }),"ready");
  await p.waitForFunction(()=>pixel(60).every(v=>v>200));
  assert.deepEqual(await p.evaluate(()=>{
    const values=[pose()];
    for(const value of [1,2,3,-1,null,4,2.5,"1",0]){
      view.level(value);
      values.push(pose());
    }
    return values;
  }),[0,1,2,3,3,3,3,3,3,0]);
  await p.evaluate(()=>view.level(3));
  await p.waitForFunction(()=>pixel(60)[2]<30);
  await p.waitForFunction(()=>pixel(60)[2]>200);
  assert.deepEqual(await p.evaluate(()=>{
    const final=pose();
    view.stop();
    view.level(2);
    return [final,pixel(),states];
  }),[3,[22,30,37],["ready","stopped"]]);
  assert.deepEqual(requests,["/motion/p01-articulation.webm"]);
});

test("Shipped camera · speech moves through intermediate poses on the current frame",async t=>{
  const p=await mount(t);
  await p.route(origin+"/motion/p01-articulation.webm",route=>route.fulfill({contentType:"video/webm",
    path:path.join(__dirname,"../portal/motion/p01-articulation.webm")}));
  // Give the resting face and open vowel known pixel values on every decoded frame.
  assert.equal(await p.evaluate(async()=>{
    const ctx=CanvasRenderingContext2D.prototype,draw=ctx.drawImage;
    ctx.drawImage=function(image,...args){
      draw.call(this,image,...args);
      if(image.videoHeight!==512)return;
      this.fillStyle="#111";this.fillRect(0,0,640,512);
      this.fillStyle="#eee";this.fillRect(320,368,160,136);
    };
    return start({portrait:"p01",articulation:"/motion/p01-articulation.webm"},{portrait:"p01"});
  }),"ready");
  assert.equal(await p.evaluate(()=>pixel()[0]),17);
  const onset=await p.evaluate(()=>{view.level(3);return pixel()[0];});
  assert.ok(onset>17&&onset<190);
  await p.waitForFunction(()=>pixel()[0]>215);
  assert.equal(await p.evaluate(()=>pixel(20)[0]),17);
  await p.evaluate(()=>view.level(0));
  await p.waitForFunction(()=>pixel()[0]===17);
  await p.evaluate(()=>view.stop());
});

test("Shipped camera · expression changes during a quiet call without HTTP range support",async t=>{
  const p=await mount(t);
  const requests=[];
  await p.route(origin+"/motion/p01-articulation.webm",async route=>{
    requests.push(route.request().headers().range);
    await route.fulfill({status:200,contentType:"video/webm",
      path:path.join(__dirname,"../portal/motion/p01-articulation.webm")});
  });
  assert.equal(await p.evaluate(()=>{
    window.drawn=new Map();
    const ctx=CanvasRenderingContext2D.prototype,draw=ctx.drawImage;
    ctx.drawImage=function(image,...args){
      draw.call(this,image,...args);
      if(image.videoHeight===512){
        window.decoder=image;
        window.atlas=this.canvas;
        return;
      }
      if(!window.atlas||image!==window.atlas||args[1]!==0)return;
      // Sample actual drawn pixels, independent of the requested seek time.
      const part=Math.floor(decoder.currentTime*24/64);
      const hashes=drawn.get(part)||new Set();
      const scan=this.getImageData(608,216,64,1).data;
      hashes.add(scan.reduce((h,v)=>(h*31+v)>>>0,0));
      drawn.set(part,hashes);
    };
    window.freed=[];
    const revoke=URL.revokeObjectURL;
    URL.revokeObjectURL=url=>{freed.push(url);revoke.call(URL,url);};
    window.player=document.createElement("audio");
    return start({portrait:"p01",articulation:"/motion/p01-articulation.webm"},
      {portrait:"p01",audio:player});
  }),"ready");
  await p.waitForFunction(()=>[...drawn.values()].filter(x=>x.size>=6).length>=3,null,{timeout:14500});
  assert.deepEqual(await p.evaluate(()=>{
    const url=decoder.src;
    view.stop();
    view.stop();
    return [player.paused,url.startsWith("blob:"),!decoder.hasAttribute("src"),freed.join()===url,
      states,pixel()];
  }),[true,true,true,true,["ready","stopped"],[22,30,37]]);
  assert.deepEqual(requests,[undefined]);
});

test("A pending performance download belongs to its call and cannot continue after hang-up",async t=>{
  const p=await mount(t);
  assert.deepEqual(await p.evaluate(async()=>{
    window.fetch=(url,init)=>new Promise((resolve,reject)=>{
      window.download=init;
      init.signal.addEventListener("abort",()=>reject(init.signal.reason));
      queueMicrotask(()=>view.stop());
    });
    await start({portrait:"p01",articulation:"/motion/p01-articulation.webm"},{portrait:"p01"});
    await new Promise(resolve=>setTimeout(resolve,0));
    return [download.signal.aborted,download.credentials,download.redirect,states,pixel()];
  }),[true,"omit","error",["stopped"],[22,30,37]]);
});

test("A partial or oversized camera download stays on the portrait",async t=>{
  const p=await mount(t);
  for(const response of ["partial","length","chunked"]){
    assert.deepEqual(await p.evaluate(async kind=>{
      window.fetch=async()=>new Response(new Uint8Array(kind==="chunked"?8388609:1),{
        status:kind==="partial"?206:200,headers:kind==="length"?{"Content-Length":"8388609"}:{}
      });
      URL.createObjectURL=()=>{window.decoded=true;return "blob:unexpected";};
      const state=await start({portrait:"p01",articulation:"/motion/p01-articulation.webm"},{portrait:"p01"});
      const result=[state,view.hasPortrait,!!window.decoded];
      view.stop();
      return result;
    },response),["error",true,false]);
  }
});

test("Articulation · reject foreign or cross-identity sheets and retain a usable portrait",async t=>{
  const p=await mount(t);
  for(const articulation of ["/motion/p02-articulation.webm","https://else.invalid/motion/p01-articulation.webm",null]){
    assert.deepEqual(await p.evaluate(async articulation=>{
      const status=await start({portrait:"p01",articulation},{portrait:"p01"});
      view.level(3);
      return [status,view.hasPortrait,pixel()];
    },articulation),["error",true,[12,96,76]]);
  }
});

async function player(p){
  await p.evaluate(async()=>{
    window.synth=new AudioContext();
    const tone=window.testTone=synth.createOscillator(),sink=synth.createMediaStreamDestination();
    window.gain=synth.createGain();
    tone.connect(gain).connect(sink);
    gain.gain.value=.3;
    tone.start();
    await synth.resume();
    window.stream=sink.stream;
    window.player=new Audio();
    player.srcObject=stream;
    window.meters=[];
    window.connections=[];
    const connect=AudioNode.prototype.connect;
    AudioNode.prototype.connect=function(target,...rest){
      connections.push([this.constructor.name,target.constructor.name]);
      return connect.call(this,target,...rest);
    };
    window.AudioContext=class extends AudioContext {
      constructor(){super();meters.push(this);}
    };
  });
}

test("Private playout · measure the remote stream only, follow mute and pause and release on stop",async t=>{
  const p=await sheet(t);
  await player(p);
  assert.equal(await p.evaluate(()=>start(source,{portrait:"p01",audio:player})),"ready");
  assert.deepEqual(await p.evaluate(async()=>{
    view.level(3);view.speaking(true);
    const markers=new Set();
    for(let i=0;i<12;i++){
      markers.add(pixel(60)[0]>200);
      await new Promise(resolve=>setTimeout(resolve,50));
    }
    return [pose(),connections.length,markers.size];
  }),[0,0,1]);
  await p.evaluate(()=>player.play());
  await p.waitForFunction(()=>pose()===3);
  await p.waitForFunction(()=>pixel(60)[2]>200);
  await p.waitForFunction(()=>pixel(60)[2]<30);
  const timings=[];
  for(const [amplitude,expected] of [[.004,0],[.035,1],[.105,2],[.3,3],[0,0],[.3,3]]){
    const before=await p.evaluate(value=>{gain.gain.value=value;return performance.now();},amplitude);
    await p.waitForFunction(n=>pose()===n,expected);
    timings.push(Math.round(await p.evaluate(()=>performance.now())-before));
  }
  t.diagnostic("Synthetic gain change to observed pose 0/1/2/3/0/3 (ms): "+timings.join(", "));
  assert.ok(Math.max(...timings)<1000);
  await p.evaluate(()=>{player.muted=true;});
  await p.waitForFunction(()=>pose()===0);
  await p.evaluate(()=>{player.muted=false;});
  await p.waitForFunction(()=>pose()===3);
  await p.evaluate(()=>player.pause());
  await p.waitForFunction(()=>pose()===0);
  await p.evaluate(()=>player.play());
  await p.waitForFunction(()=>pose()===3);
  assert.deepEqual(await p.evaluate(async()=>{
    view.stop();view.stop();
    await new Promise(resolve=>setTimeout(resolve,120));
    const [track]=stream.getAudioTracks();
    return [meters.map(ctx=>ctx.state),player.srcObject===stream,player.paused,player.muted,track.readyState,
      track.enabled,connections.length>0&&connections.every(([a,b])=>a==="MediaStreamAudioSourceNode"&&b==="AnalyserNode"),
      states,pixel()];
  }),[["closed"],true,false,false,"live",true,true,["ready","stopped"],[22,30,37]]);
  assert.equal(await p.evaluate(()=>start(source,{portrait:"p01",audio:player})),"ready");
  await p.waitForFunction(()=>pose()===3);
  await p.evaluate(()=>{stream.getAudioTracks()[0].enabled=false;});
  await p.waitForFunction(()=>pose()===0);
  await p.evaluate(()=>{view.stop();player.pause();return synth.close();});
});

test("Private playout · different sounds change the mouth at constant volume",async t=>{
  const p=await sheet(t);
  await player(p);
  await p.evaluate(async()=>{
    window.overtone=synth.createOscillator();
    window.mix=synth.createGain();
    overtone.connect(mix).connect(gain);
    gain.gain.value=0;
    overtone.start();
    await player.play();
  });
  assert.equal(await p.evaluate(()=>start(source,{portrait:"p01",audio:player})),"ready");
  for(const volume of [.04,.27]){
    for(const [want,low,high,ratio] of [[1,260,910,.33],[2,260,2420,.28],[3,750,1450,.44]]){
      await p.evaluate(([a,b,r,g])=>{
        testTone.frequency.value=a;
        overtone.frequency.value=b;
        mix.gain.value=r;
        gain.gain.value=g;
      },[low,high,ratio,volume]);
      await p.waitForFunction(n=>pose()===n,want,{timeout:4000});
      await p.evaluate(()=>gain.gain.value=0);
      await p.waitForFunction(()=>pose()===0,null,{timeout:4000});
    }
  }
  await p.evaluate(()=>{view.stop();player.pause();return synth.close();});
});

test("Private playout · a replaced or detached stream cannot keep driving the pose",async t=>{
  const p=await sheet(t);
  await player(p);
  assert.equal(await p.evaluate(async()=>{
    await player.play();
    return start(source,{portrait:"p01",audio:player});
  }),"ready");
  await p.waitForFunction(()=>pose()===3);
  await p.evaluate(async()=>{
    window.quiet=synth.createMediaStreamDestination();
    player.srcObject=quiet.stream;
    await player.play();
  });
  await p.waitForFunction(()=>connections.length>=2&&pose()===0);
  await p.evaluate(async()=>{
    player.srcObject=stream;
    await player.play();
  });
  await p.waitForFunction(()=>pose()===3);
  await p.evaluate(()=>{player.srcObject=null;});
  await p.waitForFunction(()=>pose()===0);
  assert.equal(await p.evaluate(()=>{
    view.stop();
    return stream.getAudioTracks()[0].readyState;
  }),"live");
  await p.evaluate(()=>synth.close());
});

test("Broken articulation · failed playback never starts metering",async t=>{
  const p=await mount(t);
  await player(p);
  await p.route(origin+"/motion/p01-articulation.webm",route=>route.fulfill({body:"unavailable",contentType:"video/webm"}));
  assert.deepEqual(await p.evaluate(async()=>{
    await player.play();
    const state=await start({portrait:"p01",articulation:"/motion/p01-articulation.webm"},{portrait:"p01",audio:player});
    view.level(3);
    return [state,meters.length,pixel(),player.paused];
  }),["error",0,[12,96,76],false]);
  await p.evaluate(()=>{view.stop();player.pause();return synth.close();});
});

test("Analyser failure · keep the still and leave the player running",async t=>{
  const p=await sheet(t);
  await player(p);
  await p.evaluate(async()=>{
    await player.play();
    AudioContext.prototype.createMediaStreamSource=()=>{throw Error("Unavailable");};
    await start(source,{portrait:"p01",audio:player});
  });
  await p.waitForFunction(()=>view.state==="error"&&meters[0].state==="closed");
  assert.deepEqual(await p.evaluate(()=>[pixel(),player.paused,stream.getAudioTracks()[0].readyState]),
    [[12,96,76],false,"live"]);
  await p.evaluate(()=>{view.stop();player.pause();return synth.close();});
});
