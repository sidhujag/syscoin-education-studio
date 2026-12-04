// Node 22+, Chrome/Chromium, and FFmpeg with libx264. No npm dependencies.
import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { once } from "node:events";

const episodeDir = path.dirname(fileURLToPath(import.meta.url));
const output = path.resolve(process.argv[2] || "one-hash.mp4");
const chrome = process.env.CHROME_PATH || (process.platform === "darwin" ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" : "chromium");
const ffmpeg = process.env.FFMPEG_PATH || "ffmpeg";
const fps = 24;
const profile = await fs.mkdtemp(path.join(os.tmpdir(), "proof-studies-render-"));
const intermediate = path.join(path.dirname(output), "." + path.basename(output) + "." + process.pid + ".mp4");
let encoder;
const browser = spawn(chrome, ["--headless","--disable-gpu","--disable-background-networking","--disable-component-update","--no-first-run","--no-default-browser-check","--remote-debugging-pipe","--user-data-dir="+profile,"about:blank"], {stdio:["ignore","ignore","inherit","pipe","pipe"]});
const pending = new Map();
let seq = 0, input = "", browserError;
function failBrowser(error) {
  browserError = error;
  for (const waiter of pending.values()) waiter.reject(error);
  pending.clear();
}
browser.on("error", failBrowser);
browser.on("exit", code => failBrowser(new Error("Chrome exited (" + code + ")")));
browser.stdio[3].on("error", failBrowser);
browser.stdio[4].on("data", chunk => {
  input += chunk.toString();
  let boundary;
  while ((boundary = input.indexOf("\0")) >= 0) {
    const packet = JSON.parse(input.slice(0, boundary)); input = input.slice(boundary + 1);
    const waiter = pending.get(packet.id);
    if (!waiter) continue;
    pending.delete(packet.id);
    if (packet.error) waiter.reject(new Error(packet.error.message)); else waiter.resolve(packet.result);
  }
});
function send(method, params = {}, sessionId) {
  if (browserError) return Promise.reject(browserError);
  return new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, {resolve, reject});
    browser.stdio[3].write(JSON.stringify({id,method,params,sessionId}) + "\0");
  });
}
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
try {
  const {targetId} = await send("Target.createTarget", {url:"about:blank"});
  const {sessionId} = await send("Target.attachToTarget", {targetId,flatten:true});
  const tab = (method, params) => send(method, params, sessionId);
  const evaluate = async expression => {
    const result = await tab("Runtime.evaluate", {expression,returnByValue:true});
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  };
  await tab("Page.enable");
  await tab("Emulation.setDeviceMetricsOverride", {width:720,height:1280,deviceScaleFactor:1,mobile:false});
  const url = pathToFileURL(path.join(episodeDir, "index.html")); url.searchParams.set("capture","1");
  await tab("Page.navigate", {url:url.href});
  let duration;
  for (let i=0;i<100&&!duration;i++) {duration=await evaluate("window.episode?.duration");if(!duration)await delay(50);}
  if (!duration) throw new Error("Episode did not load");
  // link() publishes a completed file atomically and preserves an existing output.
  encoder = spawn(ffmpeg, ["-hide_banner","-loglevel","error","-f","image2pipe","-framerate",String(fps),"-c:v","mjpeg","-i","pipe:0","-an","-c:v","libx264","-preset","fast","-crf","19","-pix_fmt","yuv420p","-movflags","+faststart","-n",intermediate],{stdio:["pipe","ignore","inherit"]});
  let encoderError;
  const finished = new Promise((resolve,reject) => {
    encoder.on("error",reject);
    encoder.on("close",code=>code===0?resolve():reject(new Error("FFmpeg exited ("+code+")")));
  });
  finished.catch(err=>{encoderError=err;});
  encoder.stdin.on("error",err=>{encoderError=err;});
  for(let i=0;i<duration*fps;i++) {
    if(encoderError)throw encoderError;
    await evaluate("window.episode.seek("+i/fps+")");
    const {data} = await tab("Page.captureScreenshot",{format:"jpeg",quality:93,fromSurface:true});
    if(!encoder.stdin.write(Buffer.from(data,"base64")))await Promise.race([once(encoder.stdin,"drain"),finished]);
  }
  encoder.stdin.end();await finished;
  await fs.link(intermediate,output);
  console.log("Wrote "+output+" ("+duration+" seconds, 720×1280, "+fps+" fps)");
} finally {
  encoder?.kill();
  const exited = browser.exitCode!==null || browser.signalCode!==null ? Promise.resolve() : once(browser,"close").catch(()=>{});
  browser.kill();await Promise.race([exited,delay(1500)]);
  await fs.rm(intermediate,{force:true});
  await fs.rm(profile,{recursive:true,force:true,maxRetries:4,retryDelay:100});
}
