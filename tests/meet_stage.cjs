// The private Meet renderer, real canvas, local tracks and mock SDP. No network.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const {chromium}=require("playwright-core");
const path=require("node:path");

let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const host="http://127.0.0.1:8000";
const demo={title:"Folding a paper plane",steps:[{
  title:"Start at the center",text:"Fold a piece of paper in half. Open it again.",
  visual:"flow",items:["Crease","Unfold","Check the center line"]
}]};
async function mount(t,native=false){
  const context=await browser.newContext({offline:true,viewport:{width:1320,height:760}});
  const page=await context.newPage(),errors=[],blocked=[];
  t.after(async()=>{
    await context.close();
    assert.deepEqual(errors,[]);
    assert.deepEqual(blocked,[]);
  });
  page.setDefaultTimeout(4000);
  page.on("pageerror",err=>errors.push(err.message));
  await page.route("**/*",route=>{
    const {origin,pathname}=new URL(route.request().url());
    const location=["/stage.html","/meet_stage.js"].includes(pathname)?"ops/meet":
      ["/presence.js","/stage.js","/portrait-image.js","/p01.png","/team.png"].includes(pathname)?"portal":null;
    if(origin!==host||!location){blocked.push(pathname);return route.abort();}
    return route.fulfill({path:path.join(__dirname,"..",location,pathname),headers:{
      "Content-Security-Policy":"default-src 'none'; script-src 'self'; img-src 'self'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'",
      "Permissions-Policy":"microphone=(), camera=(), display-capture=()"
    }});
  });
  await page.addInitScript(native=>{
    window.calls=[];
    const drawImage=CanvasRenderingContext2D.prototype.drawImage;
    CanvasRenderingContext2D.prototype.drawImage=function(image,...args){
      if(image instanceof HTMLImageElement)calls.push("portrait decoded");
      if(image instanceof HTMLCanvasElement)calls.push("camera painted");
      drawImage.call(this,image,...args);
    };
    const draw=CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText=function(text,...args){
      calls.push(text);
      if(calls.length>100)calls.shift();
      draw.call(this,text,...args);
    };
    if(native){
      // Chromium still builds the SDP. Stop before setting a local
      // description, which would gather ICE candidates and use the network.
      window.Offer=RTCPeerConnection;
      window.RTCPeerConnection=class extends Offer{
        async setLocalDescription(value){this.answer=value;}
        get localDescription(){return this.answer;}
        get iceGatheringState(){return "complete";}
      };
      return;
    }
    window.RTCPeerConnection=class {
      constructor(opts){
        window.link=this;
        this.options=opts;
        this.connectionState="connecting";
        this.iceGatheringState="complete";
        this.channels=[];
      }
      async setRemoteDescription(offer){this.remote=offer;}
      addTrack(track){this.channels.push({sender:{track}});}
      getTransceivers(){return this.channels;}
      async createAnswer(){return {type:"answer",sdp:"local"};}
      async setLocalDescription(desc){this.localDescription=desc;}
    };
  },native);
  await page.goto(host+"/stage.html");
  if(native)return page;
  const observed=await page.evaluate(async()=>{
    const answer=await studioStage.answer({type:"offer",sdp:"synthetic"});
    window.tick=props=>studioStage.update({portrait:"p03",name:"Juniper",sequence:0,camera_order:0,
      expires:Date.now()+3000,...props});
    const waiting=tick({portrait:""});
    link.connectionState="connected";
    return [answer,waiting,link.options,link.channels.map(c=>[c.sender.track.kind,c.direction]).sort()];
  });
  assert.deepEqual(observed,[{type:"answer",sdp:"local"},"waiting",{iceServers:[]},[["audio","sendonly"],["video","sendonly"]]]);
  return page;
}

async function shot(p,name){
  if(process.env.STUDIO_TEST_SHOTS)await p.locator("canvas").screenshot({
    path:path.join(process.env.STUDIO_TEST_SHOTS,"meet-"+name+".png")});
}

test("Camera with slides, then camera only and presentation only",async t=>{
  const page=await mount(t);
  const body=await require("./stage_clip.js")(browser,"meet-video");
  await page.route(host+"/motion/p03-articulation.webm",route=>route.fulfill({body,contentType:"video/webm"}));
  await page.evaluate(()=>{
    const send=tick;
    window.tick=frame=>send({motion:"articulation",...frame});
  });
  assert.equal(await page.evaluate(()=>tick({})),"rendered");
  await page.waitForFunction(()=>calls.includes("camera painted"));
  await shot(page,"camera");
  assert.equal(await page.evaluate(deck=>tick({deck,sequence:1,speaking:true}),demo),"rendered");
  await page.waitForFunction(()=>calls.includes("Start at the center"));
  await shot(page,"combined");
  await page.evaluate(()=>{calls.length=0;tick({deck:null,sequence:1});});
  assert.ok(await page.evaluate(()=>calls.includes("camera painted")&&calls.includes("Juniper")&&!calls.includes("Start at the center")));
  await page.evaluate(deck=>{calls.length=0; tick({portrait:"",deck,sequence:3});},demo);
  assert.ok(await page.evaluate(()=>calls.includes("Juniper")&&calls.includes("Start at the center")&&!calls.includes("camera painted")));
  await shot(page,"present");
});

test("A missing performance keeps the name and never puts a still on camera",async t=>{
  const page=await mount(t);
  let reads=0;
  await page.route(host+"/motion/p03-articulation.webm",route=>{
    reads++;
    return route.fulfill({status:404,body:""});
  });
  await page.evaluate(()=>tick({motion:"articulation"}));
  await page.waitForFunction(()=>calls.includes("portrait decoded"));
  await page.waitForFunction(()=>calls.filter(item=>item==="Juniper").length>=6);
  assert.equal(reads,1);
  assert.equal(await page.evaluate(()=>calls.includes("camera painted")),false);
  await page.evaluate(deck=>tick({motion:"articulation",deck,sequence:1}),demo);
  assert.equal(await page.evaluate(()=>calls.includes("Start at the center")&&!calls.includes("camera painted")),true);
  await shot(page,"unavailable");
});

test("Stage blanks on a short expiry and refuses late frames",async t=>{
  const page=await mount(t);
  await page.evaluate(deck=>tick({deck,sequence:1,expires:Date.now()+250}),demo);
  const blank=()=>[...document.querySelector("canvas").getContext("2d").getImageData(70,200,1,1).data].join(",")==="19,32,39,255";
  assert.equal(await page.evaluate(blank),false);
  await page.waitForFunction(blank);
  assert.equal(await page.evaluate(deck=>tick({deck,sequence:2,expires:Date.now()-20}),demo),false);
  assert.equal(await page.evaluate(blank),true);
  assert.equal(await page.evaluate(()=>tick({expires:null})),false);
  assert.equal(await page.evaluate(()=>tick({expires:undefined})),false);
  assert.equal(await page.evaluate(()=>tick({sequence:3,deck:{}})),false);
  assert.equal(await page.evaluate(blank),true);
  await shot(page,"expired");
});

test("Attendee offer produces a video and a silent audio sender, no incoming tracks",async t=>{
  const page=await mount(t,true);
  const answer=await page.evaluate(async()=>{
    const p=new Offer({iceServers:[]});
    p.addTransceiver("video",{direction:"recvonly"});
    p.addTransceiver("audio",{direction:"sendrecv"});
    const reply=await studioStage.answer(await p.createOffer());
    p.close();
    return reply;
  });
  assert.equal(answer.type,"answer");
  assert.deepEqual(answer.sdp.match(/a=sendonly/g),["a=sendonly","a=sendonly"]);
  assert.doesNotMatch(answer.sdp,/a=(recvonly|sendrecv|candidate:)/);
});

test("Meet · a silent Studio clip plays once, fits beside active video and clears on withdrawal",async t=>{
  const page=await mount(t);
  const body=await require("./stage_clip.js")(browser,"meet-paper");
  await page.route(host+"/motion/p03-articulation.webm",route=>route.fulfill({body,contentType:"video/webm"}));
  await page.route(host+"/clips/paper.webm",route=>route.fulfill({body,contentType:"video/webm"}));
  await page.evaluate(()=>{
    window.plays=[];
    const play=HTMLVideoElement.prototype.play;
    HTMLVideoElement.prototype.play=function(){if(!this.loop)plays.push(this);return play.call(this);};
    window.show=(sequence,options)=>tick({sequence,motion:"articulation",deck:{clip:"paper"},...options});
    window.paper=()=>document.querySelector("canvas").getContext("2d").getImageData(210,200,1,1).data[2]>100;
  });
  assert.equal(await page.evaluate(()=>show(1)),"rendered");
  await page.waitForFunction(()=>paper()&&plays[0].currentTime>0.1&&calls.includes("camera painted"));
  await shot(page,"clip-camera");
  assert.deepEqual(await page.evaluate(()=>{
    show(1,{portrait:""});
    return [paper(),plays.length,plays[0].muted,plays[0].loop,link.channels.length];
  }),[true,1,true,false,2]);
  await shot(page,"clip-only");
  await page.waitForFunction(()=>!plays[0].hasAttribute("src"));
  assert.deepEqual(await page.evaluate(()=>{show(1,{portrait:""});return [plays.length,paper()];}),[1,false]);
  await page.evaluate(()=>show(2,{portrait:""}));
  await page.waitForFunction(()=>paper()&&plays[1].currentTime>0);
  assert.deepEqual(await page.evaluate(()=>{
    show(2,{deck:null,portrait:""});
    show(2,{portrait:""});
    return [plays.length,plays[1].paused,plays[1].hasAttribute("src"),paper()];
  }),[2,true,false,false]);
  await page.evaluate(()=>show(3,{portrait:""}));
  await page.waitForFunction(()=>paper());
  await page.evaluate(()=>show(3,{portrait:"",expires:Date.now()+100}));
  await page.waitForFunction(()=>!paper()&&!plays[2].hasAttribute("src"));
  assert.equal(await page.evaluate(()=>show(2)),false);
  assert.equal(await page.evaluate(()=>plays.length),3);
  await page.evaluate(()=>show(4,{portrait:""}));
  await page.waitForFunction(()=>paper());
  assert.deepEqual(await page.evaluate(()=>{
    // Advance the visual clock while a healthy clip is still progressing.
    const clock=performance.now.bind(performance);
    Object.defineProperty(plays[3],"currentTime",{value:79});
    performance.now=()=>clock()+80001;
    show(4,{portrait:""});
    return [plays[3].paused,plays[3].hasAttribute("src"),paper()];
  }),[true,false,false]);
});

test("Meet · invalid, failed or stalled clip cannot replace the next authorized deck",async t=>{
  const page=await mount(t);
  let reads=0;
  await page.route(host+"/clips/missing.webm",route=>{
    reads++;
    return route.fulfill({status:404,body:""});
  });
  assert.equal(await page.evaluate(()=>tick({sequence:1,deck:{clip:"paper",url:"paper"}})),false);
  await page.evaluate(()=>{
    const play=HTMLVideoElement.prototype.play;
    HTMLVideoElement.prototype.play=function(){window.latest=this;return play.call(this);};
    window.show=(sequence,clip)=>tick({sequence,deck:{clip}});
    show(2,"missing");
  });
  await page.waitForFunction(()=>!latest.hasAttribute("src"));
  await page.evaluate(()=>show(2,"missing"));
  assert.equal(reads,1);
  let release;
  const held=new Promise(resolve=>{release=resolve;});
  await page.route(host+"/clips/held.webm",async route=>{await held;await route.abort();});
  const received=page.waitForRequest(host+"/clips/held.webm");
  await page.evaluate(()=>show(3,"held"));
  await received;
  assert.deepEqual(await page.evaluate(d=>{
    const clock=performance.now.bind(performance);
    performance.now=()=>clock()+8050;
    show(3,"held");
    const state=[latest.paused,latest.hasAttribute("src")];
    window.calls.length=0;
    tick({sequence:4,deck:d});
    return state;
  },demo),[true,false]);
  release();
  await page.waitForFunction(()=>calls.includes("Start at the center"));
  assert.equal(await page.evaluate(()=>tick({sequence:4,deck:null})),"rendered");
});

test("Meet · timed mouth levels follow the sent voice, then rest, revoke and stop",async t=>{
  const page=await mount(t);
  // Inspect which quadrant the real decoder paints at each playout time.
  const body=await require("./stage_clip.js")(browser,"meet-motion");
  let reads=0;
  await page.route(host+"/motion/p01-articulation.webm",route=>{
    reads++;
    return route.fulfill({body,contentType:"video/webm"});
  });
  assert.equal(await page.evaluate(()=>{
    window.base=window.clock=Date.now();
    Date.now=()=>clock;
    const draw=CanvasRenderingContext2D.prototype.drawImage;
    CanvasRenderingContext2D.prototype.drawImage=function(image,...args){
      if(image instanceof HTMLVideoElement){
        window.disc=image;
        window.position=Math.floor(args[0]*2/image.videoWidth)+2*Math.floor(args[1]*2/image.videoHeight);
      }
      return draw.call(this,image,...args);
    };
    window.sample={portrait:"p01",motion:"articulation",speaking:true,expires:base+3000,
      levels:[[base+100,1],[base+150,2],[base+200,3]]};
    return tick(sample);
  }),"rendered");
  await page.waitForFunction(()=>window.position===0);
  for(const [elapsed,value] of [[101,1],[151,2],[201,3],[305,0]]){
    await page.evaluate(ms=>{window.clock=base+ms;},elapsed);
    await page.waitForFunction(expected=>position===expected,value);
  }
  assert.deepEqual(await page.evaluate(()=>{
    tick({...sample,levels:[[clock,3]]});
    const live=[position,disc.muted,disc.loop,link.channels.length];
    tick({...sample,levels:[[clock,7]]});
    const rest=position;
    tick({portrait:"",camera_order:1,expires:base+3100});
    const withdrawn=disc.paused&&!disc.hasAttribute("src");
    const late=tick(sample);
    studioStage.end();
    return [...live,rest,withdrawn,late,tick({...sample,expires:base+3200})];
  }),[3,true,true,2,0,true,false,false]);
  assert.equal(reads,1);
});
