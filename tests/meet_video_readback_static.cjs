// Detached, actual Meet video settings renderer with synthetic read/write outcomes.
// No device, meeting, session, media, provider or remote API is connected.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8");
const source=read("call-media.js"),ui=read("ui.js"),html=read("index.html");
function slice(s,start,end){const a=s.indexOf(start),b=s.indexOf(end,a);assert.ok(a>=0&&b>a,start);return s.slice(a,b);}
const renderer=slice(source,"export function meetVideoSettings(","// Keep the entire selected view").replace("export function","function");
const markup=slice(html,'<details id="meet-video" hidden>','<div id="calendar-invite"');
assert.ok(renderer.includes('const request={action:"visuals",member:person.id,revision,binding,...choice()}'));
const browserType=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
let browser;
before(async()=>browser=await browserType.launch(browserType===webkit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const A="a".repeat(64),B="b".repeat(64);
const initial={revision:0,binding:A,camera:false,present:false};
const cases=[
 ["confirmed",{revision:1,binding:A,camera:true,present:false},"Confirmed."],
 ["unchanged",initial,"Save unconfirmed. Current choices shown."],
 ["different choices",{revision:1,binding:A,camera:false,present:true},"Settings changed. Review the current choices."],
 ["different binding",{revision:1,binding:B,camera:true,present:false},"Settings changed. Review the current choices."],
 ["closed and reopened",{revision:1,binding:A,camera:true,present:false},""],
 ["different member",{revision:1,binding:A,camera:true,present:false},""],
 ["initial read retry",initial,""]
];
for(const width of [320,1180])for(const [mode,returned,expected] of cases)test("Detached Meet video exact readback · "+mode+" · "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:440},offline:true,serviceWorkers:"block"});
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await page.close();assert.deepEqual(requests,[])});
  await page.setContent('<style>#detail{width:94%;max-width:none;margin:0 auto;padding:4px}#person-more{max-height:360px;overflow:auto}#meet-camera,#meet-present{width:22px;height:22px}button{padding:6px}</style><dialog id="detail" open><div id="person-more">'+markup+'</div></dialog>');
  await page.evaluate(async({renderer,ui,mode,initial,returned})=>{
    // Evaluate the exact actual helper module in this detached page. WebKit
    // cannot import a blob module from its opaque about:blank origin.
    // Strip only the export declarations; keep every helper and strict mode.
    const {$,elementPlacement,ownedReader,watchFocusedReader}=new Function('"use strict";\n'+ui.replace(/^export /gm,"")+'\nreturn {$,elementPlacement,ownedReader,watchFocusedReader};')();
    const create=new Function("$","elementPlacement","ownedReader","watchFocusedReader","api","member",renderer+";return meetVideoSettings(api,member)");
    window.calls=[];window.readCount=0;window.fixtureMember="fixture-agent";
    const api=async(op,body)=>{
      calls.push({op,body:structuredClone(body)});
      const fail=()=>{const e=new Error("Synthetic unavailable");e.status=503;throw e;};
      if(Object.hasOwn(body,"revision"))return fail();
      const n=++readCount;
      if(mode==="initial read retry")return n===1?fail():returned;
      if(n===1)return initial;
      if(n===2||n===3&&!["closed and reopened","different member"].includes(mode))return fail();
      return returned;
    };
    window.settings=create($,elementPlacement,ownedReader,watchFocusedReader,api,()=>fixtureMember);
    settings.show({id:"fixture-agent",role:"staff",manager_id:"manager"},true);
  },{renderer,ui,mode,initial,returned});
  const summary=page.locator("#meet-video summary"),camera=page.locator("#meet-camera"),present=page.locator("#meet-present"),save=page.locator("#meet-video-save"),retry=page.locator("#meet-video-retry"),status=page.locator("#meet-video-status");
  await summary.press("Enter");
  const mid=[];
  if(mode==="initial read retry"){
    await retry.waitFor();mid.push(await status.textContent());await retry.press("Enter");await camera.waitFor();
  }else{
    await camera.waitFor();await camera.press("Space");assert.ok(await camera.isChecked());
    await save.press("Enter");await retry.waitFor();mid.push(await status.textContent());
    if(["closed and reopened","different member"].includes(mode)){
      if(mode==="different member")await page.evaluate(()=>{fixtureMember="fixture-next";settings.show({id:fixtureMember,role:"staff",manager_id:"manager"},true);});
      else await summary.press("Enter");await page.waitForFunction(()=>!document.getElementById("meet-video").open);
      await summary.press("Enter");await camera.waitFor();
    }else{
      await retry.press("Enter");
      await page.waitForFunction(()=>readCount===3&&!document.getElementById("meet-video-retry").hidden);
      mid.push(await status.textContent());
      await retry.press("Enter");await camera.waitFor();
    }
  }
  const result={width,mode,mid,status:await status.textContent(),
    camera:await camera.isChecked(),present:await present.isChecked(),saveDisabled:await save.isDisabled(),
    calls:await page.evaluate(()=>calls)};
  console.log("MEET_VIDEO_EXACT_READBACK "+JSON.stringify(result));
  assert.equal(result.camera,returned.camera);assert.equal(result.present,returned.present);assert.ok(result.saveDisabled);
  const reads=result.calls.filter(c=>!Object.hasOwn(c.body,"revision")),writes=result.calls.filter(c=>Object.hasOwn(c.body,"revision"));
  assert.equal(writes.length,mode==="initial read retry"?0:1);
  assert.ok(result.calls.every(c=>c.op==="voice"&&c.body.action==="visuals"));
  assert.deepEqual(result.calls.map(c=>c.body.member),result.calls.map((c,i)=>mode==="different member"&&i===result.calls.length-1?"fixture-next":"fixture-agent"));
  if(writes.length)assert.deepEqual(writes[0].body,{action:"visuals",member:"fixture-agent",revision:0,binding:A,camera:true,present:false});
  assert.equal(reads.length,mode==="initial read retry"?2:["closed and reopened","different member"].includes(mode)?3:4);
  assert.deepEqual(mid,mode==="initial read retry"?["Couldn’t load settings."]:
    ["closed and reopened","different member"].includes(mode)?["Save unconfirmed. Check the settings."]:
    ["Save unconfirmed. Check the settings.","Save unconfirmed. Check the settings."]);
  assert.equal(result.status,expected);
  if(!["closed and reopened","different member"].includes(mode))assert.equal(await page.evaluate(()=>document.activeElement.id),"meet-camera");
});
