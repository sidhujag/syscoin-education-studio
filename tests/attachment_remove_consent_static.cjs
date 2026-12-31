// Detached actual mediaViewer and UI helpers, no accepted removal or original read.
// Native confirmation must identify the same attachment as the selected control.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8");
const media=read("media.js"),ui=read("ui.js"),html=read("index.html"),css=read("style.css");
function slice(s,a,b){const start=s.indexOf(a),end=s.indexOf(b,start);assert.ok(start>=0&&end>start,a);return s.slice(start,end);}
const viewer=media.slice(media.indexOf("export function mediaViewer(")).replace(/^export /,"");
assert.ok(viewer.startsWith("function mediaViewer("));
assert.ok(viewer.includes('await api("remove-media",{id:file.id,event_id:item.id,confirm:true})'));
const helpers=slice(ui,"export const $ =","export const text").replace(/^export /,"")+
 slice(ui,"export function node(","// Presentation only").replace(/^export /,"")+
 slice(ui,"export function pathIcon(","export const line").replace(/^export /,"");
const photo=slice(html,'<dialog id="photo-view"','</dialog>')+'</dialog>';
const engine=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
let browser;before(async()=>{browser=await engine.launch(engine===webkit?{}:{executablePath:process.env.CHROME_PATH})});after(()=>browser?.close());
const expected=["attachment 1 from message #81","attachment 2 from message #81","attachment 1 from message #82"];
for(const width of [320,1180])for(const mode of ["chat","thread"])test("Detached attachment removal confirmation · "+mode+" · "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:440},offline:true,serviceWorkers:"block"});
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  t.after(async()=>{await page.close();assert.deepEqual(requests,[])});
  const root=mode==="chat"?'<div id="messages"></div>':'<div class="discussion-list"></div>';
  await page.setContent("<style>"+css+"</style>"+root+photo);
  await page.evaluate(({helpers,viewer,mode})=>{
    window.actions=[];window.refreshes=0;
    const mount=new Function("mode",helpers+viewer+
      'const root=document.querySelector(mode==="chat"?"#messages":".discussion-list");'+
      'const v=mediaViewer((...args)=>{actions.push(args);throw Error("No accepted removal.")},()=>refreshes++,{root});'+
      'const data=[{id:81,media:[{id:"fixture-A",mime:"audio/wav",size:500},{id:"fixture-B",mime:"audio/wav",size:500}]},'+
      '{id:82,media:[{id:"fixture-C",mime:"audio/wav",size:500}]}];'+
      'for(const item of data){const article=node("article"),frames=node("div","frames");article.dataset.message=String(item.id);'+
      'for(const file of item.media)frames.append(v.render(item,file));article.append(frames);root.append(article)}');
    mount(mode);
  },{helpers,viewer,mode});
  const labels=await page.locator(".delete-file").evaluateAll(es=>es.map(e=>[e.ariaLabel,e.title]));
  assert.deepEqual(labels,expected.map(attachment=>["Remove "+attachment,"Remove "+attachment]));
  const messages=[];
  for(const attachment of expected){
    const control=page.getByRole("button",{name:"Remove "+attachment,exact:true});
    assert.equal(await control.count(),1);
    await control.focus();await control.scrollIntoViewIfNeeded();
    assert.ok(await control.evaluate(el=>{const r=el.getBoundingClientRect();return el===document.activeElement&&r.width>0&&r.height>0&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
    const event=page.waitForEvent("dialog"),pressed=control.press("Enter");
    const dialog=await event;assert.equal(dialog.type(),"confirm");messages.push(dialog.message());await dialog.dismiss();await pressed;
  }
  console.log("ATTACHMENT_REMOVE_CONSENT",JSON.stringify({width,mode,labels,messages}));
  assert.deepEqual(await page.evaluate(()=>({actions,refreshes,n:document.querySelectorAll(".chat-file").length})),{actions:[],refreshes:0,n:3});
  assert.deepEqual(messages,expected.map(attachment=>"Remove "+attachment+"? The attachment will be permanently removed from Studio. The message and previous replies will stay."));
});
