// Offline raster regression; fake encoder captures samples without producing media.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

test("Video paints the opaque scene once and preserves each progress sample",async t=>{
  // Keep reference and production canvases on the deterministic software
  // raster path; accelerated antialiasing can vary with the canvas backend.
  const browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--disable-gpu"]});
  t.after(()=>browser.close());
  const p=await browser.newPage({offline:true,serviceWorkers:"block"});
  await p.route("**/*",route=>{
    const url=new URL(route.request().url());
    assert.equal(url.origin,"https://story.example.invalid");
    if(url.pathname==="/")return route.fulfill({contentType:"text/html",body:"<!doctype html><title>Video fixture</title>"});
    assert.ok(["/storyboard.js","/ui.js"].includes(url.pathname));
    return route.fulfill({path:path.join(__dirname,"../portal",url.pathname)});
  });
  await p.goto("https://story.example.invalid/");
  const result=await p.evaluate(async()=>{
    const {video}=await import("/storyboard.js");
    const nativeDraw=CanvasRenderingContext2D.prototype.drawImage;
    const frameSvg=background=>`<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="1280" height="720" fill="${background}"/><circle cx="640" cy="360" r="300" fill="white"/><rect y="708" width="1280" height="12" fill="black"/></svg>`;
    const packet={duration_ms:6000,frames:[{start_ms:0,end_ms:3000,svg:frameSvg("#102d3c")},
      {start_ms:3000,end_ms:6000,svg:frameSvg("#ff9a69")}]};
    const reference=document.createElement("canvas");reference.width=1280;reference.height=720;
    const expected=reference.getContext("2d",{alpha:false,willReadFrequently:true});
    const images=await Promise.all(packet.frames.map(async frame=>{
      const img=new Image(),url=URL.createObjectURL(new Blob([frame.svg],{type:"image/svg+xml"}));
      try{img.src=url;await img.decode();return img;}finally{URL.revokeObjectURL(url);}
    }));
    let draws=0,matches=true,closed=0;
    const timing=[],progress=[];
    CanvasRenderingContext2D.prototype.drawImage=function(...args){draws++;return nativeDraw.apply(this,args);};
    window.VideoFrame=class{
      constructor(canvas,timing){Object.assign(this,{canvas,...timing});}
      close(){closed++;}
    };
    window.VideoEncoder=class{
      static async isConfigSupported(){return {supported:true};}
      constructor({output}){this.output=output;this.state="unconfigured";}
      configure(){this.state="configured";}
      encode(sample,{keyFrame}){
        const ms=sample.timestamp/1000,scene=Math.floor(ms/3000);
        const actual=sample.canvas.getContext("2d");
        nativeDraw.call(expected,images[scene],0,0);
        expected.fillStyle="#92efd0";
        expected.fillRect(0,708,1280*(ms+100)/packet.duration_ms,12);
        // Compare the entire first and last canvas at each scene boundary,
        // and the changing progress strip on every timestamp.
        const region=ms%3000===0||ms%3000===2900?[0,0,1280,720]:[0,708,1280,12];
        const a=actual.getImageData(...region).data,b=expected.getImageData(...region).data;
        matches&&=a.every((value,index)=>value===b[index]);
        timing.push([sample.timestamp,sample.duration,keyFrame]);
        this.output({byteLength:1,copyTo:data=>{data[0]=0;},type:keyFrame?"key":"delta",timestamp:sample.timestamp});
      }
      async flush(){}
      close(){this.state="closed";}
    };
    const blob=await video(packet,()=>true,pct=>progress.push(pct));
    return {draws,matches,closed,timing,progress,type:blob.type};
  });
  assert.equal(result.draws,2);
  assert.equal(result.matches,true);
  assert.equal(result.closed,60);
  assert.deepEqual(result.timing,Array.from({length:60},(_,i)=>[i*100000,100000,i===0||i===30]));
  assert.deepEqual(result.progress,[17,33,50,67,83,100]);
  assert.equal(result.type,"video/webm");
});
