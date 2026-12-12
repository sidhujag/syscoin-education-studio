// Node.js 22+, Chrome or Chromium, and FFmpeg with libx264.
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import fs from "node:fs/promises";
import os from "node:os";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { parseArgs } from "node:util";

const FPS = 24;
const wideScreen = new Set(["proof-in-motion", "syscoin-stack", "syscoin-story"]);
const CHROME = process.env.CHROME_PATH || (
  process.platform === "darwin" ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" : "chromium"
);
const binaryDir = fileURLToPath(new URL("../.studio/tools/imageio_ffmpeg/binaries/", import.meta.url));
const localEncoder = (await fs.readdir(binaryDir).catch(() => [])).find(name => name.startsWith("ffmpeg-"));
const FFMPEG = process.env.FFMPEG_PATH || (localEncoder && path.join(binaryDir, localEncoder)) || "ffmpeg";

function episodeURL(runID, edition) {
  const standalone = runID === "one-proof" || wideScreen.has(runID);
  if (!standalone && !/^[0-9a-f]{32}$/.test(runID)) throw new Error("Provide a completed Studio run ID or a known presentation.");
  const origin = new URL(process.env.STUDIO_URL || "http://127.0.0.1:8765");
  if (
    !["http:", "https:"].includes(origin.protocol) ||
    !["127.0.0.1", "[::1]", "localhost"].includes(origin.hostname) ||
    origin.username || origin.password || origin.pathname !== "/" || origin.search || origin.hash
  ) {
    throw new Error("Set STUDIO_URL to the Studio loopback origin.");
  }
  const path = standalone ? "/episodes/" + runID + "/" : "/runs/" + runID + "/episode/";
  return new URL(path + "?render=" + edition, origin).href;
}

function chromeClient(profile) {
  const process = spawn(
    CHROME,
    [
      "--headless", "--disable-gpu", "--disable-background-networking", "--disable-component-update",
      "--no-first-run", "--no-default-browser-check", "--hide-scrollbars",
      "--remote-debugging-pipe", "--user-data-dir=" + profile, "about:blank",
    ],
    { stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"] },
  );
  const calls = new Map();
  let sequence = 0;
  let buffer = "";
  let failure = null;

  function fail(error) {
    if (failure) return;
    failure = error;
    for (const callback of calls.values()) {
      clearTimeout(callback.timer);
      callback.reject(error);
    }
    calls.clear();
  }

  process.on("error", () => fail(new Error("Chrome could not start. Set CHROME_PATH to a working Chrome binary.")));
  process.on("exit", (code, signal) => fail(new Error("Chrome closed during rendering (" + (signal ?? code) + ").")));
  process.stdio[3].on("error", () => fail(new Error("The Chrome debugging pipe closed.")));
  process.stdio[4].on("error", () => fail(new Error("The Chrome debugging pipe closed.")));
  process.stdio[4].setEncoding("utf8");
  process.stdio[4].on("data", (chunk) => {
    buffer += chunk;
    let boundary = buffer.indexOf("\0");
    while (boundary >= 0) {
      const message = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 1);
      let packet;
      try {
        packet = JSON.parse(message);
      } catch {
        fail(new Error("Chrome sent an invalid debugging response."));
        return;
      }
      const callback = calls.get(packet.id);
      if (callback) {
        calls.delete(packet.id);
        clearTimeout(callback.timer);
        if (packet.error) callback.reject(new Error("Chrome could not " + callback.method + "."));
        else callback.resolve(packet.result);
      }
      boundary = buffer.indexOf("\0");
    }
  });

  function send(method, params = {}, sessionId) {
    if (failure) return Promise.reject(failure);
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      const timer = setTimeout(() => {
        calls.delete(id);
        reject(new Error("Chrome timed out during " + method + "."));
      }, 15000);
      calls.set(id, { resolve, reject, method, timer });
      process.stdio[3].write(JSON.stringify({ id, method, params, sessionId }) + "\0");
    });
  }

  async function close() {
    if (process.exitCode !== null || process.signalCode !== null || !process.pid) return;
    const finished = once(process, "close").catch(() => {});
    process.kill();
    await Promise.race([finished, delay(1500)]);
  }

  return { send, close };
}

function encoderClient(target, soundtrack) {
  const audio = soundtrack
    ? ["-i", soundtrack, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy", "-shortest"]
    : ["-an"];
  const process = spawn(
    FFMPEG,
    [
      "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(FPS),
      "-c:v", "mjpeg", "-i", "pipe:0", ...audio, "-c:v", "libx264", "-preset", "veryfast",
      "-crf", "19", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-n", target,
    ],
    { stdio: ["pipe", "ignore", "inherit"] },
  );
  let failure;
  const finished = new Promise((resolve, reject) => {
    process.on("error", () => reject(new Error("FFmpeg could not start. Set FFMPEG_PATH to a working binary.")));
    process.on("close", (code) => {
      if (code === 0) resolve();
      else reject(new Error("FFmpeg exited with status " + code + "."));
    });
  });
  finished.catch((error) => { failure = error; });
  process.stdin.on("error", () => { failure ||= new Error("FFmpeg stopped accepting frames."); });

  async function write(jpeg) {
    if (failure) throw failure;
    await new Promise((resolve, reject) => {
      process.stdin.write(jpeg, (error) => {
        if (error) reject(failure ?? new Error("FFmpeg stopped accepting frames."));
        else resolve();
      });
    });
  }

  return {
    write,
    async finish() { process.stdin.end(); await finished; },
    async close() {
      if (process.exitCode !== null || process.signalCode !== null || !process.pid) return;
      process.kill();
      await Promise.race([finished.catch(() => {}), delay(1500)]);
    },
  };
}

async function render(runID, filename, previewSeconds, social, board, direction) {
  const edition = social ? "social" : wideScreen.has(runID) ? "screening" : "vertical";
  const url = episodeURL(runID, edition);
  const [width, height] = { social: [720, 1280], screening: [1280, 720], vertical: [1080, 1920] }[edition];
  if (board && path.basename(filename)!=="storyboard.json") throw new Error("Use storyboard.json for preflight.");
  if (!board && !/\.mp4$/i.test(filename)) throw new Error("Use an output path ending in .mp4.");
  const output = path.resolve(filename);
  try {
    await fs.access(output);
    throw new Error("The output already exists. Choose a fresh filename.");
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  const intermediate = path.join(path.dirname(output), "." + path.basename(output) + "." + randomUUID() + ".mp4");
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), "syscoin-studio-render-"));
  let browser;
  let encoder;

  try {
    browser = chromeClient(profile);
    const { targetId } = await browser.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
    const tab = (method, params) => browser.send(method, params, sessionId);
    async function evaluate(expression) {
      const result = await tab("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
      if (result.exceptionDetails) {
        const reason = (result.exceptionDetails.exception?.description || result.exceptionDetails.text).split("\n", 1)[0];
        throw new Error("The presentation renderer failed during " + expression + ". " + reason);
      }
      return result.result.value;
    }
    await tab("Page.enable");
    await tab("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
    const navigation = await tab("Page.navigate", { url });
    if (navigation.errorText) throw new Error("Open Studio on loopback before rendering.");
    let duration;
    for (let attempt = 0; attempt < 100 && !duration; attempt += 1) {
      duration = await evaluate("typeof window.readerSeek === 'function' ? (typeof window.readerDuration === 'function' ? window.readerDuration() : window.readerDuration) : 0");
      if (!duration) await delay(100);
    }
    if (typeof duration !== "number" || !Number.isFinite(duration) || duration <= 0) {
      throw new Error("The completed episode did not load a valid vertical timeline.");
    }
    await evaluate("document.fonts.ready.then(() => true)");
    if (board || direction) {
      const plan = await evaluate("window.readerStoryboard");
      if (!plan?.shots?.length) throw new Error("Only generated films have a Studio storyboard.");
      Object.assign(plan, { fps: FPS, edition, frames: Math.ceil(duration*FPS), width, height });
      if (board) {
        // Three real frames per direction. Include a decision with its alternatives visible.
        const focus = plan.shots.find(s => s.active >= 0) || plan.shots[Math.floor(plan.shots.length/2)];
        plan.stills = [plan.shots[0], focus, plan.shots.at(-1)].map(s => (s.start+s.end)/2);
        for (const style of plan.directions) {
          await evaluate("window.readerDirection("+JSON.stringify(style)+")");
          for (const [index,t] of plan.stills.entries()) {
            await evaluate("window.readerSeek("+t+")");
            const { data } = await tab("Page.captureScreenshot", {
              format: "jpeg", quality: 88, fromSurface: true, clip:{x:0,y:0,width,height,scale:540/width},
            });
            await fs.writeFile(path.join(path.dirname(output), style+"-"+index+".jpg"), Buffer.from(data,"base64"));
          }
        }
        await fs.writeFile(output, JSON.stringify(plan,null,2), {flag:"wx"});
        return;
      }
      if (!plan.directions.includes(direction)) throw new Error("Invalid motion direction.");
      const expected = JSON.parse(await fs.readFile(path.join(path.dirname(output),"storyboard.json"), "utf8"));
      delete expected.stills;
      if (JSON.stringify(plan) !== JSON.stringify(expected)) throw new Error("Film changed after direction selection.");
      await evaluate("window.readerDirection("+JSON.stringify(direction)+")");
    }
    const soundtrack = runID === "syscoin-story" ? fileURLToPath(new URL("../episodes/syscoin-story/score.m4a", import.meta.url)) : null;
    encoder = encoderClient(intermediate, soundtrack);
    if (social && duration > 90) throw new Error("The social edition exceeds its 90-second ceiling.");
    const frames = Math.ceil(Math.min(duration, previewSeconds) * FPS);
    for (let frame = 0; frame < frames; frame += 1) {
      await evaluate("window.readerSeek(" + (frame / FPS) + ")");
      const { data } = await tab("Page.captureScreenshot", {
        format: "jpeg", quality: 93, fromSurface: true, captureBeyondViewport: false,
      });
      await encoder.write(Buffer.from(data, "base64"));
    }
    await encoder.finish();
    // A hard link publishes the completed video atomically without replacing an existing output.
    await fs.link(intermediate, output);
    console.log("Wrote " + output + " (" + (frames / FPS).toFixed(2) + "s, " + width + "×" + height + ", " + FPS + " fps" + (previewSeconds < duration ? ", preview" : "") + ").");
  } finally {
    await encoder?.close();
    await browser?.close();
    await fs.rm(intermediate, { force: true });
    await fs.rm(profile, { recursive: true, force: true, maxRetries: 4, retryDelay: 100 });
  }
}

try {
  const { values, positionals } = parseArgs({
    options: { board: {type:"boolean"}, direction: {type:"string"}, social: { type: "boolean", default: false }, help: { type: "boolean", short: "h" }, seconds: { type: "string" } },
    allowPositionals: true,
  });
  const [runID, filename] = positionals;
  if (positionals.length > 2) throw new Error("Provide one run ID and optional output filename.");
  if (values.help || !runID) {
    console.log("Usage: node scripts/render-run.mjs RUN_ID|one-proof|proof-in-motion|syscoin-stack|syscoin-story [output.mp4] [--social] [--seconds N]");
    console.log("Use --social for the short 720×1280 edition or --seconds for a preview. Optional environment: STUDIO_URL, CHROME_PATH, FFMPEG_PATH.");
  } else {
    const previewSeconds = values.seconds === undefined ? Infinity : Number(values.seconds);
    if (values.seconds !== undefined && (!Number.isFinite(previewSeconds) || previewSeconds <= 0)) {
      throw new Error("Set --seconds to a positive number.");
    }
    await render(runID, filename ?? (runID + (values.social ? "-social.mp4" : ".mp4")), previewSeconds, values.social, values.board, values.direction);
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
