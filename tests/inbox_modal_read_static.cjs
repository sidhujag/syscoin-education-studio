// Detached genuine reading scope + complete native inbox module. The local
// synthetic seen recorder cannot acknowledge any real message or account.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const root=path.join(__dirname,"..","portal"),read=n=>fs.readFileSync(path.join(root,n),"utf8");
const app=read("app.js"),inbox=read("inbox.js"),ui=read("ui.js"),index=read("index.html");
const start=app.indexOf("  reading(latest=true){"),end=app.indexOf("\n  canSwitch(key){",start);
assert.ok(start>=0&&end>start,"extract actual owner reading scope");
const reading="function "+app.slice(start+2,end).trimEnd().replace(/,$/,"");
const modalMarkup=id=>{
 const m=index.match(new RegExp('<dialog id="'+id+'"[\\s\\S]*?<\\/dialog>'));
 assert.ok(m,id);return m[0];
};
const inboxMarkup=modalMarkup("chat-inbox"),editMarkup=modalMarkup("message-edit"),photoMarkup=modalMarkup("photo-view");
const origin="https://studio-inbox-fixture.invalid",thread="dm:fictional",readingLock="studio-reading-"+thread;
const html='<!doctype html><html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+
 '#detail{width:min(680px,92vw);height:300px;padding:12px}#messages{height:160px;overflow:auto}#messages article{padding:6px;min-height:24px;background:#ddd}'+
 '#message-edit,#photo-view{width:min(560px,86vw);height:240px;padding:16px}dialog::backdrop{background:rgba(0,0,0,.8)}'+
 '#knowledge{position:absolute;top:0;right:0;margin:0;width:72px;height:42px}'+
 '</style><button id="open-inbox"><span id="inbox-count"></span></button><button><span id="work-count"></span></button>'+
 '<span id="rail-stale" hidden></span>'+inboxMarkup+editMarkup+photoMarkup+'<dialog id="chat-history"></dialog>'+
 '<dialog id="detail"><button id="show-edit">Edit fixture</button><button id="show-photo">Photo fixture</button><button id="show-knowledge">Dock Knowledge</button>'+
 '<div id="messages" tabindex="0"><article data-message="10">Earlier fictional message</article></div><dialog id="knowledge" aria-label="Knowledge"><button>Results</button></dialog></dialog>'+
 '<script type="module" src="/fixture.js"></script></html>';
const script=`import {inboxPanel} from "/inbox.js";
const $=id=>document.getElementById(id),tools={reading:()=>null},apps={obscured:()=>false};
let selected="fictional",waitingRoster=null,messageCursor=null;
const conversation=()=>"${thread}";
${reading}
window.calls=[];window.notifications=[];window.readScope=reading;
window.Notification=class{static permission="granted";static async requestPermission(){return "granted";}constructor(title,options){this.title=title;this.options=options;this.closed=false;notifications.push(this);}close(){this.closed=true;this.onclose?.();}};
localStorage.setItem("studio.chat.alerts","1");localStorage.setItem("studio.chat.last","0");
const api=async(op,body)=>{calls.push({op,body});return {through:body.through};};
const panel=inboxPanel({api,owner:()=>true,name:key=>key,open:()=>{throw Error("No actual conversation action");},reading,
 refresh:()=>{},canSwitch:()=>false,version:()=>1,unread:()=>{}});
$("detail").showModal();$("messages").focus();
$("show-edit").onclick=()=>$("message-edit").showModal();
$("show-photo").onclick=()=>$("photo-view").showModal();
$("show-knowledge").onclick=()=>$("knowledge").show();
window.push=id=>{
 const post=document.createElement("article");post.dataset.message=id;post.textContent="New fictional message "+id;
 $("messages").append(post);$("messages").scrollTop=$("messages").scrollHeight;
 panel.update({unread:1,latest:[{thread:"${thread}",id,kind:"dm",sender:"fictional",count:1}]});
};
window.poll=()=>panel.seen();
window.startModalFixture=()=>panel.update({unread:0,latest:[]});
window.fixtureReady=true;
`;
const useW=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
after(()=>browser?.close());
const flush=p=>p.evaluate(()=>navigator.locks.request("studio-inbox",()=>{}));
const lock=(p,key)=>p.evaluate(async key=>(await navigator.locks.query()).held.some(l=>l.name===key),key);
const waitLock=async(p,wanted)=>{for(let i=0;i<80;i++){if(await lock(p,readingLock)===wanted)return true;await p.waitForTimeout(20);}return false;};
const messages=(p)=>p.evaluate(()=>({calls:structuredClone(calls),notifications:notifications.map(n=>({body:n.options.body,tag:n.options.tag,closed:n.closed})),read:readScope(),exact:readScope(false),unread:document.getElementById("open-inbox").ariaLabel}));
async function context(t,width){
 browser??=await (useW?webkit:chromium).launch(useW?{}:{executablePath:process.env.CHROME_PATH});
 const context=await browser.newContext({viewport:{width,height:640},offline:!useW,ignoreHTTPSErrors:true,serviceWorkers:"block"});t.after(()=>context.close());
 const requests=[];
 await context.route("**/*",async route=>{
  const url=new URL(route.request().url());requests.push(url.href);
  if(url.origin!==origin)throw Error("Detached fixture attempted external request");
  const files={"/":html,"/fixture.js":script,"/inbox.js":inbox,"/ui.js":ui,"/observer":"<!doctype html><title>Detached lock observer</title>","/favicon.ico":""};
  assert.ok(Object.hasOwn(files,url.pathname),url.pathname);
  await route.fulfill({contentType:url.pathname.endsWith(".js")?"text/javascript":"text/html",body:files[url.pathname]});
 });
 const p=await context.newPage(),errors=[];p.on("pageerror",e=>errors.push(e.message));
 await p.goto(origin+"/");await p.bringToFront();
 await p.waitForFunction(()=>window.fixtureReady&&document.hasFocus());
 await p.evaluate(()=>startModalFixture());
 assert.equal(await waitLock(p,true),true);
 t.after(()=>{assert.deepEqual(errors,[]);assert.ok(requests.every(u=>new URL(u).origin===origin));});
 return {p};
}
for(const width of [320,1180])for(const mode of ["edit","photo","docked"])
test("Owner inbox native modal visibility and exact reading lock · "+width+" "+mode,async t=>{
 const {p}=await context(t,width);
 let dialog,selection;
 {
  dialog=mode==="edit"?"#message-edit":mode==="photo"?"#photo-view":"#knowledge";
  await p.locator("#show-"+(mode==="docked"?"knowledge":mode)).click();
  await p.waitForFunction(({dialog,modal})=>document.querySelector(dialog).open&&document.querySelector(dialog).matches(":modal")===modal,{dialog,modal:mode!=="docked"});
  if(mode==="edit"){
   selection=await p.locator("#message-edit textarea").first().evaluate(el=>{el.value="Fictional unsent correction";el.focus();el.setSelectionRange(1,8,"backward");return {value:el.value,start:el.selectionStart,end:el.selectionEnd,direction:el.selectionDirection};});
  }
 }
 // Observe the real shared lock immediately, before another Inbox poll.
 let held=await lock(p,readingLock);
 for(let i=0;i<50&&held!==(mode==="docked");i++){await p.waitForTimeout(10);held=await lock(p,readingLock);}
 await p.evaluate(()=>push(11));await flush(p);await p.waitForTimeout(20);
 const behind=await p.locator("#messages article[data-message='11']").evaluate(el=>{
  const r=el.getBoundingClientRect(),box=el.parentElement.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
  return {fits:r.top>=box.top&&r.bottom<=box.bottom,hit:el.contains(hit),active:document.activeElement.closest("dialog")?.id,focused:document.hasFocus(),hidden:document.hidden};
 });
 const during=await messages(p);
 const selected=selection&&await p.locator("#message-edit textarea").first().evaluate(el=>({value:el.value,start:el.selectionStart,end:el.selectionEnd,direction:el.selectionDirection,focused:document.activeElement===el}));
 await p.locator(dialog).evaluate(el=>el.close());
 await p.waitForFunction(()=>document.hasFocus()&&readScope()!==null);
 await p.evaluate(()=>poll());await flush(p);await p.waitForTimeout(20);const after=await messages(p);
 console.log("INBOX_MODAL_READER",JSON.stringify({width,mode,held,behind,during,selected,after}));
 assert.ok(behind.fits,"new message genuinely occupies the current reader");
 assert.equal(held,mode==="docked","old reading lock must immediately leave an actual native overlay");
 if(mode==="docked"){
  assert.ok(behind.hit);assert.deepEqual(during.calls,[{op:"seen",body:{thread,through:11}}]);
  assert.deepEqual(during.notifications,[]);assert.equal(during.unread,"Inbox");
 }else{
  assert.ok(!behind.hit&&behind.active===dialog.slice(1),"native overlay blocks message hit");
  assert.deepEqual(during.calls,[],"obscured or unfocused conversation must not mark unseen message");
  assert.equal(during.read,null);assert.equal(during.exact,null);assert.equal(during.unread,"Inbox, 1 unread");
  assert.deepEqual(during.notifications,[{body:"New direct message",tag:"studio-"+thread,closed:false}]);
  if(selection)assert.deepEqual(selected,{...selection,focused:true});
 }
 assert.deepEqual(after.calls,[{op:"seen",body:{thread,through:11}}]);assert.equal(after.unread,"Inbox");
 if(mode!=="docked")assert.ok(after.notifications.every(n=>n.closed));
 assert.ok(await waitLock(p,true));
});

test("Extracted owner reading never marks hidden or unfocused documents",()=>{
 const box={clientHeight:100,scrollHeight:100,scrollTop:0};
 const elements={"detail":{open:true},"chat-history":{open:false},"chat-inbox":{open:false},"messages":box};
 const document={hidden:false,focused:true,hasFocus(){return this.focused},querySelector(){return null}};
 const readScope=new Function("document","$","tools","apps","selected","waitingRoster","messageCursor","conversation","return "+reading)
  (document,id=>elements[id],{reading:()=>null},{obscured:()=>false},"fictional",null,null,()=>thread);
 for(const [hidden,focused,expected] of [[false,true,thread],[true,true,null],[false,false,null]]){
  document.hidden=hidden;document.focused=focused;
  assert.equal(readScope(),expected);assert.equal(readScope(false),expected);
 }
});
