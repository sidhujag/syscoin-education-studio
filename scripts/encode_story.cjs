// Run the production encoder in offline Chromium, then decode and compare every caption band.
"use strict";
const {chromium}=require("playwright-core");
const fs=require("node:fs");
const path=require("node:path");
const assert=require("node:assert/strict");
const origin="https://render.invalid";
async function encode(packet){
  const browser=await chromium.launch({executablePath:process.env.CHROME_PATH});
  try{
    const page=await browser.newPage({offline:true,serviceWorkers:"block"});
    await page.route("**/*",route=>{
      switch(route.request().url()){
        case origin+"/":return route.fulfill({contentType:"text/html",body:"<!doctype html><title>Studio export</title>"});
        case origin+"/storyboard.js":
        case origin+"/ui.js":
          return route.fulfill({contentType:"text/javascript",
            path:path.join(__dirname,"../portal",new URL(route.request().url()).pathname)});
        default:return route.abort();
      }
    });
    await page.goto(origin);
    return await page.evaluate(async packet=>{
      const {video}=await import("/storyboard.js");
      const output=await video(packet,()=>true,()=>{});
      const movie=document.createElement("video");
      const load=(event,run)=>new Promise((resolve,reject)=>{
        movie.addEventListener(event,resolve,{once:true});
        movie.onerror=()=>reject(Error("WebM failed to decode"));
        run();
      });
      await load("loadeddata",()=>{movie.src=URL.createObjectURL(output);});
      const canvas=document.createElement("canvas");
      canvas.width=1280;canvas.height=720;
      const ctx=canvas.getContext("2d",{willReadFrequently:true});
      const band=source=>{
        ctx.drawImage(source,0,0);
        return ctx.getImageData(0,506,1280,194).data;
      };
      const scenes=[];
      for(const scene of packet.frames){
        const image=new Image();
        image.src=URL.createObjectURL(new Blob([scene.svg],{type:"image/svg+xml"}));
        await image.decode();
        const expected=band(image);
        URL.revokeObjectURL(image.src);
        await load("seeked",()=>{movie.currentTime=(scene.start_ms+scene.end_ms)/2000;});
        const got=band(movie);
        let light=0,matches=0;
        for(let i=0;i<got.length;i+=4){
          if(expected[i]>220){
            light++;
            if(got[i]>180)matches++;
          }
        }
        scenes.push({at_ms:Math.round(movie.currentTime*1000),caption_pixels:light,
          matched_fraction:light?Number((matches/light).toFixed(4)):0});
      }
      URL.revokeObjectURL(movie.src);
      const data=await new Promise((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>resolve(reader.result.split(",")[1]);
        reader.onerror=reject;reader.readAsDataURL(output);
      });
      return {data,codec:"VP8",width:movie.videoWidth,height:movie.videoHeight,
        duration_ms:Math.round(movie.duration*1000),scenes};
    },packet);
  }finally{await browser.close();}
}

async function main(){
  const [source,destination]=process.argv.slice(2);
  const packet=JSON.parse(fs.readFileSync(source,"utf8"));
  const {data,...proof}=await encode(packet);
  assert.deepEqual([proof.width,proof.height,proof.duration_ms],[1280,720,packet.duration_ms]);
  assert.ok(proof.scenes.length>=2&&proof.scenes.every(s=>s.caption_pixels>500&&s.matched_fraction>.95));
  const bytes=Buffer.from(data,"base64");
  assert.equal(bytes.readUInt32BE(0),0x1a45dfa3);
  fs.writeFileSync(destination,bytes,{flag:"wx"});
  console.log(JSON.stringify(proof));
}
main().catch(err=>{console.error(err.message);process.exitCode=1;});
