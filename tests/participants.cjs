// Offline Chromium. Mount just the participant client with an in-memory API.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="https://studio.example.invalid";
// Move the caret within an editor. Home and End still scroll list readers.
const lineStartKey=process.platform==="darwin"?"Meta+ArrowLeft":"Home";
const lineEndKey=process.platform==="darwin"?"Meta+ArrowRight":"End";
let browser,server;
before(async()=>{
  server=await chromium.launchServer({executablePath:process.env.CHROME_PATH});
  browser=await chromium.connect(server.wsEndpoint());
});
// Each fixture already closes its page and verifies its captured errors.
// The isolated browser process has no persistent state. Terminate it
// explicitly instead of letting a stuck Chromium shutdown block the gate.
after(async()=>{if(server)await server.kill();});

async function mount(t,width,timezoneId,{height=760,passiveDirectory=false,mouse=false,touch=width<500}={}){
  // WebKit only accepts a native wheel on a desktop page. Keep the same
  // narrow viewport and touch capability for these mouse inputs.
  const mobile=width<500&&!(mouse&&browser.browserType().name()==="webkit");
  const page=await browser.newPage({viewport:{width,height},isMobile:mobile,hasTouch:touch,
    offline:true,serviceWorkers:"block",timezoneId});
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.setDefaultTimeout(3200);
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  await page.route("**/*",route=>{
    const url=new URL(route.request().url());
    if(url.origin===origin&&url.pathname==="/")return route.fulfill({contentType:"text/html",
      headers:{"Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:"},body:
      '<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">'+
      '<link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/participants.css"><link rel="stylesheet" href="/portraits.css">'+
      '<header><div class="shell mast"><a class="brand"><img src="/syscoin.svg" width="31" height="31">Syscoin <b>Studio</b></a>'+
      '<div class="actions" id="profile"><button class="quiet">Sign out</button></div></div></header>'+
      '<main class="shell"><div id="alert" hidden></div><section id="participant-home"></section></main>'+
      require("node:fs").readFileSync(path.join(__dirname,"../portal/index.html"),"utf8").match(/<dialog id="document-reader"[\s\S]*?<\/dialog>/)[0]});
    if(url.origin!==origin||!/^\/((participants|ui|chat|message-edits|media|document-reader|pdf-reader|work|portraits|portrait-image)\.js|(participants|style|portraits)\.css|pdf(?:\.worker)?\.mjs|(?:jbig2|openjpeg)_nowasm_fallback\.js|syscoin\.svg|(?:p01|team)\.png)$/.test(url.pathname)){
      errors.push("Unexpected request");return route.abort();
    }
    return route.fulfill({path:path.join(__dirname,"../portal",url.pathname)});
  });
  await page.goto(origin);
  await page.evaluate(async passiveDirectory=>{
    const {participantHome}=await import("/participants.js");
    const me={id:"human-"+"1".repeat(32),name:"Marie Weber"};
    const joined={id:"human-"+"2".repeat(32),name:"Luis Kim"};
    const members=[{id:"ana",name:"Ana Cruz",role:"Product engineer"},{id:"kai",name:"Kai Lee",role:"Coordinator"}];
    const channels=[{id:1,title:"Release planning",latest:42,revision:2,updated_at:1800000042},
      {id:2,title:"Design",latest:0,revision:7,updated_at:0}];
    const info={...me,channels,members,tasks:[
      {key:"peer:3",title:"Check the release notes",state:"working",workers:["ana"],links:[{id:40,thread:"group:1"}]},
      {key:"peer:4",title:"Test a cold start",state:"open",workers:[],links:[]}]};
    const calls=[],saved=new Map(),names={owner:"Owner",ana:"Ana Cruz",kai:"Kai Lee",[me.id]:me.name};
    const messages={1:[],2:[]};
    function add(group,id,member_id,body,reply_to){
      const row={id,kind:"group",member_id,created_at:1800000000+id,body};
      const items=messages[group];
      if(reply_to){
        const parent=items.find(m=>m.id===reply_to);
        row.reply={member_id:parent.member_id,body:parent.body,id:reply_to};
        parent.discussion=row.discussion={root:reply_to,count:(parent.discussion?.count||0)+1,latest:id};
      }
      items.push(row);channels.find(c=>c.id===group).latest=id;
    }
    for(let i=1;i<=38;i++)add(1,i,"kai","Progress report "+i);
    add(1,39,"owner","The patch is ready to try.");
    add(1,40,"ana","I ran a clean install on both machines. Could someone check the release notes?");
    add(1,41,me.id,"On it. I’ll post an update here.",40);
    add(1,42,"kai","We can ship once both checks pass.");
    let signedIn=true,sequence=100;
    if(passiveDirectory)Object.assign(info,{name:"María Fernanda García de la Cruz",channels:[],
      members:(Array.isArray(passiveDirectory)?passiveDirectory:["Ana Cruz","Kai Lee","Mateo Soto","Amara Lewis","Hana Mori","Salma Hassan"]).map((name,i)=>({
        id:"reader-"+i,name,role:"Educational reviewer"
      })),tasks:[{key:"reading-1",title:"Read the public educational notes",state:"open",workers:[],links:[]}]});
    window.fixture={info,messages,saved,calls,add,people:[me],joined,
      auth:{role:passiveDirectory?"viewer":"participant",expires_at:Date.now()/1000+3600},logout(){signedIn=false;home.clear();}};
    const api=async (op,body,query="")=>{
      const f=window.fixture;
      calls.push(structuredClone({op,body,query}));
      if(passiveDirectory&&op!=="channel-list")throw Error("Unexpected non-directory action "+op);
      if(op==="channel-list"){
        const result=structuredClone(info),cursor=new URLSearchParams(query).get("before");
        if(f.pages)Object.assign(result,f.pages[cursor||"first"]);
        if(f.holdDirectory){f.holdDirectory=false;await new Promise(resolve=>{f.releaseDirectory=resolve;});}
        if(f.directoryError)throw Object.assign(Error("Workspace update failed"),{status:f.directoryError});
        return result;
      }
      if(op==="channel-read"){
        const q=new URLSearchParams(query),id=Number(q.get("member").slice(6));
        const group=channels.find(c=>c.id===id),root=Number(q.get("root"));
        const focus=messages[id].find(m=>m.id===root);
        const roots=focus?.reply?messages[id].find(m=>m.id===focus.reply.id):focus;
        if(root&&f.blockedRoots?.includes(root))throw Object.assign(Error("Select a message from this group."),{status:409});
        if(root&&f.disconnected)throw Error("Connection interrupted");
        const rows=messages[id].filter(m=>(!q.has("before")||m.id<Number(q.get("before")))&&(!root||m.reply?.id===roots.id));
        const items=rows.slice(-40);
        const data=structuredClone({thread:"group:"+id,names,root:roots,group:{id,revision:group.revision,title:group.title,
          members:id===1?(f.groupMembers||["ana","kai"]):[],people:f.people},items,before:rows.length>40?items[0].id:null});
        if(f.heldPreviewVerification&&q.get("before")==="40"&&!root){
          const result=f.heldPreviewVerification;f.heldPreviewVerification=null;
          await new Promise(resolve=>{f.releasePreviewVerification=resolve;});
          if(result==="failure")throw Object.assign(Error("Synthetic delayed read failure"),{status:503});
          if(result==="mismatch"){
            const post=data.items.find(item=>item.id===39);
            if(post)post.previews=post.previews.filter(file=>file.slot!==0);
          }
        }
        if(f.withdrawPreviewCheck&&q.get("before")==="40"&&!root){
          const post=data.items.find(item=>item.id===39);
          if(post)post.previews=post.previews.filter(file=>file.slot!==0);
        }
        if(f.wait&&(!f.waitForThread||root)){
          f.wait=false;await new Promise(resolve=>{f.release=resolve;});
        }
        if(!root&&!q.has("before")&&f.latestPreviewReadError)
          throw Object.assign(Error("Synthetic latest page failure"),{status:f.latestPreviewReadError});
        if(!root&&f.channelError)throw Object.assign(Error("Channel read failed"),{status:f.channelError});
        return data;
      }
      if(op==="channel-preview"){
        if(f.delayPreview)await new Promise(resolve=>{f.finishPreview=resolve;});
        if(f.failedPreview)throw Object.assign(Error("Denied"),{status:f.failedPreview});
        return {data:f.bytes};
      }
      if(op==="channel-upload"){
        if(!channels.some(c=>c.id===body.group_id))throw Object.assign(Error("No current channel"),{status:403});
        if(f.holdUpload){f.holdUpload=false;await new Promise(resolve=>{f.finishUpload=resolve;});}
        if(f.expirePart===body.part){delete f.expirePart;throw Object.assign(Error("Upload expired"),{status:400,code:"expired"});}
        if(f.failUpload){f.failUpload=false;throw Error("Upload receipt unavailable");}
        return {ok:true};
      }
      if(op==="channel-file"){
        const item=messages[body.group_id]?.find(m=>m.id===body.event),file=item?.files?.find(f=>f.slot===body.slot&&f.sha256===body.sha256);
        if(!file)throw Object.assign(Error("File unavailable"),{status:404});
        if(f.fileDelay){f.fileDelay=false;await new Promise(resolve=>{f.finishFile=resolve;});}
        if(f.fileError)throw Object.assign(Error("Denied"),{status:f.fileError});
        const part=f.fileParts[body.part];
        return {event:body.event,part:body.part,file:{...file},data:f.fileCorrupt?f.badFileParts[body.part]:part};
      }
      if(op!=="channel-post")throw Error("Unexpected action");
      if(saved.has(body.request_id))return saved.get(body.request_id);
      if(f.timeoutBeforePost){f.timeoutBeforePost=false;throw Error("Connection interrupted before commit");}
      const g=channels.find(c=>c.id===body.group_id);
      if(f.newAgent&&body.reply_to&&body.body.includes("@Ana Cruz")){
        throw Object.assign(Error("Start a new channel post to reach the tagged agents. This thread is unavailable to one or more of them."),
          {status:409,code:"thread_unavailable"});
      }
      if(f.conflict){g.revision++;f.people.push(joined);f.conflict=false;}
      if(g.revision!==body.revision)throw Object.assign(Error("Membership changed"),
        {status:409,code:f.confirmAudience?"audience_changed":undefined});
      if(f.delay)await new Promise(resolve=>{f.complete=resolve;});
      add(g.id,++sequence,me.id,body.body,body.reply_to);
      const receipt={event_id:sequence,responders:body.body.includes("@Ana Cruz")?["ana"]:[]};
      saved.set(body.request_id,receipt);
      if(f.lost){f.lost=false;throw Error("Receipt lost");}
      return receipt;
    };
    window.home=participantHome({root:document.querySelector("#participant-home"),api,session:()=>signedIn?fixture.auth:null,apps:()=>fixture.apps});
    await home.refresh();
  },passiveDirectory);
  return page;
}
const button=(p,name)=>p.getByRole("button",{name,exact:true});
async function participantMenu(row){
  await row.locator(".message-more").press("Enter");
  const menu=row.locator(".message-actions:popover-open");
  await menu.waitFor();
  return menu;
}
const mentionOption=(p,name)=>p.getByRole("option",{name,exact:true});
async function reviewRecipients(scope){
  const review=button(scope,"Review"),confirm=button(scope,"Confirm recipients");
  await review.or(confirm).first().waitFor();
  if(await review.isVisible())await review.click();
  await confirm.waitFor();
  return confirm;
}
const menu=async(p,w)=>{if(w<751)await button(p,"Workspace").click();};
const typed=(p,label)=>p.getByRole("textbox",{name:label});
async function fits(page){
  const boxes=await page.evaluate(()=>{
    const el=document.querySelector("#participant-home");
    return [document.documentElement.scrollWidth-innerWidth,Math.ceil(el.getBoundingClientRect().bottom)-innerHeight,
      ...[...el.querySelectorAll(".ph-feed,.ph-list,.ph-content,.ph-space")].map(n=>n.scrollWidth-n.clientWidth)];
  });
  assert.ok(boxes.every(n=>n<=1),JSON.stringify(boxes));
}

for(const [width,height] of [[320,340],[568,340],[1180,340]])for(const [scale,forced,scheme] of [[1,"none","dark"],[2,"none","dark"],[1,"active","light"],[2,"active","light"],[1,"active","dark"],[2,"active","dark"]])test("Pass53 passive participant page · native current indicator "+width+"x"+height+" text "+scale+" "+forced+" "+scheme,async t=>{
 const p=await mount(t,width,undefined,{height,passiveDirectory:true});
 await p.emulateMedia({forcedColors:forced,colorScheme:scheme,reducedMotion:"reduce"});
 await menu(p,width); // local drawer disclosure only; no route/record opened
 const row=p.locator('.ph-nav[data-anchor="tasks"]'),search=p.getByRole("searchbox");
 await row.waitFor();
 assert.equal(await row.getAttribute("aria-current"),"page");
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
 if(scale===2)await row.evaluate(el=>{
  const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
  nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*2+"px","important"));
 });
 // Wait for native sidebar/drawer sizing and then establish readable geometry.
 await p.waitForFunction(()=>{
   const root=document.querySelector("#participant-home"),pane=document.querySelector(".ph-list"),side=document.querySelector(".ph-sidebar"),el=document.querySelector('.ph-nav[data-anchor="tasks"]');
   const r=el.getBoundingClientRect(),m=pane.getBoundingClientRect(),s=side.getBoundingClientRect();
   const mark=JSON.stringify([root.style.getPropertyValue("--ph-top"),r.top,r.bottom,m.top,m.bottom,s.top,s.bottom]);
   const old=window.pass53Layout;window.pass53Layout={mark,n:old?.mark===mark?old.n+1:1};return window.pass53Layout.n>=3;
 });
 await row.scrollIntoViewIfNeeded();await p.waitForTimeout(200);
 const measure=()=>row.evaluate(el=>{
  const b=n=>{const r=n.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height}};
  const r=b(el),list=b(el.closest(".ph-list")),side=b(el.closest(".ph-sidebar")),s=getComputedStyle(el),count=el.querySelector(".ph-count"), cs=getComputedStyle(count);
  const label=[...el.childNodes].find(n=>n.nodeType===Node.TEXT_NODE&&n.textContent.trim());const range=document.createRange();range.selectNodeContents(label);const g=range.getBoundingClientRect(),cb=b(count);
  const textStyle=n=>({fg:n.color,bg:n.backgroundColor,fontWeight:n.fontWeight,border:n.borderColor,decoration:n.textDecorationLine,decorationColor:n.textDecorationColor,outline:n.outline,outlineStyle:n.outlineStyle,outlineWidth:n.outlineWidth,outlineOffset:n.outlineOffset});
  const before=getComputedStyle(el,":before"),after=getComputedStyle(el,":after");
  return {r,list,side,label:label.textContent,count:count.textContent,current:el.getAttribute("aria-current"),style:textStyle(s),countStyle:textStyle(cs),
   labelRange:{left:g.left,right:g.right,top:g.top,bottom:g.bottom},countRect:cb,focus:document.activeElement===el,focusVisible:el.matches(":focus-visible"),
   labelHit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),countHit:el.contains(document.elementFromPoint(cb.left+cb.width/2,cb.top+cb.height/2)),
   hit:el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)),root:document.documentElement.scrollWidth,viewport:innerWidth,
   before:{content:before.content,width:before.width,border:before.border,position:before.position,background:before.backgroundColor,inlineStart:before.insetInlineStart,blockStart:before.insetBlockStart,blockEnd:before.insetBlockEnd,borderInlineStartWidth:before.borderInlineStartWidth,borderInlineStartColor:before.borderInlineStartColor,borderInlineStartStyle:before.borderInlineStartStyle,pointerEvents:before.pointerEvents},
   after:{content:after.content,width:after.width,border:after.border,position:after.position,background:after.backgroundColor}};
 });
 const initial=await measure();assert.ok(!initial.focus);
 await search.click();assert.ok(await search.evaluate(e=>e===document.activeElement));
 await nextAction(p);const focused=await measure();
 assert.ok(focused.focus&&focused.focusVisible&&focused.hit,JSON.stringify(focused));assert.equal(focused.current,"page");
 if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"participant-current-"+width+"x"+height+"-text"+scale+"-"+forced+"-"+scheme+".png")});
 await nextAction(p,true);assert.ok(await search.evaluate(e=>e===document.activeElement));
 assert.equal(await row.getAttribute("aria-current"),"page");assert.equal(await p.locator("#ph-current").textContent(),"Tasks");
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
 if(process.env.STUDIO_PASS53_GEOMETRY)console.log("PASS53-CURRENT "+JSON.stringify({width,height,scale,forced,scheme,initial,focused}));
 assert.ok([initial,focused].every(m=>m.label==="Tasks"&&m.count==="1"&&m.hit&&m.labelHit&&m.countHit&&m.root===m.viewport&&m.r.left>=0&&m.r.right<=width&&m.r.top>=0&&m.r.bottom<=height&&m.r.top>=m.side.top&&m.r.bottom<=m.side.bottom&&m.labelRange.left>=m.r.left&&m.labelRange.right<=m.r.right&&m.countRect.right<=m.r.right),JSON.stringify({initial,focused}));
 assert.deepEqual(initial.r,focused.r);
 assert.equal(focused.style.outlineStyle,"solid");assert.equal(focused.style.outlineWidth,"2px");
 if(forced==="active"){
  // WebKit can retain Studio's dark system colors with a light OS preference.
  // Require the actual ButtonText ink in both states, with contrast against the row.
  const ink=await row.evaluate((el,scheme)=>{
    if(!matchMedia("(forced-colors: active) and (prefers-color-scheme: "+scheme+")").matches)return null;
    const probe=document.createElement("span");
    probe.style.cssText="position:absolute;forced-color-adjust:none;color:ButtonText";
    el.append(probe);const value=getComputedStyle(probe).color;probe.remove();return value;
  },scheme);
  const channels=css=>css.match(/[\d.]+/g).map(Number);
  const luminance=rgb=>{
    const [r,g,b]=rgb.map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
    return .2126*r+.7152*g+.0722*b;
  };
  const marker=m=>m.before.content==='""'&&m.before.position==="absolute"&&m.before.inlineStart==="4px"&&m.before.blockStart==="9px"&&m.before.blockEnd==="9px"&&m.before.borderInlineStartWidth==="3px"&&m.before.borderInlineStartStyle==="solid"&&m.before.borderInlineStartColor===ink&&m.before.pointerEvents==="none";
  assert.ok(marker(initial)&&marker(focused),"Current-page marker must remain visible separately from native focus in system colors");
  // macOS can supply translucent system ink. Composite it over the opaque row.
  const fg=channels(ink),alpha=fg[3]??1;
  for(const m of [initial,focused]){
    const bg=channels(m.style.bg);assert.equal(bg[3]??1,1);
    const a=luminance(bg.map((v,i)=>fg[i]*alpha+v*(1-alpha))),b=luminance(bg);
    assert.ok((Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=3,JSON.stringify({ink,bg:m.style.bg}));
  }

 }else assert.equal(initial.before.content,"none");
});

for(const width of [320,390,1280]){
  test("Tasks, people, thread and return to the same channel at "+width,async t=>{
    const p=await mount(t,width);
    await fits(p);
    assert.equal(await p.getByText("On it. I’ll post an update here.",{exact:true}).count(),1);
    assert.ok(await p.getByText("Agent",{exact:true}).first().isVisible());
    assert.ok(await p.getByText("You",{exact:true}).isVisible());
    const input=typed(p,"Message #Release planning");
    await input.fill("An unsent thought");
    const feed=p.locator(".ph-main .ph-feed");
    await feed.evaluate(el=>el.scrollTop=el.scrollHeight-el.clientHeight-90);
    const position=await feed.evaluate(el=>el.scrollTop);
    await p.locator("[data-message='40'] .ph-reply").click();
    await p.getByText("Thread",{exact:true}).waitFor();
    const reply=typed(p,"Reply in thread");
    await reply.fill("Thanks @An");
    await mentionOption(p,"@Ana Cruz").click();
    assert.equal(await reply.inputValue(),"Thanks @Ana Cruz ");
    await fits(p);
    await button(p,"Back").click();
    assert.equal(await input.inputValue(),"An unsent thought");
    assert.ok(Math.abs(await feed.evaluate(el=>el.scrollTop)-position)<=1);
    await menu(p,width);
    await p.getByRole("searchbox").fill("engineer");
    await p.locator(".ph-list .ph-member").click();
    await p.locator(".ph-side .ph-task").click();
    await button(p,"Discussion in #Release planning").click();
    await reply.waitFor();
    assert.equal(await reply.inputValue(),"Thanks @Ana Cruz ");
    await p.locator(".ph-side [aria-label='Send message']").click();
    await p.locator(".ph-side .ph-body").filter({hasText:"Thanks @Ana Cruz"}).waitFor();
    const sent=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
    assert.equal(sent.length,1);assert.equal(sent[0].reply_to,40);
    assert.equal(sent[0].body,"Thanks @Ana Cruz");assert.equal(sent[0].revision,2);
    assert.ok(sent[0].request_id);
    for(let i=0;i<3;i++)await button(p,"Back").click();
    await menu(p,width);
    await p.getByRole("searchbox").fill("");
    await p.locator(".ph-list .ph-nav").filter({hasText:"Tasks"}).click();
    await p.getByText("Test a cold start").waitFor();
    await fits(p);
    await menu(p,width);
    await p.locator(".ph-list .ph-nav").filter({hasText:"Design"}).click();
    await p.getByText("No messages yet.",{exact:false}).waitFor();
    await menu(p,width);
    await p.locator(".ph-list .ph-nav").filter({hasText:"Release planning"}).click();
    await input.waitFor();
    assert.equal(await input.inputValue(),"An unsent thought");
    await fits(p);
    assert.equal(await p.locator("#participant-home").getByText(/human-1|Direct message|Settings/).count(),0);
  });
}

test("Participant navigation · opening a thread keeps the channel in place when the post wraps",async t=>{
  const p=await mount(t,1280),feed=p.locator(".ph-main .ph-feed"),row=feed.locator('[data-message="40"]');
  const draft=typed(p,"Message #Release planning");await draft.fill("An unsent thought");
  // Leave room for the message on one line until the thread takes some width.
  await row.locator(".ph-body").evaluate(el=>{
    el.style.font="14px/1.5 monospace";el.style.letterSpacing=".03em";
  });
  const position=await feed.evaluate(el=>el.scrollTop=el.scrollHeight-el.clientHeight-90);
  const before=await row.boundingBox();
  await row.locator(".ph-reply").press("Enter");await typed(p,"Reply in thread").waitFor();
  assert.ok((await row.boundingBox()).height>before.height);
  assert.ok(Math.abs(await feed.evaluate(el=>el.scrollTop)-position)<=1);
  await button(p,"Back").press("Enter");
  assert.ok(Math.abs(await feed.evaluate(el=>el.scrollTop)-position)<=1);
  assert.equal(await draft.inputValue(),"An unsent thought");await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant composer · pointer approval keeps an active draft at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height:width===320?210:620}),draft=typed(p,"Message #Release planning");
  await draft.fill("Meet on Monday");
  for(const editing of [false,true]){
    await p.evaluate(async()=>{fixture.info.channels[0].revision++;await home.refresh();});
    const approve=await reviewRecipients(p);
    if(editing){
      await draft.focus();await draft.evaluate(el=>el.setSelectionRange(8,14,"backward"));
    }else await p.locator(".ph-main .ph-feed").focus();
    if(width===320)await approve.tap();else await approve.click();
    assert.equal(await draft.evaluate(el=>el===document.activeElement),editing);
    assert.ok(await button(p,"Send message").isEnabled());
  }
  assert.ok(await draft.evaluate(async el=>(await import("/ui.js")).elementPlacement(el)?.full));
  await p.keyboard.type("Friday");assert.equal(await draft.inputValue(),"Meet on Friday");
  await noParticipantWrites(p);
});

for(const width of [320,750,751,1180])test("Participant composer · holding Enter to approve recipients at "+width,async t=>{
  const p=await mount(t,width),draft=typed(p,"Message #Release planning"),text="I still need to check the dates.";
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill(text);
  await p.evaluate(async()=>{fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;await home.refresh("chat");});
  const approve=await reviewRecipients(p);
  await approve.focus();
  await p.evaluate(async()=>{fixture.add(1,102,"kai","New message");await home.refresh("chat");});
  await p.locator(".ph-body").filter({hasText:"New message"}).waitFor();
  assert.ok(await approve.evaluate(el=>el===document.activeElement));
  await p.keyboard.down("Enter");await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  assert.ok(await draft.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),text);assert.deepEqual(await posts(),[]);
  await p.keyboard.press(width<=750?"Control+Enter":"Enter");
  await p.waitForFunction(()=>document.querySelector(".ph-main textarea").value==="");
  assert.deepEqual((await posts()).map(r=>[r.body,r.revision]),[[text,3]]);
});

for(const thread of [false,true])
test("Participant composer · a press on disabled Send cannot follow approval in "+(thread?"a reply":"the channel"),async t=>{
  const p=await mount(t,320,"UTC",{height:620}),main=p.locator(".ph-main");
  if(thread)await main.locator('[data-message="40"] .ph-reply').click();
  const pane=thread?p.locator(".ph-side"):main;
  const draft=pane.locator("textarea"),send=button(pane,"Send message"),text="Check the dates first.";
  await draft.fill(text);
  await p.evaluate(async()=>{fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;await home.refresh("chat");});
  const approve=await reviewRecipients(pane);
  await approve.waitFor();assert.ok(await send.isDisabled());
  const r=await send.boundingBox(),point=[r.x+r.width/2,r.y+r.height/2];
  const hits=()=>send.evaluate((el,point)=>el.contains(document.elementFromPoint(...point)),point);
  assert.ok(await hits());await p.mouse.move(...point);await p.mouse.down();
  await approve.press("Enter");
  assert.ok(await send.isEnabled());assert.ok(await hits());
  await p.mouse.up();
  await noParticipantWrites(p);assert.equal(await draft.inputValue(),text);
  await send.click();
  await p.waitForFunction(()=>fixture.saved.size===1);
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>[c.body.body,c.body.revision])),
    [[text,3]]);
});

for(const review of [true,false])
test("Participant composer · a held Space cannot send after "+(review?"review":"a transient failure"),async t=>{
  const p=await mount(t,1180),draft=typed(p,"Message #Release planning");
  const send=button(p,"Send message"),posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill("Check the delivery time");
  if(review){
    await p.evaluate(async()=>{fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;await home.refresh("chat");});
    await button(p,"Confirm recipients").focus();
  }else{
    await p.evaluate(()=>fixture.timeoutBeforePost=true);await send.focus();
  }
  await p.keyboard.down("Space");await p.keyboard.press("Enter");
  const action=review?send:button(p,"Retry same message");
  await action.waitFor();await nextAction(p);
  assert.ok(await action.evaluate(el=>el===document.activeElement));
  await p.keyboard.down("Space");await p.keyboard.up("Space");
  assert.equal((await posts()).length,review?0:1);
  assert.equal(await draft.inputValue(),"Check the delivery time");
  await p.keyboard.press("Space");await p.waitForFunction(()=>!document.querySelector(".ph-main textarea").value);
  const writes=await posts();assert.equal(writes.length,review?1:2);
  if(review)assert.equal(writes[0].revision,3);else assert.deepEqual(writes[1],writes[0]);
});

test("Participant composer · a held mention selection cannot also send",async t=>{
  const p=await mount(t,1180),draft=typed(p,"Message #Release planning");
  await draft.fill("Can you check @An");
  await mentionOption(p,"@Ana Cruz").waitFor();
  await p.keyboard.down("Enter");await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  assert.equal((await draft.inputValue()).trim(),"Can you check @Ana Cruz");
  assert.equal(await p.evaluate(()=>fixture.calls.filter(r=>r.op==="channel-post").length),0);
});

for(const width of [320,1180])for(const change of ["opening","reply","rename","roster","new focus"])
test("Participant thread · keep Back during "+change+" at "+width,async t=>{
  const p=await mount(t,width);
  const side=p.locator(".ph-side"),back=side.getByRole("button",{name:"Back",exact:true});
  const active=el=>el===document.activeElement;
  if(change==="opening")await p.evaluate(()=>{fixture.wait=fixture.waitForThread=true;});
  await p.locator(".ph-main [data-message='40'] .ph-reply").press("Enter");
  if(change==="opening"){
    await p.waitForFunction(()=>fixture.release);
    assert.ok(await back.evaluate(active));
    await p.evaluate(()=>fixture.release());
  }else{
    await side.locator("[data-message='41']").waitFor();
    await back.focus();
    await p.evaluate(async change=>{
      const {info,joined,people}=fixture;
      if(change==="rename")info.channels[0].title="Next edition";
      if(change==="roster"){people.push(joined);info.channels[0].revision++;}
      fixture.add(1,43,"kai","Checked both editions.",40);
      if(change==="new focus"){
        fixture.wait=fixture.waitForThread=true;
        fixture.pending=home.refresh();
      }else await home.refresh();
    },change);
    if(change==="new focus"){
      await p.waitForFunction(()=>fixture.release);
      const draft=side.locator("textarea");
      await draft.fill("Keep this reply");
      await p.evaluate(async()=>{fixture.release();await fixture.pending;});
      assert.ok(await draft.evaluate(active));
      assert.equal(await draft.inputValue(),"Keep this reply");
      return;
    }
    await side.locator("[data-message='43']").waitFor();
  }
  await side.locator("[data-message='41']").waitFor();
  if(change==="rename")assert.match(await side.locator(".ph-heading small").textContent(),/Next edition/);
  assert.ok(await back.evaluate(active));
  await p.keyboard.press("Enter");
  assert.ok(await side.isHidden());
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),0);
});

test("Participant composer · only mounted drafts are observed through navigation and access changes",async t=>{
  const p=await mount(t,1280);
  await p.evaluate(async()=>{
    home.clear();
    const targets=new Map(),proto=ResizeObserver.prototype;
    const {observe,unobserve,disconnect}=proto;
    proto.observe=function(el,...args){
      if(el.matches(".ph-prompt,.ph-box textarea"))targets.set(el,this);
      return observe.call(this,el,...args);
    };
    proto.unobserve=function(el){
      if(targets.get(el)===this)targets.delete(el);
      return unobserve.call(this,el);
    };
    proto.disconnect=function(){
      for(const [el,watcher] of targets)if(watcher===this)targets.delete(el);
      return disconnect.call(this);
    };
    window.watched=()=>[targets.size,Array.from(targets.keys()).filter(el=>el.matches("textarea")&&el.isConnected).length];
    await home.refresh();
  });
  const check=async n=>assert.deepEqual(await p.evaluate(()=>watched()),[n*2,n]);
  const thread=p.locator(".ph-side textarea");
  const open=()=>p.locator(".ph-main [data-message='40'] .ph-reply").click();
  await check(1);
  await open();await thread.fill("Save this draft.");await check(2);
  await p.locator(".ph-side .ph-author").first().click();await check(1);
  await button(p,"Back").click();await check(2);
  assert.equal(await thread.inputValue(),"Save this draft.");
  await button(p,"Back").click();await check(1);
  await open();await thread.waitFor();await check(2);
  await p.locator(".ph-nav").filter({hasText:"Design"}).click();
  await typed(p,"Message #Design").waitFor();await check(1);
  await p.locator(".ph-nav").filter({hasText:"Release planning"}).click();
  await open();await thread.waitFor();await check(2);
  await p.evaluate(async()=>{fixture.info.channels.shift();await home.refresh();});
  await typed(p,"Message #Design").waitFor();await check(1);
  await p.evaluate(()=>fixture.logout());await check(0);
});

const {rememberPassage,readMiddle,visibleMention,reverseTabEdit}=require("./support/draft_reader.cjs");
for(const [width,height,grow] of [[320,230],[390,320],[390,680,true]])for(const mode of ["reading","caret","selection"])
test("Participant composer · rewrap a scrolled draft after "+mode+" at "+width+(grow?" with larger type":""),async t=>{
  const p=await mount(t,grow?width:1180,"UTC",grow?{height}:{}),draft=typed(p,"Message #Release planning");
  const text=Array.from({length:24},(_,i)=>`Day ${i+1}. Please check the morning notes.`).join("\n");
  await draft.fill(text);
  await p.keyboard.press("End");
  const top=await draft.evaluate(el=>new Promise(resolve=>{
    el.addEventListener("scroll",()=>resolve(el.scrollTop),{once:true});
    el.scrollTop=(el.scrollHeight-el.clientHeight)/2;
  }));
  assert.ok(top>0);
  if(mode!=="reading"){
    const box=await draft.boundingBox();
    await draft.click({position:{x:32,y:box.height*.75}});
    if(mode==="selection")for(let i=0;i<3;i++)await p.keyboard.press("Shift+ArrowUp");
  }
  const selection=()=>draft.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]);
  const before=await selection(),[start,end,direction]=before;
  const check=mode==="reading"&&await rememberPassage(draft);
  assert.equal(await draft.evaluate(el=>el.scrollTop),top);
  if(mode==="selection")assert.ok(text.slice(start,end).includes("\n")&&direction==="backward");
  if(mode!=="reading")assert.ok(start>0&&end<text.length);
  if(grow)await draft.evaluate(el=>el.style.fontSize="22px");
  else await p.setViewportSize({width,height});
  await draft.evaluate(el=>new Promise(resolve=>{
    const observer=new ResizeObserver(()=>{observer.disconnect();resolve();});
    observer.observe(el);
  }));
  assert.deepEqual(await selection(),before);
  assert.equal(await draft.inputValue(),text);
  assert.ok(await draft.evaluate(el=>document.activeElement===el));
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,`participant-rewrap-${mode}-${width}${grow?"-large":""}.png`)});
  if(mode==="reading")await check();
  else{
    // A native textarea with the same wrapping measures the active line independently.
    const line=await draft.evaluate(el=>{
      const copy=el.cloneNode(),style=getComputedStyle(el);
      Object.assign(copy.style,{position:"fixed",visibility:"hidden",height:"1px",minHeight:"0",width:el.offsetWidth+"px"});
      el.after(copy);
      try{
        copy.value=el.value.slice(0,el.selectionStart+1);
        const bottom=copy.scrollHeight-parseFloat(style.paddingBottom);
        return {top:bottom-parseFloat(style.lineHeight),bottom,first:el.scrollTop,last:el.scrollTop+el.clientHeight};
      }finally{copy.remove();}
    });
    assert.ok(line.top>=line.first&&line.bottom<=line.last,JSON.stringify(line));
    await p.keyboard.insertText("X");
    assert.equal(await draft.inputValue(),text.slice(0,start)+"X"+text.slice(end));
  }
  await noParticipantWrites(p);
});

for(const reply of [false,true])
test("Participant composer · rapid rotation retains the focused "+(reply?"reply":"message")+" line",async t=>{
  const p=await mount(t,390,"UTC",{height:680});
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const draft=p.locator(reply?".ph-side textarea":".ph-main textarea");
  const body="Please check the new notes before the next meeting. ".repeat(16);
  await p.setViewportSize({width:501,height:240});
  await draft.fill(body);
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
  const settle=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  const end=async()=>assert.ok(await draft.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return document.activeElement===el&&el.selectionStart===el.value.length&&
      r.top>=0&&r.bottom<=innerHeight&&el.scrollHeight-el.clientHeight-el.scrollTop<=1;
  }));
  await settle();await end();
  const rotate=async()=>{
    for(const [width,height] of [[500,240],[501,680],[500,240],[501,240]])await p.setViewportSize({width,height});
    await settle();await end();
  };
  await rotate();
  // A tall, wide intermediate layout can clamp both the page and the
  // inner draft scroll before either observer sees a changed size.
  const clamped=await draft.evaluate(el=>{
    const before=el.scrollTop,min=el.style.minWidth;
    el.style.minWidth="150vw";
    const moved=el.scrollTop<before;
    el.style.minWidth=min;
    scrollTo(0,0);
    window.dispatchEvent(new Event("resize"));
    return moved;
  });
  assert.ok(clamped);await settle();await end();
  // Scrolling only the page to read earlier messages still opts out.
  await p.evaluate(()=>{scrollTo(0,0);window.dispatchEvent(new Event("resize"));});
  await settle();assert.equal(await p.evaluate(()=>scrollY),0);
  // A new edit, including one without a keydown, resumes composing.
  await draft.fill("Road 26");
  await p.evaluate(()=>scrollTo(0,0));await settle();
  // At 240px the compact composer now peeks into view. Exercise the
  // original fully off-screen editing case with less keyboard space.
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().top<innerHeight));
  await p.setViewportSize({width:501,height:200});await settle();
  await p.evaluate(()=>scrollTo(0,0));await settle();
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().top>=innerHeight));
  await p.keyboard.insertText("!");
  await settle();await end();assert.equal(await draft.inputValue(),"Road 26!");
  // A single line has no internal scroll offset to reveal a page clamp.
  await rotate();
  await p.evaluate(()=>{scrollTo(0,0);window.dispatchEvent(new Event("resize"));});
  await settle();assert.equal(await p.evaluate(()=>scrollY),0);
  await noParticipantWrites(p);
});

for(const reply of [false,true])
test("Participant composer · a short "+(reply?"reply":"message")+" follows rotation but leaves the reader alone",async t=>{
  const p=await mount(t,568,"UTC",{height:680});
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const draft=p.locator(reply?".ph-side textarea":".ph-main textarea");
  const settle=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  const resize=async dimensions=>{
    for(const [width,height] of dimensions)await p.setViewportSize({width,height});
    await settle();
  };
  await resize([[500,224]]);
  await draft.fill("Ready to review");
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
  await settle();
  const visible=()=>draft.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return el===document.activeElement&&el.selectionStart===el.value.length&&el.clientHeight===el.scrollHeight&&
      r.top>=0&&r.bottom<=innerHeight&&document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===el;
  });
  assert.ok(await visible());
  // The page can lose its offset even though a short field has no scroll of its own.
  for(const stop of [[435,700],[860,760]]){
    await resize([[420,198],stop,[390,180],[500,224]]);
    assert.ok(await visible());
  }
  const edge=await draft.evaluate(el=>el.closest(".ph-compose").getBoundingClientRect().bottom-4);
  await p.mouse.move(4,edge);await p.mouse.wheel(0,-400);
  await p.waitForFunction(()=>scrollY===0);
  await resize([[390,180],[500,224]]);
  assert.equal(await p.evaluate(()=>scrollY),0);
  await p.keyboard.insertText("!");await settle();
  assert.ok(await visible());assert.equal(await draft.inputValue(),"Ready to review!");
  await noParticipantWrites(p);
});

for(const reply of [false,true])
test("Participant composer · a "+(reply?"reply":"message")+" edit during a page scroll keeps its line",async t=>{
  const p=await mount(t,568,"UTC",{height:205});
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const draft=p.locator(reply?".ph-side textarea":".ph-main textarea");
  const settle=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await draft.fill("Review");
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));await settle();
  // A page scroll may reach a focused field without a wheel event.
  // Let the same edit race an unfinished scroll and follow a settled one.
  for(const phase of ["scrollend","scroll"]){
    await draft.evaluate((el,phase)=>new Promise(done=>{
      window.addEventListener(phase,()=>{
        el.setRangeText("!",el.selectionStart,el.selectionEnd,"end");
        el.dispatchEvent(new InputEvent("input",{bubbles:true,inputType:"insertText",data:"!"}));
        requestAnimationFrame(()=>{scrollTo(0,0);done();});
      },{once:true});
      scrollTo(0,0);
    }),phase);
    await settle();
    if(phase==="scrollend"){
      assert.equal(await p.evaluate(()=>scrollY),0);
      await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));await settle();
    }
  }
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().bottom<=innerHeight));
  assert.equal(await draft.inputValue(),"Review!!");
  await noParticipantWrites(p);
});

for(const reply of [false,true])test("Participant composer · resize during an unfinished page scroll keeps the edited "+(reply?"reply":"message")+" visible",async t=>{
  const p=await mount(t,568,"UTC",{height:205});
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const draft=p.locator(reply?".ph-side textarea":".ph-main textarea");
  const settle=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await draft.fill("Review");
  await p.evaluate(()=>scrollTo(0,document.scrollingElement.scrollHeight));await settle();
  // Deliver the edit and resize before the last frame of the same scroll.
  await draft.evaluate(el=>new Promise(done=>{
    window.addEventListener("scroll",()=>{
      el.setRangeText("!",el.selectionStart,el.selectionEnd,"end");
      el.dispatchEvent(new InputEvent("input",{bubbles:true,inputType:"insertText",data:"!"}));
      window.dispatchEvent(new Event("resize"));
      requestAnimationFrame(()=>{scrollTo(0,0);done();});
    },{once:true});
    scrollTo(0,0);
  }));
  await settle();
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().bottom<=innerHeight));
  assert.equal(await draft.inputValue(),"Review!");
  await noParticipantWrites(p);
});

test("Participant composer · keep a passage in one long paragraph through repeated reflow",async t=>{
  const p=await mount(t,390,"UTC",{height:680}),draft=typed(p,"Message #Release planning");
  const text="Take the lane past the bakery, then turn right at the next crossroads. ".repeat(16);
  await draft.fill(text);
  const check=await readMiddle(draft);
  for(const [width,height,font] of [[320,180,""],[320,180,"23px"],[470,380,"23px"],[390,680,""]]){
    await p.setViewportSize({width,height});
    await draft.evaluate((el,font)=>{el.style.fontSize=font;},font);
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    await check();
    assert.ok(await draft.evaluate(el=>document.activeElement===el&&el.selectionStart===el.value.length));
  }
  await p.keyboard.insertText("Done.");
  assert.equal(await draft.inputValue(),text+"Done.");
  assert.ok(await draft.evaluate(el=>el.scrollHeight-el.clientHeight-el.scrollTop<=1));
  await noParticipantWrites(p);
});

test("Participant composer · keep a passage through a membership check during rotation",async t=>{
  const p=await mount(t,1180),draft=p.locator(".ph-main textarea");
  const text=Array.from({length:24},(_,i)=>`Day ${i+1}. Please check the morning notes.`).join("\n");
  await draft.fill(text);
  const check=await readMiddle(draft);
  await p.evaluate(()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    fixture.wait=true;fixture.refreshing=home.refresh();
  });
  await p.waitForFunction(()=>fixture.release);
  assert.ok(await draft.isHidden());assert.equal(await draft.inputValue(),"");
  await p.setViewportSize({width:320,height:240});
  await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
  await button(p,"Review").waitFor();await check();
  await reviewRecipients(p);await check();
  assert.equal(await draft.inputValue(),text);
  assert.ok(await button(p,"Send message").isDisabled());
  await noParticipantWrites(p);
});

for(const thread of [false,true])test("Participant composer · a membership check preserves the selected "+(thread?"reply":"channel draft"),async t=>{
  const p=await mount(t,320,undefined,{height:240});
  if(thread)await p.locator("[data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),draft=pane.locator("textarea"),feed=pane.locator(".ph-feed");
  const text="Review the release notes.\n".repeat(12)+"Next Tuesday?";
  await draft.fill(text);await p.keyboard.press("Shift+ArrowLeft");
  const position=()=>draft.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection,el.scrollTop]);
  await draft.evaluate(el=>{el.scrollTop=64;scrollTo(0,document.documentElement.scrollHeight);});
  await feed.evaluate(el=>el.scrollTop=25);
  const before=await position(),reading=await feed.evaluate(el=>el.scrollTop);
  assert.deepEqual(before,[text.length-1,text.length,"backward",64]);assert.ok(reading>0);
  await p.evaluate(()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    fixture.wait=true;fixture.refreshing=home.refresh();
  });
  await p.waitForFunction(()=>fixture.release);
  assert.ok(await draft.isHidden());assert.equal(await draft.inputValue(),"");assert.equal(await feed.innerText(),"");
  await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
  await button(pane,"Review").waitFor();
  assert.equal(await draft.inputValue(),text);assert.deepEqual(await position(),before);
  assert.equal(await feed.evaluate(el=>el.scrollTop),reading);
  assert.ok(await draft.evaluate(el=>el===document.activeElement));assert.ok(await button(pane,"Send message").isDisabled());
  await p.setViewportSize({width:320,height:180});
  await p.waitForFunction(selector=>[...document.querySelectorAll(selector)].every(el=>{
    const r=el.getBoundingClientRect();return r.top>=0&&r.height>=44&&r.bottom<=innerHeight;
  }),(thread?".ph-side":".ph-main")+" .ph-box > :is(textarea,button)");
  assert.deepEqual(await position(),before);
  await p.keyboard.press("Control+Enter");await noParticipantWrites(p);
  const approve=await reviewRecipients(pane);
  assert.deepEqual(await position(),before);
  await approve.press("Enter");
  assert.ok(await draft.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),text);await noParticipantWrites(p);
});

for(const thread of [false,true])test("Participant composer · rotation during a membership check returns to the "+(thread?"reply":"channel draft"),async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),draft=pane.locator("textarea");
  await draft.fill("Review 27");await p.keyboard.press("Shift+ArrowLeft");await p.keyboard.press("Shift+ArrowLeft");
  const initial=await p.evaluate(thread=>{
    scrollTo(0,document.scrollingElement.scrollHeight);
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    fixture.wait=true;fixture.waitForThread=thread;fixture.refreshing=home.refresh("chat");
    return scrollY;
  },thread);
  await p.waitForFunction(()=>fixture.release);
  assert.ok(await draft.isHidden());assert.equal(await draft.inputValue(),"");
  await p.setViewportSize({width:568,height:260});
  await p.setViewportSize({width:320,height:180});
  assert.ok(await p.evaluate(()=>scrollY)<initial);
  await p.evaluate(async thread=>{
    fixture.release();await fixture.refreshing;
    fixture.add(1,83,"kai","Incoming update",thread?40:undefined);await home.refresh("chat");
  },thread);
  await button(pane,"Review").waitFor();
  assert.ok(await button(pane,"Send message").isDisabled());
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().bottom<=innerHeight));
  assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]),[7,9,"backward"]);
  await p.keyboard.press("q");assert.equal(await draft.inputValue(),"Review q");
  await noParticipantWrites(p);
});

for(const thread of [false,true])for(const read of [false,true])
test("Participant composer · membership remembers "+(read?"reading before rotation":"an edit before the scroll ends")+
  " in a "+(thread?"thread":"channel"),async t=>{
  const p=await mount(t,320,"UTC",{height:240});
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const panel=p.locator(thread?".ph-side":".ph-main"),draft=panel.locator("textarea"),feed=panel.locator(".ph-feed");
  const settle=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await draft.fill("Review 27");await p.keyboard.press("Shift+ArrowLeft");await p.keyboard.press("Shift+ArrowLeft");
  await p.evaluate(()=>scrollTo(0,document.scrollingElement.scrollHeight));await settle();
  await draft.evaluate((el,{thread,read})=>new Promise(done=>{
    function check(){
      fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
      fixture.wait=true;fixture.waitForThread=thread;fixture.refreshing=home.refresh("chat");done();
    }
    if(read)return check();
    // Insert during an unfinished page scroll. Its last frame can still
    // arrive after the list takes focus for the membership check.
    window.addEventListener("scroll",()=>{
      el.setRangeText("q",el.selectionStart,el.selectionEnd,"end");
      el.dispatchEvent(new InputEvent("input",{bubbles:true,inputType:"insertText",data:"q"}));
      check();
    },{once:true});
    scrollTo(0,0);
  }),{thread,read});
  await p.waitForFunction(()=>fixture.release);
  assert.ok(await feed.evaluate(el=>el===document.activeElement&&scrollY>0));
  assert.ok(await draft.isHidden());assert.equal(await draft.inputValue(),"");
  await p.evaluate(()=>scrollTo(0,0));await settle();
  if(read){
    // A taller viewport clamps the independent range after the reader
    // has intentionally moved away. The draft must stay inactive.
    await p.setViewportSize({width:390,height:600});await settle();
    await p.setViewportSize({width:320,height:180});await settle();
  }
  await p.evaluate(async thread=>{
    fixture.release();await fixture.refreshing;
    fixture.add(1,83,"kai","Incoming update",thread?40:undefined);await home.refresh("chat");
  },thread);
  await button(panel,"Review").waitFor();
  assert.ok(await button(panel,"Send message").isDisabled());
  if(read)assert.ok(await feed.evaluate(el=>el===document.activeElement&&scrollY===0));
  else assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().bottom<=innerHeight));
  await p.keyboard.press("z");assert.equal(await draft.inputValue(),read?"Review 27":"Review qz");
  await noParticipantWrites(p);
});

for(const [thread,confirm] of [[false,false],[true,false],[false,true]])
test("Participant composer · membership "+(confirm?"retires a discard decision":
  "keeps Retry on the same "+(thread?"reply":"message")),async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const panel=p.locator(thread?".ph-side":".ph-main"),draft=panel.locator("textarea"),feed=panel.locator(".ph-feed");
  const retry=button(panel,"Retry same message"),active=el=>el===document.activeElement;
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill("Gate 27");await p.evaluate(()=>fixture.lost=true);
  await p.keyboard.press("Control+Enter");await retry.waitFor();
  await nextAction(p);assert.ok(await retry.evaluate(active));
  if(confirm){
    await button(panel,"Dismiss").press("Enter");
    assert.ok(await button(panel,"Cancel").evaluate(active));
  }
  await p.evaluate(thread=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    fixture.wait=true;fixture.waitForThread=thread;fixture.refreshing=home.refresh("chat");
  },thread);
  await p.waitForFunction(()=>fixture.release);
  assert.equal(await retry.count(),0);assert.equal(await draft.inputValue(),"");
  await p.keyboard.down("Enter");
  await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
  await retry.waitFor();assert.ok(await (confirm?feed:retry).evaluate(active));
  // A held key from the list cannot activate the rebuilt action.
  await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  assert.equal((await posts()).length,1);assert.equal(await draft.inputValue(),"Gate 27");
  if(confirm)return;
  await p.keyboard.press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  const sent=await posts();
  assert.equal(sent.length,2);assert.deepEqual(sent[1],sent[0]);
  assert.equal(await p.evaluate(()=>fixture.saved.size),1);
});

for(const move of ["search","read","switch"])test("Participant composer · no return after "+move+" during a membership check",async t=>{
  const p=await mount(t,move==="read"?320:1180,undefined,{height:240}),draft=typed(p,"Message #Release planning");
  await draft.fill("Keep my place.");
  await p.evaluate(()=>{
    scrollTo(0,document.documentElement.scrollHeight);
    fixture.info.channels[0].revision++;fixture.wait=true;fixture.refreshing=home.refresh();
  });
  await p.waitForFunction(()=>fixture.release);
  if(move==="read")await p.evaluate(()=>scrollTo(0,0));
  if(move==="search")await p.getByRole("searchbox").focus();
  if(move==="switch"){
    await p.locator(".ph-nav").filter({hasText:"Design"}).click();
    await typed(p,"Message #Design").fill("A different conversation.");
  }
  await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
  if(move==="switch"){
    assert.ok(await typed(p,"Message #Design").evaluate(el=>el===document.activeElement&&el.value==="A different conversation."));
    assert.equal(await p.locator(".ph-post,.ph-options").count(),0);
  }else{
    assert.equal(await draft.inputValue(),"Keep my place.");assert.ok(await button(p,"Send message").isDisabled());
    assert.ok(await draft.evaluate(el=>el!==document.activeElement));
    if(move==="search")assert.ok(await p.getByRole("searchbox").evaluate(el=>el===document.activeElement));
    if(move==="read")assert.equal(await p.evaluate(()=>scrollY),0);
  }
  await noParticipantWrites(p);
});

for(const label of ["Try again","Refresh"])for(const size of [1,2])
test("Participant composer · "+label+" has a full touch target at text size "+size,async t=>{
  const p=await mount(t,320,undefined,{height:180}),thread=label==="Try again";
  if(thread)await p.locator("[data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),draft=pane.locator("textarea");
  await draft.waitFor();
  if(size===2)await pane.locator(".ph-chat *").evaluateAll(nodes=>{
    const fonts=nodes.map(el=>parseFloat(getComputedStyle(el).fontSize));
    nodes.forEach((el,i)=>{el.style.fontSize=2*fonts[i]+"px";el.style.fontFamily="monospace";});
  });
  await draft.fill("Save this draft.");
  await p.evaluate(async thread=>{
    scrollTo(0,document.documentElement.scrollHeight);
    if(thread){
      fixture.info.channels[0].revision++;fixture.disconnected=true;
    }else{
      // The channel list has seen a membership change before the message read.
      const channels=structuredClone(fixture.info.channels);channels[0].revision++;
      fixture.pages={first:{channels}};
    }
    await home.refresh();
    if(thread)fixture.disconnected=false;
    else{fixture.pages=null;fixture.info.channels[0].revision++;}
  },thread);
  const hit=await button(pane,label).evaluate((el,size)=>{
    if(size===2){el.style.fontSize="inherit";el.style.fontFamily="inherit";}
    const b=el.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2;
    const full=Array.from({length:44},(_,i)=>i-21.5).every(d=>
      el.contains(document.elementFromPoint(x+d,y))&&el.contains(document.elementFromPoint(x,y+d)));
    return {x,y,full:full&&b.width>=44&&b.height>=44&&b.top>=0&&b.bottom<=innerHeight};
  },size);
  assert.ok(hit.full,JSON.stringify(hit));
  await p.touchscreen.tap(hit.x,hit.y+(thread?20:-20));
  await draft.waitFor();assert.equal(await draft.inputValue(),"Save this draft.");
  assert.ok(await button(pane,"Send message").isDisabled());await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant composer · a delayed retry respects newer channel focus at "+width,async t=>{
  const p=await mount(t,width,undefined,{height:width===320?180:520}),side=p.locator(".ph-side");
  const draft=typed(p,"Message #Release planning");
  await draft.fill("Channel text");
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  await side.locator("textarea").fill("Thread text");
  await p.evaluate(async()=>{
    fixture.info.channels[0].revision++;fixture.disconnected=true;await home.refresh();
    fixture.disconnected=false;fixture.wait=true;
  });
  await button(side,"Try again").press("Enter");await p.waitForFunction(()=>fixture.release);
  assert.ok(await side.locator(".ph-feed").evaluate(el=>el===document.activeElement));
  if(width===320)await button(side,"Back").press("Enter");
  await draft.focus();await p.keyboard.press("Shift+ArrowLeft");
  await p.evaluate(()=>fixture.release());
  if(width===320)assert.ok(await side.isHidden());
  else{
    await side.locator("textarea").waitFor();
    assert.equal(await side.locator("textarea").inputValue(),"Thread text");
  }
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.selectionDirection==="backward"));
  assert.equal(await draft.inputValue(),"Channel text");await noParticipantWrites(p);
});

for(const refused of [false,true])test("Participant composer · a "+(refused?"refused":"disconnected")+" thread check clears the view until recovery",async t=>{
  const p=await mount(t,320,undefined,{height:180});
  await p.locator("[data-message='40'] .ph-reply").click();
  const side=p.locator(".ph-side"),draft=side.locator("textarea");
  await draft.fill("Private reply");await p.keyboard.press("Shift+ArrowLeft");
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
  await p.evaluate(async denied=>{
    if(denied)fixture.blockedRoots=[40];else fixture.disconnected=true;
    fixture.info.channels[0].revision++;await home.refresh();
  },refused);
  assert.ok(await draft.isHidden());assert.equal(await draft.inputValue(),"");assert.equal(await side.locator(".ph-post").count(),0);
  assert.ok(await side.locator(".ph-chat > .ph-notice").evaluate(el=>{
    const r=el.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight;
  }));
  await p.evaluate(()=>{fixture.disconnected=false;fixture.blockedRoots=[];});
  if(refused){
    await side.getByText("This conversation is no longer available.").waitFor();
    await p.evaluate(()=>home.refresh());
  }else await button(side,"Try again").press("Enter");
  await draft.waitFor();assert.ok(await side.locator(".ph-feed").evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),refused?"":"Private reply");
  if(!refused){
    const approve=await reviewRecipients(side);
    assert.ok(await approve.isVisible());
    assert.equal(await draft.evaluate(el=>el.selectionDirection),"backward");
  }
  assert.ok(await button(side,"Send message").isDisabled());await noParticipantWrites(p);
});

const {nextAction}=require("./support/draft_reader.cjs");
for(const reply of [false,true])
test("Participant composer · held Tab chooses a mention without leaving the "+(reply?"reply":"message"),async t=>{
  const {heldMentionTab}=require("./support/draft_reader.cjs");
  const p=await mount(t,390);
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const draft=p.locator(reply?".ph-side textarea":".ph-main textarea");
  await draft.fill("@An");await mentionOption(p,"@Ana Cruz").waitFor();
  await heldMentionTab(p,draft,"@Ana Cruz");await noParticipantWrites(p);
});

for(const reply of [false,true])
test("Participant composer · release Shift before Tab on return to a "+(reply?"reply":"message"),async t=>{
  const p=await mount(t,390);
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const draft=p.locator(reply?".ph-side textarea":".ph-main textarea");
  await reverseTabEdit(p,draft);await noParticipantWrites(p);
});

for(const [width,height] of [[320,180],[390,720],[1180,800]])
test("Participant composer · skip the feed to the live recipients or draft at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height}),draft=typed(p,"Message #Release planning");
  const feed=p.locator(".ph-main .ph-feed"),list=p.locator(".ph-main .ph-prompt"),approve=button(p,"Confirm recipients");
  const text="Check with everyone before sharing.";
  const receive=id=>p.evaluate(async id=>{fixture.add(1,id,"kai","New message "+id);await home.refresh("chat");},id);
  const heldEnter=async()=>{await p.keyboard.down("Enter");await p.keyboard.down("Enter");await p.keyboard.up("Enter");};
  const reading=()=>feed.evaluate(el=>el.scrollTop);
  const focused=el=>el===document.activeElement&&el.matches(":focus-visible");
  const reachable=el=>{
    const r=el.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
    return el.matches(":focus-visible")&&r.top>=0&&r.left>=0&&r.bottom<=innerHeight&&r.right<=innerWidth&&
      r.height>=44&&r.width>=44&&Array.from({length:44},(_,i)=>i-21.5).every(d=>
        el.contains(document.elementFromPoint(x+d,y))&&el.contains(document.elementFromPoint(x,y+d)));
  };
  await draft.fill(text);
  const skip=button(p,"Skip to message box");
  assert.equal(await skip.evaluate(el=>getComputedStyle(el).pointerEvents),"none");
  await feed.focus();await nextAction(p);
  assert.ok(await skip.evaluate(reachable));
  await nextAction(p);
  assert.ok(await button(p,"Earlier messages").evaluate(focused));
  await feed.evaluate(el=>{el.scrollTop=el.scrollHeight/2;el.focus();});
  const history=await reading();assert.ok(history>0);
  await nextAction(p);await receive(101);
  assert.ok(await skip.evaluate(reachable));
  await heldEnter();
  assert.ok(await draft.evaluate(focused));
  assert.ok(Math.abs(await reading()-history)<=1);
  assert.equal(await draft.inputValue(),text);
  await feed.focus();await nextAction(p);
  assert.ok(await skip.evaluate(reachable));
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:100},(_,i)=>({...fixture.joined,id:"guest"+i,name:"Reviewer "+(i+1)})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  // The compact shortcut opens the list itself. Enlarge the decision
  // on its first layout without opening it ahead of the keyboard.
  await p.evaluate(()=>document.styleSheets[0].insertRule(
    "#participant-home .ph-main .ph-notice:has(.recipient-list) .ph-options button{font-size:28px!important}"));
  const review=button(p,"Review recipients");
  assert.ok(await review.evaluate(reachable));
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"participant-skip-"+width+".png")});
  await heldEnter();
  await approve.waitFor();
  assert.equal(await approve.evaluate(el=>getComputedStyle(el).fontSize),"28px");
  await p.waitForFunction(()=>document.querySelector(".ph-prompt").tabIndex===0);
  assert.ok(await list.evaluate(focused));
  assert.ok(await list.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return r.top>=0&&r.bottom<=innerHeight&&el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
  }));
  await p.keyboard.press("End");
  await p.waitForFunction(()=>{const el=document.querySelector(".ph-prompt");return el.scrollTop>0&&el.scrollTop+el.clientHeight>=el.scrollHeight-1;});
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"participant-names-"+width+".png")});
  const position=await list.evaluate(el=>el.scrollTop);
  const prompt=await list.elementHandle(),action=await approve.elementHandle();
  await receive(102);
  assert.ok(await prompt.evaluate(focused));
  assert.ok(Math.abs(await list.evaluate(el=>el.scrollTop)-position)<=1);
  await nextAction(p);await receive(103);
  assert.ok(await action.evaluate(focused));
  assert.ok(Math.abs(await list.evaluate(el=>el.scrollTop)-position)<=1);
  assert.ok(await button(p,"Send message").isDisabled());
  await heldEnter();
  assert.ok(await draft.evaluate(focused));
  assert.equal(await draft.inputValue(),text);
  assert.ok(await button(p,"Send message").isEnabled());
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),0);
});

for(const homeFirst of [false,true])
test("Participant composer · a quick jump from the header keeps the last recipient visible"+(homeFirst?" after Home":""),async t=>{
  const p=await mount(t,568,"UTC",{height:180}),main=p.locator(".ph-main");
  const feed=main.locator(".ph-feed"),draft=main.locator("textarea"),list=main.locator(".ph-prompt");
  await draft.fill("Check the support schedule.");
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:18},(_,i)=>({id:"guest"+i,name:"Project reviewer "+(i+1)})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  await button(main,"Review recipients").waitFor();
  await feed.evaluate(el=>{el.focus();scrollTo(0,20);});
  // Reach the top with a wheel, then use the keyboard before any bounce settles.
  await p.mouse.move(100,20);await p.mouse.wheel(0,-640);
  await p.waitForFunction(()=>scrollY===0);
  await nextAction(p);await p.keyboard.press("Enter");
  if(homeFirst)await p.keyboard.press("Home");
  await p.keyboard.press("End");
  await button(main,"Confirm recipients").waitFor();
  await p.evaluate(async()=>{fixture.add(1,102,"kai","Arrival during the jump");await home.refresh("chat");});
  await p.waitForFunction(()=>{
    const el=document.querySelector(".ph-prompt");
    return el===document.activeElement&&el.scrollTop>0&&el.scrollTop+el.clientHeight>=el.scrollHeight;
  });
  const lastVisible=el=>{
    const text=document.createRange();text.selectNodeContents(el);
    const line=Array.from(text.getClientRects()).at(-1),box=el.getBoundingClientRect();
    return document.activeElement===el&&line.top>=Math.max(0,box.top)&&line.bottom<=Math.min(innerHeight,box.bottom);
  };
  // The page can still be settling after the inner list reaches its end.
  await p.waitForFunction(lastVisible,await list.elementHandle());
  await p.evaluate(async()=>{fixture.add(1,103,"kai","A new update");await home.refresh("chat");});
  await main.getByText("A new update",{exact:true}).waitFor();
  assert.ok(await list.evaluate(lastVisible));
  await nextAction(p);assert.ok(await button(main,"Confirm recipients").evaluate(el=>el===document.activeElement));
  await nextAction(p,true);assert.ok(await list.evaluate(lastVisible));
  assert.ok(await button(main,"Send message").isDisabled());
  assert.equal(await draft.inputValue(),"Check the support schedule.");await noParticipantWrites(p);
});

for(const [key,width,height] of [[null,568,210],["Enter",568,180],["Space",568,180],["Enter",982,240]])
test("Participant composer · a quick jump keeps the "+(key?"draft visible after "+key:"approval button visible")+
    (width>750?" following a masthead scroll":""),async t=>{
  const p=await mount(t,width,"UTC",{height}),main=p.locator(".ph-main");
  const draft=main.locator("textarea"),decision=button(main,"Confirm recipients"),text="The west door opens at eight.";
  await draft.fill(text);
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:18},(_,i)=>({id:"guest"+i,name:"Project reviewer "+(i+1)})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  await button(main,"Review recipients").waitFor();
  await main.locator(".ph-feed").evaluate(el=>{el.focus();scrollTo(0,20);});
  if(width>750)assert.ok(await p.evaluate(()=>!!document.elementFromPoint(100,20).closest("header")));
  await p.mouse.move(100,20);await p.mouse.wheel(0,-640);await p.waitForFunction(()=>scrollY===0);
  await nextAction(p);await p.keyboard.press("Enter");await nextAction(p);
  assert.ok(await decision.isVisible());
  if(key)await p.keyboard.press(key);
  const target=key?draft:decision;
  assert.ok(await target.evaluate(el=>el===document.activeElement));
  // Reproduce the last movement of the same scroll even on platforms
  // that clamp a wheel immediately at the top.
  await p.evaluate(async()=>{scrollTo(0,0);fixture.add(1,102,"kai","Updated hours");await home.refresh("chat");});
  await p.waitForFunction(el=>{
    const r=el.getBoundingClientRect();
    return el===document.activeElement&&r.top>=0&&r.bottom<=innerHeight;
  },await target.elementHandle());
  assert.equal(await draft.inputValue(),text);await noParticipantWrites(p);
  assert.equal(await button(main,"Send message").isEnabled(),!!key);
});

test("Participant composer · Space still scrolls the thread after a keyboard send",async t=>{
  const p=await mount(t,390),side=p.locator(".ph-side"),feed=side.locator(".ph-feed"),draft=side.locator("textarea");
  await p.evaluate(()=>{
    for(let i=0;i<20;i++)fixture.add(1,50+i,"owner","Status update "+i,40);
    fixture.delay=true;
  });
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  await draft.waitFor();
  const focused=el=>el===document.activeElement,skip=button(side,"Skip to reply");
  for(let i=0;i<10&&!await skip.evaluate(focused);i++)await nextAction(p);
  assert.ok(await skip.evaluate(focused));
  await p.keyboard.press("Enter");await p.keyboard.type("First reply.");await p.keyboard.press("Control+Enter");
  await p.waitForFunction(()=>fixture.complete);
  for(let i=0;i<10&&!await feed.evaluate(focused);i++)await nextAction(p,true);
  assert.ok(await feed.evaluate(focused));
  await p.evaluate(()=>fixture.complete());await p.waitForFunction(()=>!home.hasDraft());
  await p.evaluate(async()=>{fixture.add(1,140,"kai","New reply",40);await home.refresh("chat");});
  await side.getByText("New reply",{exact:true}).waitFor();
  await p.keyboard.press("Home");await p.waitForFunction(()=>!document.querySelector(".ph-side .ph-feed").scrollTop);
  assert.ok(await feed.evaluate(focused));
  await p.keyboard.press("Space");
  assert.equal(await draft.inputValue(),"");assert.ok(await feed.evaluate(focused));
  await p.waitForFunction(()=>document.querySelector(".ph-side .ph-feed").scrollTop>0);
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),1);
});

for(const [width,touch] of [[320,true],[1180,false]])
test("Participant composer · activate the keyboard shortcut by "+(touch?"touch":"mouse"),async t=>{
  const p=await mount(t,width,"UTC",{height:180}),draft=typed(p,"Message #Release planning");
  const feed=p.locator(".ph-main .ph-feed"),skip=feed.locator(".ph-skip");
  const text="Review the schedule before sending.\nFriday at noon.\nCheck for conflicts.";
  await draft.fill(text);
  await draft.evaluate(el=>el.setSelectionRange(2,10,"backward"));
  if(touch){
    await p.evaluate(async()=>{
      fixture.people.push(...Array.from({length:30},(_,i)=>({...fixture.joined,id:"guest"+i,name:"Reviewer "+i})));
      fixture.info.channels[0].revision++;await home.refresh("chat");
    });
    await button(p,"Review recipients").waitFor();
  }
  await feed.evaluate(el=>{el.scrollTop=el.scrollHeight/2;el.focus();});await nextAction(p);
  const history=await feed.evaluate(el=>el.scrollTop);
  const focused=el=>el===document.activeElement;
  assert.ok(await skip.evaluate(focused));
  const r=await skip.boundingBox(),x=Math.round(r.x+r.width/2),y=Math.round(r.y+r.height/2);
  if(touch){
    await p.touchscreen.tap(x,y);
    assert.ok(await p.locator(".ph-main .ph-prompt").evaluate(focused));
    await button(p,"Confirm recipients").waitFor();
    assert.ok(await button(p,"Send message").isDisabled());
  }else{
    await p.mouse.move(x,y);await p.mouse.down();
    assert.ok(await skip.evaluate(focused));
    await p.mouse.move(r.x-10,y);await p.mouse.up();
    assert.ok(await skip.evaluate(focused));
    await p.mouse.click(x,y);
    assert.ok(await draft.evaluate(focused));
  }
  assert.ok(Math.abs(await feed.evaluate(el=>el.scrollTop)-history)<=1);
  assert.equal(await draft.inputValue(),text);
  assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]),[2,10,"backward"]);
  if(touch){
    await p.setViewportSize({width:568,height:300});
    await skip.evaluate(el=>el.style.fontSize="28px");
  }
  await feed.focus();await nextAction(p);
  const box=await skip.boundingBox();
  if(touch){
    const point={x:box.x+box.width/2,y:box.y+box.height-2};
    assert.ok(await skip.evaluate((el,{x,y})=>document.elementFromPoint(x,y)===el,point));
    await p.touchscreen.tap(point.x,point.y);
    assert.ok(await p.locator(".ph-main .ph-prompt").evaluate(focused));
    assert.ok(await button(p,"Send message").isDisabled());
  }else{
    await p.mouse.move(box.x+box.width/2,box.y+box.height/2);
    await p.mouse.wheel(0,50);
    await p.waitForFunction(top=>document.querySelector(".ph-main .ph-feed").scrollTop>top,history);
    assert.ok(await skip.evaluate(focused));
  }
  await noParticipantWrites(p);
});

test("Participant composer · skip in a thread stops at an unknown delivery before Retry",async t=>{
  const p=await mount(t,1180),thread=p.locator(".ph-side"),feed=thread.locator(".ph-feed");
  const draft=typed(p,"Reply in thread"),text="Checking the thread.";
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await p.locator("[data-message='40'] .ph-reply").click();
  await draft.fill(text);
  await feed.focus();await nextAction(p);
  assert.ok(await button(p,"Skip to reply").evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Space");
  assert.ok(await draft.evaluate(el=>el===document.activeElement));
  assert.deepEqual(await posts(),[]);
  await p.evaluate(()=>fixture.lost=true);await p.keyboard.press("Enter");
  await button(p,"Retry same message").waitFor();
  await feed.focus();await nextAction(p);
  assert.ok(await button(p,"Skip to delivery status").evaluate(el=>el===document.activeElement));
  await p.keyboard.down("Enter");await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  assert.ok(await thread.locator(".ph-prompt").evaluate(el=>el===document.activeElement));
  assert.equal((await posts()).length,1);
  await nextAction(p);
  assert.ok(await button(p,"Retry same message").evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");
  await p.waitForFunction(()=>document.querySelector(".ph-side textarea").value==="");
  const sent=await posts();assert.equal(sent.length,2);assert.deepEqual(sent[1],sent[0]);
  assert.equal(await p.evaluate(()=>fixture.saved.size),1);
});

for(const [width,thread] of [[390,false],[320,true],[1180,true]])for(const lost of [false,true])
test("Participant composer · membership recheck while awaiting "+(lost?"a lost":"a saved")+" receipt at "+width,async t=>{
  const p=await mount(t,width);
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),draft=pane.locator("textarea");
  const text="The west door opens at eight.";
  const sent=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill(text);
  await p.evaluate(lost=>{fixture.delay=true;fixture.lost=lost;},lost);
  await button(pane,"Send message").click();await p.waitForFunction(()=>fixture.complete);
  await p.evaluate(thread=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    fixture.waitForThread=thread;fixture.wait=true;fixture.reading=home.refresh();
  },thread);
  await p.waitForFunction(()=>fixture.release);
  await draft.waitFor({state:"hidden"});
  await p.evaluate(async()=>{
    fixture.delay=false;fixture.complete();
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    fixture.release();await fixture.reading;await home.refresh();
  });
  await draft.waitFor();
  const [request]=await sent();assert.equal((await sent()).length,1);assert.equal(request.body,text);
  if(lost){
    assert.equal(await draft.inputValue(),text);assert.ok(await draft.isDisabled());
    assert.match(await pane.locator(".ph-compose .ph-prompt").textContent(),/Retry won’t post twice/);
    await button(pane,"Retry same message").click();
    await p.waitForFunction(()=>!home.hasDraft());
    assert.deepEqual(await sent(),[request,request]);
  }
  assert.equal(await draft.inputValue(),"");assert.ok(await draft.isEditable());
  assert.equal(await p.evaluate(()=>fixture.saved.size),1);
});

for(const thread of [false,true])test("Participant composer · a confirmed audience refusal returns an unsent "+(thread?"reply":"post")+" for review",async t=>{
  const p=await mount(t,390);
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),draft=pane.locator("textarea");
  const text="Send after the rehearsal.",send=button(pane,"Send message"),approve=button(pane,"Confirm recipients");
  const sent=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill(text);
  await p.evaluate(()=>{fixture.timeoutBeforePost=true;});
  await send.click();await button(pane,"Retry same message").waitFor();
  await p.evaluate(()=>{fixture.holdDirectory=true;fixture.conflict=true;fixture.confirmAudience=true;});
  await button(pane,"Retry same message").click();
  await p.waitForFunction(()=>fixture.releaseDirectory);
  assert.equal(await approve.count(),0);assert.ok(await send.isDisabled());
  assert.equal(await draft.inputValue(),text);assert.ok(await draft.isEditable());
  await p.evaluate(()=>fixture.releaseDirectory());await reviewRecipients(pane);
  await pane.getByText("Luis Kim",{exact:false}).waitFor();
  assert.ok(await send.isDisabled());
  await approve.click();
  assert.equal(await pane.locator(".ph-compose .ph-notice").textContent(),"");
  assert.equal(await draft.inputValue(),text);
  assert.ok(await send.isEnabled());
  const [first]=await sent();assert.deepEqual(await sent(),[first,first]);
  assert.equal(await p.evaluate(()=>fixture.saved.size),0);
  await send.click();await p.waitForFunction(()=>!home.hasDraft());
  const result=await sent();assert.equal(result.length,3);
  assert.notEqual(result[2].request_id,first.request_id);
  assert.deepEqual(result[2],{...first,request_id:result[2].request_id,revision:first.revision+1});
  assert.equal(await p.evaluate(()=>fixture.saved.size),1);
});

for(const thread of [false,true])
test("Participant composer · prompt actions leave a full enlarged line in the "+(thread?"thread":"channel"),async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),draft=pane.locator("textarea");
  const enlarge=size=>draft.evaluate((el,size)=>{el.style.fontSize=size+"px";el.style.fontFamily="Arial";},size);
  // Cover both a fresh edit and text zoom after the field has an inline height.
  if(thread)await enlarge(48);
  await draft.focus();await p.keyboard.type("ÁgJy");
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:24},(_,i)=>({...fixture.joined,id:"guest"+i,name:"Reviewer "+(i+1)})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const approve=await reviewRecipients(pane);
  for(const [height,size] of [[180,48],[240,48],[241,48],[180,64]]){
    await p.setViewportSize({width:320,height});await enlarge(size);
    const state=await draft.evaluate(async el=>{
      scrollTo(0,document.documentElement.scrollHeight);
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
      const compose=el.closest(".ph-compose"),range=new Range();
      range.selectNodeContents(compose.querySelector(".ph-prompt"));
      const action=compose.querySelector(".ph-options button"),r=action.getBoundingClientRect();
      return {line:parseFloat(getComputedStyle(el).lineHeight),client:el.clientHeight,scroll:el.scrollHeight,
        first:range.getClientRects()[0].top,bottom:el.getBoundingClientRect().bottom,
        action:r.height>=44&&action.contains(document.elementFromPoint(r.x+r.width/2,r.bottom-1))};
    });
    assert.ok(state.line<=state.client+.5&&state.scroll<=state.client+1,JSON.stringify(state));
    assert.ok(state.first>=-.5&&state.bottom<=height&&state.action,JSON.stringify(state));
  }
  await approve.press("Enter");assert.equal(await draft.inputValue(),"ÁgJy");
  assert.ok(await draft.evaluate(el=>document.activeElement===el));await noParticipantWrites(p);
});

for(const [thread,height,size,name,font,label=""] of [
  [false,280,28,"Ágj ปู่ญ",'"Noto Sans Thai",sans-serif'],
  [true,180,42,"مُتَأَلِّقٌ",'"Noto Sans","Noto Sans Arabic",sans-serif'],
  [true,180,42,"مُتَأَلِّقٌ",'Arial,"Noto Sans Arabic",sans-serif'," with mixed fonts"],
  [true,180,42,"مُتَأَلِّقٌ",'"Noto Sans Arabic",sans-serif'," with tall fonts"]
])test("Participant composer · last name keeps its accents in the "+(thread?"thread":"channel")+label,async t=>{
  const p=await mount(t,320,"UTC",{height});
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),list=pane.locator(".ph-prompt"),draft=pane.locator("textarea");
  await draft.fill("Check the names.");
  await p.evaluate(async name=>{
    fixture.groupMembers=[];
    fixture.people.push(...Array.from({length:22},(_,i)=>({id:"reader"+i,name:"Reviewer "+(i+1)})),{...fixture.joined,name});
    fixture.info.channels[0].revision++;await home.refresh("chat");
  },name);
  const approve=await reviewRecipients(pane);
  await list.evaluate((el,{size,font})=>{
    el.style.fontSize=size+"px";el.style.fontFamily=font;
    scrollTo(0,document.documentElement.scrollHeight);
  },{size,font});
  await list.focus();await p.keyboard.press("End");
  await p.waitForFunction(el=>el.scrollTop>0&&el.scrollTop+el.clientHeight>=el.scrollHeight,await list.elementHandle());
  // The final line box can fit while accents extend beyond it. Measure
  // the ink relative to an empty inline block on its actual baseline.
  const ink=await list.evaluate((el,name)=>{
    const last=el.querySelector("[role=listitem]:last-child bdi");
    const marker=document.createElement("span");marker.style.display="inline-block";last.append(marker);
    const baseline=marker.getBoundingClientRect().top;marker.remove();
    const style=getComputedStyle(el),ctx=document.createElement("canvas").getContext("2d");
    ctx.font=style.fontSize+" "+style.fontFamily;
    const glyphs=ctx.measureText(name),box=el.getBoundingClientRect();
    return {first:baseline-glyphs.actualBoundingBoxAscent,last:baseline+glyphs.actualBoundingBoxDescent,
      top:Math.max(0,box.top),bottom:Math.min(innerHeight,box.bottom),end:last.textContent===name};
  },name);
  assert.ok(ink.end&&ink.first>=ink.top-.5&&ink.last<=ink.bottom+.5,JSON.stringify(ink));
  await nextAction(p);assert.ok(await approve.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");assert.equal(await draft.inputValue(),"Check the names.");
  await noParticipantWrites(p);
});

test("Participant composer · locally enlarged review fits the warning and decision when reading each",async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(".ph-side"),draft=pane.locator("textarea"),list=pane.locator(".ph-prompt");
  await p.evaluate(()=>{document.documentElement.dir="rtl";});
  await draft.fill("Hi");
  await p.evaluate(async()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const approve=await reviewRecipients(pane);
  // Text enlargement need not affect the container's own font size.
  await pane.evaluate(el=>{
    for(const part of el.querySelectorAll(".ph-options button,.ph-prompt")){
      part.style.fontSize="42px";part.style.fontFamily="monospace";
    }
    el.querySelector("textarea").style.fontSize="48px";
  });
  for(let i=0;i<4&&!await list.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
  assert.ok(await list.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("End");await p.keyboard.press("Home");
  assert.ok(await list.evaluate(el=>{
    const range=new Range();range.selectNodeContents(el.firstChild);
    const r=range.getBoundingClientRect(),box=el.getBoundingClientRect();
    return r.top>=Math.max(0,box.top)-.5&&r.bottom<=Math.min(innerHeight,box.bottom)+.5;
  }));
  await nextAction(p);
  assert.ok(await approve.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js"),{rect:r,full}=elementPlacement(el);
    return document.activeElement===el&&full&&r.width>=44&&r.height>=44&&el.scrollWidth<=el.clientWidth;
  }));
  await p.keyboard.press("Enter");assert.equal(await draft.inputValue(),"Hi");
  assert.ok(await draft.evaluate(async el=>document.activeElement===el&&(await import("/ui.js")).elementPlacement(el).full));
  await noParticipantWrites(p);
});

test("Participant composer · two large lines can show the matched name and distinguishing surname",async t=>{
  const {visibleMention}=require("./support/draft_reader.cjs");
  const p=await mount(t,320,"UTC",{height:180});
  const names=["Nunes","Silva","Ramos"];
  await p.evaluate(async names=>{
    const people=names.map((part,i)=>({id:"writer"+i,name:"Rosa Ferreira "+part,role:"Writer"}));
    fixture.groupMembers=people.map(m=>m.id);fixture.info.members.push(...people);
    fixture.info.channels[0].revision++;await home.refresh();
    document.styleSheets[0].insertRule(".ph-pick{font-size:42px!important;font-family:monospace!important}");
    document.styleSheets[0].insertRule(".ph-box textarea{font-size:48px!important}");
  },names);
  const panel=p.locator(".ph-main"),draft=panel.locator("textarea");
  await draft.tap();await p.keyboard.type("@Fer");
  for(const [i,name] of names.entries()){
    if(i)await draft.press("ArrowDown");
    const shown=await visibleMention(panel.locator(".ph-selected"));
    assert.ok(shown.includes("Ferreira")&&shown.includes(name),shown);
    assert.ok(await draft.evaluate(async el=>document.activeElement===el&&(await import("/ui.js")).elementPlacement(el).full));
  }
  await draft.press("Enter");assert.equal(await draft.inputValue(),"@Rosa Ferreira Ramos ");await noParticipantWrites(p);
});

for(const [width,height] of [[320,180],[390,620],[568,240],[568,300]])for(const dir of ["ltr","rtl"])
test("Participant composer · opening review twice cannot confirm at "+width+" "+dir,async t=>{
  const p=await mount(t,width,"UTC",{height,touch:true});
  await p.evaluate(dir=>{document.documentElement.dir=dir;},dir);
  const pane=p.locator(".ph-main"),draft=pane.locator("textarea"),text="Check the new dates";
  const review=button(pane,"Review"),confirm=button(pane,"Confirm recipients"),send=button(pane,"Send message");
  await draft.fill(text);
  await p.evaluate(async()=>{fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;await home.refresh();});
  await review.waitFor();assert.equal(await confirm.count(),0);assert.ok(await send.isDisabled());
  if(height>=280){
    const r=await send.boundingBox();
    assert.ok(r.height>=44&&r.y>=0&&r.y+r.height<=height,"Keep Send fully visible alongside the draft");
  }
  await review.scrollIntoViewIfNeeded();
  const r=await review.boundingBox(),tap=()=>p.touchscreen.tap(r.x+r.width/2,r.y+r.height/2);
  assert.ok(r.height>=44&&r.width>=44,JSON.stringify(r));
  await tap();await confirm.waitFor();await tap();
  assert.ok(await send.isDisabled());assert.ok(await confirm.isVisible());
  assert.equal(await draft.inputValue(),text);await noParticipantWrites(p);
  await p.evaluate(()=>home.refresh());
  assert.ok(await confirm.isVisible());
  await p.evaluate(async()=>{fixture.info.channels[0].revision++;await home.refresh();});
  await review.waitFor();assert.equal(await confirm.count(),0);assert.ok(await send.isDisabled());
  assert.equal(await draft.inputValue(),text);await noParticipantWrites(p);
});

for(const rtl of [false,true])test("Participant composer · a repeated approval tap stays clear of Send "+(rtl?"RTL":"LTR"),async t=>{
  const p=await mount(t,320,"UTC",{height:240});
  await p.evaluate(rtl=>{document.documentElement.dir=rtl?"rtl":"ltr";},rtl);
  if(rtl)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(rtl?".ph-side":".ph-main"),draft=pane.locator("textarea");
  const send=button(pane,"Send message");
  const text=rtl?"Check the figures. ".repeat(65).slice(0,1200):"Please check both pictures and the reporting period before publishing.";
  if(rtl){
    await draft.fill(text+"!");assert.equal(await pane.locator(".ph-counter").textContent(),"-1");assert.ok(await send.isDisabled());
  }
  await draft.fill(text);await p.keyboard.press("Shift+ArrowLeft");
  await p.evaluate(async()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const approve=await reviewRecipients(pane);
  if(rtl)assert.equal(await pane.locator(".ph-counter").textContent(),"0");
  await pane.locator(".ph-compose").evaluate(async el=>{
    const parts=[...el.querySelectorAll(".ph-prompt,.ph-options button,.ph-counter,textarea")];
    const sizes=parts.map(e=>parseFloat(getComputedStyle(e).fontSize));
    parts.forEach((e,i)=>{e.style.fontSize=2*sizes[i]+"px";e.style.fontFamily="monospace";});
    scrollTo(0,document.documentElement.scrollHeight);
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
  });
  const a=await approve.boundingBox(),x=rtl?a.x+8:a.x+a.width-8,y=a.y+a.height-7;
  await p.touchscreen.tap(x,y);await noParticipantWrites(p);assert.ok(await send.isEnabled());
  const s=await send.boundingBox();
  await p.touchscreen.tap(x,y);await noParticipantWrites(p);assert.equal(await draft.inputValue(),text);
  assert.ok((rtl?a.x-s.x-s.width:s.x-a.x-a.width)>=16,"Leave space for native touch adjustment");
  await send.tap();
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>[c.body.body,c.body.revision,c.body.reply_to||null])),[[text,3,rtl?40:null]]);
});

for(const [width,height,zoom,rtl,reply,lower,mention] of [
  [390,740,1,true,true,false],[320,210,1,false,false,true],
  [320,240,2,false,false,false],[320,180,2,false,true,false,true],
  [390,240,2,false,true,true],[320,180,3,true,true,true]
])test("Participant composer · a second approval tap preserves the next "+(mention?"mention":"edit")+" at "+width+"×"+height,async t=>{
  const p=await mount(t,width,"UTC",{height});
  await p.evaluate(rtl=>{document.documentElement.dir=rtl?"rtl":"ltr";},rtl);
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(reply?".ph-side":".ph-main"),draft=pane.locator("textarea");
  const send=button(pane,"Send message");
  const lead="Confirm the two release pictures and the reporting period by ";
  await draft.fill(lead+"Monday");
  await p.evaluate(async()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const approve=await reviewRecipients(pane);
  if(zoom>1)await pane.locator(".ph-compose").evaluate(async(el,zoom)=>{
    const parts=[el,...el.querySelectorAll("*")].filter(e=>!e.closest(".recipient-list"));
    const sizes=parts.map(e=>parseFloat(getComputedStyle(e).fontSize));
    parts.forEach((e,i)=>{e.style.fontSize=zoom*sizes[i]+"px";e.style.fontFamily="monospace";});
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
  },zoom);
  await draft.focus();
  if(!mention)await draft.evaluate(e=>e.setSelectionRange(e.value.length-6,e.value.length,"backward"));
  // The user may have scrolled to read the decision with the editor below it.
  if(lower)await approve.evaluate(e=>e.scrollIntoView({block:"end",behavior:"instant"}));
  else await draft.evaluate(e=>e.scrollIntoView({block:"nearest",behavior:"instant"}));
  const a=await approve.boundingBox(),x=a.x+a.width/2,y=zoom===1?a.y+2:a.y+a.height-2;
  assert.ok(await approve.evaluate((e,{x,y})=>e.contains(document.elementFromPoint(x,y)),{x,y}));
  await p.touchscreen.tap(x,y);assert.ok(await send.isEnabled());
  await p.touchscreen.tap(x,y);
  if(zoom===1)assert.ok(await draft.evaluate(async el=>
    el===document.activeElement&&(await import("/ui.js")).elementPlacement(el).full));
  if(mention){
    await button(pane,"Mention an agent").tap();
    const pick=mentionOption(pane,"@Ana Cruz"),row=await pick.boundingBox();
    assert.ok(row.y>=0&&row.y+44<=height,"Show the next choice above the draft");
    await pick.tap();assert.ok((await draft.inputValue()).includes("@Ana Cruz"));
  }else{
    await p.keyboard.type("Friday");assert.equal(await draft.inputValue(),lead+"Friday");
  }
  assert.equal(await pane.locator(".ph-reviewed").count(),0);
  await noParticipantWrites(p);
});

test("Participant composer · Home and End keep the focused recipient list in view",async t=>{
  const p=await mount(t,320,"UTC",{height:180}),text="Review the plan.";
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(".ph-side"),draft=pane.locator("textarea"),list=pane.locator(".ph-prompt");
  await draft.click();await p.keyboard.type(text);
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:22},(_,i)=>({id:"reader"+i,name:"Reviewer "+(i+1)})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const approve=await reviewRecipients(pane);
  for(let i=0;i<4&&!await list.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
  assert.ok(await list.evaluate(el=>el===document.activeElement&&el.scrollHeight>el.clientHeight));
  // Home at the top can move the entire page, hiding the names that End reaches.
  for(const key of ["Home","End","End","Home"]){
    await p.keyboard.press(key);
    await p.waitForFunction(key=>{
      const el=document.querySelector(".ph-side .ph-prompt"),r=el.getBoundingClientRect();
      const reached=key==="Home"?el.scrollTop===0:el.scrollTop+el.clientHeight>=el.scrollHeight;
      return reached&&el===document.activeElement&&r.top>=0&&r.bottom<=innerHeight;
    },key);
  }
  await nextAction(p);assert.ok(await approve.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");
  await p.keyboard.press(lineStartKey);
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.selectionStart===0));
  await p.keyboard.press(lineEndKey);
  assert.equal(await draft.evaluate(el=>el.selectionStart),text.length);
  assert.equal(await draft.inputValue(),text);await noParticipantWrites(p);
});

test("Participant composer · text zoom makes a capped approval list keyboard reachable",async t=>{
  const p=await mount(t,1180,"UTC",{height:320});
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(".ph-side"),draft=pane.locator("textarea"),list=pane.locator(".ph-prompt");
  await draft.fill("Review privately.");
  await p.evaluate(async()=>{fixture.info.channels[0].revision++;await home.refresh("chat");});
  const approve=button(pane,"Confirm recipients");await approve.focus();
  // Keep the same two-line scrollport as the names wrap. Only the
  // content grows, so the reader must notice overflow without a resize.
  await list.evaluate(el=>el.style.lineHeight="36px");
  const enlarge=size=>list.evaluate(async(el,size)=>{
    el.style.fontSize=size+"px";
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    return [el.clientHeight,el.scrollHeight,el.tabIndex];
  },size);
  const [height,initial,tab]=await enlarge(12);
  assert.deepEqual([initial,tab],[height,-1]);
  const [same,content]=await enlarge(24);
  assert.ok(same===height&&content>height);
  await nextAction(p,true);assert.ok(await list.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("End");
  await p.waitForFunction(el=>el.scrollTop>0&&el.scrollTop+el.clientHeight>=el.scrollHeight,await list.elementHandle());
  await nextAction(p);assert.ok(await approve.evaluate(el=>el===document.activeElement));
  await approve.press("Enter");assert.equal(await draft.inputValue(),"Review privately.");await noParticipantWrites(p);
});

test("Participant composer · a newly clipped audience stays accessible before approval",async t=>{
  const p=await mount(t,390),draft=typed(p,"Message #Release planning");
  await draft.fill("Review all recipients.");
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:14},(_,i)=>({...fixture.joined,id:"guest"+i,name:"Member "+(i+1)})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const approve=await reviewRecipients(p),list=p.locator(".ph-compose .ph-prompt");
  assert.ok(await list.evaluate(e=>e.scrollHeight<=e.clientHeight));
  await p.setViewportSize({width:320,height:180});
  await p.waitForFunction(()=>document.querySelector(".ph-prompt")?.tabIndex===0);
  await approve.focus();await p.keyboard.press("Shift+Tab");
  assert.ok(await list.evaluate(e=>e===document.activeElement));
  // End scrolls asynchronously. A rounded offset one pixel from the end
  // can still clip the last name. Establish visibility before the refresh.
  const lastNameVisible=e=>{
    const end=document.createRange();end.selectNodeContents(e);const last=Array.from(end.getClientRects()).at(-1);
    return e===document.activeElement&&last.bottom<=Math.min(innerHeight,e.getBoundingClientRect().bottom);
  };
  await p.keyboard.press("End");
  await p.waitForFunction(()=>{const e=document.querySelector(".ph-prompt");return e.scrollTop>0&&e.scrollTop+e.clientHeight>=e.scrollHeight-1;});
  await p.waitForFunction(lastNameVisible,await list.elementHandle());
  await p.evaluate(async()=>{fixture.add(1,102,"kai","New message");await home.refresh("chat");});
  await p.locator(".ph-body").filter({hasText:"New message"}).waitFor();
  assert.ok(await list.evaluate(lastNameVisible));
  assert.ok(await button(p,"Send message").isDisabled());
  assert.equal(await draft.inputValue(),"Review all recipients.");
  assert.equal(await p.evaluate(()=>fixture.saved.size),0);
});

test("Participant composer · retired retry and discard controls cannot act on another draft",async t=>{
  const p=await mount(t,390),draft=typed(p,"Message #Release planning");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill("Check tomorrow.");await p.evaluate(()=>fixture.lost=true);await button(p,"Send message").click();
  const retry=await button(p,"Retry same message").elementHandle(),dismiss=await button(p,"Dismiss").elementHandle();
  await dismiss.click();
  const forget=await button(p,"Forget this draft").elementHandle(),cancel=await button(p,"Cancel").elementHandle();
  await forget.click();await draft.fill("Unrelated unsent text");
  await retry.evaluate(el=>el.click());
  assert.equal((await posts()).length,1);assert.equal(await draft.inputValue(),"Unrelated unsent text");
  await p.evaluate(()=>fixture.lost=true);await button(p,"Send message").click();
  await button(p,"Retry same message").waitFor();
  await dismiss.evaluate(el=>el.click());assert.ok(await button(p,"Dismiss").isVisible());
  await button(p,"Dismiss").click();await cancel.evaluate(el=>el.click());await forget.evaluate(el=>el.click());
  assert.ok(await button(p,"Cancel").isVisible());assert.equal(await draft.inputValue(),"Unrelated unsent text");
  await button(p,"Cancel").click();await button(p,"Retry same message").click();
  await p.waitForFunction(()=>document.querySelector(".ph-main textarea").value==="");
  const sent=await posts();assert.equal(sent.length,3);assert.deepEqual(sent[1],sent[2]);assert.equal(await p.evaluate(()=>fixture.saved.size),2);
});

for(const height of [118,180])
test("Participant composer · touch approval leaves Send in reach at "+height,async t=>{
  const p=await mount(t,320,"UTC",{height}),main=p.locator(".ph-main"),draft=main.locator("textarea");
  const list=main.locator(".ph-prompt"),send=button(main,"Send message");
  const text="Please check both release pictures before the weekly report.";
  await draft.fill(text);await p.keyboard.press("Shift+ArrowLeft");
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:32},(_,i)=>({...fixture.joined,id:"guest"+i,name:"Reviewer "+(i+1)})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const approve=await reviewRecipients(main);
  await main.locator(".ph-compose").evaluate(el=>{
    const all=[el,...el.querySelectorAll("*")].filter(e=>!e.closest(".recipient-list"));
    const sizes=all.map(e=>parseFloat(getComputedStyle(e).fontSize));
    all.forEach((e,i)=>{e.style.fontSize=2*sizes[i]+"px";e.style.fontFamily="monospace";});
  });
  await draft.focus();
  for(let i=0;i<3;i++)await nextAction(p,true);
  assert.ok(await list.evaluate(e=>e===document.activeElement));
  await p.keyboard.press("End");await nextAction(p);
  await p.evaluate(async()=>{fixture.add(1,102,"kai","New message");await home.refresh("chat");});
  assert.ok(await approve.evaluate(e=>e===document.activeElement));assert.ok(await send.isDisabled());
  const b=await approve.boundingBox();await p.touchscreen.tap(b.x+b.width/2,b.y+b.height/2);
  await noParticipantWrites(p);assert.ok(await send.isEnabled());
  assert.deepEqual(await draft.evaluate(e=>[e===document.activeElement,e.selectionStart,e.selectionEnd,e.selectionDirection]),
    [false,text.length-1,text.length,"backward"]);
  const r=await send.boundingBox();
  assert.ok(r.height>=44&&r.width>=44&&r.y>=0&&r.y+r.height<=height,"Show all of Send without focusing the editor");
  await p.touchscreen.tap(r.x+r.width/2,r.y+r.height-1);
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>[c.body.body,c.body.revision])),[[text,3]]);
});

for(const [width,height] of [[320,180],[390,720]])for(const path of ["retry","cancel","forget","audience","audience enlarged","mention"])
test("Participant composer · new post during "+path+" "+height,async t=>{
  const p=await mount(t,width,"UTC",{height}),draft=typed(p,"Message #Release planning");
  const text="Could you check both pictures and let me know which one to send?";
  const reach=async label=>{
    const b=label.startsWith("@")?mentionOption(p,label):button(p,label);await b.waitFor();
    const full=await b.evaluate(async e=>{
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
      const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
      const hit=(x,y)=>e.contains(document.elementFromPoint(x,y));
      return r.width>=44&&r.height>=44&&Array.from({length:44},(_,i)=>i-21.5).every(d=>hit(x+d,y)&&hit(x,y+d));
    });
    assert.ok(full,label);return b;
  };
  const refresh=async()=>{
    await p.evaluate(async()=>{fixture.add(1,102,"kai","New message");await home.refresh("chat");});
    await p.locator(".ph-body").filter({hasText:"New message"}).waitFor();
  };
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
  await draft.fill(text);
  if(path==="mention"){
    await (await reach("Mention an agent")).tap();
    const entry=await reach("@Ana Cruz");
    const rect=await entry.boundingBox();await p.touchscreen.tap(rect.x+rect.width/2,rect.y+rect.height-1);
    assert.equal((await draft.inputValue()).trim(),text+" @Ana Cruz");assert.deepEqual(await posts(),[]);return;
  }
  if(path==="audience"||path==="audience enlarged"){
    await p.evaluate(async()=>{
      fixture.people.push(...Array.from({length:32},(_,i)=>({...fixture.joined,id:"guest"+i,name:"Reviewer "+(i+1)})));
      fixture.info.channels[0].revision++;await home.refresh("chat");
    });
    const review=await reach("Review");
    assert.ok(await button(p,"Send message").isDisabled());
    assert.equal(await button(p,"Confirm recipients").count(),0);
    await review.tap();assert.deepEqual(await posts(),[]);
    const current=await reach("Confirm recipients");
    assert.ok(await button(p,"Send message").isDisabled());
    const list=p.locator(".ph-compose .ph-prompt");
    const recipients=["Owner","Marie Weber",...Array.from({length:32},(_,i)=>"Reviewer "+(i+1)),"Ana Cruz","Kai Lee"];
    const checkNames=async()=>{
      assert.deepEqual(await list.getByRole("listitem").allTextContents(),recipients);
      // Only measure the name text. The list itself extends past both
      // edges of the reading area while someone scrolls through it.
      const lines=await list.evaluate(el=>{
        const range=document.createRange(),box=el.getBoundingClientRect();
        return Array.from(el.querySelectorAll("[role=listitem] bdi")).flatMap(name=>{
          range.selectNodeContents(name);
          return Array.from(range.getClientRects()).filter(r=>r.bottom>box.top&&r.top<box.bottom)
            .map(r=>r.top>=box.top-1&&r.bottom<=box.bottom+1);
        });
      });
      assert.ok(lines.length&&lines.every(Boolean),"Show complete recipient lines above the decision");
    };
    if(path==="audience enlarged"){
      // Read both the change and the first name before moving the list.
      for(const target of [list,current])await target.evaluate(el=>{
        el.style.fontSize=2*parseFloat(getComputedStyle(el).fontSize)+"px";
      });
      await draft.evaluate(el=>el.style.fontSize=2*parseFloat(getComputedStyle(el).fontSize)+"px");
      await reach("Confirm recipients");
      assert.ok(await draft.evaluate(el=>el.selectionEnd===el.value.length&&
        el.scrollHeight-el.clientHeight-el.scrollTop<=1&&parseFloat(getComputedStyle(el).lineHeight)<=el.clientHeight),
        "Keep the last edited draft line readable during review");
      const first=await list.evaluate(el=>{
        const box=el.getBoundingClientRect(),range=new Range();
        const visible=node=>{
          range.selectNodeContents(node);
          const r=range.getBoundingClientRect();
          return r.height>0&&r.top>=Math.max(0,box.top)&&r.bottom<=Math.min(innerHeight,box.bottom)&&
            r.left>=Math.max(0,box.left)&&r.right<=Math.min(innerWidth,box.right);
        };
        return el.scrollTop===0&&visible(el.firstChild)&&visible(el.querySelector("[role=listitem] bdi"));
      });
      assert.ok(first,"Show the change and the first recipient together at double text size");
    }
    await checkNames();
    if(height===180){
      // A wider font can put the introduction on both available lines.
      await list.evaluate(el=>el.style.fontFamily="monospace");
      await checkNames();
      await list.evaluate(el=>el.style.removeProperty("font-family"));
    }
    await list.evaluate(el=>el.scrollTop=el.scrollHeight);const previous=await list.evaluate(el=>el.scrollTop);
    assert.ok(previous>0);
    await current.focus();await refresh();
    assert.ok(await current.evaluate(el=>el===document.activeElement));
    assert.equal(await list.evaluate(el=>el.scrollTop),previous);
    await checkNames();
    await p.keyboard.press("Enter");assert.equal(await draft.inputValue(),text);
    assert.ok(await draft.evaluate(el=>el===document.activeElement));
    assert.deepEqual(await posts(),[]);assert.ok(await button(p,"Send message").isEnabled());
    await (await reach("Send message")).tap();assert.deepEqual((await posts()).map(row=>row.revision),[3]);return;
  }
  await p.evaluate(()=>fixture.lost=true);await (await reach("Send message")).tap();
  const retry=await reach("Retry same message"),dismiss=await reach("Dismiss");
  assert.ok(await draft.isDisabled());
  if(path==="retry"){
    await retry.focus();await refresh();assert.ok(await retry.evaluate(e=>e===document.activeElement));
    await p.keyboard.press("Enter");
    await p.waitForFunction(()=>document.querySelector(".ph-main textarea").value==="");
    const sent=await posts();assert.equal(sent.length,2);assert.deepEqual(sent[0],sent[1]);
    assert.equal(await p.evaluate(()=>fixture.saved.size),1);
    assert.equal(await p.locator(".ph-body").filter({hasText:text}).count(),1);
  }else{
    await dismiss.press("Enter");const cancel=await reach("Cancel"),forget=await reach("Forget this draft");
    assert.ok(await cancel.evaluate(e=>e===document.activeElement));
    await refresh();assert.ok(await cancel.evaluate(e=>e===document.activeElement));
    if(path==="forget"){await forget.tap();assert.equal(await draft.inputValue(),"");}
    else{await cancel.press("Enter");await reach("Retry same message");assert.equal(await draft.inputValue(),text);assert.ok(await dismiss.evaluate(e=>e===document.activeElement));}
    assert.equal((await posts()).length,1);
    assert.equal(await p.evaluate(()=>fixture.saved.size),1);
  }
});

for(const width of [320,390,1280]){
  test("Lost receipt, channel switch and membership change at "+width,async t=>{
    const p=await mount(t,width);
    const text="Please check sentence 3.";
    const input=typed(p,"Message #Release planning");
    await p.evaluate(()=>{fixture.lost=true;});
    await input.fill(text);
    await button(p,"Send message").click();
    await button(p,"Retry same message").waitFor();
    await p.locator(".ph-body").filter({hasText:text}).waitFor();
    await menu(p,width);await p.locator(".ph-list .ph-nav").filter({hasText:"Design"}).click();
    await typed(p,"Message #Design").fill("An unrelated message");
    await p.evaluate(async()=>{
      fixture.people.push(fixture.joined);
      fixture.info.channels[0].revision++;
      await home.refresh("chat");
    });
    await menu(p,width);await p.locator(".ph-list .ph-nav").filter({hasText:"Release planning"}).click();
    await button(p,"Retry same message").waitFor();
    assert.ok(await input.isDisabled());
    assert.ok(await p.evaluate(()=>home.hasDraft()));
    assert.equal(await input.inputValue(),text);
    await fits(p);
    await button(p,"Retry same message").click();
    await p.waitForFunction(()=>document.querySelector("textarea").value==="");
    const [calls,posted]=await p.evaluate(()=>[fixture.calls.filter(c=>c.op==="channel-post"),fixture.saved.size]);
    assert.equal(posted,1);assert.equal(calls.length,2);assert.deepEqual(calls[0],calls[1]);
    assert.equal(calls[0].body.revision,2);
    assert.equal(await p.evaluate(()=>home.hasDraft()),true); // Design is still in progress.
    assert.equal(await p.locator(".ph-body").filter({hasText:text}).count(),1);
  });
  test("Draft held for a changed audience, conflict in flight and explicit approval at "+width,async t=>{
    const p=await mount(t,width);
    const input=typed(p,"Message #Release planning");
    await input.fill("Draft for the current audience");
    await p.evaluate(async()=>{fixture.info.channels[0].revision++;await home.refresh();});
    assert.equal(await input.inputValue(),"Draft for the current audience");
    assert.ok(await button(p,"Send message").isDisabled());
    await (await reviewRecipients(p)).click();
    await p.evaluate(()=>{fixture.conflict=true;});
    await button(p,"Send message").click();
    const approve=await reviewRecipients(p);
    await p.getByText("Luis Kim",{exact:false}).waitFor();
    await fits(p);
    assert.ok(await button(p,"Send message").isDisabled());
    assert.equal(await p.evaluate(()=>fixture.saved.size),0);
    await approve.click();
    await button(p,"Send message").click();
    await p.locator(".ph-body").filter({hasText:"Draft for the current audience"}).waitFor();
    const posts=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
    assert.deepEqual(posts.map(p=>p.revision),[3,4]);
    assert.notEqual(posts[0].request_id,posts[1].request_id);
  });
}

for(const width of [320,1280]){
  test("Keyboard activation reaches the selected pane without walking the directory at "+width,async t=>{
    const p=await mount(t,width);
    await p.evaluate(async()=>{
      for(let id=3;id<=40;id++)fixture.info.channels.push({id,title:"Project "+id,revision:1,latest:0});
      await home.refresh();
    });
    await menu(p,width);
    const tasks=p.locator('[data-anchor="tasks"]');
    await tasks.focus();
    await p.evaluate(async()=>{
      fixture.info.channels.unshift(fixture.info.channels.pop());
      await home.refresh();
    });
    assert.ok(await tasks.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");
    assert.ok(await p.getByRole("region",{name:"Tasks"}).evaluate(el=>el===document.activeElement));
    if(width===320)await nextAction(p); // Workspace
    await nextAction(p);
    const first=p.locator(".ph-main .ph-task").first();
    assert.ok(await first.evaluate(el=>el===document.activeElement));
    await p.evaluate(()=>home.refresh());
    assert.ok(await first.evaluate(el=>el===document.activeElement));
    await menu(p,width);
    await p.locator('[data-anchor="channel:1"]').press("Space");
    await typed(p,"Message #Release planning").waitFor();
    assert.ok(await p.locator(".ph-main").evaluate(el=>el===document.activeElement));
  });
  test("A late agent can be addressed in a separately reviewed channel post at "+width,async t=>{
    const p=await mount(t,width),message="@Ana Cruz could you share the build number?";
    await p.evaluate(()=>{fixture.newAgent=true;});
    await p.locator(".ph-main [data-message='40'] .ph-reply").click();
    const thread=typed(p,"Reply in thread"),side=p.locator(".ph-side");
    await thread.fill(message);
    await button(side,"Send message").click();
    const move=button(side,"Review as channel post");
    await move.waitFor();
    assert.match(await side.innerText(),/Start a new channel post/);
    assert.ok(await thread.isEditable());
    assert.ok(await button(side,"Send message").isDisabled());
    assert.equal(await button(side,"Review").count(),0);
    assert.equal(await button(side,"Confirm recipients").count(),0);
    await fits(p);
    await move.click();
    const draft=typed(p,"Message #Release planning");
    await draft.waitFor();assert.equal(await draft.inputValue(),message);
    assert.equal(await p.evaluate(()=>fixture.saved.size),0);
    await button(p,"Send message").click();
    await p.locator(".ph-body").filter({hasText:message}).waitFor();
    const posts=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
    assert.deepEqual(posts.map(m=>m.reply_to),[40,undefined]);
    assert.notEqual(posts[0].request_id,posts[1].request_id);
    assert.equal(await p.evaluate(()=>home.hasDraft()),false);
  });
}

test("Recovering a refused thread never replaces an unconfirmed channel draft",async t=>{
  const p=await mount(t,1280),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await p.evaluate(()=>{fixture.newAgent=fixture.lost=true;});
  await typed(p,"Message #Release planning").fill("Unconfirmed channel message");
  await button(main,"Send message").click();
  await button(main,"Retry same message").waitFor();
  await main.locator("[data-message='40'] .ph-reply").click();
  const thread=typed(p,"Reply in thread");
  await thread.fill("@Ana Cruz could you check this?");
  await button(side,"Send message").click();
  await button(side,"Review as channel post").click();
  await side.getByText(/Finish your existing channel draft/).waitFor();
  assert.equal(await typed(p,"Message #Release planning").inputValue(),"Unconfirmed channel message");
  assert.ok(await button(main,"Retry same message").isVisible());
  await thread.fill("I’ll check this instead.");
  await button(side,"Send message").click();
  await side.locator(".ph-body").filter({hasText:"I’ll check this instead."}).waitFor();
  const saved=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  assert.deepEqual(saved.map(m=>m.reply_to),[undefined,40,40]);
  assert.equal(await p.evaluate(()=>fixture.saved.size),2);
});

test("Rejoin retires only a definitively unavailable thread draft, including a link to a reply",async t=>{
  const p=await mount(t,390);
  await p.evaluate(async()=>{
    fixture.info.tasks[0].links[0].id=41;
    await home.refresh("work");
  });
  await menu(p,390);await p.locator('[data-anchor="tasks"]').click();
  await p.locator(".ph-main .ph-task").first().click();
  await button(p,"Discussion in #Release planning").click();
  await typed(p,"Reply in thread").fill("Only earlier readers should see this");
  await p.evaluate(async()=>{
    fixture.blockedRoots=[40,41];fixture.info.channels[0].revision+=2;
    await home.refresh();
  });
  await p.getByText("This conversation is no longer available.").waitFor();
  assert.equal(await p.evaluate(()=>home.hasDraft()),false);
  assert.equal(await p.locator(".ph-side textarea").inputValue(),"");
});

test("Hidden drafts throttle transient checks and recheck on recovery at the same revision",async t=>{
  const p=await mount(t,1280),open=async id=>{
    const row=p.locator(".ph-main [data-message='"+id+"']");
    if(id===39)await participantMenu(row);
    await row.locator(".ph-reply").click();
  };
  const draft=typed(p,"Reply in thread");
  await p.clock.install();
  for(const id of [39,40]){
    await open(id);await draft.fill("Reply "+id);
    await button(p,"Back").click();
  }
  await p.evaluate(async()=>{
    fixture.calls.length=0;fixture.blockedRoots=[39];fixture.disconnected=true;
    fixture.info.channels[0].revision+=2;
    await home.refresh();await home.refresh();await home.refresh();
    fixture.disconnected=false;
  });
  const requests=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&c.query.includes("&root=")));
  assert.equal(requests.length,2);
  await p.clock.fastForward(5100);
  await p.evaluate(async()=>{await home.refresh();await home.refresh();});
  const afterRecovery=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&c.query.includes("&root=")));
  assert.equal(afterRecovery.length,3);
  assert.match(afterRecovery.at(-1).query,/&root=40$/);
  await open(40);await draft.waitFor();assert.equal(await draft.inputValue(),"Reply 40");
  assert.ok(await button(p,"Confirm recipients").isVisible());
  await draft.fill("");
  assert.equal(await p.evaluate(()=>home.hasDraft()),false);
});

test("Chat polling reads only changed visible content and ignores revoked or stale data",async t=>{
  const p=await mount(t,390);
  await p.evaluate(async()=>{
    fixture.calls.length=0;
    for(const area of ["all","work","chat"]){
      fixture.info.channels[1].latest++;
      await home.refresh(area);
    }
  });
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),Array(3).fill("channel-list"));
  await button(p,"Workspace").click();
  await p.evaluate(async()=>{
    fixture.add(1,50,"ana","This will appear after returning");
    await home.refresh("chat");
  });
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read").length),0);
  await button(p,"Back to workspace").click();
  await p.getByText("This will appear after returning").waitFor();
  await p.evaluate(()=>{
    fixture.add(1,51,"ana","Late message");
    fixture.wait=true;fixture.older=home.refresh("chat");
  });
  await p.waitForFunction(()=>fixture.release);
  await p.evaluate(async()=>{
    fixture.info.channels.shift();
    await home.refresh("all");
    fixture.release();await fixture.older;
  });
  await typed(p,"Message #Design").waitFor();
  assert.equal(await p.getByText("Late message").count(),0);
  await p.evaluate(()=>fixture.logout());
  assert.equal(await p.locator("#participant-home").textContent(),"");
});

for(const height of [180,540])test("Participant history · touch the edges of message actions at 320×"+height,async t=>{
  const p=await mount(t,320,"UTC",{height}),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
  const draft=main.locator("textarea"),side=p.locator(".ph-side"),text="Save this draft.";
  if(height===540)await p.evaluate(async()=>{
    document.documentElement.dir="rtl";
    fixture.info.members.find(m=>m.id==="kai").name="K";
    await home.refresh();
  });
  await p.evaluate(()=>{
    Object.defineProperty(navigator,"clipboard",{value:{async writeText(value){fixture.copied=value;}}});
  });
  await draft.fill(text);
  for(const [selector,root] of [
    ['[data-message="42"] button.ph-author',0],
    ['[data-message="42"] .ph-meta .ph-copy-message',"copy"],
    ['[data-message="42"] .ph-meta .ph-reply',42],
    ['[data-message="40"] .ph-message>.ph-reply',40],
    ['[data-message="41"] button.ph-quote',40],
    ['[data-message="41"] .ph-message>.ph-reply',40],[".ph-older",null]
  ]){
    if(selector.includes(".ph-meta"))await feed.locator('[data-message="42"] .message-more').tap();
    const target=feed.locator(selector);
    await target.waitFor();
    const hit=await target.evaluate(async el=>{
      el.scrollIntoView({block:"center",behavior:"instant"});
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      const r=el.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
      const owns=(x,y)=>el.contains(document.elementFromPoint(x,y));
      const full=Array.from({length:44},(_,i)=>i-21.5).every(d=>owns(x+d,y)&&owns(x,y+d));
      return {x,y,full,icon:!!el.closest(".ph-meta")&&!!el.querySelector("svg")};
    });
    assert.ok(hit.full,selector);
    await p.touchscreen.tap(hit.x+(hit.icon?20:0),hit.y+(hit.icon?0:20));
    if(root==="copy"){
      assert.equal(await p.evaluate(()=>fixture.copied),origin+"/#chat=group%3A1&message=42");
      assert.ok(await side.isHidden());
      assert.equal(await p.locator(".chat-copy-status").evaluate(el=>getComputedStyle(el).pointerEvents),"none");
    }else if(root===null)await feed.locator('[data-message="1"]').waitFor();
    else{
      if(root){
        await side.locator("textarea").waitFor();
        assert.equal(await p.evaluate(()=>new URLSearchParams(fixture.calls.filter(c=>c.op==="channel-read").at(-1).query).get("root")),String(root));
      }else await side.getByText(height===540?"K":"Kai Lee",{exact:true}).first().waitFor();
      await button(side,"Back").tap();await draft.waitFor();
    }
    assert.equal(await draft.inputValue(),text);
  }
  await noParticipantWrites(p);
});

for(const later of [false,true])
test("Participant composer · a wrapped review shortcut stays above the history edge"+(later?" after focus":""),async t=>{
  const p=await mount(t,320,"UTC",{height:180}),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
  const draft=main.locator("textarea"),text="Review the dates before sending.";
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
  await draft.fill(text);
  await p.evaluate(async()=>{
    fixture.people.push(...Array.from({length:32},(_,i)=>({...fixture.joined,id:"reader"+i,name:"Reviewer "+i})));
    fixture.info.channels[0].revision++;await home.refresh("chat");
  });
  const list=main.locator(".ph-prompt"),approve=button(main,"Confirm recipients"),skip=button(main,"Review recipients");
  await reviewRecipients(main);
  const enlarge=el=>{el.style.fontSize="28px";el.style.fontFamily="monospace";};
  for(const item of [list,approve])await item.evaluate(enlarge);
  if(!later)await skip.evaluate(enlarge);
  // A wrapped decision must leave the change and the first name visible
  // before the reader moves focus or scrolls the recipient list.
  assert.ok(await list.evaluate(el=>{
    const box=el.getBoundingClientRect(),range=new Range();
    return [el.firstChild,el.querySelector("[role=listitem] bdi")].every(node=>{
      range.selectNodeContents(node);
      const r=range.getBoundingClientRect();
      return r.height>0&&r.top>=Math.max(0,box.top)&&r.bottom<=Math.min(innerHeight,box.bottom)&&
        r.left>=Math.max(0,box.left)&&r.right<=Math.min(innerWidth,box.right);
    });
  }));
  await feed.evaluate(el=>{el.scrollTop=el.scrollHeight/2;el.focus();});
  await nextAction(p);
  if(later)await skip.evaluate(enlarge);
  const point=await skip.evaluate(async el=>{
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    const b=el.getBoundingClientRect(),x=b.x+b.width/2,y=b.bottom-2;
    return {x,y,full:el===document.activeElement&&b.top>=0&&b.bottom<=innerHeight&&
      el.contains(document.elementFromPoint(x,b.top+2))&&el.contains(document.elementFromPoint(x,y))};
  });
  assert.ok(point.full);
  const history=await feed.evaluate(el=>el.scrollTop);
  await p.touchscreen.tap(point.x,point.y);
  assert.ok(await list.evaluate(el=>el===document.activeElement));
  assert.ok(Math.abs(await feed.evaluate(el=>el.scrollTop)-history)<=1);
  // Cross the change of layout at End, then while reading a middle name.
  const resize=async height=>{
    await p.setViewportSize({width:320,height});
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  };
  const visible=async name=>list.getByText(name,{exact:true}).evaluate(el=>{
    const box=el.closest(".ph-prompt").getBoundingClientRect(),range=new Range();
    range.selectNodeContents(el);
    const r=range.getBoundingClientRect();
    return r.top>=Math.max(0,box.top)&&r.bottom<=Math.min(innerHeight,box.bottom);
  });
  await p.keyboard.press("End");
  for(const height of [205,180]){await resize(height);assert.ok(await visible("Kai Lee"));}
  await list.getByText("Reviewer 12",{exact:true}).evaluate(el=>{
    const box=el.closest(".ph-prompt");
    box.scrollTop+=el.getBoundingClientRect().top-box.getBoundingClientRect().top;
  });
  await resize(180);
  for(const height of [540,180]){await resize(height);assert.ok(await visible("Reviewer 12"));}
  await p.evaluate(()=>scrollTo(0,0));await resize(180);
  await resize(205);await resize(180);
  assert.equal(await p.evaluate(()=>scrollY),0);
  assert.equal(await draft.inputValue(),text);assert.ok(await button(main,"Send message").isDisabled());
  await noParticipantWrites(p);
});

for(const size of [42,160])test("Participant history · the next Tab stays with the returned messages at "+size,async t=>{
  const p=await mount(t,1180),pane=p.locator(".ph-main"),feed=pane.locator(".ph-feed");
  await p.evaluate(async size=>{
    for(let i=43;i<=size;i++)fixture.add(1,i,"kai","Team log "+i);
    await home.refresh();
  },size);
  const earlier=button(pane,"Earlier messages"),first=feed.locator('[data-message="'+(size-39)+'"]');
  await earlier.focus();await earlier.evaluate(el=>el.scrollIntoView({block:"nearest",behavior:"instant"}));
  const top=()=>first.evaluate(el=>el.getBoundingClientRect().top-el.closest(".ph-feed").getBoundingClientRect().top);
  const before=await top();assert.ok(before>0&&before<await feed.evaluate(el=>el.clientHeight));
  await p.keyboard.press("Enter");
  await feed.locator('[data-message="'+Math.max(1,size-79)+'"]').waitFor();
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  assert.ok(await feed.evaluate(el=>el===document.activeElement));
  await nextAction(p);
  assert.ok(await feed.locator(".ph-skip").evaluate(el=>el===document.activeElement));
  const after=await top();
  assert.ok(Math.abs(after-before)<=1,JSON.stringify({before,after}));
  await noParticipantWrites(p);
});

for(const mode of ["clipped","during read","last page","click","tap","visible thread"])
test("Participant history · the next key follows the reader · "+mode,async t=>{
  const thread=mode==="during read"||mode==="tap"||mode==="visible thread",size=mode==="last page"?77:160;
  const p=await mount(t,mode==="tap"||mode==="visible thread"?390:1180,"UTC",{height:540});
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),feed=pane.locator(".ph-feed");
  const earlier=button(pane,"Earlier messages"),draft=pane.locator("textarea");
  await draft.fill("Keep this draft.");
  await p.evaluate(async({size,thread})=>{
    for(let i=43;i<=size;i++)fixture.add(1,i,"kai","Team log "+i,thread?40:undefined);
    await home.refresh();fixture.calls.length=0;fixture.wait=true;fixture.waitForThread=thread;
  },{size,thread});
  await earlier.waitFor();
  await feed.evaluate(el=>el.scrollTop=0);
  // Leave the original thread post in view for the visible-pager control.
  if(mode==="tap")await earlier.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
  if(mode==="visible thread")await earlier.tap();
  else if(mode==="click"||mode==="tap")await earlier[mode]();
  else{
    await earlier.focus();
    if(mode==="clipped"){
      const top=await earlier.evaluate(el=>{
        const feed=el.closest(".ph-feed"),offset=()=>el.getBoundingClientRect().top-feed.getBoundingClientRect().top;
        feed.scrollTop+=offset()+1;
        return offset();
      });
      assert.ok(top<0&&top>=-2);
    }
    await p.keyboard.press("Enter");
  }
  await p.waitForFunction(()=>!!fixture.release);
  if(mode==="during read"||mode==="last page"){
    const box=await feed.boundingBox();
    await p.mouse.move(box.x+box.width/2,box.y+box.height/2);
    await p.mouse.wheel(0,380);
    await p.waitForFunction(el=>el.scrollTop>=379,await feed.elementHandle());
  }
  const prior=await feed.evaluate(el=>{
    const bounds=el.getBoundingClientRect();
    const row=[...el.querySelectorAll("[data-message]")].find(r=>r.getBoundingClientRect().bottom>bounds.top);
    return {id:row.dataset.message,top:row.getBoundingClientRect().top-bounds.top};
  });
  await p.evaluate(()=>fixture.release());
  await feed.locator('[data-message="'+Math.max(1,size-79)+'"]').waitFor();
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  if(mode==="visible thread"){
    assert.ok(await earlier.evaluate(el=>el===document.activeElement&&
      el.getBoundingClientRect().bottom<=el.closest(".ph-feed").getBoundingClientRect().bottom));
  }else{
    assert.ok(await feed.evaluate(el=>el===document.activeElement));
    await nextAction(p);
    assert.ok(await feed.locator(".ph-skip").evaluate(el=>el===document.activeElement));
  }
  const top=await feed.locator('[data-message="'+prior.id+'"]').evaluate(el=>
    el.getBoundingClientRect().top-el.closest(".ph-feed").getBoundingClientRect().top);
  assert.ok(Math.abs(top-prior.top)<=1,JSON.stringify({prior,top}));
  assert.equal(await draft.inputValue(),"Keep this draft.");
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&c.query.includes("&before=")).length),1);
  await noParticipantWrites(p);
});

for(const mode of ["channel","thread","two pages","arrival","scroll","focus","navigation","membership","second change","boundary","denied","retry"])
test("Participant history · resume earlier reading after a membership check · "+mode,async t=>{
  const thread=["thread","denied","retry"].includes(mode);
  const p=await mount(t,thread||mode==="two pages"?390:1180);
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),feed=pane.locator(".ph-feed"),draft=pane.locator("textarea");
  await draft.waitFor();
  await p.evaluate(async thread=>{
    for(let i=43;i<=160;i++)fixture.add(1,i,"kai","Team log "+i,thread?40:undefined);
    await home.refresh();
  },thread);
  const earlier=button(pane,"Earlier messages"),cue=feed.getByRole("status").filter({hasText:/earlier messages/});
  const pages=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&c.query.includes("&before=")).map(c=>c.query));
  const deep=mode==="two pages";
  await earlier.click();
  if(deep)await earlier.click();
  await draft.fill("Read this before posting.");
  await p.keyboard.press("Shift+ArrowLeft");
  await feed.locator(deep?"[data-message='55']":"[data-message='95']").evaluate(row=>row.scrollIntoView({block:"center"}));
  const reading=()=>feed.evaluate(el=>{
    const r=el.getBoundingClientRect();
    const row=[...el.querySelectorAll("[data-message]")].find(e=>e.getBoundingClientRect().bottom>r.top);
    return {id:Number(row.dataset.message),offset:row.getBoundingClientRect().top-r.top};
  });
  const before=await reading();
  assert.ok(deep?before.id>=41&&before.id<81:before.id>=81&&before.id<121,JSON.stringify(before));
  await p.evaluate(thread=>{
    fixture.calls.length=0;
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    fixture.wait=true;fixture.waitForThread=thread;fixture.refreshing=home.refresh();
  },thread);
  await p.waitForFunction(()=>fixture.release);
  assert.equal(await feed.locator("[data-message]").count(),0);assert.equal(await draft.inputValue(),"");
  if(mode==="second change")await p.evaluate(async()=>{fixture.info.channels[0].revision++;await home.refresh();});
  await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
  await button(pane,thread||mode==="two pages"?"Review":"Confirm recipients").waitFor();
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.selectionDirection==="backward"));
  assert.equal(await feed.locator("[data-message='"+before.id+"']").count(),0);
  assert.deepEqual(await pages(),[]);
  if(mode==="second change"){
    assert.equal(await cue.count(),0);await noParticipantWrites(p);return;
  }
  await cue.waitFor();
  if(process.env.STUDIO_TEST_SHOTS&&["channel","thread"].includes(mode))
    await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"resume-"+mode+".png")});
  if(mode==="arrival")await p.evaluate(async()=>{fixture.add(1,161,"kai","One more");await home.refresh();});
  if(mode==="membership"||mode==="navigation"){
    if(mode==="membership")await p.evaluate(async()=>{fixture.info.channels[0].revision++;await home.refresh();});
    else{
      await p.locator(".ph-main .ph-people").click();
      await button(p,"Back").click();
    }
    assert.equal(await cue.count(),0);assert.deepEqual(await pages(),[]);
    await noParticipantWrites(p);return;
  }
  if(mode==="denied")await p.evaluate(()=>fixture.blockedRoots=[40]);
  if(mode==="boundary")await p.evaluate(()=>fixture.messages[1]=fixture.messages[1].filter(m=>m.id>=110));
  if(mode==="retry")await p.evaluate(()=>fixture.disconnected=true);
  if(mode==="scroll"||mode==="focus")await p.evaluate(()=>{fixture.wait=true;fixture.release=null;});
  await earlier.press("Enter");
  assert.equal((await pages()).length,1);
  if(mode==="scroll"||mode==="focus"){
    await p.waitForFunction(()=>!!fixture.release);
    const author=feed.locator("[data-message='121'] .ph-author");
    if(mode==="scroll")await feed.locator("[data-message='141']").evaluate(row=>row.scrollIntoView({block:"center"}));
    else await author.focus();
    const newer=await reading();
    const row=feed.locator("[data-message='"+newer.id+"']");
    await p.evaluate(()=>fixture.release());
    await feed.locator("[data-message='95']").waitFor();
    if(mode==="focus")assert.ok(await author.evaluate(el=>el===document.activeElement));
    // The newly loaded page can put other rows in the space above this one.
    const offset=await row.evaluate(el=>el.getBoundingClientRect().top-el.parentElement.getBoundingClientRect().top);
    assert.ok(Math.abs(offset-newer.offset)<=1);
  }else if(mode==="denied"){
    await pane.getByText("This conversation is no longer available.").waitFor();
    assert.equal(await feed.locator("[data-message]").count(),0);assert.ok(await draft.isHidden());
  }else if(mode==="boundary"){
    assert.equal(await earlier.count(),0);
    assert.equal(await feed.locator("[data-message='95']").count(),0);
  }else{
    if(mode==="retry"){
      await p.evaluate(()=>fixture.disconnected=false);
      await button(pane,"Try again").press("Enter");
    }else if(deep){
      assert.ok(await cue.isVisible());await earlier.click();
    }
    const after=await reading();
    assert.equal(after.id,before.id);
    assert.ok(Math.abs(after.offset-before.offset)<=1);
    assert.equal(await draft.inputValue(),"Read this before posting.");
    assert.ok(await button(pane,"Send message").isDisabled());
  }
  assert.equal((await pages()).length,deep||mode==="retry"?2:1);
  assert.equal(await cue.count(),0);
  if(mode==="arrival"||mode==="boundary"){
    // WebKit can reveal the previous focus after the page has rendered.
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    assert.ok(await feed.evaluate(el=>el===document.activeElement));
    if(mode==="arrival"){
      const settled=await reading();
      assert.equal(settled.id,before.id);
      assert.ok(Math.abs(settled.offset-before.offset)<=1);
    }
    await nextAction(p);
    assert.ok(await feed.locator(".ph-skip").evaluate(el=>el===document.activeElement));
  }
  await noParticipantWrites(p);
});

for(const [height,depth,mode] of [
  [180,1,"forward"],[240,2,"forward"],[640,1,"reverse"],[180,2,"reverse"],[180,1,"scroll"],[240,1,"new focus"]
])
test("Participant history · keyboard paging after a membership check · "+mode+" at 320×"+height,async t=>{
  const p=await mount(t,320,"UTC",{height}),pane=p.locator(".ph-side"),feed=pane.locator(".ph-feed");
  const earlier=button(pane,"Earlier messages"),draft=pane.locator("textarea"),cue=feed.getByRole("status");
  const focused=el=>el===document.activeElement&&el.matches(":focus-visible");
  const pages=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&c.query.includes("&before=")).length);
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  await draft.waitFor();
  await p.evaluate(async()=>{
    for(let i=43;i<=160;i++)fixture.add(1,i,"kai","Team log "+i,40);
    await home.refresh();
  });
  for(let i=0;i<depth;i++)await earlier.click();
  const post=feed.locator(depth===2?"[data-message='58']":"[data-message='98']");
  const offset=(target=post)=>target.evaluate(el=>el.getBoundingClientRect().top-el.closest(".ph-feed").getBoundingClientRect().top);
  await draft.fill("Review first.");
  await post.evaluate(row=>row.scrollIntoView({block:"center"}));
  const before=await offset();
  await p.evaluate(async()=>{
    fixture.calls.length=0;
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    await home.refresh();
  });
  await cue.waitFor();
  await feed.focus();
  await nextAction(p);await nextAction(p);
  assert.ok(await feed.locator(".ph-original .ph-author").evaluate(focused));
  await nextAction(p);
  if(mode==="reverse"){await nextAction(p);await nextAction(p,true);}
  assert.ok(await earlier.evaluate(focused));
  assert.ok(await cue.isVisible());assert.equal(await pages(),0);
  if(mode==="scroll"){
    await p.keyboard.press("PageDown");
    await cue.waitFor({state:"detached"});
    assert.equal(await pages(),0);
  }else if(mode==="new focus"){
    await p.evaluate(()=>fixture.wait=true);
    await p.keyboard.press("Enter");
    await p.waitForFunction(()=>!!fixture.release);
    await nextAction(p);
    const author=feed.locator("[data-message='121'] .ph-author");
    assert.ok(await author.evaluate(focused));
    const moved=await offset(author);
    await p.evaluate(()=>fixture.release());
    await post.waitFor();
    assert.ok(await author.evaluate(focused));
    assert.ok(Math.abs(await offset(author)-moved)<=1);
    assert.equal(await pages(),1);
  }else{
    for(let i=0;i<depth;i++){
      assert.ok(await earlier.evaluate(focused));assert.ok(await cue.isVisible());
      await p.keyboard.press("Enter");
      assert.equal(await pages(),i+1);
    }
    assert.ok(Math.abs(await offset()-before)<=1);
  }
  assert.equal(await cue.count(),0);assert.equal(await draft.inputValue(),"Review first.");
  assert.ok(await button(pane,"Send message").isDisabled());await noParticipantWrites(p);
});

for(const method of ["click","tap"])
test("Participant history · typing after a "+method+" returns to the selected draft range",async t=>{
  const p=await mount(t,320,"UTC",{height:180}),pane=p.locator(".ph-side");
  const draft=pane.locator("textarea"),earlier=button(pane,"Earlier messages");
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  await draft.waitFor();
  await p.evaluate(async()=>{
    for(let i=43;i<=148;i++)fixture.add(1,i,"owner","Update "+i,40);
    await home.refresh();
  });
  await earlier.click();
  await draft.fill("Check status?");await p.keyboard.press("Shift+ArrowLeft");
  const range=()=>draft.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]);
  const before=await range(),post=pane.locator("[data-message='95']");
  await post.evaluate(el=>el.scrollIntoView({block:"center"}));
  await p.evaluate(()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    fixture.wait=fixture.waitForThread=true;fixture.refreshing=home.refresh();
  });
  await p.waitForFunction(()=>!!fixture.release);
  assert.ok(await draft.isHidden());assert.equal(await draft.inputValue(),"");
  await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
  await pane.locator(".ph-feed [role='status']").waitFor();
  assert.deepEqual(await range(),before);
  await earlier[method]();await post.waitFor();
  const focused=()=>draft.evaluate(el=>el===document.activeElement);
  for(let i=0;i<8&&!await focused();i++)await nextAction(p);
  assert.ok(await focused());assert.deepEqual(await range(),before);
  await p.keyboard.type("!");
  assert.equal(await draft.inputValue(),"Check status!");
  assert.ok(await button(pane,"Send message").isDisabled());await noParticipantWrites(p);
});

test("A cold page, earlier posts and a new arrival retain the reader's place",async t=>{
  const p=await mount(t,1280),feed=p.locator(".ph-main .ph-feed");
  const y=id=>p.locator('[data-message="'+id+'"]').evaluate(row=>row.getBoundingClientRect().top);
  await feed.evaluate(el=>el.scrollTop=0);
  const before=await y(3);
  await button(p,"Earlier messages").click();
  assert.equal(await p.locator("[data-message='1']").count(),1);
  assert.ok(Math.abs(await y(3)-before)<1);
  const query=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read").at(-1).query);
  assert.ok(query.includes("&before=3"));
  await p.evaluate(async()=>{fixture.add(1,43,"ana","A new message");await home.refresh("chat");});
  assert.ok(Math.abs(await y(3)-before)<1);
  assert.equal(await p.locator("[data-message]").count(),43);
});

for(const width of [320,390,1180]){
  test("A mention follows the current caret in either direction at "+width,async t=>{
    const p=await mount(t,width),draft=typed(p,"Message #Release planning"),text="Is it ready?";
    for(const right of [true,false]){
      await draft.fill(text);
      // Hit the middle of the text line. On touch layouts the first
      // eleven pixels can be padding, where a click selects the start.
      const move=async end=>{
        const box=await draft.boundingBox();
        await p.mouse.click(box.x+(end?box.width-3:2),box.y+box.height/2);
      };
      await move(!right);
      assert.equal(await draft.evaluate(el=>el.selectionStart),right?0:text.length);
      await button(p,"Mention an agent").click();
      await move(right);
      assert.equal(await draft.evaluate(el=>el.selectionStart),right?text.length:0);
      await mentionOption(p,"@Ana Cruz").click();
      assert.equal(await draft.inputValue(),right?text+" @Ana Cruz ":"@Ana Cruz "+text);
    }
    assert.equal(await p.evaluate(()=>fixture.calls.some(c=>c.op==="channel-post")),false);
  });
}

for(const width of [320,1180])test("Tab chooses a highlighted mention and otherwise moves focus at "+width,async t=>{
  const p=await mount(t,width),draft=typed(p,"Message #Release planning");
  await draft.fill("Don't ship this build.");await draft.press(lineStartKey);
  assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd]),[0,0]);
  await p.keyboard.type("@");
  await draft.press("ArrowDown");await draft.press("Tab");
  assert.equal(await draft.inputValue(),"@Kai Lee Don't ship this build.");
  assert.ok(await draft.evaluate(e=>document.activeElement===e));
  await draft.press("Tab");
  assert.ok(!await draft.evaluate(e=>document.activeElement===e));
  await draft.fill("@An");await draft.press("Shift+Tab");
  assert.equal(await draft.inputValue(),"@An");
  assert.ok(!await draft.evaluate(e=>document.activeElement===e));
  assert.equal(await p.evaluate(()=>fixture.calls.some(c=>c.op==="channel-post")),false);
});

for(const width of [320,1180])for(const mode of ["caret","selection","pointer","escape","Tab","Enter",...(width===320?["newline"]:[])])test("Implicit participant mention · current caret and native key intent "+mode+" at "+width,async t=>{
  const p=await mount(t,width),draft=typed(p,"Message #Release planning"),text="Please review @An";
  await draft.fill("Please review ");await p.keyboard.type("@An");await mentionOption(p,"@Ana Cruz").waitFor();
  assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd]),[text.length,text.length]);
  if(mode==="selection")await p.keyboard.press("Shift+"+lineStartKey);
  else if(mode==="pointer")await draft.click({position:{x:2,y:11}});
  else if(["caret","escape","newline"].includes(mode))await p.keyboard.press(lineStartKey);
  if(!["Tab","Enter"].includes(mode))assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd]),[0,mode==="selection"?text.length:0]);
  if(mode==="escape")await p.keyboard.press("Escape");
  await p.keyboard.press(["Enter","newline"].includes(mode)?"Enter":"Tab");
  const after=await draft.evaluate(el=>({value:el.value,focused:el===document.activeElement,open:!el.closest(".ph-compose").querySelector(".ph-choices").hidden}));
  const chosen=["Tab","Enter"].includes(mode);
  assert.deepEqual(after,{value:chosen?"Please review @Ana Cruz ":mode==="newline"?"\n"+text:text,focused:chosen||mode==="newline",open:false});
  assert.equal(await p.evaluate(()=>fixture.calls.some(c=>c.op==="channel-post")),false);
});

for(const [width,reply] of [[320,true],[1180,false]])test("Review recipients · separate names in the participant "+(reply?"thread":"channel"),async t=>{
  const p=await mount(t,width);
  await p.evaluate(async()=>{
    const names=["Lee, Jordan","Miles","Lee","Jordan, Miles"];
    fixture.info.members.push(...names.map((name,i)=>({id:"reader-"+i,name,role:"Designer"})));
    await home.refresh();
  });
  if(reply)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(reply?".ph-side":".ph-main"),draft=pane.locator("textarea");
  await draft.fill("Review this draft.");
  for(const [i,pair] of [["Lee, Jordan","Miles"],["Lee","Jordan, Miles"]].entries()){
    await p.evaluate(async i=>{
      fixture.groupMembers=["reader-"+(2*i),"reader-"+(2*i+1)];
      fixture.info.channels[0].revision++;await home.refresh("chat");
    },i);
    const approve=await reviewRecipients(pane);
    const list=pane.getByRole("list",{name:"Recipients",exact:true});
    assert.deepEqual(await list.getByRole("listitem").allTextContents(),["Owner","Marie Weber",...pair]);
    assert.ok(await button(pane,"Send message").isDisabled());
    if(reply)await approve.tap();else await approve.press("Enter");
    assert.equal(await draft.inputValue(),"Review this draft.");await noParticipantWrites(p);
  }
});

for(const width of [320,1180])test("Participant audience · same-name replacements are explicit before approval at "+width,async t=>{
  const p=await mount(t,width),draft=typed(p,"Message #Release planning");
  await p.evaluate(async()=>{
    const [first,second]=fixture.info.members;
    first.name="Sam";second.name="Sam\uFE0F";first.role=second.role="Analyst";
    fixture.groupMembers=["ana"];fixture.info.channels[0].revision++;await home.refresh();
  });
  await draft.fill("Review a draft.");
  if(width>500){
    const members=p.locator(".ph-list .ph-member");
    assert.deepEqual(await members.locator("strong").allTextContents(),["Sam","Sam"]);
    assert.deepEqual(await members.locator("small").allTextContents(),["Analyst · ana","Analyst · kai"]);
  }
  for(const members of [["ana","kai"],["kai"],["ana"]]){
    await p.evaluate(async ids=>{
      fixture.groupMembers=ids;fixture.info.channels[0].revision++;await home.refresh();
    },members);
    const action=await reviewRecipients(p);
    const prompt=await p.locator(".ph-prompt:visible").innerText();
    for(const id of ["ana","kai"])assert.equal(prompt.includes("Sam · "+id),members.includes(id),prompt);
    if(width===320)await action.tap();else await action.press("Enter");
    assert.equal(await draft.inputValue(),"Review a draft.");
    assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
  }
});

test("Participant audience · a replacement cannot reuse a departed recipient’s name",async t=>{
  const p=await mount(t,1180),draft=typed(p,"Message #Release planning");
  await p.evaluate(async()=>{
    fixture.info.members=[{id:"first",name:"Kim",role:"Designer"}];
    fixture.groupMembers=["first"];fixture.info.channels[0].revision++;await home.refresh();
  });
  await draft.fill("Still editing.");
  await p.evaluate(async()=>{
    fixture.info.members=[{id:"second",name:"Kim",role:"Designer"}];
    fixture.groupMembers=["second"];fixture.info.channels[0].revision++;await home.refresh();
  });
  const approve=button(p,"Confirm recipients");await approve.waitFor();
  const note=await p.locator(".ph-prompt:visible").innerText();
  assert.match(note,/Kim · second/);assert.doesNotMatch(note,/first/);
  await approve.press("Enter");assert.equal(await draft.inputValue(),"Still editing.");
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const variant of ["abbreviated","shared","overlapping","repeated","joined"])test("Participant mentions · "+variant+" surnames stay distinct after reordering",async t=>{
  const {movedSurnames,chooseMovedSurname}=require("./support/draft_reader.cjs");
  const p=await mount(t,320,"UTC",{height:180}),people=movedSurnames(variant).reverse();
  await p.evaluate(async list=>{
    fixture.groupMembers=list.map(m=>m.id);fixture.info.members.push(...list);
    fixture.info.channels[0].revision++;await home.refresh();
  },people);
  const panel=p.locator(".ph-main"),draft=panel.locator("textarea");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await chooseMovedSurname(draft,panel.locator(".ph-choices"),people,"option",variant==="overlapping");
  assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Review");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual((await posts()).map(b=>[b.body,b.mentions]),[["@"+people.at(-1).name+" Review",[people.at(-1).id]]]);
});

test("Participant mentions · fitting an overlapping name leaves the other choices in their own rows",async t=>{
  const {visibleMention}=require("./support/draft_reader.cjs");
  const p=await mount(t,320,"UTC",{height:180}),name="Isabella Maria Pereira de Almeida Costa Santos";
  const people=Array.from({length:100},(_,i)=>({id:"writer-"+i,name:name+(i?" Lima"+i:""),role:"Writer"}));
  await p.evaluate(async list=>{
    fixture.groupMembers=list.map(m=>m.id);fixture.info.members.push(...list);
    fixture.info.channels[0].revision++;await home.refresh();
    document.styleSheets[0].insertRule(".ph-pick{font:28px monospace!important}");
  },people);
  const panel=p.locator(".ph-main"),draft=panel.locator("textarea"),menu=panel.locator(".ph-choices");
  // Every longer label contains the first one's preview. Observe actual preview
  // mutations so the assertion stays independent of browser speed.
  await menu.evaluate(el=>{
    fixture.previews=[];
    new MutationObserver(changes=>{
      for(const change of changes)if(change.target.classList?.contains("mention-preview"))
        for(const node of change.addedNodes)fixture.previews.push(node.textContent);
    }).observe(el,{subtree:true,childList:true});
  });
  await draft.fill("@Isa");
  const rows=menu.locator("button");
  assert.equal(await rows.count(),people.length);
  assert.match(await visibleMention(rows.first()),/Isabella.*Santos/);
  assert.equal(await p.evaluate(()=>fixture.previews.some(text=>text.includes("Lima"))),false);
  await draft.press("ArrowUp");
  assert.match(await visibleMention(rows.last()),/Isa.*Lima99/);
  await draft.press("Enter");assert.equal(await draft.inputValue(),"@"+people.at(-1).name+" ");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body.mentions));
  assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Review");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual(await posts(),[[people.at(-1).id]]);
});

for(const same of [true,false])test("Participant mentions · "+(same?"similar IDs":"shared surnames")+" stay distinct in enlarged choices",async t=>{
  const {crowdedMentions,chooseCrowdedMention}=require("./support/draft_reader.cjs");
  const p=await mount(t,320,"UTC",{height:180}),people=crowdedMentions(same);
  await p.evaluate(async list=>{
    fixture.groupMembers=list.map(m=>m.id);fixture.info.members.push(...list);
    fixture.info.channels[0].revision++;await home.refresh();
  },people);
  const panel=p.locator(".ph-main"),draft=panel.locator("textarea");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await chooseCrowdedMention(draft,panel.locator(".ph-choices"),people,"option");
  assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Review");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual((await posts()).map(b=>b.mentions),[[people[1].id]]);
});

for(const [thread,mixed] of [[false,false],[true,false],[false,true]])
test("Participant mentions · the first and next names stay readable "+(mixed?"with mixed ID lengths":thread?"above a short reply":"above a short draft"),async t=>{
  const {crowdedMentions,visibleMention}=require("./support/draft_reader.cjs");
  const p=await mount(t,320,"UTC",{height:mixed?180:118}),people=crowdedMentions(true);
  if(mixed){
    people.length=5;
    people[4].id="member-11111111111141118111112111111111";
  }
  await p.evaluate(async ({people,thread})=>{
    fixture.groupMembers=people.map(m=>m.id);fixture.info.members.push(...people);
    fixture.info.channels[0].revision++;await home.refresh();
    document.documentElement.dir=thread?"rtl":"ltr";
    document.styleSheets[0].insertRule(".ph-pick{font-size:28px!important;font-family:monospace!important}");
  },{people,thread});
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const panel=p.locator(thread?".ph-side":".ph-main"),draft=panel.locator("textarea");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.tap();await p.keyboard.type("@Fer");
  const shown=new Set();
  for(const [i,person] of people.entries()){
    if(i)await draft.press("ArrowDown");
    const row=panel.getByRole("option",{name:"@"+person.name+" · "+person.id,exact:true});
    assert.match(await row.getAttribute("class"),/ph-selected/);
    const text=await visibleMention(row),letters=text.replace(/[^a-z0-9]/gi,"");
    assert.ok(letters.includes("Fer")&&/\d/.test(letters)&&!shown.has(letters),text);
    shown.add(letters);
    assert.ok(await row.evaluate(async el=>{
      const {elementPlacement}=await import("/ui.js");
      const {rect,clip}=elementPlacement(el),field=elementPlacement(document.activeElement);
      return Math.min(rect.bottom,clip.bottom)-Math.max(rect.top,clip.top)>=44&&field.full&&field.rect.height>=44;
    }));
  }
  await draft.press("ArrowDown");await draft.press("ArrowDown");await draft.press("Enter");
  assert.equal(await draft.inputValue(),"@"+people[1].name+" ");assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Read");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual((await posts()).map(b=>[b.mentions,b.reply_to||null]),[[[people[1].id],thread?40:null]]);
});

test("Participant mentions · reversed parts of a compound surname in a reply",async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  const order=[["Paz","Sol"],["Sol","Paz"]];
  const people=order.map(([a,b],i)=>({id:"coast-"+i,name:"Maya De-La-Cruz-De-La-"+a+"-De-La-"+b+"-De-La-Cruz",role:"Writer"}));
  await p.evaluate(async list=>{
    fixture.groupMembers=list.map(m=>m.id);fixture.info.members.push(...list);
    fixture.info.channels[0].revision++;await home.refresh();
    document.styleSheets[0].insertRule(".ph-pick{font:28px monospace!important;letter-spacing:.03em}");
  },people);
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const panel=p.locator(".ph-side"),draft=panel.locator("textarea");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill("@May");
  for(const [i,person] of people.entries()){
    if(i)await draft.press("ArrowDown");
    const selected=panel.getByRole("option",{name:"@"+person.name,exact:true});
    const visible=await visibleMention(selected);
    assert.match(await selected.getAttribute("class"),/ph-selected/);
    assert.ok(visible.replace(/[^a-z]/gi,"").includes(order[i].join(""))&&visible.includes("May"),visible);
  }
  await draft.press("Enter");assert.equal(await draft.inputValue(),"@"+people[1].name+" ");assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Review");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual((await posts()).map(b=>[b.mentions,b.reply_to]),[[[people[1].id],40]]);
});

for(const [query,first,second,third] of [
  ["Fer",["Luna","Reis"],["Mora","Paz"],["Cruz","Costa"]],
  ["Ferreira",["Montemayor","Montesinos"],["Villarreal","Villalobos"],[]]
])test("Participant mentions · visible surname combinations after zoom for @"+query,async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  const endings=first.flatMap(a=>second.flatMap(b=>(third.length?third:[""]).map(c=>[a,b,c].filter(Boolean))));
  const people=endings.map((parts,i)=>({id:"reader-"+i,name:"Ana Maria Ferreira de Lima "+parts.join(" "),role:"Writer"}));
  await p.evaluate(async list=>{
    fixture.groupMembers=list.map(m=>m.id);fixture.info.members.push(...list);
    fixture.info.channels[0].revision++;await home.refresh();
  },people);
  await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const panel=p.locator(".ph-side"),draft=panel.locator("textarea");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill("@"+query);
  await panel.evaluate(async el=>{
    const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
    nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  });
  const labels=new Set();
  for(const [i,person] of people.entries()){
    if(i)await draft.press("ArrowDown");
    const selected=panel.getByRole("option",{name:"@"+person.name,exact:true});
    const shown=await visibleMention(selected);
    assert.match(await selected.getAttribute("class"),/ph-selected/);
    assert.ok(shown.includes(query),shown);
    const letters=shown.replace(/[^a-z]/gi,"");
    assert.ok(!labels.has(letters),shown);labels.add(letters);
    assert.equal(await draft.inputValue(),"@"+query);
  }
  await draft.press("Enter");assert.equal(await draft.inputValue(),"@"+people.at(-1).name+" ");assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Review");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual((await posts()).map(b=>[b.mentions,b.reply_to]),[[[people.at(-1).id],40]]);
});

for(const thread of [false,true])test("Participant mentions · overlapping surnames after zoom in "+(thread?"a reply":"a channel"),async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  const endings=["Ruiz Paz","Paz Ruiz","Ruiz Sol","Sol Ruiz"];
  const people=endings.map((last,i)=>({id:"coast-"+i,name:"Marisol María Inés de la Cruz "+last,role:"Analyst"}));
  await p.evaluate(async list=>{
    fixture.groupMembers=list.map(m=>m.id);fixture.info.members.push(...list);
    fixture.info.channels[0].revision++;await home.refresh();
  },people);
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const panel=p.locator(thread?".ph-side":".ph-main"),draft=panel.locator("textarea");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill("@Ine");
  await panel.locator(".ph-pick").last().evaluate(async el=>{
    const size=parseFloat(getComputedStyle(el).fontSize)*2;
    document.styleSheets[0].insertRule(".ph-pick{font-size:"+size+"px!important}");
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
  });
  for(const [i,last] of endings.entries()){
    if(i)await draft.press("ArrowDown");
    const selected=panel.getByRole("option",{name:"@"+people[i].name,exact:true});
    const shown=await visibleMention(selected);
    assert.match(await selected.getAttribute("class"),/ph-selected/);
    assert.ok(shown.includes("Iné")&&shown.replace(/\s/g,"").includes(last.replace(" ","")),shown);
    assert.equal(await draft.inputValue(),"@Ine");
  }
  await draft.press("Enter");assert.equal(await draft.inputValue(),"@"+people[3].name+" ");assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Review");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual((await posts()).map(b=>[b.mentions,b.reply_to||null]),[[[people[3].id],thread?40:null]]);
});

for(const thread of [false,true])test("Participant mentions · Page keys reveal the selected name in a "+(thread?"thread":"channel"),async t=>{
  const p=await mount(t,320,"UTC",{height:180});
  const names=["Lima","Silva"].map(last=>"Isabella Maria Ferreira de Almeida Carvalho "+last);
  await p.evaluate(async names=>{
    fixture.groupMembers=["north","south"];
    fixture.info.members.push(...names.map((name,i)=>({name,id:fixture.groupMembers[i],role:"Analyst"})));
    fixture.info.channels[0].revision++;await home.refresh();
  },names);
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const panel=p.locator(thread?".ph-side":".ph-main"),draft=panel.locator("textarea");
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill("@Is");
  await panel.locator(".ph-pick").first().evaluate(el=>{
    const size=parseFloat(getComputedStyle(el).fontSize)*2;
    document.styleSheets[0].insertRule(".ph-pick{font-size:"+size+"px!important}");
  });
  await p.keyboard.type("a");
  const selected=panel.locator(".ph-selected");
  for(const [i,last] of ["Lima","Silva"].entries()){
    if(i)await p.keyboard.press("ArrowDown");
    const visible=await visibleMention(selected);
    assert.ok(visible.includes("Isabella")&&visible.includes(last),visible);
    assert.equal(await panel.getByRole("option",{name:"@"+names[i],exact:true}).getAttribute("class"),await selected.getAttribute("class"));
  }
  const lines=()=>selected.evaluate(el=>{
    const menu=el.parentElement,top=menu.getBoundingClientRect().top+menu.clientTop;
    const range=new Range();range.selectNodeContents(el);
    return [...range.getClientRects()].map(r=>r.top>=top-.5&&r.bottom<=top+menu.clientHeight+.5&&
      el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)));
  });
  for(const key of ["PageDown","PageUp"]){
    const seen=await lines();assert.ok(seen.includes(false));
    for(let i=0;i<seen.length;i++){
      await p.keyboard.press(key);
      (await lines()).forEach((visible,j)=>seen[j]||=visible);
    }
    assert.ok(seen.every(Boolean),key+" must expose every line of the name");
    assert.equal(await selected.evaluate(el=>el.lastChild.data),"@"+names[1]);
    assert.deepEqual(await draft.evaluate(el=>[document.activeElement===el,el.value,el.selectionStart,el.selectionEnd]),[true,"@Isa",4,4]);
  }
  await p.keyboard.press("Enter");assert.equal(await draft.inputValue(),"@"+names[1]+" ");assert.deepEqual(await posts(),[]);
  await p.keyboard.type("Review");await button(panel,"Send message").press("Enter");await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual((await posts()).map(b=>[b.body,b.mentions,b.reply_to||null]),[["@"+names[1]+" Review",["south"],thread?40:null]]);
});

test("Participant mentions · apostrophe variants keep the selected identity and caret",async t=>{
  const p=await mount(t,320),main=p.locator(".ph-main"),draft=main.locator("textarea");
  await p.evaluate(async()=>{
    fixture.info.members[0].name="Kai O'Connell";fixture.info.members[1].name="Dára O’Connor";
    fixture.info.channels[0].revision++;await home.refresh();
  });
  const choices=main.locator(".ph-choices"),rows=choices.locator(".ph-pick");
  await draft.fill("Review, please.");await draft.press(lineStartKey);
  await p.keyboard.type("@O'Co");
  assert.deepEqual(await rows.allTextContents(),["@Kai O'Connell","@Dára O’Connor"]);
  assert.ok(await choices.getAttribute("id"));assert.ok(await rows.first().getAttribute("id"));
  assert.equal(await draft.getAttribute("aria-controls"),await choices.getAttribute("id"));
  assert.equal(await draft.getAttribute("aria-activedescendant"),await rows.first().getAttribute("id"));
  await draft.press("ArrowDown");
  assert.equal(await draft.getAttribute("aria-activedescendant"),await rows.last().getAttribute("id"));
  await draft.evaluate(el=>el.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",isComposing:true,bubbles:true})));
  assert.equal(await draft.inputValue(),"@O'CoReview, please.");
  await draft.press("Tab");
  assert.equal(await draft.getAttribute("aria-activedescendant"),null);
  assert.equal(await draft.getAttribute("aria-controls"),null);
  assert.equal(await draft.inputValue(),"@Dára O’Connor Review, please.");
  assert.equal(await draft.evaluate(el=>el.selectionStart),"@Dára O’Connor ".length);
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body.mentions));
  assert.deepEqual(await posts(),[]);
  await button(main,"Send message").click();await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual(await posts(),[["kai"]]);
});

for(const [width,name,spelling,lost] of [[320,"Dára","Da\u0301ra",true],[1180,"Da\u0301ra","Dára",false]])
test("Participant mentions · completing an accented name preserves the following text at "+width,async t=>{
  const p=await mount(t,width),draft=typed(p,"Message #Release planning");
  await p.evaluate(async({name,lost})=>{
    fixture.info.members[0].name="Dara";fixture.info.members[1].name=name;
    fixture.lost=lost;fixture.info.channels[0].revision++;await home.refresh();
  },{name,lost});
  const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  await draft.fill(spelling.slice(1)+", please review.");await draft.press(lineStartKey);
  await p.keyboard.type("@D");await draft.press("ArrowDown");await draft.press("Tab");
  const body="@"+name+", please review.";
  assert.equal(await draft.inputValue(),body);
  assert.equal(await draft.evaluate(el=>el.selectionStart),1+name.length);
  assert.deepEqual(await posts(),[]);
  await button(p,"Send message").click();
  if(lost)await button(p,"Retry same message").click();
  await p.waitForFunction(()=>!home.hasDraft());
  const [sent]=await posts();
  assert.equal(sent.body,body);assert.deepEqual(sent.mentions,["kai"]);
  assert.deepEqual(await posts(),lost?[sent,sent]:[sent]);
  assert.equal(await p.evaluate(()=>fixture.saved.size),1);
});

test("Participant mentions · an authored name cannot occupy another recipient’s suffix",async t=>{
  const p=await mount(t,1180),draft=typed(p,"Message #Release planning");
  await p.evaluate(async()=>{
    fixture.groupMembers=["eng","dev-1","dev-2"];
    const names=["Sam","Sam\uFE0F","Sam · dev-1"];
    fixture.info.members.push(...fixture.groupMembers.map((id,i)=>({id,name:names[i],role:"Analyst"})));
    fixture.info.channels[0].revision++;await home.refresh();
  });
  for(const [index,name] of [[1,"Sam\uFE0F"],[2,"Sam · dev-1"]]){
    await draft.fill("@Sam");
    assert.deepEqual(await p.locator(".ph-pick:visible").allTextContents(),
      ["@Sam · eng","@Sam · dev-1","@Sam · dev-1 · dev-2"]);
    for(let i=0;i<index;i++)await draft.press("ArrowDown");
    await draft.press("Tab");assert.equal(await draft.inputValue(),"@"+name+" ");
    await p.keyboard.type("Review.");await button(p,"Send message").click();
    await p.waitForFunction(()=>!home.hasDraft());
  }
  const posts=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  assert.deepEqual(posts.map(b=>[b.body,b.mentions]),[
    ["@Sam\uFE0F Review.",["dev-1"]],["@Sam · dev-1 Review.",["dev-2"]]]);
});

for(const width of [320,1180])test("Selected agent mention uses the exact ID and receipt at "+width,async t=>{
  const p=await mount(t,width),draft=typed(p,"Message #Release planning");
  await p.evaluate(()=>fixture.lost=true);
  await draft.fill("@An");await mentionOption(p,"@Ana Cruz").click();
  await p.keyboard.type("Review please.");
  await button(p,"Send message").click();
  await button(p,"Retry same message").waitFor();await button(p,"Retry same message").click();
  await p.waitForFunction(()=>!home.hasDraft());
  const posts=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  assert.deepEqual(posts[0].mentions,["ana"]);assert.deepEqual(posts[1],posts[0]);
  await draft.fill("@An");await mentionOption(p,"@Ana Cruz").click();
  await draft.fill("Ordinary manual @Kai Lee");await button(p,"Send message").click();
  await p.waitForFunction(()=>!home.hasDraft());
  const raw=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").at(-1).body);
  assert.equal(raw.body,"Ordinary manual @Kai Lee");assert.equal(raw.mentions,undefined);
});

test("An open picker cannot replace a selection, a different name or a following word",async t=>{
  const p=await mount(t,1180),draft=typed(p,"Message #Release planning");
  const pick=async(text,start,end=start)=>{
    await draft.fill(text);
    await button(p,"Mention an agent").click();
    await draft.evaluate((el,range)=>el.setSelectionRange(...range),[start,end]);
    await mentionOption(p,"@Ana Cruz").click();
    return draft.inputValue();
  };
  assert.equal(await pick("Keep this text.",0,4),"Keep this text.");
  assert.equal(await pick("@Kai Lee replied.",3),"@Kai Lee replied.");
  assert.equal(await pick("@Ana Cruz, can you check?",3),"@Ana Cruz, can you check?");
  assert.equal(await pick("@An can you check?",3),"@Ana Cruz can you check?");
});

test("Long insertions and text drops remain editable and cannot send a shortened draft",async t=>{
  const p=await mount(t,390,undefined,{mouse:true}),draft=typed(p,"Message #Release planning");
  const over="🔎".repeat(1197)+"TAIL";
  const cdp=browser.browserType().name()==="chromium"?await p.context().newCDPSession(p):null;
  for(const drop of [false,true]){
    await draft.fill("");
    assert.equal(await draft.evaluate(el=>el.maxLength),-1);
    if(drop&&!cdp){
      // The WebKit driver has no CDP. Drag real plain text into the
      // editor and verify the native drop as well as its exact value.
      await draft.evaluate((el,text)=>{
        const source=document.createElement("div");
        source.id="drag-text";source.draggable=true;source.textContent="Drag text";
        source.style.cssText="position:fixed;inset:24px auto auto 24px;z-index:100";
        source.ondragstart=e=>e.dataTransfer.setData("text/plain",text);
        el.addEventListener("drop",e=>{if(e.isTrusted)source.dataset.dropped="yes";},{once:true});
        document.body.append(source);
      },over);
      const source=p.locator("#drag-text");
      await source.dragTo(draft,{targetPosition:{x:10,y:10}});
      assert.equal(await source.getAttribute("data-dropped"),"yes");
      await source.evaluate(el=>el.remove());
    }else if(drop){
      const box=await draft.boundingBox();
      const data={items:[{mimeType:"text/plain",data:over}],dragOperationsMask:1};
      for(const type of ["dragEnter","dragOver","drop"])
        await cdp.send("Input.dispatchDragEvent",{type,x:box.x+10,y:box.y+10,data});
    }else await p.keyboard.insertText(over);
    assert.equal(await draft.inputValue(),over);
    await p.getByText("Shorten your message to 1,200 characters.").waitFor();
    assert.ok(await button(p,"Send message").isDisabled());
    await draft.press("Control+Enter");
    assert.equal(await p.evaluate(()=>fixture.calls.some(c=>c.op==="channel-post")),false);
    assert.equal(await draft.inputValue(),over);
  }
  // A native drop can select the entire inserted range.
  await draft.evaluate(el=>el.setSelectionRange(el.value.length,el.value.length));
  await draft.press("Backspace");
  assert.equal(await draft.inputValue(),over.slice(0,-1));
  assert.ok(await button(p,"Send message").isEnabled());
  await button(p,"Send message").click();
  await p.waitForFunction(()=>!home.hasDraft());
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body.body)),
    [over.slice(0,-1)]);
});

for(const [width,thread,move] of [[1180,false,false],[390,true,false],[1180,true,true]])
test("Participant composer · typing after a keyboard send at "+width+" in "+(thread?"thread":"channel"),async t=>{
  const p=await mount(t,width);
  if(thread)await p.locator(".ph-main [data-message='40'] .ph-reply").click();
  const pane=p.locator(thread?".ph-side":".ph-main"),draft=pane.locator("textarea"),feed=pane.locator(".ph-feed");
  await p.evaluate(()=>{fixture.delay=true;});
  await draft.fill("First note.");await draft.press(width<751?"Control+Enter":"Enter");
  await p.waitForFunction(()=>fixture.complete);assert.ok(await draft.isDisabled());
  if(move)await feed.focus();
  await p.evaluate(()=>fixture.complete());await p.waitForFunction(()=>!home.hasDraft());
  assert.ok(await draft.isEditable());
  if(move)assert.ok(await feed.evaluate(el=>el===document.activeElement));
  else{
    await p.keyboard.type("Another note.");
    assert.equal(await draft.inputValue(),"Another note.");
  }
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),1);
});

test("A second send before acknowledgement cannot post twice or lose the pending text",async t=>{
  const p=await mount(t,1180),draft=typed(p,"Message #Release planning");
  await draft.fill("Send exactly once.");
  await p.evaluate(()=>{
    fixture.delay=true;
    const send=document.querySelector(".ph-main [aria-label='Send message']");
    send.click();send.click();
  });
  await p.waitForFunction(()=>fixture.complete);
  await p.getByText("Sending…").waitFor();
  assert.ok(await draft.isDisabled());
  assert.ok(await button(p,"Send message").isDisabled());
  await p.evaluate(()=>home.refresh());
  assert.equal(await draft.inputValue(),"Send exactly once.");
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),1);
  await p.evaluate(()=>fixture.complete());
  await p.waitForFunction(()=>!home.hasDraft());
  assert.equal(await draft.inputValue(),"");
  assert.equal(await p.evaluate(()=>fixture.saved.size),1);
});

test("Keyboard mentions, Unicode limit, literal text and no delayed send across teardown",async t=>{
  const p=await mount(t,1280),input=typed(p,"Message #Release planning");
  await input.fill("@An");await input.press("Enter");
  assert.equal(await input.inputValue(),"@Ana Cruz ");
  await input.fill("🔎".repeat(1201));assert.ok(await button(p,"Send message").isDisabled());
  await input.fill("🔎".repeat(1200));assert.ok(await button(p,"Send message").isEnabled());
  const text="<b>Tuesday</b> https://example.invalid/notes";
  await input.fill(text);await input.press("Enter");
  await p.getByText(text).waitFor();
  assert.equal(await p.locator(".ph-body a, .ph-body b").count(),0);
  await p.evaluate(()=>{fixture.delay=true;});
  await input.fill("Pending at logout");await input.press("Enter");
  await p.waitForFunction(()=>fixture.complete);
  assert.ok(await button(p,"Send message").isDisabled());
  await p.evaluate(()=>{fixture.logout();fixture.complete();});
  assert.equal(await p.locator("#participant-home").textContent(),"");
});

test("A task linked to a reply reopens the canonical thread and recovers its draft",async t=>{
  const p=await mount(t,390);
  await p.evaluate(async()=>{
    fixture.info.tasks[0].links[0].id=41;
    await home.refresh("work");
  });
  await button(p,"Workspace").click();
  await p.locator(".ph-nav").filter({hasText:"Tasks"}).click();
  await p.locator(".ph-main .ph-task").first().click();
  await button(p,"Discussion in #Release planning").click();
  const reply=typed(p,"Reply in thread");
  await reply.fill("Ready to verify");
  assert.equal(await p.evaluate(()=>home.hasDraft()),true);
  await button(p,"Back").click();
  await button(p,"Back").click();
  await button(p,"Workspace").click();
  await p.locator(".ph-nav").filter({hasText:"Release planning"}).click();
  await p.locator("[data-message='40'] .ph-reply").click();
  await reply.waitFor();
  assert.equal(await reply.inputValue(),"Ready to verify");
  await p.locator(".ph-side [aria-label='Send message']").click();
  await p.locator(".ph-side .ph-body").filter({hasText:"Ready to verify"}).waitFor();
  assert.equal(await p.evaluate(()=>fixture.calls.find(c=>c.op==="channel-post").body.reply_to),40);
  assert.equal(await p.evaluate(()=>home.hasDraft()),false);
});

for(const width of [320,1180])test("Pass27 passive participant person pane retains unchanged visible task metadata at "+width,async t=>{
  const p=await mount(t,width);
  if(width<500)await button(p,"Workspace").click();
  await p.locator('.ph-nav[data-anchor="tasks"]').click();
  if(width<500)await button(p,"Workspace").click();
  await p.locator('.ph-list [data-anchor="member:ana"]').click();
  const side=p.locator(".ph-side"),task=side.locator('[data-anchor="task:peer:3"]'),head=side.locator(".ph-heading h2");
  await task.waitFor();await task.focus();
  assert.ok(await task.evaluate(el=>el===document.activeElement));
  const old=await task.elementHandle(),previous=await head.elementHandle();
  const selected=await head.evaluate(el=>{const r=document.createRange();r.selectNodeContents(el);getSelection().removeAllRanges();getSelection().addRange(r);return getSelection().toString();});
  assert.equal(selected,"Ana Cruz");
  await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.members[1].name="Updated unrelated public member";await home.refresh();});
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
  assert.ok(await old.evaluate(el=>el.isConnected&&el===document.activeElement));
  assert.ok(await previous.evaluate(el=>el.isConnected));
  assert.equal(await p.evaluate(()=>getSelection().toString()),selected);
  await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks[0].title="Updated educational note";await home.refresh();});
  assert.match(await task.innerText(),/Updated educational note/);
  assert.ok(!await old.evaluate(el=>el.isConnected));
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
  await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks[0].workers.push("kai");await home.refresh();});
  assert.match(await task.innerText(),/Updated unrelated public member/);
  const worker=await task.elementHandle();
  await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.members[1].name="Updated visible worker";await home.refresh();});
  assert.match(await task.innerText(),/Updated visible worker/);
  assert.ok(!await worker.evaluate(el=>el.isConnected));
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});

for(const width of [320,1180])for(const mode of ["people","task member","discussion"])
test("Participant details · keep the selected "+mode+" across roster updates at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height:width===320?240:620}),side=p.locator(".ph-side");
  if(mode==="people"){
    await p.evaluate(async()=>{
      fixture.people.push(...Array.from({length:24},(_,i)=>({...fixture.joined,id:"guest"+i,name:"Guest "+i})));
      fixture.info.channels[0].revision++;await home.refresh();
    });
    await p.locator(".ph-main .ph-people").press("Enter");
  }else{
    await menu(p,width);await p.locator('.ph-nav[data-anchor="tasks"]').press("Enter");
    await p.locator('.ph-main [data-anchor="task:peer:3"]').press("Enter");
  }
  const discussion=mode==="discussion",pane=side.locator(".ph-content");
  await nextAction(p);if(discussion)await nextAction(p);
  const row=side.locator(discussion?".ph-link":'[data-anchor="member:ana"]');
  const focused=el=>el===document.activeElement&&el.matches(":focus-visible");
  const original=await row.elementHandle(),offset=await pane.evaluate(el=>el.scrollTop);
  assert.ok(await original.evaluate(focused));
  await p.evaluate(async()=>{
    fixture.info.members.push({id:"new-agent",name:"New reviewer",role:"Reviewer"});await home.refresh();
  });
  assert.ok(await original.evaluate(focused));
  assert.equal(await pane.evaluate(el=>el.scrollTop),offset);
  await p.evaluate(async mode=>{
    if(mode==="discussion")fixture.info.tasks[0].links.unshift({thread:"group:1",id:41});
    else{
      fixture.info.members[0].role="Release editor";
      if(mode==="task member")fixture.info.tasks[0].workers.unshift("kai");
    }
    await home.refresh();fixture.calls.length=0;
  },mode);
  const current=discussion?row.filter({hasText:"Message #40"}):row;
  assert.ok(await current.evaluate(focused));
  assert.ok(await current.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return r.top>=0&&r.bottom<=innerHeight&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  if(!discussion)assert.match(await current.innerText(),/Release editor/);
  if(mode==="people"){
    await p.keyboard.press("Enter");assert.equal(await side.locator("h2").innerText(),"Ana Cruz");
  }else{
    await p.evaluate(async discussion=>{
      const task=fixture.info.tasks[0];
      if(discussion)task.links.pop();else task.workers.pop();
      await home.refresh();
    },discussion);
    assert.ok(await side.locator("h2").evaluate(focused));
    await p.keyboard.press("Enter");
    assert.equal(await side.locator("h2").innerText(),"Task");
  }
  assert.ok(await p.evaluate(()=>fixture.calls.every(c=>c.op==="channel-list")));
});

for(const width of [320,1180])for(const move of [false,true])
test("Participant details · channel membership recheck "+(move?"respects newer focus":"returns to the channel heading")+" at "+width,async t=>{
 const p=await mount(t,width);
 await p.locator(".ph-main .ph-people").press("Enter");
 await nextAction(p);
 assert.ok(await p.locator('.ph-side [data-anchor="member:ana"]').evaluate(el=>el===document.activeElement));
 await p.evaluate(()=>{
   fixture.calls.length=0;
   fixture.groupMembers=["kai"];
   fixture.info.channels[0].revision++;
   fixture.wait=true;fixture.refreshing=home.refresh();
 });
 await p.waitForFunction(()=>fixture.release);
 assert.ok(await p.locator(".ph-side").isHidden());
 const newer=p.locator(".ph-main .ph-feed");
 if(move){
   await newer.focus();
   assert.ok(await newer.evaluate(el=>el===document.activeElement));
 }
 await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
 const target=move?newer:p.getByRole("heading",{name:"# Release planning",exact:true});
 assert.ok(await target.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list","channel-read"]);
 await p.locator(".ph-main .ph-people").press("Enter");
 assert.deepEqual(await p.locator(".ph-side button.ph-member").evaluateAll(rows=>rows.map(r=>r.dataset.anchor)),["member:kai"]);
 await noParticipantWrites(p);
});

for(const width of [320,1180])test("Independent participant public Tasks retains unchanged keyboard row at "+width,async t=>{
 const p=await mount(t,width);
 if(width<500)await button(p,"Workspace").click();
 await p.locator('.ph-nav[data-anchor="tasks"]').click();
 const selected=p.locator('.ph-content [data-anchor="task:peer:3"]');await selected.waitFor();await selected.focus();
 const original=await selected.elementHandle();assert.ok(await original.evaluate(e=>e===document.activeElement));
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks[1].state="working";await home.refresh();});
 const after=await p.evaluate(()=>({tag:document.activeElement.tagName,anchor:document.activeElement.dataset.anchor||""}));
 assert.equal(after.anchor,"task:peer:3",JSON.stringify(after));assert.ok(await original.evaluate(e=>e.isConnected&&e===document.activeElement));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});

for(const width of [320,1180])test("Independent participant public Tasks replaces changed displayed row and retains its focus at "+width,async t=>{
 const p=await mount(t,width);if(width<500)await button(p,"Workspace").click();await p.locator('.ph-nav[data-anchor="tasks"]').click();
 const selected=p.locator('.ph-content [data-anchor="task:peer:3"]');await selected.focus();const original=await selected.elementHandle();
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks[0].title="Updated read-only title";await home.refresh();});
 assert.match(await selected.innerText(),/Updated read-only title/);assert.ok(await selected.evaluate(e=>e===document.activeElement));
 assert.equal(await original.evaluate(e=>e.isConnected),false);assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});
for(const width of [320,1180])test("Independent participant public Tasks returns focused removed row to safe heading at "+width,async t=>{
 const p=await mount(t,width);if(width<500)await button(p,"Workspace").click();await p.locator('.ph-nav[data-anchor="tasks"]').click();
 const selected=p.locator('.ph-content [data-anchor="task:peer:3"]');await selected.focus();
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks.shift();await home.refresh();});
 assert.ok(await p.locator('#ph-current').evaluate(e=>{const r=e.getBoundingClientRect();return e===document.activeElement&&r.top>=0&&r.bottom<=innerHeight;}));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});
for(const width of [320,1180])for(const position of ["clipped","offscreen"])test("Independent participant public Tasks removal preserves deliberate "+position+" scroll at "+width,async t=>{
 const p=await mount(t,width);await p.setViewportSize({width,height:340});
 await p.evaluate(async()=>{fixture.info.tasks=Array.from({length:20},(_,i)=>({key:"peer:"+(100+i),title:"Read-only public task "+i,state:"working",workers:["ana"],links:[]}));await home.refresh();});
 if(width<500)await button(p,"Workspace").click();await p.locator('.ph-nav[data-anchor="tasks"]').click();
 const selected=p.locator('.ph-content [data-anchor="task:peer:110"]');await selected.focus();
 const before=await selected.evaluate((e,position)=>{const pane=e.closest('.ph-content'),b=pane.getBoundingClientRect(),r=e.getBoundingClientRect();
   pane.scrollTop+=r.top-b.top+(position==="offscreen"?r.height+20:r.height/2);const a=e.getBoundingClientRect();return {y:pane.scrollTop,top:a.top,bottom:a.bottom,paneTop:b.top,focused:e===document.activeElement};},position);
 assert.ok(before.focused&&before.top<before.paneTop&&before.y>50&&(position==="clipped"?before.bottom>before.paneTop:before.bottom<before.paneTop),JSON.stringify(before));
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks=fixture.info.tasks.filter(t=>t.key!=="peer:110");await home.refresh();});
 const after=await p.locator('#ph-current').evaluate(e=>({y:e.closest('.ph-panel').querySelector('.ph-content').scrollTop,focused:e===document.activeElement}));
 assert.ok(after.focused&&after.y===before.y,JSON.stringify({before,after}));assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});
for(const width of [320,1180])test("Independent participant public Tasks preserves deliberate newer row focus at "+width,async t=>{
 const p=await mount(t,width);if(width<500)await button(p,"Workspace").click();await p.locator('.ph-nav[data-anchor="tasks"]').click();
 const first=p.locator('.ph-content [data-anchor="task:peer:3"]'),second=p.locator('.ph-content [data-anchor="task:peer:4"]');await first.focus();await second.focus();const original=await second.elementHandle();
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks.shift();await home.refresh();});
 assert.ok(await original.evaluate(e=>e.isConnected&&e===document.activeElement));assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});

for(const width of [320,1180])test("Independent participant public Tasks removal does not move deliberate outside focus at "+width,async t=>{
 const p=await mount(t,width);if(width<500)await button(p,"Workspace").click();await p.locator('.ph-nav[data-anchor="tasks"]').click();
 const selected=p.locator('.ph-content [data-anchor="task:peer:3"]');await selected.focus();
 const outside=width<500?button(p,"Workspace"):p.getByRole("searchbox");await outside.focus();
 assert.ok(await outside.evaluate(e=>e===document.activeElement));
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks.shift();await home.refresh();});
 assert.ok(await outside.evaluate(e=>e===document.activeElement));assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});


for(const [width,height] of [[320,240],[568,220]])test("Public member detail · keyboard can read the overflowing empty task pane at "+width+"x"+height,async t=>{
 const p=await mount(t,width);await p.setViewportSize({width,height});
 const name="Alexandra María Rivera Fernández de la Torre",role="Independent technical documentation and reference reviewer";
 await p.evaluate(async({name,role})=>{Object.assign(fixture.info.members.find(m=>m.id==="ana"),{name,role});fixture.info.tasks=[];await home.refresh();},{name,role});
 await menu(p,width);await p.locator('[data-anchor="member:ana"]').press("Enter");
 const pane=p.locator(".ph-side"),body=pane.locator(".ph-content"),back=pane.getByRole("button",{name:"Back",exact:true});
 await body.getByText("No public tasks for "+name+".",{exact:true}).waitFor();
 await pane.evaluate(box=>{const nodes=[box,...box.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.setProperty("font-size",2*sizes[i]+"px","important"));});
 // The resize observer installs the keyboard stop after the text reflows.
 await pane.locator('.ph-content[role="region"][tabindex="0"]').waitFor();
 const measured=await body.evaluate(e=>({client:e.clientHeight,scroll:e.scrollHeight,role:e.getAttribute("role"),tab:e.getAttribute("tabindex"),focusable:e.querySelectorAll("button,a,input,select,textarea").length}));
 console.log("PUBLIC_EMPTY_READER",JSON.stringify({width,height,measured}));
 assert.ok(measured.scroll>measured.client&&measured.focusable===0,JSON.stringify(measured));
 assert.equal(measured.role,"region");assert.equal(measured.tab,"0");
 const before=await p.evaluate(()=>fixture.calls.length);
 await back.focus();await p.keyboard.press("Tab");assert.ok(await body.evaluate(e=>e===document.activeElement));
 await body.press("End",{delay:100});await p.waitForFunction(()=>{const e=document.querySelector(".ph-side .ph-content");return e.scrollHeight-e.clientHeight-e.scrollTop<=2;});
 assert.ok(await body.evaluate(e=>e===document.activeElement));
 assert.equal(await p.evaluate(()=>fixture.calls.length),before);
 // A passive result can add an actual control while the old text reader
 // owns focus. Preserve the region, then retire its extra tab stop on blur.
 await p.evaluate(async()=>{fixture.info.tasks=[{key:"peer:3",title:"Review the evidence",state:"working",workers:["ana"],links:[]}];await home.refresh();});
 const task=body.getByRole("button",{name:/Review the evidence/});await task.waitFor({state:"attached"});
 assert.ok(await body.evaluate(e=>e===document.activeElement));assert.equal(await body.getAttribute("tabindex"),"-1");
 await p.keyboard.press("Tab");assert.ok(await task.evaluate(e=>e===document.activeElement));
 assert.equal(await body.getAttribute("tabindex"),null);assert.equal(await body.getAttribute("role"),null);
 const refreshCalls=await p.evaluate(before=>fixture.calls.slice(before),before);
 assert.ok(refreshCalls.length&&refreshCalls.every(c=>["channel-list","channel-read"].includes(c.op)&&c.body==null),JSON.stringify(refreshCalls));
});

for(const dir of ["ltr","rtl"])for(const moved of [false,true])test("Public member detail · passive header growth respects reader placement "+dir+" moved="+moved,async t=>{
 const p=await mount(t,320);await p.setViewportSize({width:320,height:240});
 const name="Alexandra María Rivera Fernández de la Torre";
 await p.evaluate(async({name,dir})=>{
   document.documentElement.dir=dir;
   const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/participants.css"));
   sheet.insertRule("#participant-home .ph-side .ph-heading h2{font-size:32px!important}",sheet.cssRules.length);
   sheet.insertRule("#participant-home .ph-side .ph-heading small{font-size:24px!important}",sheet.cssRules.length);
   sheet.insertRule("#participant-home .ph-side .ph-content{font-size:30px!important}",sheet.cssRules.length);
   sheet.insertRule("#participant-home .ph-side .ph-content .ph-empty{font-size:28px!important}",sheet.cssRules.length);
   Object.assign(fixture.info.members.find(m=>m.id==="ana"),{name,role:"Engineer"});fixture.info.tasks=[];await home.refresh();
 },{name,dir});
 await menu(p,320);await p.locator('[data-anchor="member:ana"]').press("Enter");
 const body=p.locator(".ph-side .ph-content"),back=p.locator(".ph-side").getByRole("button",{name:"Back",exact:true});
 await body.getByText("No public tasks for "+name+".",{exact:true}).waitFor();
 await back.focus();await p.keyboard.press("Tab");assert.ok(await body.evaluate(e=>e===document.activeElement));
 await body.evaluate(e=>e.scrollIntoView({block:"end",behavior:"instant"}));
 const placement=()=>body.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();return {focus:e===document.activeElement,full:!!elementPlacement(e)?.full,top:r.top,bottom:r.bottom,y:e.parentElement.scrollTop,page:scrollY};});
 if(moved)await body.evaluate(e=>e.parentElement.scrollBy({top:-40,behavior:"instant"}));
 const before=await placement();assert.ok(before.focus&&before.full!==moved,JSON.stringify(before));
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.members.find(m=>m.id==="ana").role="Independent technical documentation and infrastructure evidence review coordinator ".repeat(2);await home.refresh();});
 const after=await placement();console.log("PUBLIC_READER_REFLOW",JSON.stringify({dir,moved,before,after}));assert.ok(after.focus);
 if(moved){assert.equal(after.y,before.y);assert.equal(after.page,before.page);}
 else{
   assert.ok(after.full,JSON.stringify(after));
   await body.press("End",{delay:100});await p.waitForFunction(()=>{const e=document.querySelector(".ph-side .ph-content");return e.scrollHeight-e.clientHeight-e.scrollTop<=2;});
   const last=await body.evaluate(e=>{const text=e.querySelector(".ph-empty").firstChild,r=document.createRange();r.setStart(text,text.length-6);r.setEnd(text,text.length);const box=r.getBoundingClientRect();return {top:box.top,bottom:box.bottom,hit:e.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2))};});
   assert.ok(last.top>=0&&last.bottom<=240&&last.hit,JSON.stringify(last));
 }
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&c.body==null)));
});

for(const width of [320,1180])for(const input of ["Space","pointer"])test("Public member detail · held "+input+" cannot follow a changed page at "+width,async t=>{
 const p=await mount(t,width,undefined,{mouse:true});
 await p.evaluate(async()=>{
   fixture.pages={first:{tasks:[],before:"10"},"10":{tasks:[],before:""},
     "20":{tasks:[{key:"peer:8",title:"Earlier public note",workers:["ana"],state:"open"}],before:""}};
   await home.refresh();
 });
 await menu(p,width);await p.locator('[data-anchor="member:ana"]').press("Enter");
 const pane=p.locator(".ph-side"),older=pane.getByRole("button",{name:"Older tasks",exact:true});
 await older.focus();
 const original=await older.elementHandle();
 await p.evaluate(async()=>{fixture.info.members.find(m=>m.id==="ana").role="Writer";await home.refresh();});
 assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
 if(input==="Space")await p.keyboard.down("Space");
 else{
   const {x,y,width:w,height:h}=await older.boundingBox();
   await p.mouse.move(x+w/2,y+h/2);await p.mouse.down();
 }
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.pages.first.before="20";await home.refresh();});
 if(input==="Space")await p.keyboard.up("Space");else await p.mouse.up();
 const reads=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-list"&&c.query).map(c=>c.query));
 assert.deepEqual(await reads(),[]);
 assert.ok(await original.evaluate(el=>!el.isConnected));
 await older.press("Enter");await pane.getByText("Earlier public note",{exact:true}).waitFor();
 assert.deepEqual(await reads(),["&before=20"]);
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&!c.body)));
});

for(const dir of ["ltr","rtl"])test("Public member detail · selection survives only unchanged reading text "+dir,async t=>{
 const p=await mount(t,320);await p.setViewportSize({width:320,height:240});
 await p.evaluate(async dir=>{
   document.documentElement.dir=dir;
   const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/participants.css"));
   sheet.insertRule("#participant-home .ph-side .ph-content .ph-empty{font-size:32px!important}",sheet.cssRules.length);
   Object.assign(fixture.info.members.find(m=>m.id==="ana"),{name:"Blanca María Rivera Fernández de la Torre",role:"Writer"});
   fixture.info.tasks=[];await home.refresh();
 },dir);
 await menu(p,320);await p.locator('[data-anchor="member:ana"]').press("Enter");
 const pane=p.locator(".ph-side"),body=pane.locator(".ph-content"),back=pane.getByRole("button",{name:"Back",exact:true});
 await pane.locator('.ph-content[role="region"][tabindex="0"]').waitFor();
 await back.focus();await p.keyboard.press("Tab");
 const selected=await body.evaluateHandle(el=>{
   const text=el.querySelector(".ph-empty").firstChild;
   getSelection().setBaseAndExtent(text,15,text,3);
   return text;
 });
 const read=()=>body.evaluate((el,text)=>{
   const s=getSelection();
   return {focused:document.activeElement===el,selected:s.toString(),same:s.anchorNode===text&&s.focusNode===text,range:[s.anchorOffset,s.focusOffset]};
 },selected);
 const before=await read();
 assert.deepEqual(before,{focused:true,selected:"public tasks",same:true,range:[15,3]});
 const change=patch=>p.evaluate(async patch=>{Object.assign(fixture.info.members.find(m=>m.id==="ana"),patch);await home.refresh();},patch);
 await change({role:"Independent documentation and evidence reviewer"});
 assert.match(await pane.locator(".ph-heading small").textContent(),/Independent documentation/);
 assert.deepEqual(await read(),before);
 await change({name:"Blanca Rivera"});
 assert.equal(await body.locator(".ph-empty").textContent(),"No public tasks for Blanca Rivera.");
 assert.equal((await read()).selected,"");assert.ok(await selected.evaluate(text=>!text.isConnected));
});

test("Public member detail · text growth updates a fixed-size empty reader",async t=>{
 const p=await mount(t,320);await p.setViewportSize({width:320,height:240});
 const name="Alexandra María Rivera Fernández de la Torre";
 await p.evaluate(async name=>{fixture.info.members.find(m=>m.id==="ana").name=name;fixture.info.tasks=[];await home.refresh();},name);
 await menu(p,320);await p.locator('[data-anchor="member:ana"]').press("Enter");
 const body=p.locator(".ph-side .ph-content"),back=p.locator(".ph-side").getByRole("button",{name:"Back",exact:true});
 await body.getByText("No public tasks for "+name+".",{exact:true}).waitFor();
 // A capped nested reader can keep the same actual box when only its
 // text grows. Keep that box fixed and exercise real intrinsic reflow.
 await body.evaluate(e=>{e.style.flex="0 0 160px";e.style.height="160px";e.style.minHeight="0";});
 const font=async size=>{await body.evaluate((e,size)=>{for(const child of e.children){child.style.fontSize=size+"px";child.style.lineHeight="1.5";}},size);await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));};
 const state=()=>body.evaluate(e=>({height:e.clientHeight,width:e.clientWidth,scroll:e.scrollHeight,role:e.getAttribute("role"),tab:e.getAttribute("tabindex")}));
 await font(10);const before=await state();assert.equal(before.height,before.scroll);assert.equal(before.tab,null);
 await font(32);const grown=await state();console.log("PUBLIC_INTRINSIC",JSON.stringify({before,grown}));
 assert.deepEqual([grown.width,grown.height],[before.width,before.height]);assert.ok(grown.scroll>grown.height);assert.equal(grown.tab,"0");
 await back.focus();await p.keyboard.press("Tab");assert.ok(await body.evaluate(e=>e===document.activeElement));
 await font(10);assert.equal((await state()).tab,"-1");assert.ok(await body.evaluate(e=>e===document.activeElement));
 await p.keyboard.press("Shift+Tab");assert.ok(await back.evaluate(e=>e===document.activeElement));assert.equal((await state()).tab,null);
});

for(const [width,height,scale] of [[320,340,1],[320,340,2],[568,320,1],[568,320,2],[1180,340,1],[1180,340,2],
  [320,240,2],[568,220,2]])test("Public member detail · enlarged identity leaves a readable public task pane at "+width+"x"+height+" text="+scale,async t=>{
  const p=await mount(t,width);await p.setViewportSize({width,height});
  const name="Alexandra María Rivera Fernández de la Educación",role="Scientific documentation and educational reference reviewer";
  await p.evaluate(async({name,role})=>{
    Object.assign(fixture.info.members.find(m=>m.id==="ana"),{name,role});
    fixture.info.tasks=[{key:"peer:3",title:"Read the public educational notes",state:"working",workers:["ana"],links:[]}];
    await home.refresh();
  },{name,role});
  await menu(p,width);await p.locator('[data-anchor="member:ana"]').press("Enter");
  const pane=p.locator(".ph-side"),title=pane.locator(".ph-heading h2"),body=pane.locator(".ph-content"),
    task=body.getByText("Read the public educational notes",{exact:true}),back=pane.getByRole("button",{name:"Back",exact:true});
  await task.waitFor({state:"attached"});
  if(scale===2)await pane.evaluate(box=>{
    const nodes=[box,...box.querySelectorAll("*")],sizes=nodes.map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]);
    for(const [el,size] of sizes)if(Number.isFinite(size))el.style.setProperty("font-size",size*2+"px","important");
  });
  assert.equal(await title.textContent(),name);assert.equal(await pane.locator(".ph-heading small").textContent(),"Agent · "+role);
  const taskButton=body.locator(".ph-task");await taskButton.focus();
  const actual=await task.evaluate(el=>{
    const body=el.closest(".ph-content"),panel=body.closest(".ph-panel"),space=panel.closest(".ph-space"),
      button=el.closest(".ph-task"),text=el.firstChild;
    const bounds=container=>{const r=container.getBoundingClientRect(),top=r.top+container.clientTop;
      return {top,bottom:top+container.clientHeight};};
    const visible=()=>{const b=bounds(body),p=bounds(panel),s=space.getBoundingClientRect();
      return {top:Math.max(0,b.top,p.top,s.top),bottom:Math.min(innerHeight,b.bottom,p.bottom,s.bottom)};};
    const unreadable=[];
    for(const m of text.data.matchAll(/\S+/g)){
      const range=document.createRange();range.setStart(text,m.index);range.setEnd(text,m.index+m[0].length);
      const pieces=()=>[...range.getClientRects()].filter(r=>r.width&&r.height);
      for(let i=0;i<pieces().length;i++){
        for(const container of [body,panel]){
          const r=pieces()[i],b=bounds(container),delta=r.top<b.top?Math.floor(r.top-b.top):r.bottom>b.bottom?Math.ceil(r.bottom-b.bottom):0;
          if(delta)container.scrollBy({top:delta,behavior:"instant"});
        }
        // The participant workspace may itself be taller than a very short
        // viewport. Reveal that viewport edge through the ordinary page scroll.
        const r=pieces()[i],delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
        if(delta)scrollBy({top:delta,behavior:"instant"});
        const after=pieces()[i],b=visible();
        if(after.top<b.top-.5||after.bottom>b.bottom+.5)unreadable.push({word:m[0],glyphHeight:after.height,visibleHeight:b.bottom-b.top,top:after.top,bottom:after.bottom,clip:b});
      }
    }
    const r=button.getBoundingClientRect(),b=visible(),top=Math.max(r.top,b.top),bottom=Math.min(r.bottom,b.bottom);
    return {focused:button===document.activeElement,hit:bottom>top&&button.contains(document.elementFromPoint((r.left+r.right)/2,(top+bottom)/2)),
      unreadable,bodyClient:body.clientHeight,bodyScroll:body.scrollHeight,bodyWidth:body.clientWidth,bodyX:body.scrollWidth,doc:document.documentElement.scrollWidth};
  });
  assert.ok(actual.focused&&actual.hit&&actual.unreadable.length===0&&actual.bodyX<=actual.bodyWidth&&actual.doc<=width,JSON.stringify(actual));
  // Return from the public record without activating any task, link or write.
  await back.focus();
  const backHit=await back.evaluate(el=>{
    const r=el.getBoundingClientRect(),panel=el.closest(".ph-panel").getBoundingClientRect();
    return el===document.activeElement&&r.top>=Math.max(0,panel.top)-.5&&r.bottom<=Math.min(innerHeight,panel.bottom)+.5&&
      el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
  });
  assert.ok(backHit);
  assert.ok(await p.evaluate(()=>fixture.calls.every(r=>["channel-list","channel-read"].includes(r.op))));
});

for(const width of [320,1280])test("Pass28 passive public task labels distinguish contributions from current activity at "+width,async t=>{
  const p=await mount(t,width);
  const rows=[
    {key:"peer:10",title:"Submitted reading",state:"submitted",workers:["ana"],label:"Submitted",names:"Ana Cruz"},
    {key:"peer:11",title:"Approved comparison",state:"approved",workers:["kai"],label:"Approved",names:"Kai Lee"},
    {key:"peer:12",title:"Amend the summary",state:"changes",workers:["ana"],label:"Changes requested",names:"Ana Cruz"},
    {key:"peer:13",title:"Read the notes",state:"question",workers:[],label:"Needs clarification",names:"No listed members"},
    {key:"peer:14",title:"Earlier reference",state:"held",workers:[],label:"Held",names:"No listed members"},
    {key:"peer:15",title:"Another comparison",state:"revise",workers:["kai"],label:"Revision requested",names:"Kai Lee"},
    {key:"peer:16",title:"Reading invitation",state:"offered",workers:[],label:"Invited",names:"No listed members"},
    {key:"peer:17",title:"Current reading",state:"working",workers:["ana","kai"],label:"Accepted",names:"Ana Cruz, Kai Lee"},
    {key:"peer:18",title:"Unlisted contributor",state:"open",workers:["unlisted"],label:"Open",names:"No listed members"}
  ];
  // A participant task exposes its state and currently visible associated
  // member IDs, not proof that all named people are actively working.
  await p.evaluate(async rows=>{
    fixture.info.channels=[];fixture.info.tasks=rows.map(({label,names,...task})=>({...task,links:[]}));
    await home.refresh("work");fixture.calls.length=0;
  },rows);
  const main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await main.getByText(rows[0].title,{exact:true}).waitFor();
  const found=[];
  for(const item of rows){
    const card=main.locator('[data-anchor="task:'+item.key+'"]');
    const cardLabel=await card.locator(".ph-label").innerText(),cardNames=await card.locator("small").innerText();
    await card.click();await side.getByText(item.title,{exact:true}).waitFor();
    const detailLabel=await side.locator(".ph-heading small").innerText(),heading=await side.locator(".ph-content .ph-label").innerText();
    const people=await side.locator(".ph-content .ph-member strong").allInnerTexts();
    const detailNames=people.length?people.join(", "):await side.locator(".ph-content .ph-empty").innerText();
    found.push({cardLabel,cardNames,detailLabel,heading,detailNames});
    await fits(p);await button(p,"Back").click();
  }
  await menu(p,width);
  const search=p.getByRole("searchbox"),result=p.locator(".ph-list .ph-task");
  const queries=["Changes requested","changes","Needs clarification","question","Revision requested","revise","Invited","offered","Accepted","working"];
  const matches=[];
  for(const q of queries){await search.fill(q);matches.push(await result.locator("strong").allInnerTexts());}
  assert.deepEqual(await p.evaluate(()=>fixture.calls),[],"local task reading and filtering need no extra requests");
  assert.deepEqual(found,rows.map(r=>({cardLabel:r.label,cardNames:r.names,detailLabel:r.label,heading:"Task members",detailNames:r.names})));
  assert.deepEqual(matches,["Amend the summary","Amend the summary","Read the notes","Read the notes",
    "Another comparison","Another comparison","Reading invitation","Reading invitation","Current reading","Current reading"].map(title=>[title]));
});

test("Mobile viewer navigation, channel people and explicit zero states",async t=>{
  const p=await mount(t,320);
  await p.evaluate(()=>{
    const nav=document.createElement("nav");
    for(const title of ["Team","Work","Channels"]){
      const b=document.createElement("button");b.textContent=title;nav.append(b);
    }
    document.querySelector(".mast").append(nav);
  });
  await p.waitForFunction(()=>document.querySelector("#participant-home").getBoundingClientRect().bottom<=innerHeight+1);
  await fits(p);
  assert.ok(await button(p,"Team").isVisible()&&await button(p,"Sign out").isVisible());
  await button(p,"People · 4 channel members").click();
  assert.equal(await p.locator(".ph-side .ph-member").count(),4);
  await button(p,"Back").click();
  await p.evaluate(async()=>{fixture.info.tasks=[];await home.refresh("work");});
  await button(p,"Workspace").click();
  await p.locator(".ph-nav").filter({hasText:"Tasks"}).click();
  await p.getByText("No public tasks to show yet.").waitFor();
  await fits(p);
  await button(p,"Workspace").click();
  await p.getByRole("searchbox").fill("No possible match");
  await p.getByText("No matches").waitFor();
});

test("Delayed channel read after changing identities cannot repaint the next visitor",async t=>{
  const p=await mount(t,1280);
  await typed(p,"Message #Release planning").fill("Do not transfer");
  await p.evaluate(()=>{
    fixture.wait=true;fixture.add(1,50,"ana","Late from previous visit");
    fixture.late=home.refresh("chat");
  });
  await p.waitForFunction(()=>fixture.release);
  await p.evaluate(async()=>{
    fixture.info.channels.shift();
    Object.assign(fixture.info,fixture.joined);
    await home.refresh("all");
    fixture.release();await fixture.late;
  });
  await typed(p,"Message #Design").waitFor();
  assert.equal(await p.locator(".ph-identity strong").textContent(),"Luis Kim");
  assert.equal(await p.locator("#participant-home").getByText("Late from previous visit").count(),0);
  assert.equal(await p.evaluate(()=>home.hasDraft()),false);
});


for(const width of [320,568,1180])for(const paged of [false,true])test("Content54 passive directory empty scope at "+width+" paged="+paged,async t=>{
 const p=await mount(t,width,"UTC",{height:340,passiveDirectory:true});
 await p.evaluate(async paged=>{
   fixture.info.tasks=[{key:"reading-1",title:"Current public reading",state:"open",workers:[],links:[]}];
   fixture.info.before=paged?"1800000000:42":null;
   // Already supplied fictional older example, not retrieved or opened.
   if(paged)fixture.pages={first:{tasks:fixture.info.tasks,before:"1800000000:42"},"1800000000:42":{tasks:[{key:"reading-2",title:"Older public notes",state:"open",workers:[],links:[]}],before:null}};
   await home.refresh();
 },paged);
 await menu(p,width);
 const list=p.locator(".ph-list"),field=p.locator(".ph-search input");
 const prior=await p.evaluate(()=>fixture.calls.length);
 await field.fill("Older public notes");
 const empty=list.locator(".ph-empty");await empty.waitFor();
 const older=list.getByRole("button",{name:"Older tasks",exact:true});
 assert.equal(await older.isVisible(),paged);
 await list.evaluate(root=>{const nodes=[root,...root.querySelectorAll("*")],sizes=nodes.map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]);for(const [el,size] of sizes)if(Number.isFinite(size))el.style.setProperty("font-size",size*2+"px","important");});
 const observed=await empty.textContent();
 const geometry=await empty.evaluate(el=>{
  const parent=el.closest(".ph-list"),b=parent.getBoundingClientRect(),range=document.createRange();range.selectNodeContents(el);
  return {left:Math.max(0,b.left+parent.clientLeft),right:Math.min(innerWidth,b.left+parent.clientLeft+parent.clientWidth),top:Math.max(0,b.top+parent.clientTop),bottom:Math.min(innerHeight,b.top+parent.clientTop+parent.clientHeight),rects:[...range.getClientRects()].filter(x=>x.width&&x.height).map(x=>({l:x.left,r:x.right,t:x.top,b:x.bottom,hit:el.contains(document.elementFromPoint((x.left+x.right)/2,(x.top+x.bottom)/2))}))};
 });
 assert.ok(geometry.rects.length&&geometry.rects.every(x=>x.l>=geometry.left-.5&&x.r<=geometry.right+.5&&x.t>=geometry.top-.5&&x.b<=geometry.bottom+.5&&x.hit),JSON.stringify(geometry));
 if(paged){
   await field.focus();await nextAction(p);
   assert.ok(await older.evaluate(el=>el===document.activeElement),"Older tasks native focus, no activation");
 }
 assert.equal(await p.evaluate(()=>fixture.calls.length),prior,"Local directory filter and focus never request data");
 assert.ok(await p.evaluate(()=>fixture.calls.every(r=>r.op==="channel-list"&&r.body==null)));
 console.log("CONTENT54_SCOPE",JSON.stringify({width,paged,observed,older:await older.isVisible()}));
 assert.equal(observed,paged?"No matches on this page.":"No matches");
 // A matching title and blank local filter still show the same controls.
 // No task, person, or older/newer page is ever opened.
 await field.fill("Current public reading");await list.getByText("Current public reading",{exact:true}).waitFor();
 assert.equal(await empty.count(),0);
 await field.fill("");await list.locator("[data-anchor=tasks]").waitFor();
 assert.equal(await empty.count(),0);
 assert.equal(await p.evaluate(()=>fixture.calls.length),prior);
});

for(const width of [320,1180])test("Participant workspace · local member lookup by ID, words and aliases at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   fixture.info.members.push({id:"agent-2048",name:"Célia O’Keeffe",role:"Learning editor"});
   await home.refresh();fixture.calls.length=0;
 });
 await menu(p,width);
 const field=p.getByRole("searchbox"),list=p.locator(".ph-list");
 const matches=async term=>{
   await field.fill(term);
   return list.locator("[data-anchor]").evaluateAll(rows=>rows.map(row=>row.dataset.anchor));
 };
 // Only members get word-order matching. A room or task still needs its own substring.
 assert.deepEqual(await matches("release"),["channel:1","task:peer:3"]);
 assert.deepEqual(await matches("planning release"),[]);
 assert.deepEqual(await matches("notes release"),[]);
 assert.deepEqual(await matches("agent-204"),[]);
 assert.deepEqual(await matches("AGENT-2048"),[]);
 // Neither a human in the open channel nor the workspace owner is in the agent roster.
 assert.deepEqual(await matches(await p.evaluate(()=>fixture.info.id)),[]);
 assert.deepEqual(await matches("owner"),[]);
 const terms=["celia","editor celia","LEARNING O'Keeffe","O‘Keeffe","OʼKeeffe","OʻKeeffe","O‛Keeffe"," agent-2048 "];
 const results=[];
 for(const term of terms)results.push(await matches(term));
 if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"participant-id-"+width+".png")});
 assert.deepEqual(results,terms.map(()=>["member:agent-2048"]));
 assert.equal(await list.locator(".ph-member strong").innerText(),"Célia O’Keeffe");
 await nextAction(p);
 assert.ok(await list.locator(".ph-member").evaluate(el=>el===document.activeElement));
 await p.keyboard.press("Enter");
 assert.equal(await p.locator(".ph-side h2").innerText(),"Célia O’Keeffe");
 assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
 await fits(p);
});

for(const width of [320,1280])test("Pass17 diagnostic · filtered passive participant directory preserves visible projection at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   for(let id=1;id<=25;id++)fixture.info.members.push({id:"other-"+id,name:"Other member "+id,role:"Reader"});
   await home.refresh();
 });
 await menu(p,width);
 await p.locator(".ph-search input").fill("Ana Cruz");
 const row=p.locator(".ph-list .ph-member");assert.equal(await row.count(),1);
 await row.focus();const original=await row.elementHandle();
 await p.evaluate(()=>{window.removedDirectoryNodes=0;new MutationObserver(records=>{for(const record of records)removedDirectoryNodes+=record.removedNodes.length;}).observe(document.querySelector(".ph-list"),{childList:true});});
 const before=await p.evaluate(()=>fixture.calls.length);
 await p.evaluate(()=>home.refresh());await p.waitForTimeout(30);
 const same=await p.evaluate(()=>removedDirectoryNodes);assert.equal(same,0);
 const mid=await p.evaluate(()=>fixture.calls.length);assert.equal(await p.evaluate(([a,b])=>fixture.calls.slice(a,b).filter(r=>r.op==="channel-list").length,[before,mid]),1);
 await p.evaluate(async()=>{fixture.info.members.at(-1).name="Other member changed";await home.refresh();});
 await p.waitForTimeout(30);
 const removed=await p.evaluate(()=>removedDirectoryNodes),retained=await original.evaluate(el=>el.isConnected&&el===document.activeElement);
 const ops=await p.evaluate(n=>fixture.calls.slice(n).map(r=>r.op),before);
 console.log(JSON.stringify({width,same,removed,retained,ops}));
 assert.equal(await row.count(),1);assert.ok(ops.every(op=>["channel-list","channel-read"].includes(op)));
 assert.equal(removed,0);assert.ok(retained);
 assert.equal(await p.evaluate(n=>fixture.calls.slice(n).filter(r=>r.op==="channel-list").length,mid),1);
 await p.locator(".ph-search input").fill("Other member changed");
 assert.equal(await row.count(),1);assert.equal(await row.getAttribute("data-anchor"),"member:other-25");assert.equal(await row.locator("strong").innerText(),"Other member changed");
});

for(const width of [320,1280])test("Pass17 diagnostic · filtered directory updates visible fields without stealing newer focus at "+width,async t=>{
 const p=await mount(t,width);await menu(p,width);
 const search=p.locator(".ph-search input");await search.fill("Ana");
 const row=p.locator(".ph-list .ph-member");assert.equal(await row.count(),1);
 const original=await row.elementHandle();await search.focus();
 await p.evaluate(async()=>{fixture.info.members[0].role="Updated role";await home.refresh();});
 assert.match(await row.innerText(),/Updated role/);assert.ok(!await original.evaluate(el=>el.isConnected));
 assert.ok(await search.evaluate(el=>document.activeElement===el));
 await search.fill("release notes");
 const task=p.locator(".ph-list .ph-task");assert.equal(await task.count(),1);assert.match(await task.innerText(),/Ana Cruz/);
 const previous=await task.elementHandle();await search.focus();
 await p.evaluate(async()=>{fixture.info.members[0].name="Ana New Name";await home.refresh();});
 assert.match(await task.innerText(),/Ana New Name/);assert.ok(!await previous.evaluate(el=>el.isConnected));
 assert.ok(await search.evaluate(el=>document.activeElement===el));
 assert.ok(await p.evaluate(()=>fixture.calls.every(r=>["channel-list","channel-read"].includes(r.op))));
});

for(const width of [320,390,1280]){
  test("A channel moving to the top keeps the current directory rows in place at "+width,async t=>{
    const p=await mount(t,width);
    await p.evaluate(async()=>{
      for(let id=3;id<=36;id++)fixture.info.channels.push({id,title:"Project "+id,revision:2,latest:0});
      await home.refresh();
    });
    await menu(p,width);
    const room=p.locator(".ph-list .ph-nav").filter({hasText:"Project 17"});
    await room.evaluate(el=>el.scrollIntoView({block:"center"}));
    const y=()=>room.evaluate(el=>el.getBoundingClientRect().top);
    const first=await y();
    await p.evaluate(async()=>{
      fixture.info.channels.unshift(fixture.info.channels.pop());
      await home.refresh("chat");
    });
    assert.ok(Math.abs(await y()-first)<=1);
  });

  test("Older public tasks, personal results and live changes on another page at "+width,async t=>{
    const p=await mount(t,width);
    const main=p.locator(".ph-main");
    await p.evaluate(async()=>{
      const tasks=start=>Array.from({length:40},(_,i)=>({key:"peer:"+(start+i),title:"Release "+(start+i),workers:["ana"],state:"open"}));
      fixture.pages={
        first:{tasks:tasks(1),before:"1800000000:42"},
        "1800000000:42":{tasks:tasks(41),before:"1800000000:2"},
        "1800000000:2":{tasks:[{key:"peer:1",title:"Check final file",workers:["kai"],state:"working"}]}
      };
      await home.refresh("work");
    });
    await menu(p,width);
    await p.locator(".ph-list .ph-nav").filter({hasText:"Tasks"}).click();
    assert.equal(await main.locator(".ph-task").count(),40);
    await button(main,"Older tasks").click();
    await p.getByText("Release 80",{exact:true}).waitFor();
    await button(main,"Older tasks").click();
    await p.getByText("Check final file").waitFor();
    await fits(p);
    await p.evaluate(async()=>{
      fixture.pages["1800000000:2"].tasks[0].title="Check corrected file";
      await home.refresh("work");
    });
    assert.equal(await main.locator(".ph-task").count(),1);
    await p.getByText("Check corrected file").waitFor();
    await button(main,"Newer tasks").click();
    await p.getByText("Release 41",{exact:true}).waitFor();
    await menu(p,width);
    await p.locator(".ph-list .ph-member").filter({hasText:"Kai Lee"}).click();
    const side=p.locator(".ph-side");
    await side.getByText("No tasks for Kai Lee on this page.").waitFor();
    await button(side,"Older tasks").click();
    await side.getByText("Check corrected file").waitFor();
    await fits(p);
    await button(side,"Latest").click();
    await side.getByText("No tasks for Kai Lee on this page.").waitFor();
    await button(side,"Back").click();
    await p.getByText("Release 1",{exact:true}).waitFor();
    const calls=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-list").map(c=>c.query));
    assert.ok(calls.includes("&before=1800000000%3A42"));
    assert.equal(calls.at(-1),"");
  });
}

for(const width of [1180,1280])test("Participant public selected task distinguishes off-page from complete absence "+width,async t=>{
  const p=await mount(t,width,"UTC");
  await p.locator('.ph-list [data-anchor="tasks"]').press("Enter");
  await p.evaluate(async()=>{
    // A full public page ends at the numeric task ID that breaks the timestamp tie.
    const tasks=Array.from({length:41},(_,i)=>({key:"peer:"+(41-i),title:"Public outcome "+(41-i),
      updated:1800000000,state:"open",workers:[],links:[]}));
    Object.assign(tasks[0],{state:"working",workers:["ana"],links:[{thread:"group:1",id:40}]});
    Object.assign(fixture.info,{portrait:"",owner_portrait:""});
    fixture.pages={first:{tasks:tasks.slice(0,40),before:"1800000000:2"},"1800000000:2":{tasks:tasks.slice(40)}};
    await home.refresh();fixture.calls.length=0;
  });
  const main=p.locator(".ph-main"),side=p.locator(".ph-side");
  const row=id=>main.locator('[data-anchor="task:peer:'+id+'"]');
  const title=id=>side.getByText("Public outcome "+id,{exact:true});
  const discussion=side.locator('[data-anchor="discussion:1:40"]');
  const offPage=async()=>{
    const note=side.getByText("This task is not on the current public tasks page.",{exact:true});
    await note.waitFor();
    assert.equal(await side.locator(".ph-title,.ph-link").count(),0);
    assert.ok(await note.evaluate(e=>{
      const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }));
  };
  await row(41).press("Enter");await title(41).waitFor();await discussion.waitFor();
  assert.ok(await main.isVisible()&&await side.isVisible());
  await button(main,"Older tasks").press("Enter");await row(1).waitFor();await offPage();
  await button(main,"Newer tasks").press("Enter");await title(41).waitFor();await discussion.waitFor();
  await button(side,"Back").press("Enter");
  assert.ok(await row(41).evaluate(el=>el===document.activeElement));

  await button(main,"Older tasks").press("Enter");await row(1).press("Enter");await title(1).waitFor();
  await button(main,"Newer tasks").press("Enter");await row(41).waitFor();await offPage();
  // Withdraw only the older task. The same 40 rows now form the complete list.
  await p.evaluate(async()=>{
    fixture.pages={first:{tasks:fixture.pages.first.tasks}};
    await home.refresh();
  });
  await side.getByText("This item is no longer available.",{exact:true}).waitFor();
  await button(side,"Back").press("Enter");
  assert.ok(await main.getByRole("heading",{name:"Tasks",exact:true}).evaluate(el=>el===document.activeElement));
  const calls=await p.evaluate(()=>fixture.calls),older="&before=1800000000%3A2";
  assert.ok(calls.every(c=>c.op==="channel-list"&&c.body==null));
  assert.deepEqual(calls.map(c=>c.query),[older,"",older,"",""]);
});


// Passive directory and public task metadata only. Never activate a channel,
// member, task card, send, download or preview operation under test.
async function passiveDirectory(t,width,long=false){
  const p=await mount(t,width);
  if(long){
    await p.setViewportSize({width,height:480});
    await p.evaluate(async()=>{
      for(let id=3;id<=45;id++)fixture.info.channels.push({id,title:"Lesson "+id,revision:1,latest:0,updated_at:0});
      await home.refresh();
    });
  }
  await menu(p,width);
  // Opening the compact directory restores the masthead. Its ResizeObserver
  // updates --ph-top on a later frame; do not position a reader against a
  // transient pane while the header is still settling.
  await p.waitForFunction(()=>{
    const root=document.querySelector("#participant-home"),pane=document.querySelector(".ph-list");
    const header=document.querySelector("body > header"),r=pane.getBoundingClientRect();
    const top=Math.ceil(root.getBoundingClientRect().top+scrollY);
    const fitted=root.style.getPropertyValue("--ph-top")===top+"px";
    const mark=JSON.stringify([top,r.top,r.bottom,pane.clientHeight,header.getBoundingClientRect().height]);
    const previous=window.directoryLayout;
    window.directoryLayout={mark,frames:previous?.mark===mark?previous.frames+1:1};
    return fitted&&r.height>0&&header.getClientRects().length&&window.directoryLayout.frames>=3;
  });
  return p;
}
async function directoryGeometry(p,selector){return p.locator(selector).evaluate(el=>{
  const list=document.querySelector(".ph-list"),r=el.getBoundingClientRect(),b=list.getBoundingClientRect();
  return {focused:document.activeElement===el,scroll:list.scrollTop,top:r.top,bottom:r.bottom,
    paneTop:b.top+list.clientTop,paneBottom:b.top+list.clientTop+list.clientHeight,height:innerHeight};
});}
async function noParticipantWrites(p){assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>!['channel-list','channel-read'].includes(c.op))),[]);}
for(const width of [320,1180])test("Participant workspace · removed focused directory entry returns to visible safe search at "+width,async t=>{
  const p=await passiveDirectory(t,width),row=p.locator('[data-anchor="channel:2"]');await row.focus();
  const before=await directoryGeometry(p,'[data-anchor="channel:2"]');assert.ok(before.focused&&before.top>=before.paneTop&&before.bottom<=before.paneBottom,JSON.stringify(before));
  await p.evaluate(async()=>{fixture.info.channels.splice(1,1);await home.refresh();});
  await row.waitFor({state:"detached"});const search=p.getByRole("searchbox");
  assert.ok(await search.isVisible());await noParticipantWrites(p);
  const after=await search.evaluate(el=>({focus:el===document.activeElement,tag:document.activeElement.tagName,top:el.getBoundingClientRect().top,bottom:el.getBoundingClientRect().bottom,height:innerHeight}));
  assert.ok(after.focus&&after.top>=0&&after.bottom<=after.height,JSON.stringify({before,after}));
});
for(const width of [320,1180])test("Participant workspace · still-current formerly visible directory row remains visible after reorder at "+width,async t=>{
  const p=await passiveDirectory(t,width,true),selector='[data-anchor="channel:20"]',row=p.locator(selector);
  await row.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
  const before=await directoryGeometry(p,selector);assert.ok(before.focused&&before.top>=before.paneTop&&before.bottom<=before.paneBottom&&before.scroll>0,JSON.stringify(before));
  await p.evaluate(async()=>{const at=fixture.info.channels.findIndex(c=>c.id===20);fixture.info.channels.push(fixture.info.channels.splice(at,1)[0]);await home.refresh();});
  const after=await directoryGeometry(p,selector);await noParticipantWrites(p);
  assert.ok(after.focused&&after.top>=after.paneTop&&after.bottom<=after.paneBottom,JSON.stringify({before,after}));
});
for(const width of [320,1180])test("Participant workspace · deliberate offscreen directory focus and scroll survives a passive update at "+width,async t=>{
  const p=await passiveDirectory(t,width,true),selector='[data-anchor="channel:20"]',row=p.locator(selector);
  await row.focus();await p.locator(".ph-list").evaluate(el=>el.scrollTop=0);
  const before=await directoryGeometry(p,selector);assert.ok(before.focused&&before.top>before.paneBottom&&before.scroll===0,JSON.stringify(before));
  await p.evaluate(async()=>{fixture.info.channels.find(c=>c.id===21).title="Changed lesson caption";await home.refresh();});
  const after=await directoryGeometry(p,selector);await noParticipantWrites(p);
  assert.ok(after.focused&&after.scroll===before.scroll&&after.top>after.paneBottom,JSON.stringify({before,after}));
});
for(const width of [320,1180])for(const mode of ["same","removed"])test("Participant workspace · public task focus "+mode+" during ordinary read at "+width,async t=>{
  const p=await passiveDirectory(t,width);await p.locator('[data-anchor="tasks"]').press("Enter");
  const row=p.locator('.ph-main [data-anchor="task:peer:3"]');await row.waitFor();await row.focus();
  const before=await row.evaluate(el=>({focus:el===document.activeElement,top:el.getBoundingClientRect().top,bottom:el.getBoundingClientRect().bottom,h:innerHeight}));
  assert.ok(before.focus&&before.top>=0&&before.bottom<=before.h,JSON.stringify(before));
  await p.evaluate(async mode=>{if(mode==="same")fixture.info.tasks[1].title="Updated title for unrelated task";else fixture.info.tasks.shift();await home.refresh();},mode);
  if(mode==="same")await p.getByText("Updated title for unrelated task",{exact:true}).waitFor();else await row.waitFor({state:"detached"});
  const after=await p.evaluate(()=>{const a=document.activeElement,r=a.getBoundingClientRect();return {tag:a.tagName,cls:a.className,id:a.id,anchor:a.dataset.anchor||"",top:r.top,bottom:r.bottom,h:innerHeight};});
  await noParticipantWrites(p);
  assert.ok((mode==="same"?after.anchor==="task:peer:3":after.id==="ph-current")&&after.top>=0&&after.bottom<=after.h,JSON.stringify({before,after}));
});
for(const width of [320,1180])test("Participant workspace · newer deliberate search focus survives a changed directory read at "+width,async t=>{
  const p=await passiveDirectory(t,width),row=p.locator('[data-anchor="channel:2"]');await row.focus();
  await p.evaluate(async()=>{fixture.info.channels.splice(1,1);const reading=home.refresh();document.querySelector('.ph-search input').focus();await reading;});
  await row.waitFor({state:"detached"});assert.ok(await p.getByRole("searchbox").evaluate(el=>el===document.activeElement));await noParticipantWrites(p);
});
for(const width of [320,1180])test("Participant workspace · removed deliberately clipped directory row preserves scroll at "+width,async t=>{
  const p=await passiveDirectory(t,width,true),selector='[data-anchor="channel:20"]',row=p.locator(selector);
  await row.focus();await row.evaluate(el=>{
    const list=document.querySelector(".ph-list"),r=el.getBoundingClientRect(),b=list.getBoundingClientRect();
    list.scrollTop+=r.top-(b.bottom-8);
  });
  const before=await directoryGeometry(p,selector);assert.ok(before.focused&&before.scroll>50&&before.top<before.paneBottom&&before.bottom>before.paneBottom,JSON.stringify(before));
  await p.evaluate(async()=>{fixture.info.channels.splice(fixture.info.channels.findIndex(c=>c.id===20),1);await home.refresh();});
  await row.waitFor({state:"detached"});const search=p.getByRole("searchbox");assert.ok(await search.evaluate(el=>el===document.activeElement));
  const after=await p.locator(".ph-list").evaluate(el=>el.scrollTop);assert.equal(after,before.scroll,JSON.stringify({before,after}));await noParticipantWrites(p);
});
async function passiveTaskDirectory(t,width,mouse=false){
  const p=await mount(t,width,undefined,{mouse});await p.setViewportSize({width,height:480});
  await p.evaluate(async()=>{
    fixture.info.tasks=Array.from({length:20},(_,i)=>({key:"peer:"+(i+1),title:"Lesson "+(i+1)+" reading notes",state:"open",workers:[],links:[]}));
    await home.refresh();
  });
  await menu(p,width);await p.locator('[data-anchor="tasks"]').press("Enter");return p;
}
async function taskGeometry(p,selector){return p.locator(selector).evaluate(el=>{
  const pane=document.querySelector(".ph-main .ph-content"),r=el.getBoundingClientRect(),b=pane.getBoundingClientRect();
  return {focused:document.activeElement===el,scroll:pane.scrollTop,top:r.top,bottom:r.bottom,
    paneTop:b.top+pane.clientTop,paneBottom:b.top+pane.clientTop+pane.clientHeight,height:innerHeight};
});}
for(const width of [320,1180])test("Participant workspace · moved visible same task remains keyboard visible after read at "+width,async t=>{
  const p=await passiveTaskDirectory(t,width),selector='.ph-main [data-anchor="task:peer:10"]',row=p.locator(selector);
  await row.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
  const before=await taskGeometry(p,selector);assert.ok(before.focused&&before.scroll>50&&before.top>=before.paneTop&&before.bottom<=Math.min(before.paneBottom,before.height),JSON.stringify(before));
  await p.evaluate(async()=>{fixture.info.tasks.push(fixture.info.tasks.splice(9,1)[0]);await home.refresh();});
  const after=await taskGeometry(p,selector);assert.ok(after.focused&&after.top>=after.paneTop&&after.bottom<=Math.min(after.paneBottom,after.height),JSON.stringify({before,after}));await noParticipantWrites(p);
});
for(const width of [320,1180])for(const mode of ["same","removed"])test("Participant workspace · "+mode+" deliberately clipped task preserves pane scroll at "+width,async t=>{
  const p=await passiveTaskDirectory(t,width),selector='.ph-main [data-anchor="task:peer:10"]',row=p.locator(selector);
  await row.focus();await row.evaluate(el=>{
    const pane=document.querySelector(".ph-main .ph-content"),r=el.getBoundingClientRect(),b=pane.getBoundingClientRect();
    pane.scrollTop+=r.top-b.top+r.height/2;
  });
  const before=await taskGeometry(p,selector);assert.ok(before.focused&&before.scroll>50&&before.top<before.paneTop&&before.bottom>before.paneTop,JSON.stringify(before));
  await p.evaluate(async mode=>{if(mode==="same")fixture.info.tasks[15].title="Changed unrelated lesson";else fixture.info.tasks.splice(9,1);await home.refresh();},mode);
  if(mode==="same")await p.getByText("Changed unrelated lesson",{exact:true}).waitFor();else await row.waitFor({state:"detached"});
  const after=await taskGeometry(p,mode==="same"?selector:"#ph-current");
  assert.ok(after.focused&&after.scroll===before.scroll&&(mode!=="same"||after.top<after.paneTop&&after.bottom>after.paneTop),JSON.stringify({before,after}));
  await noParticipantWrites(p);
});
for(const width of [320,1180])test("Participant workspace · delayed stale directory read cannot repaint newer focus at "+width,async t=>{
  const p=await passiveDirectory(t,width),row=p.locator('[data-anchor="channel:2"]');await row.focus();
  await p.evaluate(()=>{fixture.oldRow=fixture.info.channels.splice(1,1)[0];fixture.holdDirectory=true;fixture.oldRead=home.refresh();});
  await p.waitForFunction(()=>fixture.releaseDirectory);
  await p.evaluate(async()=>{fixture.info.channels.splice(1,0,fixture.oldRow);await home.refresh();});
  assert.ok(await row.evaluate(el=>el===document.activeElement));const search=p.getByRole("searchbox");await search.focus();
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.oldRead;});
  assert.ok(await row.isVisible());assert.ok(await search.evaluate(el=>el===document.activeElement));await noParticipantWrites(p);
});
for(const width of [320,1180])test("Participant workspace · deliberate outside focus during delayed metadata read remains current at "+width,async t=>{
  const p=await passiveTaskDirectory(t,width),row=p.locator('.ph-main [data-anchor="task:peer:10"]');await row.focus();
  await p.evaluate(()=>{fixture.info.tasks[15].title="Current changed lesson";fixture.holdDirectory=true;fixture.oldRead=home.refresh();});
  await p.waitForFunction(()=>fixture.releaseDirectory);const outside=p.locator(".ph-main");await outside.focus();
  assert.ok(await outside.isVisible()&&await outside.evaluate(el=>el===document.activeElement));
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.oldRead;});
  await p.getByText("Current changed lesson",{exact:true}).waitFor({state:"attached"});assert.ok(await outside.evaluate(el=>el===document.activeElement));
  await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["tasks","person"])test("Pass116 diagnostic · Older passive paging retains keyboard context in "+mode+" at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{fixture.pages={
  first:{tasks:[{key:"peer:3",title:"Current public note",workers:["ana"],state:"open"}],before:"10"},
  "10":{tasks:[{key:"peer:8",title:"Earlier public note",workers:["ana"],state:"open"}],before:""}
 };await home.refresh();});
 await menu(p,width);
 if(mode==="tasks")await p.locator('[data-anchor="tasks"]').press("Enter");
 else await p.locator('[data-anchor="member:ana"]').press("Enter");
 const pane=p.locator(mode==="tasks"?".ph-main":".ph-side"),older=pane.getByRole("button",{name:"Older tasks",exact:true});
 await older.focus();assert.ok(await older.evaluate(el=>el===document.activeElement));
 await older.press("Enter");await pane.getByText("Earlier public note",{exact:true}).waitFor();
 const after=await pane.evaluate(el=>{const a=document.activeElement,r=a.getBoundingClientRect();return {owned:el.contains(a),tag:a.tagName,text:a.textContent,visible:r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth};});
 assert.ok(after.owned&&after.visible,JSON.stringify(after));
 assert.ok(await p.evaluate(()=>fixture.calls.every(r=>["channel-list","channel-read"].includes(r.op))));
});
for(const width of [320,1180])test("Pass116 diagnostic · successive passive public Tasks refreshes retain exact row and fallback heading at "+width,async t=>{
 const p=await mount(t,width);await menu(p,width);await p.locator('[data-anchor="tasks"]').press("Enter");
 const target=p.locator('.ph-main [data-anchor="task:peer:3"]');await target.focus();const original=await target.elementHandle();
 await p.evaluate(async()=>{fixture.info.tasks[1].title="Updated unrelated record";await home.refresh();});
 assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
 await p.evaluate(async()=>{fixture.info.tasks[1].state="working";await home.refresh();});
 assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
 await p.evaluate(async()=>{fixture.info.tasks.shift();await home.refresh();});
 const heading=p.locator("#ph-current");assert.ok(await heading.evaluate(el=>el===document.activeElement));const first=await heading.elementHandle();
 await p.evaluate(async()=>{fixture.info.tasks[0].title="Another changed record";await home.refresh();});
 assert.ok(await first.evaluate(el=>el.isConnected&&el===document.activeElement));
 assert.ok(await p.evaluate(()=>fixture.calls.every(r=>["channel-list","channel-read"].includes(r.op))));
});

for(const width of [320,1180])for(const mode of ["tasks","person"])test("Pass116 diagnostic · delayed Older read respects newer deliberate outside focus in "+mode+" at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{fixture.pages={
  first:{tasks:[{key:"peer:3",title:"Current public note",workers:["ana"],state:"open"}],before:"10"},
  "10":{tasks:[{key:"peer:8",title:"Earlier public note",workers:["ana"],state:"open"}],before:""}
 };await home.refresh();});
 await menu(p,width);if(mode==="tasks")await p.locator('[data-anchor="tasks"]').press("Enter");else await p.locator('[data-anchor="member:ana"]').press("Enter");
 const pane=p.locator(mode==="tasks"?".ph-main":".ph-side"),older=pane.getByRole("button",{name:"Older tasks",exact:true});
 await p.evaluate(()=>{fixture.holdDirectory=true;});await older.focus();await older.press("Enter");
 await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 const outside=width<500?pane.getByRole("button",{name:mode==="tasks"?"Workspace":"Back",exact:true}):p.getByRole("searchbox");await outside.focus();
 assert.ok(await outside.evaluate(el=>el===document.activeElement));
 await p.evaluate(()=>fixture.releaseDirectory());await pane.getByText("Earlier public note",{exact:true}).waitFor();
 assert.ok(await outside.evaluate(el=>el===document.activeElement));
 assert.ok(await p.evaluate(()=>fixture.calls.every(r=>["channel-list","channel-read"].includes(r.op))));
});

for(const [width,zone,offset,hours] of [[320,"UTC",0,[12,13]],[1280,"UTC",0,[12,13]],
  [320,"America/Los_Angeles",-8,[12,23]],[1280,"Asia/Tokyo",9,[1,13]]])test(
  "Pass34 passive participant history separates same weekday and date in different years at "+width+" "+zone,async t=>{
  const p=await mount(t,width,zone),at=(year,day,hour)=>Date.UTC(year,0,day,hour-offset)/1000;
  const samples=[
    {id:101,member_id:"ana",created_at:at(2018,1,hours[0]),body:"Earlier educational note."},
    {id:102,member_id:"kai",created_at:at(2018,1,hours[1]),body:"Same earlier date."},
    {id:103,member_id:"ana",created_at:at(2024,1,hours[0]),body:"A separate later learning note."},
    {id:104,member_id:"kai",created_at:at(2024,1,hours[1]),body:"Same later date."},
    {id:105,member_id:"ana",created_at:at(2024,2,hours[0]),body:"The following day."}
  ];
  if(offset)assert.notEqual(new Date(samples[0].created_at*1000).getUTCDate(),new Date(samples[1].created_at*1000).getUTCDate());
  await p.evaluate(async rows=>{
    fixture.messages[1]=rows.map(row=>({...row,kind:"group"}));
    const group=fixture.info.channels.find(c=>c.id===1);
    group.latest=rows.at(-1).id;group.updated_at=rows.at(-1).created_at;
    fixture.calls.length=0;await home.refresh("chat");
  },samples);
  const feed=p.locator(".ph-main .ph-feed");
  await feed.getByText(samples.at(-1).body,{exact:true}).waitFor();
  // Navigation controls in the log are separate from dated history.
  const reading=()=>feed.locator(":scope > .ph-day, :scope > [data-message]").evaluateAll(rows=>
    rows.map(row=>row.matches(".ph-day")?{day:row.textContent}:
      {id:Number(row.dataset.message),time:row.querySelector("time").dateTime}));
  const report=await reading();
  const labels=await p.evaluate(rows=>{
    const format=new Intl.DateTimeFormat([],{weekday:"short",month:"short",day:"numeric",year:"numeric"});
    return [0,2,4].map(index=>format.format(rows[index].created_at*1000));
  },samples);
  const times=samples.map(row=>({id:row.id,time:new Date(row.created_at*1000).toISOString()}));
  assert.deepEqual(report.filter(row=>row.id),times);
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(r=>r.op)),["channel-list","channel-read"]);
  await fits(p);
  const author=feed.locator('[data-message="101"] .ph-author');
  await author.focus();const retained=await author.elementHandle();
  assert.ok(await retained.evaluate(el=>el===document.activeElement));
  await p.evaluate(async()=>{
    fixture.messages[1].at(-1).body="An updated following-day note.";
    fixture.info.channels.find(c=>c.id===1).updated_at++;
    await home.refresh("chat");
  });
  await feed.getByText("An updated following-day note.",{exact:true}).waitFor();
  assert.ok(await retained.evaluate(el=>el.isConnected&&el===document.activeElement));
  assert.deepEqual(await reading(),report);
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(r=>r.op)),["channel-list","channel-read","channel-list","channel-read"]);
  // Same local calendar dates share a heading even across a UTC date boundary.
  // Equal weekday/month/day strings in different years must stay distinct.
  assert.deepEqual(report,[{day:labels[0]},times[0],times[1],{day:labels[1]},times[2],times[3],{day:labels[2]},times[4]]);
});

for(const width of [320,568])test("Participant navigation · incoming posts keep the chosen message action at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height:180}),main=p.locator(".ph-main"),editor=main.locator("textarea");
  const copy="I can check the inbound schedule.";
  await editor.click();await p.keyboard.type(copy);
  const chosen=main.locator('[data-message="42"] '+(width===320?".message-more":".ph-author"));
  for(let i=0;i<5&&!await chosen.evaluate(e=>e===document.activeElement);i++)await nextAction(p,true);
  const check=()=>chosen.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js");
    await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
    const {rect,full}=elementPlacement(el);
    return el===document.activeElement&&el.matches(":focus-visible")&&full&&
      el.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2));
  });
  assert.ok(await check());
  for(const id of [43,44]){
    await p.evaluate(async id=>{
      fixture.add(1,id,"ana","The crossing moved to the other terminal. Check the next shuttle before the meeting.");
      await home.refresh("chat");
    },id);
    await main.locator('[data-message="'+id+'"]').waitFor();
    assert.ok(await check());
  }
  await p.keyboard.press("Enter");
  if(width===320){
    await main.locator('[data-message="42"] .message-actions .ph-reply').press("Enter");
    await p.locator(".ph-side textarea").waitFor();
    assert.match(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read").at(-1).query),/&root=42\b/);
  }else await p.locator(".ph-side").getByText("Kai Lee",{exact:true}).first().waitFor();
  await p.keyboard.press("Enter");await editor.waitFor();
  assert.equal(await editor.inputValue(),copy);await noParticipantWrites(p);
});

for(const away of [false,true])test("Participant navigation · a new post "+(away?"respects Home":"follows the latest message while drafting"),async t=>{
  const p=await mount(t,568,"UTC",{height:180}),main=p.locator(".ph-main"),editor=main.locator("textarea");
  const feed=main.locator(".ph-feed"),reply=feed.locator('[data-message="42"] .message-more');
  await editor.fill("Check the names");
  if(away){
    for(let i=0;i<5&&!await reply.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
    assert.ok(await reply.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Home");
    await p.waitForFunction(()=>document.querySelector(".ph-main .ph-feed").scrollTop===0);
  }
  await p.evaluate(async()=>{
    fixture.add(1,43,"ana","I have the tickets.");
    await home.refresh("chat");
  });
  await feed.locator('[data-message="43"]').waitFor();
  const distance=await feed.evaluate(el=>[el.scrollTop,el.scrollHeight-el.scrollTop-el.clientHeight]);
  if(away){
    assert.equal(distance[0],0);
    assert.ok(await reply.evaluate(async el=>el===document.activeElement&&!(await import("/ui.js")).elementPlacement(el)?.visible));
  }else{
    assert.ok(distance[1]<1);
    assert.ok(await editor.evaluate(el=>el===document.activeElement));
  }
  assert.equal(await editor.inputValue(),"Check the names");await noParticipantWrites(p);
});

test("Participant navigation · the first reply keeps its thread and a retired message parks on the feed",async t=>{
  const p=await mount(t,320,"UTC",{height:180}),main=p.locator(".ph-main"),editor=main.locator("textarea");
  const more=main.locator('[data-message="42"] .message-more'),action=main.locator('[data-message="42"] .ph-reply');
  await editor.fill("Check this on Monday");
  for(let i=0;i<5&&!await more.evaluate(e=>e===document.activeElement);i++)await nextAction(p,true);
  assert.ok(await more.evaluate(e=>e===document.activeElement));
  await p.keyboard.press("Enter");await action.focus();
  assert.ok(await action.evaluate(e=>e===document.activeElement));
  await p.evaluate(async()=>{
    fixture.add(1,43,"ana","I can help.",42);
    await home.refresh("chat");
  });
  assert.equal(await action.textContent(),"1 reply");
  assert.ok(await action.evaluate(async e=>e===document.activeElement&&(await import("/ui.js")).elementPlacement(e).full));
  await p.evaluate(async()=>{
    for(let i=44;i<90;i++)fixture.add(1,i,"ana","Next update "+i);
    await home.refresh("chat");
  });
  assert.equal(await action.count(),0);
  assert.ok(await main.locator(".ph-feed").evaluate(e=>e===document.activeElement));
  await p.keyboard.press("Enter");
  assert.equal(await p.locator(".ph-side textarea").count(),0);
  assert.equal(await editor.inputValue(),"Check this on Monday");await noParticipantWrites(p);
});

test("Refreshing a 200-post feed retains unchanged rows and refreshes the changed discussion",async t=>{
  const p=await mount(t,1280);
  await p.evaluate(async()=>{
    for(let i=43;i<=200;i++)fixture.add(1,i,"ana","Build note "+i);
    await home.refresh("chat");
  });
  for(let i=0;i<4;i++)await button(p,"Earlier messages").click();
  const result=await p.evaluate(async()=>{
    const articles=()=>[...document.querySelectorAll(".ph-main article")];
    const rows=articles(),r=rows[50];
    r.scrollIntoView({block:"center"});
    const top=r.getBoundingClientRect().top;
    for(let i=201;i<=210;i++)fixture.add(1,i,"ana","Next item "+i);
    await home.refresh("chat");
    return [rows.length,articles().length,rows.filter(el=>!el.isConnected).length,r.getBoundingClientRect().top-top];
  });
  assert.deepEqual(result,[200,210,0,0]);
  await p.evaluate(async()=>{
    fixture.add(1,211,"ana","This one needs a follow-up",201);
    await home.refresh("chat");
  });
  assert.equal(await p.locator("[data-message='201'] .ph-reply").textContent(),"1 reply");
});

test("An earlier page already requested is recovered when the channel advances",async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{fixture.wait=true;});
  await button(p,"Earlier messages").click();
  await p.waitForFunction(()=>fixture.release);
  await p.evaluate(async()=>{
    fixture.add(1,43,"ana","A message after requesting history");
    await home.refresh("chat");
    fixture.release();
  });
  await p.waitForFunction(()=>!!document.querySelector("[data-message='43']"));
  assert.equal(await p.locator("[data-message='1']").count(),1);
  assert.equal(await p.locator("[data-message]").count(),43);
});

test("An earlier-page click during a delayed refresh uses the updated cursor once",async t=>{
  const p=await mount(t,1280);
  await p.evaluate(()=>{
    fixture.add(1,43,"ana","A message before requesting history");
    fixture.wait=true;
    fixture.fresh=home.refresh("chat");
  });
  await p.waitForFunction(()=>fixture.release);
  await button(p,"Earlier messages").click();
  await p.evaluate(async()=>{fixture.release();await fixture.fresh;});
  await p.waitForFunction(()=>!!document.querySelector("[data-message='1']"));
  assert.equal(await p.locator("[data-message]").count(),43);
  const earlier=await p.evaluate(()=>fixture.calls.filter(c=>c.query.includes("&before=")));
  assert.equal(earlier.length,1);
});

test("A delayed page cannot restore history from the previous channel stay",async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{fixture.wait=true;});
  await button(p,"Earlier messages").click();
  await p.waitForFunction(()=>fixture.release);
  await p.evaluate(async()=>{
    fixture.info.channels[0].revision++;
    fixture.messages[1].length=0;
    fixture.add(1,45,"kai","After rejoining");
    await home.refresh("chat");
    fixture.release();
  });
  await p.getByText("After rejoining").waitFor();
  assert.equal(await p.locator("[data-message]").count(),1);
  assert.equal(await p.locator("[data-message='1']").count(),0);
});

async function visualPost(p){
  await p.evaluate(async()=>{
    const f=fixture,canvas=document.createElement("canvas");
    canvas.width=160;canvas.height=90;
    const pen=canvas.getContext("2d");
    pen.fillStyle="#bee0cd";pen.fillRect(0,0,160,90);
    pen.fillStyle="#164639";pen.fillRect(20,22,102,8);pen.fillRect(20,40,63,8);pen.fillRect(20,58,88,8);
    f.bytes=canvas.toDataURL("image/jpeg").split(",")[1];
    const raw=Uint8Array.from(atob(f.bytes),ch=>ch.charCodeAt(0));
    const hash=await crypto.subtle.digest("SHA-256",raw);
    f.digest=Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,"0")).join("");
    f.owner=f.messages[1].find(m=>m.id===39);
    f.owner.previews=["image/png","video/mp4","image/webp","video/webm"].map((mime,slot)=>({mime,slot,preview:f.digest}));
    // Neither another author nor unsupported, malformed metadata can offer a preview.
    f.messages[1].at(-1).previews=f.owner.previews;
    f.messages[1][36].member_id="owner";
    f.messages[1][36].previews=[{slot:0,mime:"audio/wav",preview:f.digest},{slot:1,mime:"image/png",preview:"bad"}];
    f.info.channels[0].updated_at++;
    const create=URL.createObjectURL.bind(URL),revoke=URL.revokeObjectURL.bind(URL);
    f.urls=new Set();
    URL.createObjectURL=blob=>{const url=create(blob);f.urls.add(url);return url;};
    URL.revokeObjectURL=url=>{f.urls.delete(url);revoke(url);};
    await home.refresh("chat");
  });
}
const previewCalls=p=>p.evaluate(()=>fixture.calls.filter(x=>x.op==="channel-preview").map(x=>x.body));
const urls=p=>p.evaluate(()=>fixture.urls.size);

for(const width of [320,390,1280]){
  test("Channel and thread offer owner images and video stills only on demand at "+width,async t=>{
    const p=await mount(t,width);await visualPost(p);
    const row=p.locator(".ph-main [data-message='39']");
    assert.equal(await p.locator(".ph-preview").count(),4);
    assert.deepEqual(await previewCalls(p),[]);
    await button(row,"Video still 2 of 4 · Message #39").click();
    await row.locator("img").waitFor();
    await fits(p);
    const digest=await p.evaluate(()=>fixture.digest);
    assert.deepEqual(await previewCalls(p),[{group_id:1,event:39,slot:1,preview:digest}]);
    assert.match(await row.locator("img").getAttribute("alt"),/Video still/);
    assert.match(await row.locator("img").getAttribute("src"),/^blob:/);
    assert.equal(await p.locator("#participant-home audio,#participant-home video,#participant-home [download]").count(),0);
    await button(row,"Image 1 of 4 · Message #39").click();
    await row.getByRole("img",{name:"Image preview 1 of 4"}).waitFor();
    assert.equal(await urls(p),1);
    await (await participantMenu(row)).locator(".ph-reply").click();
    const root=p.locator(".ph-side [data-message='39']");
    await button(root,"Image 3 of 4 · Message #39").click();
    await root.locator("img").waitFor();
    assert.equal(await urls(p),1);
    await fits(p);
    await p.evaluate(async()=>{fixture.owner.previews=[];await home.refresh("chat");});
    assert.equal(await urls(p),0);
    assert.equal(await p.locator(".ph-frame img").count(),0);
    assert.equal((await previewCalls(p)).length,3);
  });
}

test("A refreshed attachment from an older page is checked without downloading more bytes",async t=>{
  const p=await mount(t,1280);await visualPost(p);
  const row=p.locator("[data-message='39']");
  await button(row,"Video still 2 of 4 · Message #39").click();
  await row.locator("img").waitFor();
  await p.evaluate(async()=>{
    for(let j=0;j<5;j++){
      for(let i=0;i<10;i++)fixture.add(1,43+j*10+i,"kai","Ship checklist");
      await home.refresh("chat");
    }
  });
  assert.equal(await urls(p),1);
  await p.evaluate(async()=>{fixture.owner.previews.splice(1,1);await home.refresh("chat");});
  assert.equal(await urls(p),0);
  assert.equal((await previewCalls(p)).length,1);
  assert.equal(await row.locator("img").count(),0);
  assert.equal(await p.evaluate(()=>fixture.calls.at(-1).query),"&member=group:1&before=40");
});

for(const change of ["switch","membership","expiry","logout"]){
  test("Ignore an unresolved preview after "+change,async t=>{
    const p=await mount(t,1280);await visualPost(p);
    await p.evaluate(()=>{fixture.delayPreview=true;});
    await button(p,"Image 1 of 4 · Message #39").click();
    await p.waitForFunction(()=>fixture.finishPreview);
    if(change==="switch")await p.locator(".ph-nav").filter({hasText:"Design"}).click();
    await p.evaluate(async change=>{
      if(change==="membership"){fixture.info.channels[0].revision++;await home.refresh();}
      if(change==="expiry")fixture.auth.expires_at=0;
      if(change==="logout")fixture.logout();
      fixture.finishPreview();
    },change);
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    assert.equal(await urls(p),0);
    assert.equal(await p.locator(".ph-frame img").count(),0);
    assert.equal((await previewCalls(p)).length,1);
  });
}

test("A rotated preview retries only the selected image after a fresh tap",async t=>{
  const p=await mount(t,320,undefined,{height:641});await visualPost(p);
  const row=p.locator(".ph-main [data-message='39']");
  await p.evaluate(()=>{fixture.failedPreview=503;});
  await button(row,"Image 3 of 4 · Message #39").focus();await p.keyboard.down("Enter");
  const retry=button(row,"Try again · Image 3 of 4 · Message #39");await retry.waitFor();
  await p.setViewportSize({width:320,height:180});
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
  await p.evaluate(()=>{fixture.failedPreview=0;});
  await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  const target=await retry.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js"),{rect:r,full}=elementPlacement(el);
    const x=r.x+r.width/2,y=r.y+r.height/2;
    return {x,y,full,active:document.activeElement===el,hit:el.contains(document.elementFromPoint(x,y)),w:r.width,h:r.height};
  });
  assert.ok(target.active&&target.full&&target.hit&&target.w>=44&&target.h>=44,JSON.stringify(target));
  assert.equal((await previewCalls(p)).length,1);assert.equal(await urls(p),0);
  await p.touchscreen.tap(target.x,target.y);
  const picture=row.getByRole("img",{name:"Image preview 3 of 4"});await picture.waitFor();
  assert.ok(await picture.evaluate(el=>{
    const r=el.getBoundingClientRect();return el.naturalWidth===160&&document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===el;
  }));
  const calls=await previewCalls(p);
  assert.equal(calls.length,2);assert.equal(calls[0].slot,2);assert.deepEqual(calls[1],calls[0]);
  await p.keyboard.press("Enter");assert.equal(await urls(p),0);
});

test("Preview bytes must match the selected digest, fit the allowance and survive a fresh permission check",async t=>{
  const p=await mount(t,390);await visualPost(p);
  const row=p.locator(".ph-main [data-message='39']");
  const open=button(row,"Image 1 of 4 · Message #39");
  await p.evaluate(()=>{fixture.good=fixture.bytes;fixture.bytes=fixture.good.slice(0,40)+"AA"+fixture.good.slice(42);});
  await open.click();
  await row.getByText("Couldn’t load this preview.",{exact:false}).waitFor();
  assert.equal(await urls(p),0);
  const retry=button(row,"Try again · Image 1 of 4 · Message #39");
  await p.evaluate(()=>{fixture.bytes="A".repeat(65540);});
  await retry.click();
  await row.getByText("Couldn’t load this preview.",{exact:false}).waitFor();
  assert.equal(await urls(p),0);
  await p.evaluate(()=>{fixture.bytes=fixture.good;fixture.failedPreview=409;});
  await retry.click();
  await row.getByText("This preview is no longer available.").waitFor();
  assert.equal(await open.count(),0);assert.equal(await retry.count(),0);
  assert.equal(await urls(p),0);
});

test("Expiry clears an already decoded JPEG without another poll",async t=>{
  const p=await mount(t,390);await p.clock.install();await visualPost(p);
  await p.evaluate(()=>{fixture.auth.expires_at=(Date.now()+5000)/1000;});
  await button(p,"Image 1 of 4 · Message #39").click();
  await p.locator(".ph-frame img").waitFor();
  assert.equal(await urls(p),1);
  await p.clock.fastForward(6000);
  assert.equal(await urls(p),0);
  assert.equal(await p.locator(".ph-frame img").count(),0);
});

test("A superseded JPEG cannot replace the user's selection, even through a new reply",async t=>{
  const p=await mount(t,390);await visualPost(p);
  const row=p.locator(".ph-main [data-message='39']");
  await p.evaluate(()=>{fixture.delayPreview=true;});
  await button(row,"Video still 2 of 4 · Message #39").click();
  await p.waitForFunction(()=>fixture.finishPreview);
  await p.evaluate(()=>{fixture.delayPreview=false;});
  await button(row,"Image 1 of 4 · Message #39").click();
  const picture=row.getByRole("img",{name:"Image preview 1 of 4"});
  await picture.waitFor();
  const src=await picture.getAttribute("src");
  await p.evaluate(async()=>{
    fixture.finishPreview();
    fixture.add(1,43,"kai","New reply about the image",39);
    await home.refresh("chat");
  });
  assert.equal(await picture.getAttribute("src"),src);
  assert.equal(await urls(p),1);
  assert.equal((await previewCalls(p)).length,2);
  await button(row,"Image 1 of 4 · Message #39").click();
  assert.equal(await urls(p),0);
});

test("Removed metadata cancels an unresolved image even with no new post or membership change",async t=>{
  const p=await mount(t,1280);await visualPost(p);
  await p.evaluate(()=>{fixture.delayPreview=true;});
  await button(p,"Video still 4 of 4 · Message #39").click();
  await p.waitForFunction(()=>fixture.finishPreview);
  await p.evaluate(async()=>{
    fixture.owner.previews.pop();
    await home.refresh("all");
    fixture.finishPreview();
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  });
  assert.equal(await urls(p),0);
  assert.equal(await p.locator(".ph-frame img").count(),0);
  assert.equal(await button(p,"Video still 4 of 4 · Message #39").count(),0);
  assert.equal((await previewCalls(p)).length,1);
});

for(const width of [320,390,1320])test("Guest identity, audience and message controls at "+width,async t=>{
  const p=await mount(t,width),main=p.locator(".ph-main"),post=main.locator("[data-message='42']");
  await main.getByText("4 members · Studio channel").waitFor();
  await main.getByText("Visible to channel members").waitFor();
  const face=post.locator(".post-face");
  assert.equal(await face.textContent(),"KL");
  assert.equal(await face.getAttribute("aria-hidden"),"true");
  await post.locator(".ph-author").click();
  const profile=p.locator(".ph-side .ph-head");
  assert.equal(await profile.locator(".post-face").getAttribute("data-hue"),await face.getAttribute("data-hue"));
  assert.equal(await profile.locator("small").textContent(),"Agent · Coordinator");
  await button(p,"Back").click();
  const reply=(await participantMenu(post)).getByRole("menuitem",{name:"Reply to Kai Lee · Message #42",exact:true});
  await reply.focus();
  assert.equal(await reply.evaluate(el=>getComputedStyle(el).opacity),"1");
  await reply.press("Enter");
  await typed(p,"Reply in thread").fill("An unsent reply");
  const send=button(p.locator(".ph-side"),"Send message");
  const icon=await send.locator("svg").boundingBox(),box=await send.boundingBox();
  for(const [a,d] of [["x","width"],["y","height"]])
    assert.ok(Math.abs(icon[a]+icon[d]/2-box[a]-box[d]/2)<1);
  await fits(p);await button(p,"Back").click();
  await menu(p,width);
  assert.ok(await button(p,"Sign out").isVisible());
  await p.getByText("Channel guest",{exact:true}).waitFor();
  assert.equal(await p.locator(".ph-identity .post-face").textContent(),"MW");
  assert.equal(await p.getByText(/Knowledge|Direct messages/).count(),0);
  assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-read","channel-list"].includes(c.op))));
});

for(const [width,height,scale,forced] of [[320,340,1,false],[568,320,1,false],[1180,340,1,false],[320,340,2,false],[568,320,2,false],[1180,340,2,false],[320,220,2,true],[568,220,2,true],[1180,340,2,true]])test("Pass54 passive public channel names remain readable at "+width+"x"+height+" text="+scale+" forced="+forced,async t=>{
  const p=await mount(t,width,undefined,{height,passiveDirectory:true});
  if(forced)await p.emulateMedia({forcedColors:"active"});
  const titles=["Fictional educational reading and comparison of public reference notes","Références éducatives et étude des exemples — María Fernández","公开教育参考资料的阅读和比较 — fictional reading notes","Reading room"];
  await p.evaluate(async titles=>{
    fixture.info.channels=titles.map((title,i)=>({id:20+i,title,revision:1,latest:0,updated_at:0}));
    await home.refresh("work");
  },titles);
  await menu(p,width);
  const sidebar=p.locator(".ph-sidebar"),list=sidebar.locator(".ph-list"),channels=list.locator("[data-anchor^='channel:']");
  assert.equal(await channels.count(),titles.length);
  if(scale===2)await sidebar.evaluate(el=>{const nodes=[el,...el.querySelectorAll(".ph-list,.ph-nav,.ph-nav *,.ph-label,.ph-identity,.ph-identity *")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));});
  const evidence=[];
  await sidebar.getByRole("searchbox").focus();await nextAction(p);
  assert.ok(await list.locator("[data-anchor=tasks]").evaluate(e=>e===document.activeElement));
  for(const [i,title] of titles.entries()){
    const row=channels.nth(i);await nextAction(p);
    const actual=await row.evaluate(el=>{
      const list=el.closest(".ph-list"),sidebar=list.closest(".ph-sidebar");
      const bounds=n=>{const b=n.getBoundingClientRect(),top=b.top+n.clientTop;return {top,bottom:top+n.clientHeight}};
      const visibleBounds=()=>{const a=bounds(list),b=bounds(sidebar);return {top:Math.max(0,a.top,b.top),bottom:Math.min(innerHeight,a.bottom,b.bottom)};};
      const fields=[];
      const [hash,title]=el.querySelectorAll(":scope>span");
      const rects=target=>{const r=new Range();r.selectNodeContents(target);return [...r.getClientRects()];};
      const hashBox=hash.getBoundingClientRect();
      const titleBox=title.getBoundingClientRect();
      const geometry={hashWidth:hashBox.width,hashGlyph:rects(hash).map(r=>[r.left,r.right,r.top,r.bottom]),titleGlyph:rects(title).map(r=>[r.left,r.right,r.top,r.bottom]),titleStart:titleBox.left};
      const noOverlap=rects(hash).every(a=>rects(title).every(b=>a.right<=b.left||b.right<=a.left||a.bottom<=b.top||b.bottom<=a.top));
      for(const target of el.querySelectorAll(":scope>span")){
        const text=target.firstChild,range=new Range();range.selectNodeContents(target);const pieces=()=>[...range.getClientRects()].filter(r=>r.width&&r.height);
        const within=pieces().every(r=>{const x=target.getBoundingClientRect();return r.left>=x.left-.5&&r.right<=x.right+.5&&r.top>=x.top-.5&&r.bottom<=x.bottom+.5;});
        const splits=[...text.data.matchAll(/[A-Za-zÀ-ÿ]+/g)].filter(m=>{const r=new Range();r.setStart(text,m.index);r.setEnd(text,m.index+m[0].length);return r.getClientRects().length>1;}).map(m=>m[0]);
        const hit=[];
        for(let j=0;j<pieces().length;j++){
          for(const pane of [list,sidebar]){
            const q=pieces()[j],b=bounds(pane),d=q.top<b.top?Math.floor(q.top-b.top):q.bottom>b.bottom?Math.ceil(q.bottom-b.bottom):0;
            if(d)pane.scrollBy({top:d,behavior:"instant"});
          }
          const q=pieces()[j],b=visibleBounds();if(q.top<b.top||q.bottom>b.bottom)window.scrollBy({top:q.top<b.top?Math.floor(q.top-b.top):Math.ceil(q.bottom-b.bottom),behavior:"instant"});
          const r=pieces()[j],v=visibleBounds();hit.push(r.top>=v.top-.5&&r.bottom<=v.bottom+.5&&r.left>=0&&r.right<=innerWidth&&target.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)));
        }
        fields.push({text:target.textContent,within,splits,hit,color:getComputedStyle(target).color});
      }
      return {fields,noOverlap,geometry,focus:el===document.activeElement&&el.matches(":focus-visible"),horizontal:list.scrollWidth<=list.clientWidth+1&&sidebar.scrollWidth<=sidebar.clientWidth+1&&document.documentElement.scrollWidth<=innerWidth};
    });
    assert.deepEqual(actual.fields.map(x=>x.text),["#",title]);evidence.push(actual);
    assert.ok(Math.abs(actual.geometry.hashWidth-(scale===2?26:19))<.6,JSON.stringify(actual.geometry));
    if(scale===1&&title==="Reading room"){
      const [left]=actual.geometry.hashGlyph,[right]=actual.geometry.titleGlyph;
      assert.ok(left[2]<right[3]&&right[2]<left[3]&&left[1]<right[0],"Short ordinary channel marker and title stay on the same row");
    }
    if(process.env.STUDIO_PASS54_CAPTURE&&i===0)await row.screenshot({path:"/tmp/studio-perf-pass54-fixed-"+width+"-"+height+"-text"+scale+"-"+forced+".png"});
  }
  if(process.env.STUDIO_PASS54_CAPTURE)console.log("PASS54 channel labels "+JSON.stringify({width,height,scale,forced,evidence}));
  assert.ok(evidence.every(e=>e.focus&&e.horizontal&&e.noOverlap&&e.fields.every((f,i)=>(i===0||f.within)&&f.splits.length===0&&f.hit.length>0&&f.hit.every(Boolean))),JSON.stringify(evidence));
  assert.ok((await p.evaluate(()=>fixture.calls)).every(c=>c.op==="channel-list"));
});

test("A long channel name keeps the full audience label and a single-line empty composer",async t=>{
  const p=await mount(t,320),room="Release engineering — mobile builds and cold start review";
  await p.evaluate(async title=>{fixture.info.channels[0].title=title;await home.refresh();},room);
  const draft=typed(p,"Message #"+room);
  await draft.waitFor();
  assert.ok(await draft.evaluate(el=>el.scrollHeight<=el.clientHeight+1&&el.clientHeight<=44));
  await draft.fill("First line\nSecond line");
  assert.ok(await draft.evaluate(el=>el.clientHeight>44));
  await fits(p);
});

test("A slow guest preview clears on dismissal without losing the draft",async t=>{
  const p=await mount(t,320);await visualPost(p);
  await p.clock.install();await p.clock.pauseAt(new Date(Date.now()+3000));
  await p.evaluate(()=>fixture.delayPreview=true);
  const draft=typed(p,"Message #Release planning"),toggle=button(p,"Image 1 of 4 · Message #39");
  await draft.fill("An unsent idea");await toggle.click();
  await p.waitForFunction(()=>!!fixture.finishPreview);
  await p.clock.fastForward(1999);
  assert.equal(await p.locator(".ph-frame .still-loading").count(),0);
  await p.clock.fastForward(1);assert.ok(await p.isVisible(".ph-frame .still-loading"));
  await toggle.click();await p.evaluate(()=>fixture.finishPreview());await fits(p);
  assert.equal(await p.locator(".ph-frame .still-loading,.ph-frame img").count(),0);
  assert.equal(await urls(p),0);assert.equal(await draft.inputValue(),"An unsent idea");
});

for(const width of [320,1180])test("Public task detail never renders private commitment attribution at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   fixture.info.tasks[0].commitments=[{member:"ana",state:"changes",reviewer:"kai",at:1800000040,
     body:"Nonpublic reviewer note"}];
   await home.refresh();
 });
 await menu(p,width);await p.locator(".ph-list .ph-nav").filter({hasText:"Tasks"}).click();
 await p.locator(".ph-main .ph-task").first().click();
 const detail=p.locator(".ph-side");
 await detail.getByText("Task members",{exact:true}).waitFor();
 assert.match(await detail.innerText(),/Ana Cruz/);
 assert.doesNotMatch(await detail.innerText(),/Reviewed by|Handoff from|Nonpublic reviewer note|Participation/);
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>c.op==="channel-list"||c.op==="channel-read")));
 await fits(p);
});

for(const width of [320,1180])for(const input of ["Space","pointer"])for(const changed of [false,true])
for(const view of ["directory","member","tasks"])
test("Participant workspace · held pager "+view+" "+input+" "+(changed?"new":"same")+" path at "+width,async t=>{
 const p=await mount(t,width,undefined,{mouse:true});
 await p.evaluate(async()=>{fixture.pages={
  first:{tasks:[{key:"peer:3",title:"Current public note",workers:["ana"],state:"open"}],before:"10"},
  "10":{tasks:[{key:"peer:8",title:"Earlier public note",workers:["ana"],state:"open"}],before:""},
  "20":{tasks:[{key:"peer:9",title:"Another public note",workers:["ana"],state:"open"}],before:""}
 };await home.refresh();});
 await menu(p,width);
 if(view==="tasks")await p.locator('.ph-nav[data-anchor="tasks"]').press("Enter");
 if(view==="directory")await p.getByRole("searchbox").fill("public note");
 if(view==="member")await p.locator('[data-anchor="member:ana"]').press("Enter");
 const list=p.locator(view==="directory"?".ph-list":view==="member"?".ph-side":".ph-main");
 const older=list.getByRole("button",{name:"Older tasks",exact:true});
 await older.focus();
 const original=await older.elementHandle();
 const point=await older.evaluate(el=>{const r=el.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2];});
 const key=await older.getAttribute('data-page-key');
 assert.ok(await older.evaluate((el,pt)=>el.contains(document.elementFromPoint(...pt)),point));
 if(input==="Space")await p.keyboard.down("Space");
 else{await p.mouse.move(...point);await p.mouse.down();}
 await p.evaluate(async change=>{
  fixture.pages.first.tasks[0].title="Updated public note";
  if(change)fixture.pages.first.before="20";
  await home.refresh();fixture.calls.length=0;
 },changed);
 await list.getByText("Updated public note",{exact:true}).waitFor();
 assert.equal(await older.getAttribute('data-page-key')===key,!changed);
 const result=await original.evaluate((el,pt)=>({connected:el.isConnected,focused:el===document.activeElement,under:el.contains(document.elementFromPoint(...pt))}),point);
 if(input==="Space")await p.keyboard.up("Space");else await p.mouse.up();
 const calls=await p.evaluate(()=>fixture.calls.filter(row=>row.op==="channel-list"));
 assert.deepEqual(calls,changed?[]:[{op:"channel-list",body:null,query:"&before=10"}],JSON.stringify({result,calls}));
 assert.equal(result.connected,!changed);
 if(!changed)await list.getByText("Earlier public note",{exact:true}).waitFor();
 await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant workspace · filtered directory Older read retains keyboard context at "+width,async t=>{
 const p=await passiveDirectory(t,width);
 await p.evaluate(async()=>{fixture.pages={
  first:{tasks:[{key:"peer:3",title:"Current public note",workers:["ana"],state:"open"}],before:"10"},
  "10":{tasks:[{key:"peer:8",title:"Earlier public note",workers:["ana"],state:"open"}],before:""}
 };await home.refresh();});
 const search=p.getByRole("searchbox");await search.fill("public note");
 const list=p.locator(".ph-list"),older=list.getByRole("button",{name:"Older tasks",exact:true});await older.focus();
 const before=await older.evaluate(el=>{const r=el.getBoundingClientRect(),pane=el.closest(".ph-list"),b=pane.getBoundingClientRect();return {focus:el===document.activeElement,visible:r.top>=Math.max(0,b.top+pane.clientTop)&&r.bottom<=Math.min(innerHeight,b.top+pane.clientTop+pane.clientHeight)};});
 assert.ok(before.focus&&before.visible,JSON.stringify(before));
 await p.evaluate(()=>fixture.calls.length=0);await older.press("Enter");await list.getByText("Earlier public note",{exact:true}).waitFor();
 const after=await search.evaluate(el=>{const r=el.getBoundingClientRect();return {focus:el===document.activeElement,tag:document.activeElement.tagName,visible:r.top>=0&&r.bottom<=innerHeight};});
 assert.ok(after.focus&&after.visible,JSON.stringify({before,after}));assert.equal(await p.evaluate(()=>fixture.calls.filter(r=>r.op==="channel-list").length),1);await noParticipantWrites(p);
});

for(const [width,height,mode] of [
  [320,340,"retry"],[568,300,"poll"],[390,485,"move"],[1180,650,"retry"],
  [1180,650,"tasks"],[390,485,"person"]
])test("Participant workspace · failed page recovery with "+mode+" at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height,passiveDirectory:true});
  await p.evaluate(async()=>{
    fixture.pages={first:{before:"old:1"},"old:1":{before:null,
      tasks:[{key:"reading-2",title:"Older learning map",state:"open",workers:["reader-0"],links:[]}]}};
    await home.refresh();fixture.calls.length=0;fixture.directoryError=503;
  });
  const directory=mode!=="tasks"&&mode!=="person",search=p.getByRole("searchbox");
  if(mode!=="tasks")await menu(p,width);
  if(mode==="person")await p.locator('[data-anchor="member:reader-0"]').press("Enter");
  const pane=p.locator(directory?".ph-list":mode==="tasks"?".ph-main":".ph-side");
  const older=button(pane,"Older tasks"),retry=button(p,"Try again");
  const focused=async el=>el===document.activeElement&&(await import("/ui.js")).elementPlacement(el)?.full;
  if(directory){await search.fill("learning");await nextAction(p);}
  else await older.focus();
  await older.evaluate(el=>el.scrollIntoView({block:"nearest",behavior:"instant"}));
  assert.ok(await older.evaluate(focused));
  await p.keyboard.press("Enter");await retry.waitFor();
  assert.ok(await older.evaluate(focused));
  if(width<500)for(const control of [older,retry]){
    const bounds=await control.boundingBox();
    assert.ok(bounds?.height>=44&&bounds.width>=44,JSON.stringify(bounds));
  }
  if(directory){
    for(let i=0;i<6&&!await retry.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
  }else await retry.focus();
  assert.ok(await retry.evaluate(focused));
  if(mode==="poll"){
    const original=await retry.elementHandle();
    await p.evaluate(()=>home.refresh());
    assert.ok(await original.evaluate(focused));
  }
  await p.evaluate(()=>{fixture.directoryError=null;fixture.holdDirectory=true;});
  if(mode==="poll")await p.evaluate(()=>{fixture.pending=home.refresh();});
  else await p.keyboard.press("Enter");
  await p.waitForFunction(()=>fixture.releaseDirectory);
  const outside=button(p,"Sign out");
  if(mode==="move")await outside.focus();
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
  await pane.getByText("Older learning map",{exact:true}).waitFor();
  const target=mode==="move"?outside:directory?search:pane.locator(".ph-heading h2");
  assert.ok(await target.evaluate(focused));
  if(directory)assert.equal(await search.inputValue(),"learning");
  assert.deepEqual(await p.evaluate(()=>fixture.calls),Array(mode==="poll"?3:2).fill({op:"channel-list",body:null,query:"&before=old%3A1"}));
});

for(const width of [320,1180])for(const mode of ["visible","offscreen"])test("Participant workspace · filtered directory retained pager preserves "+mode+" reader intent at "+width,async t=>{
 const p=await passiveDirectory(t,width);await p.setViewportSize({width,height:460});
 await p.evaluate(async()=>{fixture.pages={first:{tasks:Array.from({length:30},(_,i)=>({key:"peer:"+(i+10),title:"Public note "+i,state:"open",workers:["ana"]})),before:"10"}};await home.refresh();});
 const search=p.getByRole("searchbox");await search.fill("public note");
 const list=p.locator(".ph-list"),older=list.getByRole("button",{name:"Older tasks",exact:true});
 await older.focus();
 if(mode==="offscreen")await list.evaluate(el=>el.scrollTop=0);
 const geometry=el=>{const r=el.getBoundingClientRect(),pane=el.closest(".ph-list"),b=pane.getBoundingClientRect();return {focus:el===document.activeElement,y:pane.scrollTop,top:r.top,bottom:r.bottom,paneTop:b.top+pane.clientTop,paneBottom:b.top+pane.clientTop+pane.clientHeight};};
 const before=await older.evaluate(geometry);
 assert.ok(before.focus&&(mode==="offscreen"?before.top>=before.paneBottom:before.top>=before.paneTop&&before.bottom<=before.paneBottom),JSON.stringify(before));
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.pages.first.tasks[29].title="Public note updated";await home.refresh();});
 const after=await older.evaluate(geometry);
 assert.ok(after.focus&&(mode==="offscreen"?after.y===before.y&&after.top>=after.paneBottom:after.top>=after.paneTop&&after.bottom<=after.paneBottom),JSON.stringify({before,after}));
 assert.equal(await p.evaluate(()=>fixture.calls.filter(r=>r.op==="channel-list").length),1);await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant workspace · delayed filtered directory Older read respects newer search focus at "+width,async t=>{
 const p=await passiveDirectory(t,width);
 await p.evaluate(async()=>{fixture.pages={
  first:{tasks:[{key:"peer:3",title:"Current public note",workers:["ana"],state:"open"}],before:"10"},
  "10":{tasks:[{key:"peer:8",title:"Earlier public note",workers:["ana"],state:"open"}],before:""}
 };await home.refresh();});
 const search=p.getByRole("searchbox");await search.fill("public note");const older=p.locator(".ph-list").getByRole("button",{name:"Older tasks",exact:true});
 await p.evaluate(()=>{fixture.calls.length=0;fixture.holdDirectory=true;});await older.focus();await older.press("Enter");await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 await search.focus();await search.evaluate(el=>el.setSelectionRange(1,4,"backward"));assert.ok(await search.evaluate(el=>el===document.activeElement));
 await p.evaluate(()=>fixture.releaseDirectory());await p.locator(".ph-list").getByText("Earlier public note",{exact:true}).waitFor();
 assert.deepEqual(await search.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection,el===document.activeElement]),["public note",1,4,"backward",true]);
 assert.equal(await p.evaluate(()=>fixture.calls.filter(r=>r.op==="channel-list").length),1);await noParticipantWrites(p);
});

for(const [width,height,scale] of [
  [320,760,1],[568,760,1],[1180,760,1],[320,340,1],[568,320,1],[1180,340,1],
  [320,760,2],[568,760,2],[1180,760,2],[320,340,2],[568,320,2],[1180,340,2],
  [320,220,2],[568,220,2],[1180,220,2]
])test("Pass40 passive participant directory stays readable at "+width+"x"+height+" text="+scale,async t=>{
  const p=await mount(t,width,undefined,{height,passiveDirectory:true});
  await menu(p,width);
  const sidebar=p.locator(".ph-sidebar"),list=sidebar.locator(".ph-list"),search=sidebar.getByRole("searchbox");
  if(scale===2)await sidebar.evaluate(el=>{
    const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
    nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));
  });
  assert.equal(await sidebar.locator(".ph-identity strong").textContent(),"María Fernanda García de la Cruz");
  assert.equal(await sidebar.locator(".ph-identity small").textContent(),"Workspace viewer");
  // Every ordinary directory row is keyboard-reachable, without opening
  // any member, task, channel, or contacting a service.
  await search.focus();await nextAction(p);
  assert.ok(await list.locator("[data-anchor=tasks]").evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
  const members=list.locator(".ph-member");
  assert.equal(await members.count(),6);
  for(const member of await members.all()){
    await nextAction(p);assert.ok(await member.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
  }
  const last=members.last();
  assert.equal(await last.locator("strong").textContent(),"Salma Hassan");
  assert.equal(await last.locator("small").textContent(),"Educational reviewer");
  const actual=await last.evaluate(el=>{
    const list=el.closest(".ph-list"),sidebar=list.closest(".ph-sidebar"),space=sidebar.closest(".ph-space");
    const bounds=container=>{const r=container.getBoundingClientRect(),top=r.top+container.clientTop;
      return {top,bottom:top+container.clientHeight};};
    const visible=()=>{const l=bounds(list),s=bounds(sidebar),p=space.getBoundingClientRect();
      return {top:Math.max(0,l.top,s.top,p.top),bottom:Math.min(innerHeight,l.bottom,s.bottom,p.bottom)};};
    const unreadable=[];let total=0;
    for(const target of el.querySelectorAll(".ph-text>strong,.ph-text>small")){
      const range=document.createRange();range.selectNodeContents(target);
      const pieces=()=>[...range.getClientRects()].filter(r=>r.width&&r.height);
      for(let i=0;i<pieces().length;i++){
        total++;
        for(const container of [list,sidebar]){
          const r=pieces()[i],b=bounds(container),delta=r.top<b.top?Math.floor(r.top-b.top):r.bottom>b.bottom?Math.ceil(r.bottom-b.bottom):0;
          if(delta)container.scrollBy({top:delta,behavior:"instant"});
        }
        const r=pieces()[i],delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
        if(delta)scrollBy({top:delta,behavior:"instant"});
        const after=pieces()[i],b=visible(),hit=target.contains(document.elementFromPoint((after.left+after.right)/2,(after.top+after.bottom)/2));
        if(after.top<b.top-.5||after.bottom>b.bottom+.5||!hit)unreadable.push({text:target.textContent,rect:after.toJSON(),clip:b,hit});
      }
    }
    const hit=el.getBoundingClientRect(),b=visible(),top=Math.max(hit.top,b.top),bottom=Math.min(hit.bottom,b.bottom);
    return {focused:el===document.activeElement,hit:bottom>top&&el.contains(document.elementFromPoint((hit.left+hit.right)/2,(top+bottom)/2)),
      total,unreadable,listHeight:list.clientHeight,listOverflow:list.scrollWidth-list.clientWidth,
      sidebarHeight:sidebar.clientHeight,sidebarScroll:sidebar.scrollHeight,sidebarOverflow:sidebar.scrollWidth-sidebar.clientWidth,
      pageOverflow:document.documentElement.scrollWidth-innerWidth};
  });
  assert.ok(actual.focused&&actual.hit&&actual.total>0&&actual.unreadable.length===0&&
    actual.listOverflow<=1&&actual.sidebarOverflow<=1&&actual.pageOverflow===0,JSON.stringify(actual));
  // The directory retains its search and mobile Back control after reading.
  await search.focus();const searchHit=await search.evaluate(el=>{
    const r=el.getBoundingClientRect();return el===document.activeElement&&r.top>=0&&r.bottom<=innerHeight&&
      el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
  });
  assert.ok(searchHit);
  if(width<751){
    await nextAction(p,true);
    const back=sidebar.getByRole("button",{name:"Back to workspace",exact:true});
    assert.ok(await back.evaluate(el=>{
      const r=el.getBoundingClientRect();return el===document.activeElement&&r.top>=0&&r.bottom<=innerHeight&&
        el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }));
  }
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});

for(const [width,height] of [[320,220],[568,220],[1180,220],[320,340],[1180,340],[320,760],[1180,760]])
test("Pass40 passive participant directory wheel reaches the last readable role at "+width+"x"+height,async t=>{
  const p=await mount(t,width,undefined,{height,passiveDirectory:true,mouse:true});
  await menu(p,width);
  const sidebar=p.locator(".ph-sidebar");
  await sidebar.evaluate(el=>{
    const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
    nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));
  });
  const metrics=()=>sidebar.evaluate(el=>{
    const list=el.querySelector(".ph-list"),last=list.querySelector(".ph-member:last-child"),role=last.querySelector("small");
    const b=list.getBoundingClientRect(),s=el.getBoundingClientRect(),space=el.closest(".ph-space").getBoundingClientRect();
    const range=document.createRange();range.selectNodeContents(role);
    const lines=[...range.getClientRects()].filter(r=>r.width&&r.height);
    const visible={top:Math.max(0,b.top,s.top,space.top),bottom:Math.min(innerHeight,b.bottom,s.bottom,space.bottom)};
    return {page:scrollY,pageMax:document.documentElement.scrollHeight-innerHeight,
      outer:el.scrollTop,outerMax:el.scrollHeight-el.clientHeight,
      inner:list.scrollTop,innerMax:list.scrollHeight-list.clientHeight,
      role:role.textContent,lines:lines.length,
      hit:lines.length>0&&lines.every(r=>r.top>=visible.top-.5&&r.bottom<=visible.bottom+.5&&
        role.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)))};
  });
  const initial=await metrics();assert.equal(initial.role,"Educational reviewer");
  const x=Math.min(100,width/2),y=height-35;
  assert.ok(await sidebar.evaluate((el,{x,y})=>el.contains(document.elementFromPoint(x,y)),{x,y}));
  await p.mouse.move(x,y);
  let actual=initial;
  // Deliberately use trusted wheel input, not a programmatic scroll. On a
  // short screen the outer sidebar and the page must both be reachable.
  for(let i=0;i<12&&!actual.hit;i++){
    const prior=actual;
    await p.mouse.wheel(0,360);
    await p.waitForFunction(previous=>{
      const sidebar=document.querySelector(".ph-sidebar"),list=sidebar.querySelector(".ph-list");
      return scrollY!==previous.page||sidebar.scrollTop!==previous.outer||list.scrollTop!==previous.inner;
    },prior,{timeout:2500});
    // Wait until this wheel's scroll movement settles before another input.
    assert.ok(await p.evaluate(async()=>{
      const sample=()=>[scrollY,document.querySelector(".ph-sidebar").scrollTop,document.querySelector(".ph-list").scrollTop].join(",");
      let prior=sample(),stable=0;
      for(let frames=0;stable<3&&frames<90;frames++){
        await new Promise(requestAnimationFrame);const current=sample();stable=current===prior?stable+1:0;prior=current;
      }
      return stable===3;
    }));
    actual=await metrics();
  }
  assert.ok(actual.hit&&actual.inner>0&&actual.lines>0,JSON.stringify({initial,actual}));
  if(height<=340)assert.ok(actual.outer>0&&(!actual.pageMax||actual.page>0),JSON.stringify({initial,actual}));
  else assert.equal(actual.outer+actual.page,0);
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
});

for(const width of [320,1180])test("Pass50 passive avatar initials retain complete fictional graphemes at "+width,async t=>{
  const cases=[
    ["Ada Lovelace","AL"],["Longsingleword","LO"],["Élodie Martin","ÉM"],["E\u0301lodie Martin","E\u0301M"],
    ["किरण शर्मा","किश"],["กำแพง ใจดี","กำใ"],["👩🏽‍🔬 Lab","👩🏽‍🔬L"],["🇨🇦 Reader","🇨🇦R"],
    ["李小龍","李小"],["ß Example","SS"],["👩🏽‍🔬","👩🏽‍🔬"],["🇨🇦","🇨🇦"]
  ];
  const p=await mount(t,width,undefined,{height:760,passiveDirectory:cases.map(([name])=>name)});
  await menu(p,width);
  const members=p.locator(".ph-list .ph-member");assert.equal(await members.count(),cases.length);
  const observed=[];
  for(const [i,[name,expected]] of cases.entries()){
    const row=members.nth(i),face=row.locator(".ph-face");
    await row.scrollIntoViewIfNeeded();
    const actual=await face.evaluate(el=>{
      const range=new Range();range.selectNodeContents(el);
      const box=el.getBoundingClientRect(),pieces=[...range.getClientRects()].filter(r=>r.width&&r.height);
      return {text:el.textContent,within:pieces.length>0&&pieces.every(r=>r.left>=box.left-.5&&r.right<=box.right+.5&&r.top>=box.top-.5&&r.bottom<=box.bottom+.5&&el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)))};
    });
    assert.equal(await row.locator("strong").textContent(),name);
    observed.push({name,expected,...actual});
  }
  console.log("PASS50 initials "+JSON.stringify(observed));
  assert.deepEqual(observed.map(x=>x.text),cases.map(x=>x[1]));
  assert.ok(observed.every(x=>x.within),JSON.stringify(observed));
  const legacy=await p.evaluate(async()=>{
    const {avatarInitials}=await import("/ui.js");
    const normal=[avatarInitials(""),avatarInitials("  "),avatarInitials("ß Example")];
    const segmenter=Intl.Segmenter;
    try{
      Intl.Segmenter=undefined;
      const old=await import("/ui.js?initials-fallback");
      return {normal,fallback:["E\u0301lodie Martin","👩🏽‍🔬 Lab","Ada Lovelace","李小龍","","ß Example"].map(old.avatarInitials)};
    }finally{Intl.Segmenter=segmenter;}
  });
  assert.deepEqual(legacy,{normal:["","","SS"],fallback:["EM","👩L","AL","李小","","SS"]});
  assert.ok((await p.evaluate(()=>fixture.calls)).every(c=>c.op==="channel-list"));
});

async function checkNavigationFocus(target){
  const state=await target.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js"),placement=elementPlacement(el),r=placement?.rect;
    const hit=y=>el.contains(document.elementFromPoint(r.x+r.width/2,y));
    return {active:el===document.activeElement,keyboard:el.matches(":focus-visible"),full:placement?.full,
      top:r?.top,bottom:r?.bottom,hit:r&&hit(r.top+1)&&hit(r.bottom-1),
      sized:r&&(!matchMedia("(any-pointer:coarse)").matches||r.width>=44&&r.height>=44)};
  });
  assert.ok(state.active&&state.keyboard&&state.full&&state.hit&&state.sized,JSON.stringify(state));
}

for(const width of [320,1180])for(const move of [false,true])
test("Participant portrait · rename and loss of editing "+(move?"respects newer focus":"keeps keyboard context")+" at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height:340}),search=p.getByRole("searchbox");
  await p.evaluate(async()=>{fixture.info.portrait="";await home.refresh();});
  await menu(p,width);await search.focus();await nextAction(p,true);
  if(width===320)await nextAction(p,true);
  const edit=await button(p,"Change your portrait").elementHandle();
  await checkNavigationFocus(edit);
  await p.evaluate(async()=>{fixture.info.name="Mónica Díaz";await home.refresh();});
  assert.equal(await edit.textContent(),"MD");await checkNavigationFocus(edit);
  await p.keyboard.press("Enter");await p.locator(".portrait-picker").waitFor();
  await p.evaluate(async()=>{fixture.info.name="Renée Soto";await home.refresh();});
  await p.keyboard.press("Escape");await p.locator(".portrait-picker").waitFor({state:"hidden"});
  assert.equal(await edit.textContent(),"RS");await checkNavigationFocus(edit);
  const other=width===320?button(p,"Back to workspace"):p.locator(".ph-main textarea");
  if(move)await other.focus();
  await p.evaluate(async()=>{delete fixture.info.portrait;await home.refresh();});
  assert.equal(await p.locator(".portrait-self").count(),0);
  assert.equal(await p.locator(".ph-identity strong").textContent(),"Renée Soto");
  assert.ok(await (move?other:search).evaluate(el=>el===document.activeElement));
  await noParticipantWrites(p);
});

for(const move of [false,true])test("Participant navigation · first channel read keeps "+(move?"new focus":"Workspace"),async t=>{
  const p=await mount(t,320,"UTC",{height:240});
  await button(p,"Workspace").press("Enter");
  await p.evaluate(()=>fixture.wait=true);
  await p.locator('.ph-nav[data-anchor="channel:2"]').press("Enter");
  await p.waitForFunction(()=>fixture.release);
  await nextAction(p);
  const workspace=await button(p,"Workspace").elementHandle();
  await checkNavigationFocus(workspace);
  if(move)await nextAction(p);
  await p.evaluate(()=>fixture.release());
  await p.locator(".ph-main .ph-people").waitFor();
  if(move)assert.ok(await p.locator(".ph-main .ph-feed").evaluate(el=>el===document.activeElement));
  else{
    await checkNavigationFocus(workspace);
    await p.keyboard.press("Enter");
    const back=await button(p,"Back to workspace").elementHandle();
    await p.evaluate(async()=>{fixture.info.members[0].name="Mónica Díaz";await home.refresh();});
    await checkNavigationFocus(back);
    await p.keyboard.press("Enter");
    await checkNavigationFocus(workspace);
  }
  await noParticipantWrites(p);
});

for(const [width,action] of [[320,"Workspace"],[390,"People"],[568,"Workspace"],[1180,"People"]])
test("Participant navigation · a member rename keeps "+action+" at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height:width===568?300:340});
  const workspace=action==="Workspace";
  await p.locator(".ph-main .ph-feed").focus();await nextAction(p,true);
  if(workspace)await nextAction(p,true);
  const control=await (workspace?button(p,"Workspace"):p.locator(".ph-main .ph-people")).elementHandle();
  await checkNavigationFocus(control);
  await p.evaluate(async()=>{fixture.info.members[0].name="Mónica Díaz";await home.refresh();});
  await checkNavigationFocus(control);
  await p.keyboard.press("Enter");
  const pane=p.locator(workspace?".ph-sidebar":".ph-side");
  await pane.getByText("Mónica Díaz",{exact:true}).waitFor();
  await checkNavigationFocus(button(pane,workspace?"Back to workspace":"Back"));
  await noParticipantWrites(p);
});

for(const mode of ["Workspace","Back to workspace","access"])
test("Participant navigation · a disappearing header action leaves a safe heading, "+mode,async t=>{
  const p=await mount(t,320,"UTC",{height:240});
  await p.locator(".ph-main .ph-feed").focus();await nextAction(p,true);
  if(mode==="access"){
    await checkNavigationFocus(p.locator(".ph-main .ph-people"));
    await p.evaluate(async()=>{fixture.info.channels.shift();await home.refresh();});
  }else{
    await nextAction(p,true);
    if(mode==="Back to workspace")await p.keyboard.press("Enter");
    await checkNavigationFocus(button(p,mode));
    await p.setViewportSize({width:1180,height:340});
  }
  await p.waitForFunction(()=>document.activeElement.id==="ph-current");
  const title=p.locator("#ph-current");
  assert.equal(await title.textContent(),mode==="access"?"# Design":"# Release planning");
  await p.keyboard.press("Enter");
  assert.ok(await title.evaluate(el=>el===document.activeElement));
  assert.ok(await p.locator(".ph-side").isHidden());await noParticipantWrites(p);
});

for(const [width,height,mode] of [
  [320,180,"immediate"],[320,180,"held"],[390,640,"tap"],[1180,610,"held"],
  [320,180,"move"],[1180,680,"move"],[320,240,"scroll"],[320,180,"move and scroll"],
  [320,180,"move while holding Tab"],[320,180,"move while holding Tab and rotate"],[320,180,"move while holding Tab and scroll"],
  [320,180,"retry"],[320,240,"refused"],[320,180,"lost access"],[320,180,"move then lose access"],
  [1180,610,"move then lose access"]
])test("Participant navigation · Back during a membership check, "+mode+" at "+width,async t=>{
  const p=await mount(t,width,"UTC",{height}),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  const draft=main.locator("textarea"),title=main.locator("#ph-current"),feed=main.locator(".ph-feed");
  const held=mode!=="immediate",move=mode.startsWith("move"),lost=mode.includes("access");
  const holding=mode.includes("holding Tab");
  const active=el=>el===document.activeElement;
  const visibleFocus=async el=>{
    const {elementPlacement}=await import("/ui.js");
    return el===document.activeElement&&elementPlacement(el)?.full;
  };
  await draft.fill("Travel date?");
  await main.locator('[data-message="40"] .ph-reply').press("Enter");
  await side.locator("textarea").waitFor();
  await p.evaluate(async held=>{
    const f=fixture;
    f.calls.length=0;f.people.push(f.joined);f.info.channels[0].revision++;
    // Both panes read together on desktop. A hidden channel waits for Back.
    if(held&&innerWidth>750){f.wait=true;f.pending=home.refresh();}
    else{await home.refresh();f.wait=held;}
  },held);
  if(width>750)await p.waitForFunction(()=>fixture.release);
  await checkNavigationFocus(button(side,"Back"));
  if(mode==="held"&&width===320)await p.evaluate(()=>scrollTo(0,61));
  if(mode==="tap")await button(side,"Back").tap();
  else await p.keyboard.press("Enter");
  let top;
  if(held){
    await p.waitForFunction(()=>fixture.release);
    assert.ok(await title.evaluate(visibleFocus));
    assert.ok(await draft.isHidden());assert.equal(await main.locator(".ph-people").count(),0);
    if(move){
      if(holding)await p.keyboard.down("Tab");
      else await nextAction(p);
      assert.ok(await feed.evaluate(active));
    }
    if(mode.includes("rotate"))await p.setViewportSize({width:568,height:240});
    if(mode.includes("scroll"))top=await p.evaluate(()=>{scrollTo(0,73);return scrollY;});
    if(lost)await p.evaluate(async()=>{fixture.info.channels.shift();await home.refresh();});
    await p.evaluate(async mode=>{
      fixture.channelError=mode==="retry"?503:mode==="refused"?403:null;
      fixture.release();await fixture.pending;
    },mode);
  }
  if(mode==="retry"||mode==="refused"){
    const retry=button(main,"Try again");
    if(mode==="retry")await retry.waitFor();
    else await main.getByText("This conversation is no longer available.").waitFor();
    assert.ok(await title.evaluate(visibleFocus));assert.ok(await draft.isHidden());
    assert.equal(await main.locator("[data-message],.ph-people").count(),0);
    await p.evaluate(()=>fixture.channelError=null);
    if(mode==="retry"){
      await nextAction(p);assert.ok(await retry.evaluate(active));await p.keyboard.press("Enter");
    }else await p.evaluate(()=>home.refresh());
  }
  await main.locator(".ph-people").waitFor();
  if(holding){
    if(top===undefined)assert.ok(await feed.evaluate(visibleFocus));
    await p.keyboard.up("Tab");
  }
  await p.evaluate(()=>home.refresh());
  assert.equal(await title.textContent(),lost?"# Design":"# Release planning");
  assert.equal(await draft.inputValue(),lost?"":"Travel date?");
  assert.equal(await button(main,width<=750?"Review":"Confirm recipients").isVisible(),!lost);
  if(lost)assert.equal(await button(main,"Confirm recipients").count(),0);
  if(!lost)assert.ok(await button(main,"Send message").isDisabled());
  const current=move&&!lost||mode==="retry"?feed:title;
  if(top!==undefined){
    assert.ok(top>0);assert.equal(await p.evaluate(()=>scrollY),top);assert.ok(await current.evaluate(active));
  }else{
    assert.ok(await current.evaluate(visibleFocus));
    if(current===title){
      await p.keyboard.press("Enter");assert.ok(await title.evaluate(active));
      await nextAction(p);await checkNavigationFocus(main.locator(".ph-people"));
    }
  }
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&c.query==="&member=group:1").length),
    mode==="retry"||mode==="refused"?2:1);
  await noParticipantWrites(p);
});

for(const resize of [false,true])
test("Participant navigation · Back keeps the "+(resize?"refusal visible after resizing":"loading status visible during Tab"),async t=>{
  const p=await mount(t,resize?390:320,"UTC",{height:resize?640:180}),main=p.locator(".ph-main");
  const feed=main.locator(".ph-feed"),note=main.locator(".ph-chat > .ph-notice");
  const checkNotice=async text=>{
    await main.getByText(text,{exact:true}).waitFor();
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)))));
    assert.ok(await note.evaluate(async el=>{
      const {elementPlacement}=await import("/ui.js");
      return elementPlacement(el)?.full&&el.scrollHeight<=el.clientHeight;
    }));
    assert.ok(await feed.evaluate(async el=>el===document.activeElement&&(await import("/ui.js")).elementPlacement(el)?.visible));
  };
  await main.locator("textarea").fill("Arrival time?");
  await main.locator('[data-message="40"] .ph-reply').press("Enter");
  await p.locator(".ph-side textarea").waitFor();
  await p.evaluate(async()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    await home.refresh();fixture.wait=true;
  });
  if(!resize)await p.clock.install();
  await p.keyboard.press("Enter");await p.waitForFunction(()=>fixture.release);
  if(resize)await note.evaluate(el=>{el.style.font="28px/1.5 monospace";});
  // Back already returns to the pending feed. Traverse from its actual
  // preceding keyboard stop before testing a held forward Tab landing.
  assert.ok(await feed.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Shift+Tab");
  assert.ok(await button(main,"Workspace").evaluate(el=>el===document.activeElement));
  await p.keyboard.down("Tab");
  await checkNotice("Loading messages…");
  if(!resize){
    // The longer label can push the focused list below the screen
    // even when the label itself still fits.
    await p.setViewportSize({width:390,height:640});
    await note.evaluate(el=>{el.style.font="28px/1.5 monospace";});
    await p.setViewportSize({width:320,height:170});
    await p.clock.fastForward(2100);
    await checkNotice("Still loading messages…");
  }
  await p.keyboard.up("Tab");
  await p.evaluate(()=>{fixture.channelError=409;fixture.release();});
  await checkNotice("This conversation is no longer available.");
  if(resize){
    await p.setViewportSize({width:320,height:180});
    await checkNotice("This conversation is no longer available.");
  }
  await p.evaluate(()=>{fixture.channelError=null;return home.refresh();});
  await checkNavigationFocus(feed);
  assert.equal(await main.locator("textarea").inputValue(),"Arrival time?");
  assert.ok(await button(main,"Send message").isDisabled());await noParticipantWrites(p);
});

for(const [code,scroll,large,painted] of [[503,false],[403,false],[409,true],[404,false,true],[409,true,false,true]])
test("Participant navigation · Back shows a failed read while Tab is held, "+code+(painted?" after paint":""),async t=>{
  const p=await mount(t,320,"UTC",{height:180}),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  const draft=main.locator("textarea"),feed=main.locator(".ph-feed");
  await draft.fill("What changed?");
  await main.locator('[data-message="40"] .ph-reply').press("Enter");
  await side.locator("textarea").waitFor();
  await p.evaluate(async()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    await home.refresh();fixture.wait=true;
  });
  await checkNavigationFocus(button(side,"Back"));
  await p.keyboard.press("Enter");await p.waitForFunction(()=>fixture.release);
  const active=el=>el===document.activeElement;
  // Back already focuses this feed; establish the real previous Tab stop.
  assert.ok(await feed.evaluate(active));
  await p.keyboard.press("Shift+Tab");
  assert.ok(await button(main,"Workspace").evaluate(active));
  await p.keyboard.down("Tab");
  assert.ok(await feed.evaluate(active));
  // Also scroll once the loading notice has been revealed. The edge of
  // Workspace can then be visible as the member count returns.
  if(painted)await p.evaluate(()=>new Promise(done=>requestAnimationFrame(done)));
  // Measure and scroll together. The first paint can move the page between browser calls.
  const top=scroll?await p.evaluate(()=>{const y=scrollY;scrollBy(0,-24);return y;}):null;
  if(large)await main.locator(".ph-chat > .ph-notice").evaluate(el=>{
    el.style.fontSize=2*parseFloat(getComputedStyle(el).fontSize)+"px";el.style.fontFamily="monospace";
  });
  await p.evaluate(code=>{fixture.channelError=code;fixture.release();},code);
  const notice=code===503?button(main,"Try again"):main.getByText("This conversation is no longer available.");
  await notice.waitFor();
  assert.ok(await feed.evaluate(active));
  if(scroll)assert.equal(await p.evaluate(()=>scrollY),top-24);
  else assert.ok(await notice.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect();
    return elementPlacement(el)?.full&&el.scrollHeight<=el.clientHeight&&
      el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  await p.keyboard.up("Tab");
  assert.ok(await draft.isHidden());assert.equal(await main.locator("[data-message],.ph-people").count(),0);
  await p.evaluate(()=>fixture.channelError=null);
  if(code===503){
    await nextAction(p,true);await checkNavigationFocus(notice);await p.keyboard.press("Enter");
  }else await p.evaluate(()=>home.refresh());
  await draft.waitFor();assert.equal(await draft.inputValue(),"What changed?");
  assert.ok(await button(main,"Review").isVisible());assert.ok(await button(main,"Send message").isDisabled());
  if(scroll){
    assert.equal(await p.evaluate(()=>scrollY),top-24);
    if(painted)assert.ok(await feed.evaluate(async(el,y)=>{
      await new Promise(done=>requestAnimationFrame(done));
      return el===document.activeElement&&scrollY===y;
    },top-24));
  }else await checkNavigationFocus(feed);
  await noParticipantWrites(p);
});

for(const activate of [false,true])
test("Participant navigation · Back after scrolling from Try again, "+(activate?"explicit retry":"passive refresh"),async t=>{
  const p=await mount(t,320,"UTC",{height:180}),main=p.locator(".ph-main");
  const draft=main.locator("textarea"),feed=main.locator(".ph-feed"),retry=button(main,"Try again");
  await draft.fill("When do we meet?");
  await main.locator('[data-message="40"] .ph-reply').press("Enter");
  await p.locator(".ph-side textarea").waitFor();
  await p.evaluate(async()=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    await home.refresh();fixture.wait=true;
  });
  await p.keyboard.press("Enter");await p.waitForFunction(()=>fixture.release);
  await nextAction(p);
  await p.evaluate(()=>{fixture.channelError=503;fixture.release();});
  await retry.waitFor();await nextAction(p,true);await checkNavigationFocus(retry);
  assert.ok(await p.evaluate(()=>{
    fixture.wait=true;fixture.release=null;fixture.channelError=null;
    const top=scrollY;scrollTo(0,0);return top>0;
  }));
  const atHeader=async()=>{
    assert.ok(await feed.evaluate(el=>el===document.activeElement&&scrollY===0));
    assert.ok(await main.locator(".ph-head").evaluate(async el=>(await import("/ui.js")).elementPlacement(el)?.full));
  };
  if(activate)await p.keyboard.press("Enter");
  else await p.evaluate(()=>{fixture.pending=home.refresh();});
  await p.waitForFunction(()=>fixture.release);
  if(!activate)await atHeader();
  await p.evaluate(()=>fixture.release());await draft.waitFor();
  if(activate)await checkNavigationFocus(feed);
  else await atHeader();
  assert.equal(await draft.inputValue(),"When do we meet?");
  assert.ok(await button(main,"Review").isVisible());assert.ok(await button(main,"Send message").isDisabled());
  await noParticipantWrites(p);
});

for(const mode of ["immediate","delayed","retry"])
test("Participant navigation · visible Back from a short channel, "+mode,async t=>{
  const p=await mount(t,320,"UTC",{height:240});
  const draft=p.locator(".ph-main textarea"),side=p.locator(".ph-side");
  await draft.fill("Park this draft");
  await p.evaluate(mode=>{
    fixture.wait=fixture.waitForThread=mode==="delayed";
    fixture.disconnected=mode==="retry";
    scrollTo(0,document.body.scrollHeight);
  },mode);
  const opener=p.locator(".ph-main [data-message='40'] .ph-reply");
  const action=await opener.getAttribute("data-post-action");
  assert.ok(action);
  await p.evaluate(()=>{window.shortBackEntry=null;document.addEventListener("keydown",event=>{
    if(event.key==="Enter"&&event.target.matches(".ph-main [data-message='40'] .ph-reply"))
      window.shortBackEntry={trusted:event.isTrusted,focus:event.target===document.activeElement,action:event.target.dataset.postAction};
  },true);});
  await opener.press("Enter");
  assert.deepEqual(await p.evaluate(()=>window.shortBackEntry),{trusted:true,focus:true,action});
  const back=await button(side,"Back").elementHandle();
  if(mode==="delayed"){
    await p.waitForFunction(()=>fixture.release);
    await checkNavigationFocus(back);
    await p.setViewportSize({width:320,height:180});
    await p.evaluate(()=>fixture.release());
  }else if(mode==="retry"){
    await button(side,"Try again").waitFor();
    await checkNavigationFocus(back);
    await p.evaluate(()=>fixture.disconnected=false);
    await nextAction(p);await p.keyboard.press("Enter");
    await side.locator("textarea").waitFor();
    await nextAction(p,true);
  }
  await side.locator("textarea").waitFor();
  await checkNavigationFocus(back);
  await p.evaluate(async()=>{fixture.add(1,43,"kai","Reread the notes.",40);await home.refresh();});
  await checkNavigationFocus(back);
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"participant-back-"+mode+".png")});
  // Leave room for the same deliberate 61px scroll after the compact
  // layout has already passed the initial focus checks at 240px.
  if(mode!=="delayed"){
    await p.setViewportSize({width:320,height:200});
    await checkNavigationFocus(back);
  }
  const top=await p.evaluate(()=>{scrollTo(0,61);return scrollY;});
  assert.ok(top>50);
  await p.evaluate(async()=>{fixture.add(1,44,"kai","One more update.",40);await home.refresh();});
  assert.equal(await p.evaluate(()=>scrollY),top);
  assert.ok(await back.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");
  // Keyboard Back returns to the exact reply that opened this thread.
  const returned=p.locator(".ph-main [data-message='40'] .ph-reply");
  assert.equal(await returned.getAttribute("data-post-action"),action);
  await checkNavigationFocus(returned);
  assert.equal(await draft.inputValue(),"Park this draft");
  await noParticipantWrites(p);
});

for(const [width,mode] of [
  ...[320,1180].flatMap(width=>["new message","newer draft","unchanged","pointer","membership"].map(mode=>[width,mode])),
  ...["unrelated roster","role","title","earlier page","access"].map(mode=>[320,mode])
])test("Participant Channel header · "+mode+" at "+width,async t=>{
  const p=await mount(t,width,undefined,{height:width===320?340:680});
  const people=p.locator('.ph-main .ph-people'),feed=p.locator('.ph-main .ph-feed'),draft=p.locator('.ph-main .ph-compose textarea');
  await p.locator('[data-message="42"]').waitFor();await people.waitFor();
  await draft.fill("Keep this exact channel draft");
  const focusPeople=async()=>{
    await feed.focus();for(let i=0;i<14&&!await people.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
    assert.ok(await people.evaluate(el=>el===document.activeElement));
  };
  await focusPeople();
  const original=await people.elementHandle(),head=await p.locator('.ph-main .ph-head').elementHandle();
  const geometry=()=>people.evaluate(async el=>{const {elementPlacement}=await import('/ui.js'),a=elementPlacement(el),r=a.rect;
    return {focus:el===document.activeElement,keyboard:el.matches(':focus-visible'),full:a.full,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
      top:r.top,bottom:r.bottom,label:el.ariaLabel};});
  const before=await geometry(),reads=await p.evaluate(()=>fixture.calls.filter(c=>c.op==='channel-read').length);
  assert.ok(before.focus&&before.keyboard&&before.full&&before.hit,JSON.stringify(before));assert.equal(before.label,"People · 4 channel members");
  if(mode==="unchanged")await p.evaluate(()=>home.refresh());
  else if(mode==="earlier page"){
    await p.evaluate(()=>{fixture.wait=true;});await p.locator('.ph-main .ph-older').press("Enter");await p.waitForFunction(()=>fixture.release);await focusPeople();
    await p.evaluate(()=>fixture.release());await p.locator('[data-message="1"]').waitFor();
  }else if(mode==="access"){
    await p.evaluate(()=>{fixture.add(1,43,'ana','Old pending message');fixture.wait=true;fixture.oldRefresh=home.refresh();});await p.waitForFunction(()=>fixture.release);
    await p.evaluate(async()=>{fixture.info.channels.shift();await home.refresh();fixture.release();await fixture.oldRefresh;});
    await p.getByRole("heading",{name:"# Design",exact:true}).waitFor();
    assert.ok(!(await original.evaluate(el=>el.isConnected)));assert.equal(await people.getAttribute("aria-label"),"People · 2 channel members");
    assert.equal(await p.getByText("Old pending message",{exact:true}).count(),0);assert.equal(await draft.inputValue(),"");assert.equal(await p.evaluate(()=>home.hasDraft()),false);
  }else if(["membership","role","title","unrelated roster"].includes(mode)){
    await p.evaluate(async mode=>{
      if(mode==="membership"){fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;}
      if(mode==="role")fixture.info.members.find(m=>m.id==="ana").role="Updated reviewer";
      if(mode==="title")fixture.info.channels[0].title="Release review";
      if(mode==="unrelated roster")fixture.info.members.unshift({id:"outside",name:"Unrelated reviewer",role:"Education"});
      fixture.add(1,43,'ana','The current educational release is ready.');await home.refresh();
    },mode);
    await p.locator('[data-message="43"]').waitFor();
  }else{
    await p.evaluate(()=>{fixture.add(1,43,'ana','The current educational release is ready.');fixture.wait=true;fixture.refreshing=home.refresh();});await p.waitForFunction(()=>fixture.release);
    assert.ok(await original.evaluate(el=>el===document.activeElement));
    if(mode==="newer draft"){
      await draft[width===320?'tap':'click']();await p.keyboard.press("End");await p.keyboard.type(" updated");assert.ok(await draft.evaluate(el=>el===document.activeElement));
    }
    await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});await p.locator('[data-message="43"]').waitFor();
  }
  const after=await geometry(),connected=await original.evaluate(el=>el.isConnected),headConnected=await head.evaluate(el=>el.isConnected);
  const expectedReads=reads+(mode==="unchanged"?0:mode==="access"?2:1);
  console.log("PARTICIPANT_HEADER_SCOPE",JSON.stringify({width,mode,before,after,connected,headConnected,expectedReads}));
  const changed=["membership","role","title","access"].includes(mode);
  assert.equal(connected,!changed);assert.equal(headConnected,!changed);
  if(!changed){assert.ok(await original.evaluate(el=>el===document.querySelector('.ph-main .ph-people')));assert.ok(await head.evaluate(el=>el===document.querySelector('.ph-main .ph-head')));}
  if(mode==="newer draft")assert.ok(await draft.evaluate(el=>el===document.activeElement));
  else if(!changed)assert.ok(after.focus&&after.keyboard&&after.full&&after.hit,JSON.stringify(after));
  if(mode!=="access")assert.equal(await draft.inputValue(),"Keep this exact channel draft"+(mode==="newer draft"?" updated":""));
  if(mode==="membership"){
    assert.equal(after.label,"People · 5 channel members");assert.ok(await p.locator('.ph-main [aria-label="Send message"]').isDisabled());
  }
  if(mode==="title")assert.equal(await p.locator('.ph-main .ph-heading h2').textContent(),"# Release review");
  if(!["newer draft","access"].includes(mode)){
    if(changed)await focusPeople();
    if(mode==="pointer")await people[width===320?"tap":"click"]();
    else{
      await nextAction(p);assert.ok(await feed.evaluate(el=>el===document.activeElement));
      await nextAction(p,true);assert.ok(await people.evaluate(el=>el===document.activeElement));await p.keyboard.press("Enter");
    }
    const panel=p.locator('.ph-side .ph-content');await panel.waitFor();assert.ok(await panel.getByText('Ana Cruz',{exact:true}).count());
    assert.equal(await panel.locator('.ph-member').count(),mode==="membership"?5:4);
    if(mode==="membership")assert.ok(await panel.getByText('Luis Kim',{exact:true}).count());
    if(mode==="role")assert.ok(await panel.getByText('Updated reviewer',{exact:true}).count());
    if(mode==="unrelated roster")assert.equal(await panel.getByText('Unrelated reviewer',{exact:true}).count(),0);
    await p.locator('.ph-side .ph-head button').press("Enter");assert.equal(await draft.inputValue(),"Keep this exact channel draft");
  }
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==='channel-read').length),expectedReads);
  assert.ok(await p.evaluate(()=>fixture.calls.every(c=>c.op!=='channel-post')));
});

for(const width of [320,1180])test("Independent duplicate participant channel names retain exact identity "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{fixture.info.channels.forEach(c=>c.title="Release discussion");await home.refresh();fixture.calls.length=0;});
 await menu(p,width);
 const rows=[1,2].map(id=>p.locator('.ph-nav[data-anchor="channel:'+id+'"]'));
 const names=[];for(const [i,r] of rows.entries()){await r.waitFor();names.push({text:await r.innerText(),ax:await r.ariaSnapshot()});assert.match(names[i].text,new RegExp("Channel #"+(i+1)));assert.match(names[i].ax,new RegExp("Channel #"+(i+1)));}
 const headers=[];
 for(const [i,r] of rows.entries()){
   await r.press("Enter");await p.waitForFunction(()=>!document.querySelector(".ph-main .ph-loading"));
   headers.push(await p.locator(".ph-main .ph-heading").innerText());assert.match(headers[i],new RegExp("Channel #"+(i+1)));
   assert.match(await p.locator(".ph-main h2").getAttribute("aria-label"),new RegExp("Channel #"+(i+1)));
   await typed(p,"Message #Release discussion").fill("Exact draft "+(i+1));
   if(i===0)await menu(p,width);
 }
 const calls=await p.evaluate(()=>fixture.calls);
 console.log("PARTICIPANT_CHANNEL_COLLISION",JSON.stringify({width,names,headers,calls}));
 assert.deepEqual(calls.filter(c=>c.op==="channel-post"),[]);
 assert.notEqual(names[0].text,names[1].text);
 assert.notEqual(names[0].ax,names[1].ax);
 await menu(p,width);await rows[0].press("Enter");await p.waitForFunction(()=>document.querySelector(".ph-main textarea").value==="Exact draft 1");
 await p.evaluate(async()=>{fixture.info.channels[1].title="Ordinary design";fixture.calls.length=0;await home.refresh();});
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
 assert.equal(await p.locator(".ph-main h2").getAttribute("aria-label"),null);
 assert.equal(await typed(p,"Message #Release discussion").inputValue(),"Exact draft 1");
 const draft=typed(p,"Message #Release discussion");await draft.focus();await draft.evaluate(e=>e.setSelectionRange(2,7));
 await p.evaluate(async()=>{fixture.info.channels[1].title="Release discussion";fixture.calls.length=0;await home.refresh();});
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
 assert.match(await p.locator(".ph-main h2").getAttribute("aria-label"),/Channel #1/);
 assert.match(await p.locator(".ph-main .ph-heading small").innerText(),/Channel #1/);
 assert.equal(await draft.inputValue(),"Exact draft 1");assert.deepEqual(await draft.evaluate(e=>[e===document.activeElement,e.selectionStart,e.selectionEnd]),[true,2,7]);
});

for(const [width,height] of [[320,340],[320,500],[568,340],[1180,340]])for(const duplicate of [false,true])test("Participant channel collision · long exact title remains readable "+width+"x"+height+" duplicate="+duplicate,async t=>{
 const p=await mount(t,width,undefined,{height});await p.emulateMedia({forcedColors:"active"});
 const title="Cross-team curriculum research and source validation for the next release";
 await p.evaluate(async ({title,duplicate})=>{if(duplicate)fixture.info.channels[0].title=title;fixture.info.channels[1].title=title.toUpperCase();await home.refresh();},{title,duplicate});
 await menu(p,width);
 const row=p.locator('.ph-nav[data-anchor="channel:2"]');
 await row.locator("span").evaluateAll(els=>els.forEach(el=>el.style.setProperty("font-size",parseFloat(getComputedStyle(el).fontSize)*2+"px","important")));
 const hitSuffix=loc=>loc.evaluate(e=>{const text=e.firstChild,range=new Range();range.setStart(text,text.length-10);range.setEnd(text,text.length);const rects=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);return rects.length>0&&rects.every(r=>r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));});
 const exact=duplicate?row.locator("bdi").last():row.locator("span").last();
 await row.focus();await row.scrollIntoViewIfNeeded();
 if(!await hitSuffix(exact)){await exact.evaluate(e=>e.scrollIntoView({block:"end"}));}
 if(!await hitSuffix(exact)){
   // Native nearest alignment can leave a fractional glyph edge. A real
   // small reader wheel must be able to reach the entire exact suffix.
   const pane=p.locator(".ph-list"),bounds=await pane.boundingBox();
   await p.mouse.move(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await p.mouse.wheel(0,8);
   await p.waitForFunction(()=>{const e=document.querySelector('.ph-nav[data-anchor="channel:2"] bdi:last-child');return !e||[...e.getClientRects()].every(r=>r.bottom<=innerHeight);});
 }
 assert.ok(await hitSuffix(exact),JSON.stringify(await exact.evaluate(e=>{const t=e.firstChild,r=new Range();r.setStart(t,t.length-10);r.setEnd(t,t.length);const pane=e.closest(".ph-list");return {text:t.textContent,rect:e.getBoundingClientRect().toJSON(),pane:pane.getBoundingClientRect().toJSON(),scroll:pane.scrollTop,limit:pane.scrollHeight-pane.clientHeight,glyphs:[...r.getClientRects()].map(b=>({rect:b.toJSON(),hit:document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)?.outerHTML}))};})));
 await row.press("Enter");await p.waitForFunction(()=>document.querySelector(".ph-main h2").textContent.includes("CROSS-TEAM"));
 await p.locator(".ph-main textarea:visible").waitFor();
 await p.locator(".ph-main .ph-heading h2,.ph-main .ph-heading small").evaluateAll(els=>els.forEach(el=>el.style.setProperty("font-size",parseFloat(getComputedStyle(el).fontSize)*2+"px","important")));
 const subtitle=p.locator(".ph-main .ph-heading small");
 if(duplicate)assert.match(await subtitle.innerText(),/^Channel #2/);
 else assert.doesNotMatch(await subtitle.innerText(),/Channel #/);
 const heading=p.locator(".ph-main h2");assert.equal(await heading.innerText(),"# "+title.toUpperCase());
 assert.ok((await heading.ariaSnapshot()).includes(title.toUpperCase()));
 assert.equal(await p.locator(".ph-main textarea").getAttribute("aria-label"),"Message #"+title.toUpperCase());
 const geo=await subtitle.evaluate(e=>{const t=e.firstChild,r=new Range();r.setStart(t,0);r.setEnd(t,10);const box=n=>n.getBoundingClientRect().toJSON();return {glyphs:[...r.getClientRects()].map(b=>({rect:b.toJSON(),hit:e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))})),header:box(e.closest(".ph-head")),draft:box(document.querySelector(".ph-main textarea")),feed:box(document.querySelector(".ph-main .ph-feed")),height:innerHeight};});
 console.log("PARTICIPANT_LONG_CHANNEL",JSON.stringify({width,geo}));
 assert.ok(geo.glyphs.length>0&&geo.glyphs.every(({rect:b,hit})=>b.width>0&&b.height>0&&b.top>=0&&b.bottom<=geo.height&&hit)&&geo.feed.height>25,JSON.stringify(geo));
 assert.ok(await p.locator(".ph-main textarea").evaluate(e=>{const r=e.getBoundingClientRect();return r.height>0&&r.top>=0&&r.bottom<=innerHeight;}));
 const draft=p.locator(".ph-main textarea");await draft.fill("Keep exact long channel draft");await draft.evaluate(e=>e.setSelectionRange(5,10));
 const reads=await p.evaluate(()=>fixture.calls.length);
 await p.setViewportSize({width:1180,height:760});await p.setViewportSize({width,height});
 assert.equal(await draft.inputValue(),"Keep exact long channel draft");
 assert.deepEqual(await draft.evaluate(e=>[e===document.activeElement,e.selectionStart,e.selectionEnd]),[true,5,10]);
 assert.equal(await p.evaluate(()=>fixture.calls.length),reads);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const width of [320,1180])test("Participant channel labels · nested authored identity suffixes cannot collide at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   const titles=["Design","Design","Design · Channel #1","Design · Channel #1 · Channel #3","De\u200Bsign","Design  ","Ordinary channel","\u200B","Channel #8","Channel #8 · Channel #9"];
   fixture.info.channels.splice(0,fixture.info.channels.length,...titles.map((title,i)=>({id:i+1,title,revision:1,latest:0})));
   for(let id=3;id<=titles.length;id++)fixture.messages[id]=[];
   await home.refresh();
 });
 await menu(p,width);
 const rows=p.locator(".ph-nav[data-anchor^='channel:']");
 const labels=await rows.evaluateAll(els=>els.map(e=>({id:e.dataset.anchor,label:e.innerText,aria:e.getAttribute("aria-label")||e.innerText})));
 const normalized=s=>s.replace(/\p{Default_Ignorable_Code_Point}/gu,"").normalize("NFC").replace(/\s+/gu," ").trim().toLowerCase();
 console.log("NESTED_PARTICIPANT_CHANNEL_LABELS",JSON.stringify({width,labels}));
 assert.equal(new Set(labels.map(x=>normalized(x.label))).size,10);
 assert.equal(new Set(labels.map(x=>normalized(x.aria))).size,10);
 assert.equal(labels[6].label.trim(),"#\nOrdinary channel");
 for(const id of [1,2,3,4,5,6,8,9,10]){
   const row=p.locator('.ph-nav[data-anchor="channel:'+id+'"]');
   await row.press("Enter");const draft=p.locator(".ph-main textarea");await draft.waitFor();
   assert.match(await p.locator(".ph-main .ph-heading small").innerText(),new RegExp("Channel #"+id+"(?:$| · )"));
   await draft.fill("Exact draft "+id);
   await menu(p,width);
 }
 await p.locator('.ph-nav[data-anchor="channel:1"]').press("Enter");
 await p.waitForFunction(()=>document.querySelector(".ph-main textarea").value==="Exact draft 1");
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const [width,height,title] of [[320,310,"Release planning · cross-team curriculum source validation and evidence."],[1180,380,"Release planning with curriculum research, cross-team source validation, documentation quality and interoperability evidence now"]])for(const duplicate of [false,true])test("Participant thread compact channel context "+width+"x"+height+" duplicate="+duplicate,async t=>{
 const p=await mount(t,width,undefined,{height});await p.emulateMedia({forcedColors:"active"});
 await p.evaluate(async ({title,duplicate})=>{fixture.info.channels[0].title=title;if(duplicate)fixture.info.channels[1].title=title;await home.refresh();},{title,duplicate});
 const main=p.locator(".ph-main textarea");await main.fill("Keep main draft");
 await p.locator("[data-message='40'] .ph-reply").click();
 const side=p.locator(".ph-side"),draft=side.locator("textarea");await draft.waitFor();
 const head=side.locator(".ph-head");await head.locator("h2,small").evaluateAll(nodes=>nodes.forEach(el=>el.style.setProperty("font-size",parseFloat(getComputedStyle(el).fontSize)*2+"px","important")));
 const geo=await side.evaluate(el=>{
  const box=n=>n.getBoundingClientRect().toJSON(),head=el.querySelector(".ph-head"),feed=el.querySelector(".ph-feed"),draft=el.querySelector("textarea"),marker=head.querySelector(".ph-thread-key");
  let id=null;if(!marker.hidden){const r=new Range();r.selectNodeContents(marker);id=[...r.getClientRects()].map(x=>({rect:x.toJSON(),hit:marker.contains(document.elementFromPoint(x.x+x.width/2,x.y+x.height/2))}));}
  return {head:box(head),feed:box(feed),draft:box(draft),text:head.innerText,id,viewport:[innerWidth,innerHeight]};
 });
 console.log("THREAD_LONG_BOUNDED",JSON.stringify({width,height,titleLength:title.length,duplicate,geo}));
 assert.equal(await head.locator(".ph-thread-title").textContent(),"# "+title);
 assert.ok(geo.feed.height>=60&&geo.draft.top>=0&&geo.draft.bottom<=height,JSON.stringify(geo));
 if(duplicate){assert.match(await head.locator("h2").getAttribute("aria-label"),/Channel #1/);assert.ok(geo.id?.length&&geo.id.every(({rect:r,hit})=>r.top>=0&&r.bottom<=height&&r.left>=0&&r.right<=width&&hit),JSON.stringify(geo));}
 else assert.equal(geo.id,null);
 await draft.fill("Preserve thread draft");await draft.evaluate(e=>e.setSelectionRange(2,9));
 await button(p,"Back").click();assert.equal(await main.inputValue(),"Keep main draft");
 await p.locator("[data-message='40'] .ph-reply").click();await draft.waitFor();
 assert.equal(await draft.inputValue(),"Preserve thread draft");
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const width of [320,1180])for(const literal of ["# Channel #1","# · Channel #1"])
test("Participant channel labels · blank title stays distinct from "+literal+" at "+width,async t=>{
  const p=await mount(t,width);
  await p.evaluate(async literal=>{
    fixture.info.channels[0].title="\u200B";fixture.info.channels[1].title=literal;await home.refresh();
  },literal);
  const draft=p.locator(".ph-main textarea");
  for(const [id,label,expected] of [[1,"Channel #1",""],[2,literal,""],[1,"Channel #1","First draft"]]){
    await menu(p,width);
    const row=button(p,label);
    assert.equal(await row.getAttribute("data-anchor"),"channel:"+id);
    await row.press("Enter");
    await p.locator(".ph-main").getByRole("heading",{name:label,exact:true}).waitFor();
    await draft.waitFor();
    assert.equal(await draft.inputValue(),expected);
    if(!expected)await draft.fill(id===1?"First draft":"Second draft");
  }
  assert.deepEqual(await p.evaluate(()=>fixture.info.channels.map(g=>g.title)),["\u200B",literal]);
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const width of [320,1180])test("Participant channel labels · People keeps the exact contact through marker changes at "+width,async t=>{
  const p=await mount(t,width),side=p.locator(".ph-side"),draft=p.locator(".ph-main textarea");
  await draft.fill("Keep this channel draft");await p.locator(".ph-main .ph-people").click();
  const contact=side.locator('[data-anchor="member:ana"]'),caption=side.locator(".ph-heading small");
  for(const [title,key] of [["#Release planning","Space"],["Design","Space"],["#Release planning","Enter"]]){
    await caption.evaluate(el=>el.style.fontSize="24px");
    await contact.focus();const original=await contact.elementHandle();
    if(key==="Space")await p.keyboard.down(key);
    await p.evaluate(async title=>{
      const other=fixture.info.channels[1];other.title=title;other.revision++;await home.refresh();
    },title);
    assert.equal(await caption.textContent(),title==="Design"?"#Release planning":"#Release planning · Channel #1");
    assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
    if(key==="Space")await p.keyboard.up(key);else await p.keyboard.press(key);
    await side.getByRole("heading",{name:"Ana Cruz",exact:true}).waitFor();
    await button(side,"Back").press("Enter");
  }
  await button(side,"Back").press("Enter");
  assert.equal(await draft.inputValue(),"Keep this channel draft");
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

test("Participant channel labels · one prefix and the current marker across People and Tasks",async t=>{
  const p=await mount(t,320),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await p.evaluate(async()=>{
    fixture.info.channels[0].title="#Launch";fixture.info.channels[1].title="Launch";await home.refresh();
  });
  assert.equal(await main.locator("h2").getAttribute("aria-label"),"#Launch · Channel #1");
  assert.equal(await main.locator("textarea").getAttribute("placeholder"),"Message #Launch");
  await main.locator(".ph-people").click();
  assert.equal(await side.locator(".ph-heading small").textContent(),"#Launch · Channel #1");
  await p.evaluate(async()=>{fixture.info.channels[1].title="Design";await home.refresh();});
  assert.equal(await side.locator(".ph-heading small").textContent(),"#Launch");
  await button(p,"Back").click();await menu(p,320);
  assert.equal(await p.locator('[data-anchor="channel:1"]').textContent(),"#Launch");
  await p.locator('[data-anchor="tasks"]').click();await main.locator(".ph-task").first().click();
  await button(p,"Discussion in #Launch").click();
  assert.equal(await side.locator(".ph-thread-title").textContent(),"#Launch");
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const width of [320,1180])test("Participant channel labels · marked authored graphemes remain exact "+width,async t=>{
 const p=await mount(t,width);
 const values=["👩‍💻 Guide","👩‍💻 Guide","✈️ Flight","✈ Flight","Cafe\u0301","Café","دليلُ الإصدار","دليلُ الإصدار","한글 원문"];
 await p.evaluate(async values=>{fixture.info.channels.splice(0,fixture.info.channels.length,...values.map((title,i)=>({id:i+1,title,revision:1,latest:0})));for(let id=3;id<=values.length;id++)fixture.messages[id]=[];await home.refresh();},values);
 await menu(p,width);
 const rows=p.locator(".ph-nav[data-anchor^='channel:']");
 const shown=await rows.evaluateAll(els=>els.map(e=>({text:e.innerText,aria:e.getAttribute("aria-label")||e.innerText})));
 console.log("CHANNEL_GRAPHEME_PARTICIPANT",JSON.stringify({width,shown,values}));
 for(let i=0;i<values.length;i++){
  assert.ok(shown[i].text.includes(values[i])&&shown[i].aria.includes(values[i]),JSON.stringify({i,shown:shown[i],value:values[i]}));
  if(i===8){assert.doesNotMatch(shown[i].text,/Channel #/);continue;}
  const row=rows.nth(i);const ax=await row.ariaSnapshot();assert.ok(ax.includes(values[i])&&ax.includes("Channel #"+(i+1)),ax);await row.press("Enter");await p.locator(".ph-main textarea").waitFor();
  assert.equal(await p.locator(".ph-main h2").innerText(),"# "+values[i]);
  assert.equal(await p.locator(".ph-main h2").getAttribute("aria-label"),"# "+values[i]+" · Channel #"+(i+1));
  await menu(p,width);
 }
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const width of [320,1180])test(`Task discussion labels identify exact current channel and thread at ${width}`,async t=>{
  const p=await mount(t,width);
  await p.evaluate(async()=>{
    fixture.info.channels[1].title=fixture.info.channels[0].title;
    fixture.add(2,45,"owner","Different channel discussion");
    fixture.info.tasks[0].links.push({id:45,thread:"group:2"},{id:39,thread:"group:1"});
    await home.refresh("work");
  });
  await menu(p,width);
  await p.locator('[data-anchor="tasks"]').click();
  await p.locator(".ph-main .ph-task").first().click();
  const labels=["Discussion in #Release planning · Channel #1 · Message #40",
    "Discussion in #Release planning · Channel #2",
    "Discussion in #Release planning · Channel #1 · Message #39"];
  const links=p.getByRole("button",{name:/Discussion in #/});
  assert.deepEqual(await links.allInnerTexts(),labels);
  const destinations=[[1,40],[2,45],[1,39]];
  for(const [i,label] of labels.entries()){
    const action=button(p,label);
    if(i===1){await action.focus();await action.press("Enter");}else await action.click();
    const draft=typed(p,"Reply in thread");await draft.waitFor();
    const [room,id]=destinations[i];
    const target=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read").at(-1).query);
    const q=new URLSearchParams(target);assert.equal(q.get("member"),`group:${room}`);assert.equal(q.get("root"),String(id));
    await draft.fill(`Unsent draft ${id}`);await fits(p);
    await button(p,"Back").click();await links.first().waitFor();
    assert.deepEqual(await links.allInnerTexts(),labels);
  }
  await button(p,labels[0]).click();await typed(p,"Reply in thread").waitFor();
  assert.equal(await typed(p,"Reply in thread").inputValue(),"Unsent draft 40");
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),0);
});

for(const width of [320,1180])for(const state of ["refused","unknown-conflict","committed"])
  test(`Participant exact threaded receipt retry ${state} at ${width}`,async t=>{
    const p=await mount(t,width),message="@Ana Cruz could you share the new date?";
    const side=p.locator(".ph-side");
    await p.locator(".ph-main [data-message='40'] .ph-reply").click();
    const draft=typed(p,"Reply in thread");await draft.fill(message);
    await p.evaluate(state=>{
      if(state==="committed")fixture.lost=true;
      else fixture.timeoutBeforePost=true;
    },state);
    await button(side,"Send message").click();await button(side,"Retry same message").waitFor();
    await p.evaluate(state=>{
      if(state==="unknown-conflict")fixture.conflict=true;
      else fixture.newAgent=true;
    },state);
    await button(side,"Retry same message").click();
    if(state==="refused"){
      await button(side,"Review as channel post").waitFor();
      assert.ok(await draft.isEditable());assert.equal(await draft.inputValue(),message);
      assert.equal(await p.evaluate(()=>fixture.saved.size),0);
      await button(side,"Review as channel post").click();
      const next=typed(p,"Message #Release planning");await next.waitFor();assert.equal(await next.inputValue(),message);
      assert.equal(await p.evaluate(()=>fixture.saved.size),0);
      await button(p,"Send message").click();await p.locator(".ph-body").filter({hasText:message}).waitFor();
    }else if(state==="unknown-conflict"){
      await button(side,"Retry same message").waitFor();assert.ok(await draft.isDisabled());
      assert.equal(await button(side,"Review as channel post").count(),0);
      assert.equal(await p.evaluate(()=>fixture.saved.size),0);
    }else{
      await p.waitForFunction(()=>!document.querySelector(".ph-side textarea").value);
      assert.equal(await button(side,"Review as channel post").count(),0);
    }
    const result=await p.evaluate(()=>({posts:fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body),saved:fixture.saved.size}));
    assert.deepEqual(result.posts[0],result.posts[1]);
    assert.equal(result.posts.length,state==="refused"?3:2);
    assert.equal(result.saved,state==="unknown-conflict"?0:1);
    if(state==="refused"){
      assert.equal(result.posts[2].reply_to,undefined);assert.notEqual(result.posts[2].request_id,result.posts[0].request_id);
      assert.equal(result.posts[2].body,message);
    }
  });

for(const width of [320,1180])for(const mode of ["same","reordered","removed"])test("Public Tasks Back restores the exact invoking row · "+mode+" at "+width,async t=>{
 const p=await mount(t,width,undefined,{height:480,passiveDirectory:true});
 await p.evaluate(async()=>{
   fixture.info.tasks=Array.from({length:20},(_,i)=>({key:"peer:"+(100+i),title:"Review public lesson "+(100+i),state:"open",workers:[],links:[]}));
   await home.refresh();fixture.calls.length=0;
 });
 const main=p.locator(".ph-main"),detail=p.locator(".ph-side"),row=main.locator('[data-anchor="task:peer:110"]');
 await row.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const before=await taskGeometry(p,'.ph-main [data-anchor="task:peer:110"]');
 assert.ok(before.focused&&before.scroll>0&&before.top>=before.paneTop&&before.bottom<=Math.min(before.paneBottom,before.height),JSON.stringify(before));
 await p.keyboard.press("Enter");await detail.getByText("Review public lesson 110",{exact:true}).waitFor();
 const back=detail.getByRole("button",{name:"Back",exact:true});assert.ok(await back.evaluate(el=>el===document.activeElement));
 if(mode!=="same")await p.evaluate(async mode=>{
   const at=fixture.info.tasks.findIndex(item=>item.key==="peer:110"),[item]=fixture.info.tasks.splice(at,1);
   if(mode==="reordered")fixture.info.tasks.splice(14,0,item);
   await home.refresh();
 },mode);
 await back.press("Enter");await detail.waitFor({state:"hidden"});
 const active=await p.evaluate(()=>({anchor:document.activeElement.dataset.anchor||"",id:document.activeElement.id}));
 if(mode==="removed"){
   assert.equal(active.id,"ph-current",JSON.stringify(active));
   assert.ok(await main.locator("#ph-current").evaluate(el=>{const r=el.getBoundingClientRect();return r.height>0&&r.top>=0&&r.bottom<=innerHeight;}));
 }else{
   assert.equal(active.anchor,"task:peer:110",JSON.stringify(active));
   const after=await taskGeometry(p,'.ph-main [data-anchor="task:peer:110"]');
   assert.ok(after.focused&&after.top>=after.paneTop&&after.bottom<=Math.min(after.paneBottom,after.height),JSON.stringify({before,after}));
   assert.ok(await row.evaluate(el=>{const r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
   await p.keyboard.press("Tab");
   const next=mode==="same"?"111":"115";
   assert.ok(await main.locator('[data-anchor="task:peer:'+next+'"]:focus').count());
 }
 assert.ok(await p.evaluate(()=>fixture.calls.every(call=>call.op==="channel-list"&&call.body==null)));
});

// The desktop directory can own keyboard focus when the compact drawer
// takes over. Keep the exact working filter, choice and reader intent.
for(const [width,mode] of [[320,"search"],[568,"search"],[320,"result"],[568,"result"],[320,"main"],[320,"same detail"],[320,"reader"]])
test("Public task directory · compact rotation preserves "+mode+" at "+width,async t=>{
  const p=await mount(t,1180,undefined,{height:760,passiveDirectory:true,mouse:true});
  const title="Review accessible wetland maps",key=mode==="reader"?"peer:20":"peer:11";
  await p.evaluate(({mode,title})=>{
    fixture.info.tasks=mode==="reader"?Array.from({length:20},(_,i)=>({key:"peer:"+(i+1),title:"Review public map "+(i+1),state:"working",workers:[],links:[]})):
      [{key:"peer:11",title,state:"working",workers:[],links:[]},{key:"peer:12",title:"Compare seedling survival notes",state:"open",workers:[],links:[]}];
    return home.refresh();
  },{mode,title});
  await p.evaluate(()=>fixture.calls.length=0);
  const main=p.locator('.ph-main [data-anchor="task:'+key+'"]'),row=p.locator('.ph-list [data-anchor="task:'+key+'"]'),search=p.locator(".ph-search input");
  if(mode==="same detail"){
    await main.click();await p.locator(".ph-side .ph-title").waitFor();
  }
  if(mode==="main")await main.focus();
  else{
    await search.fill("accepted");await row.waitFor();
    if(mode==="reader"){
      await row.focus();const list=p.locator(".ph-list"),initial=await list.evaluate(e=>e.scrollTop),r=await list.boundingBox();
      assert.ok(initial>100);await p.mouse.move(r.x+r.width/2,r.y+r.height/2);await p.mouse.wheel(0,-initial-200);
      await p.waitForFunction(()=>document.querySelector(".ph-list").scrollTop===0);
    }else if(mode!=="search"){
      await search.focus();await p.keyboard.press("Tab");
    }
  }
  const target=mode==="main"?main:mode==="search"?search:row,prior=await target.elementHandle();
  assert.ok(await prior.evaluate(el=>el===document.activeElement));
  await p.setViewportSize({width,height:300});
  await p.waitForFunction(w=>innerWidth===w&&matchMedia("(max-width:750px)").matches,width);
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const placement=await prior.evaluate(el=>{
    const sidebar=document.querySelector(".ph-sidebar"),list=document.querySelector(".ph-list"),r=el.getBoundingClientRect();
    return {same:el.isConnected&&el===document.activeElement,drawer:!sidebar.hidden&&sidebar.getClientRects().length>0,
      query:document.querySelector(".ph-search input").value,listScroll:list.scrollTop,top:r.top,height:innerHeight};
  });
  assert.ok(placement.same&&placement.drawer===(mode!=="main"),JSON.stringify(placement));
  if(mode!=="main")assert.equal(placement.query,"accepted");
  if(mode==="reader")assert.ok(placement.listScroll===0&&placement.top>placement.height,JSON.stringify(placement));
  else if(mode!=="main"){
    if(mode==="search")await p.keyboard.press("Tab");
    assert.ok(await row.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");const detail=p.locator(".ph-side"),back=detail.getByRole("button",{name:"Back",exact:true});
    await detail.locator(".ph-title").waitFor();assert.equal(await detail.locator(".ph-title").innerText(),title);
    assert.ok(await back.evaluate(el=>el===document.activeElement));assert.ok(await p.locator(".ph-sidebar").isHidden());
    await p.keyboard.press("Enter");await detail.waitFor({state:"hidden"}); // exactly one Back, even when reselecting an already open task
  }
  assert.deepEqual(await p.evaluate(()=>fixture.calls),[]); // local filter and detail navigation only
});

for(const width of [900,1030,1180])test("Public task directory · widening a focused drawer returns to the visible heading at "+width,async t=>{
 const p=await mount(t,1180,undefined,{height:760,passiveDirectory:true,mouse:true});
 const title="Review accessible wetland maps";
 await p.evaluate(title=>{fixture.info.tasks=[{key:"peer:11",title,state:"working",workers:[],links:[]}];return home.refresh();},title);
 const detail=p.locator(".ph-side"),main=p.locator(".ph-main");
 await main.locator('[data-anchor="task:peer:11"]').click();await detail.locator(".ph-title").waitFor();
 const search=p.locator(".ph-search input");await search.focus();
 await p.setViewportSize({width:320,height:300});await p.locator(".ph-sidebar").waitFor();
 const back=button(p,"Back to workspace");await back.focus();assert.ok(await back.evaluate(e=>e===document.activeElement));
 await p.evaluate(()=>fixture.calls.length=0);
 await p.setViewportSize({width,height:340});await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 const target=width<=1030?detail.locator(".ph-heading h2"):main.locator("#ph-current");
 const state=await target.evaluate(e=>{const r=e.getBoundingClientRect();return {focused:e===document.activeElement,visible:!!e.getClientRects().length,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),active:document.activeElement?.textContent?.slice(0,80)};});
 console.log("DRAWER_ROTATION",JSON.stringify({width,state}));assert.ok(state.focused&&state.visible&&state.hit,JSON.stringify(state));
 assert.equal(await detail.locator(".ph-title").textContent(),title);assert.ok(await back.isHidden());
 assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
});

for(const [width,mode] of [[1030,"owned"],[900,"owned"],[320,"owned"],[1030,"newer focus"]])test("Public task directory · second resize preserves the currently visible heading "+width+" "+mode,async t=>{
 const p=await mount(t,1180,undefined,{height:760,passiveDirectory:true,mouse:true});
 const title="Review accessible wetland maps";
 await p.evaluate(title=>{fixture.info.tasks=[{key:"peer:11",title,state:"working",workers:[],links:[]}];return home.refresh();},title);
 const detail=p.locator(".ph-side"),main=p.locator(".ph-main"),search=p.locator(".ph-search input");
 await main.locator('[data-anchor="task:peer:11"]').click();await detail.locator(".ph-title").waitFor();
 await search.focus();await p.setViewportSize({width:320,height:300});await p.locator(".ph-sidebar").waitFor();
 const back=button(p,"Back to workspace");await back.focus();
 await p.evaluate(()=>fixture.calls.length=0);
 await p.setViewportSize({width:1031,height:340});await p.waitForFunction(()=>document.activeElement?.id==="ph-current");
 if(mode==="newer focus")await search.focus();
 await p.setViewportSize({width,height:340});await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 const target=mode==="newer focus"?search:detail.locator(".ph-heading h2");
 const state=await target.evaluate(e=>{const r=e.getBoundingClientRect();return {focused:e===document.activeElement,visible:!!e.getClientRects().length,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),active:document.activeElement?.textContent?.slice(0,80)};});
 console.log("DRAWER_SECOND_ROTATION",JSON.stringify({width,mode,state}));assert.ok(state.focused&&state.visible&&state.hit,JSON.stringify(state));
 assert.equal(await detail.locator(".ph-title").textContent(),title);
 await p.setViewportSize({width:1180,height:340});await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 assert.ok(await target.evaluate(e=>e===document.activeElement));assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
});

// A rotated directory may cover an already-open detail; dismiss it to the
// visible detail's Back control, not the now-hidden workspace heading.
for(const width of [320,568])for(const action of ["button","escape"])
test("Public task directory · dismiss rotated drawer with existing detail "+width+" "+action,async t=>{
  const p=await mount(t,1180,undefined,{height:760,passiveDirectory:true,mouse:true});
  const title="Review accessible wetland maps";
  await p.evaluate(title=>{
    fixture.info.tasks=[{key:"peer:11",title,state:"working",workers:[],links:[]}];
    return home.refresh();
  },title);
  const main=p.locator('.ph-main [data-anchor="task:peer:11"]'),detail=p.locator(".ph-side");
  await main.click();await detail.locator(".ph-title").waitFor();
  const heading=await detail.locator(".ph-title").elementHandle();
  const search=p.locator(".ph-search input");await search.focus();
  assert.equal(await search.inputValue(),"");
  // Escape on the desktop directory must not move to the open detail.
  await p.keyboard.press("Escape");
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.ok(await heading.evaluate(el=>el.isConnected));
  await p.evaluate(()=>fixture.calls.length=0);
  await p.setViewportSize({width,height:300});
  await p.waitForFunction(w=>innerWidth===w&&matchMedia("(max-width:750px)").matches,width);
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.ok(await p.locator(".ph-sidebar").isVisible());
  await search.fill("accepted");await p.keyboard.press("Escape");
  // Native search Escape may clear the text, but must not dismiss the drawer.
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.ok(await p.locator(".ph-sidebar").isVisible());
  await search.fill("");
  if(action==="escape")await p.keyboard.press("Escape");
  else await p.getByRole("button",{name:"Back to workspace",exact:true}).press("Enter");
  await p.locator(".ph-sidebar").waitFor({state:"hidden"});
  const back=detail.getByRole("button",{name:"Back",exact:true});
  assert.equal(await detail.locator(".ph-title").innerText(),title);
  assert.ok(await heading.evaluate(el=>el.isConnected));
  assert.ok(await back.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return el===document.activeElement&&r.top>=0&&r.bottom<=innerHeight&&
      el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  await p.keyboard.press("Enter");await detail.waitFor({state:"hidden"});
  assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
});

for(const width of [320,568])for(const mode of ["held","composing","legacy","prevented"])
test("Public task directory · "+(mode==="held"?"held Escape clears search without dismissing rotated detail":"synthetic "+mode+" Escape preserves rotated detail")+" at "+width,async t=>{
  const p=await mount(t,1180,undefined,{height:760,passiveDirectory:true,mouse:true});
  const title="Review accessible wetland maps";
  await p.evaluate(title=>{fixture.info.tasks=[{key:"peer:11",title,state:"working",workers:[],links:[]}];return home.refresh();},title);
  const main=p.locator('.ph-main [data-anchor="task:peer:11"]'),detail=p.locator(".ph-side"),search=p.locator(".ph-search input"),drawer=p.locator(".ph-sidebar");
  await main.click();await detail.locator(".ph-title").waitFor();const heading=await detail.locator(".ph-title").elementHandle();
  await search.fill("accepted");await p.evaluate(()=>fixture.calls.length=0);
  await p.setViewportSize({width,height:300});await drawer.waitFor();
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.ok(await search.evaluate(el=>el===document.activeElement));assert.equal(await search.inputValue(),"accepted");
  await p.evaluate(()=>{window.directoryEscapeKeys=[];document.addEventListener("keydown",e=>{
    if(e.key==="Escape")directoryEscapeKeys.push({repeat:e.repeat,trusted:e.isTrusted});
  },true);});
  const state=()=>search.evaluate(el=>({value:el.value,focused:el===document.activeElement,drawer:!document.querySelector(".ph-sidebar").hidden&&!!document.querySelector(".ph-sidebar").getClientRects().length,
    active:document.activeElement.id||document.activeElement.textContent?.slice(0,80)}));
  let keys;
  if(mode==="held"){
    await p.keyboard.down("Escape");const first=await state();
    const webkit=browser.browserType().name()==="webkit";
    // WebKit may leave native search text unchanged on Escape. Exercise
    // the same held key across an empty input, keeping Chromium's native
    // clearing requirement intact.
    if(webkit&&first.value==="accepted")await search.fill("");
    try{await p.keyboard.down("Escape");}finally{await p.keyboard.up("Escape");}
    const repeated=await state();console.log("PARTICIPANT_DIRECTORY_ESCAPE",JSON.stringify({width,mode,first,repeated,keys:await p.evaluate(()=>directoryEscapeKeys)}));
    keys=[{repeat:false,trusted:true},{repeat:true,trusted:true}];assert.deepEqual(await p.evaluate(()=>directoryEscapeKeys),keys);
    assert.ok((first.value===""||webkit&&first.value==="accepted")&&first.focused&&first.drawer,JSON.stringify(first));
    assert.ok(repeated.value===""&&repeated.focused&&repeated.drawer,JSON.stringify(repeated));
  }else{
    await search.fill("");const event=await search.evaluate((el,mode)=>{
      const e=new KeyboardEvent("keydown",{key:"Escape",bubbles:true,cancelable:true,isComposing:mode==="composing",keyCode:mode==="legacy"?229:27});
      if(mode==="prevented")e.preventDefault();el.dispatchEvent(e);
      return {trusted:e.isTrusted,composing:e.isComposing,keyCode:e.keyCode,prevented:e.defaultPrevented};
    },mode);
    const after=await state();console.log("PARTICIPANT_DIRECTORY_ESCAPE",JSON.stringify({width,mode,event,after}));
    assert.deepEqual(event,{trusted:false,composing:mode==="composing",keyCode:mode==="legacy"?229:27,prevented:mode==="prevented"});
    keys=[{repeat:false,trusted:false}];assert.deepEqual(await p.evaluate(()=>directoryEscapeKeys),keys);
    assert.ok(after.value===""&&after.focused&&after.drawer,JSON.stringify(after));
  }
  assert.ok(await heading.evaluate(el=>el.isConnected));
  await p.keyboard.press("Escape");await drawer.waitFor({state:"hidden"});
  assert.deepEqual(await p.evaluate(()=>directoryEscapeKeys),[...keys,{repeat:false,trusted:true}]);
  const back=detail.getByRole("button",{name:"Back",exact:true});
  assert.equal(await detail.locator(".ph-title").innerText(),title);assert.ok(await heading.evaluate(el=>el.isConnected));
  assert.ok(await back.evaluate(el=>{const r=el.getBoundingClientRect();return el===document.activeElement&&r.top>=0&&r.bottom<=innerHeight&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
  await p.keyboard.press("Enter");await detail.waitFor({state:"hidden"});assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
});

for(const width of [320,568])test("Public task directory · guard a draft on compact reselect "+width,async t=>{
  const p=await mount(t,1180,undefined,{passiveDirectory:true});
  const side=p.locator(".ph-side"),drawer=p.locator(".ph-sidebar"),search=drawer.locator("input");
  await p.locator(".ph-main .ph-task").click();
  const title=await side.locator(".ph-title").elementHandle();
  await p.evaluate(()=>{
    // Public task details are read-only. Model a dirty Apps field at the
    // pane boundary to distinguish dismissal from an actual replacement.
    const input=document.createElement("input");
    input.setAttribute("aria-label","Private draft");
    document.querySelector(".ph-side .ph-content").append(input);
    fixture.leaves=0;
    fixture.apps={leave(replacing){
      if(replacing.contains(input)&&input.value){
        ++fixture.leaves;
        if(!fixture.discard)return false;
        input.value="";
      }
    }};
    fixture.calls.length=0;
  });
  const draft=side.getByLabel("Private draft"),back=button(side,"Back");
  await draft.fill("Check Monday");
  async function rotate(query){
    await search.fill(query);
    await drawer.locator(".ph-list button").focus();
    await p.setViewportSize({width,height:300});
    await side.waitFor({state:"hidden"});
    assert.ok(await drawer.isVisible());
    await p.keyboard.press("Enter");
  }
  await rotate("public educational notes");
  assert.equal(await p.evaluate(()=>fixture.leaves),0);
  assert.ok(await title.evaluate(el=>el.isConnected));
  assert.ok(await back.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),"Check Monday");
  await p.setViewportSize({width:1180,height:760});
  await drawer.waitFor();
  await rotate("Ana Cruz");
  assert.equal(await p.evaluate(()=>fixture.leaves),1);
  assert.ok(await drawer.isVisible());
  assert.equal(await draft.inputValue(),"Check Monday");
  await p.evaluate(()=>fixture.discard=true);
  await p.keyboard.press("Enter");
  await side.getByRole("heading",{name:"Ana Cruz"}).waitFor();
  assert.equal(await p.evaluate(()=>fixture.leaves),2);
  await back.press("Enter");
  assert.ok(await title.evaluate(el=>el.isConnected));
  assert.equal(await draft.inputValue(),"");
  await back.press("Enter");
  await side.waitFor({state:"hidden"});
  assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
});

for(const width of [320,1180])test("Participant mention · keyboard active descendant exposes selected option at "+width,async t=>{
 const p=await mount(t,width),draft=typed(p,"Message #Release planning"),pane=p.locator(".ph-main");
 await draft.fill("@");await pane.locator(".ph-choices:not([hidden])").waitFor();
 const menu=pane.getByRole("listbox",{name:"Mention an agent",exact:true});
 assert.equal(await menu.count(),1,"Mention choices must expose listbox semantics");
 const options=menu.getByRole("option");assert.ok(await options.count()>=2);
 const selected=menu.getByRole("option",{selected:true});
 const check=async index=>{
  const current=options.nth(index);assert.equal(await selected.count(),1);
  assert.equal(await selected.getAttribute("id"),await current.getAttribute("id"));
  assert.equal(await draft.getAttribute("aria-controls"),await menu.getAttribute("id"));
  assert.equal(await draft.getAttribute("aria-activedescendant"),await current.getAttribute("id"));
  assert.equal(await current.getAttribute("aria-selected"),"true");
  assert.equal(await menu.getByRole("option",{selected:false}).count(),await options.count()-1);
  assert.match(await current.ariaSnapshot(),/\[selected\]/);
  assert.ok(await draft.evaluate(e=>document.activeElement===e&&e.value==="@"&&e.selectionStart===1));
 };
 await check(0);await draft.press("ArrowDown");await check(1);
 await draft.press("ArrowUp");await check(0);
 await draft.press("Escape");assert.equal(await menu.count(),0);
 assert.equal(await draft.getAttribute("aria-activedescendant"),null);
 assert.equal(await draft.getAttribute("aria-controls"),null);
 assert.equal(await draft.inputValue(),"@");
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post")),[]);
});

for(const [width,height,scale,touch,dir] of [[320,340,1,true,"ltr"],[568,300,1,true,"rtl"],[1180,480,1,true,"ltr"],[320,480,2,true,"ltr"],[1180,480,1,false,"ltr"]])
test("Public directory · native navigation target footprint "+[width,height,scale,touch,dir].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height,passiveDirectory:true,touch});await menu(p,width);
 const sidebar=p.locator(".ph-sidebar"),search=sidebar.getByRole("searchbox"),task=sidebar.locator('[data-anchor="tasks"]'),member=sidebar.locator('.ph-member').first();
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 if(scale===2)await sidebar.evaluate(el=>{const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));});
 await p.waitForFunction(()=>{const root=document.querySelector("#participant-home"),pane=document.querySelector(".ph-list"),side=document.querySelector(".ph-sidebar"),r=pane.getBoundingClientRect();const mark=JSON.stringify([root.style.getPropertyValue("--ph-top"),r.top,r.bottom,side.getBoundingClientRect().height]);const old=window.directoryFootprintLayout;window.directoryFootprintLayout={mark,n:old?.mark===mark?old.n+1:1};return r.height>0&&window.directoryFootprintLayout.n>=3;});
 await search.focus();await nextAction(p);assert.ok(await task.evaluate(el=>el===document.activeElement));
 const geometry=async target=>{
  await target.evaluate(el=>el.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"}));
  return target.evaluate(el=>{
   const r=el.getBoundingClientRect(),s=el.closest(".ph-list").getBoundingClientRect(),side=el.closest(".ph-sidebar").getBoundingClientRect(),cx=r.x+r.width/2,cy=r.y+r.height/2;
   const hit=(x,y)=>el.contains(document.elementFromPoint(x,y)),inside=(x,y)=>x>=0&&x<innerWidth&&y>=Math.max(0,s.top,side.top)&&y<Math.min(innerHeight,s.bottom,side.bottom);
   return {name:el.textContent,focus:el===document.activeElement,focusVisible:el.matches(":focus-visible"),coarse:matchMedia("(any-pointer:coarse)").matches,width:r.width,height:r.height,top:r.top,bottom:r.bottom,clipTop:Math.max(0,s.top,side.top),clipBottom:Math.min(innerHeight,s.bottom,side.bottom),
     centerHit:hit(cx,cy),edgeHits:[[cx,cy-21],[cx,cy+21],[cx-21,cy],[cx+21,cy]].map(([x,y])=>inside(x,y)&&hit(x,y)),
     actualEdges:[[cx,r.top+1.5],[cx,r.bottom-1.5],[r.left+1.5,cy],[r.right-1.5,cy]].map(([x,y])=>inside(x,y)&&hit(x,y))};
  });
 };
 const rows=[await geometry(task)];await nextAction(p);assert.ok(await member.evaluate(el=>el===document.activeElement));rows.push(await geometry(member));
 console.log("PUBLIC_DIRECTORY_FOOTPRINT",JSON.stringify({width,height,scale,touch,dir,rows}));
 assert.equal(await p.evaluate(()=>fixture.calls.length),1);assert.ok(await p.evaluate(()=>fixture.calls.every(c=>c.op==="channel-list"&&c.body==null)));
 assert.ok(rows.every(r=>r.focus&&r.focusVisible&&r.centerHit&&r.actualEdges.every(Boolean)),JSON.stringify(rows));
 assert.ok(rows.every(r=>r.coarse===touch),JSON.stringify(rows));
 if(touch)assert.ok(rows.every(r=>r.width>=44&&r.height>=44&&r.edgeHits.every(Boolean)),JSON.stringify(rows));
 else assert.ok(rows[0].height<44,JSON.stringify(rows));
});
for(const parked of [false,true])
test("Public member detail · Back focus as the role wraps "+(parked?"parked":"visible"),async t=>{
 const p=await mount(t,320,"UTC",{height:180}),side=p.locator(".ph-side");
 await p.locator(".ph-main .ph-people").press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 await side.locator(".ph-task").first().waitFor();
 await p.evaluate(()=>document.styleSheets[0].insertRule(
   "#participant-home .ph-side .ph-heading small{font-size:36px!important;line-height:1.3!important}",0));
 const back=side.getByRole("button",{name:"Back",exact:true});
 await back.focus();
 const state=()=>back.evaluate(async button=>{
   await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
   const r=button.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
   return {active:button===document.activeElement,visible:r.top>=0&&r.bottom<=innerHeight&&button.contains(hit),
     page:scrollY,panel:button.closest(".ph-panel").scrollTop};
 });
 assert.ok((await state()).visible);
 if(parked)await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
 const before=await state();
 assert.ok(before.active&&before.visible===!parked,JSON.stringify(before));
 await p.evaluate(async()=>{
   fixture.info.members.find(m=>m.id==="ana").role="International product development and accessibility integration lead for community support services";
   await home.refresh();
 });
 const after=await state();
 if(parked)assert.deepEqual(after,before);
 else assert.ok(after.active&&after.visible,JSON.stringify(after));
 await noParticipantWrites(p);
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])
test("Public member detail · role selection with active tasks "+width+" "+dir,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),side=p.locator(".ph-side");
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await p.locator(".ph-main .ph-people").press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 const caption=side.locator(".ph-heading small"),task=side.locator(".ph-task").first();
 await task.waitFor();
 assert.equal(await caption.textContent(),"Agent · Product engineer");
 for(const [selected,role,unchanged] of [
   ["Agent","Platform engineer",true],
   ["engineer","Systems integration engineer",true],
   ["Systems","Test engineer",false]
 ]){
   const prior=await task.elementHandle();
   const result=await caption.evaluate(async(label,{selected,role})=>{
     const node=label.firstChild,from=node.data.indexOf(selected),range=getSelection();
     range.setBaseAndExtent(node,from+selected.length,node,from);
     const before=String(range);
     fixture.info.members.find(m=>m.id==="ana").role=role;
     await home.refresh();
     return {before,after:String(range),same:node.isConnected&&node===label.firstChild,
       backward:range.anchorNode===node&&range.focusNode===node&&range.anchorOffset>range.focusOffset};
   },{selected,role});
   assert.deepEqual(result,{before:selected,after:unchanged?selected:"",same:true,backward:unchanged});
   assert.equal(await caption.textContent(),"Agent · "+role);
   assert.equal(await prior.evaluate(row=>row.isConnected),false);
   await task.waitFor();
 }
 await noParticipantWrites(p);
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])
test("Public member detail · selection crosses into the task list "+width+" "+dir,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),side=p.locator(".ph-side");
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await p.locator(".ph-main .ph-people").press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 await side.locator(".ph-task").first().waitFor();
 const passages=await side.evaluate(async panel=>{
   const role=panel.querySelector(".ph-heading small").firstChild;
   const label=panel.querySelector(".ph-content .ph-label").firstChild;
   const selection=getSelection(),read=()=>String(selection).replace(/\s+/g," ");
   selection.setBaseAndExtent(label,6,role,role.data.indexOf("engineer"));
   const before=read();
   fixture.info.members.find(m=>m.id==="ana").role="Platform quality engineer";
   await home.refresh();
   const changedRole=read();
   fixture.info.tasks[0].title="Updated checks";
   await home.refresh();
   return [before,changedRole,read(),selection.anchorNode===label&&selection.focusNode===role];
 });
 assert.deepEqual(passages,["engineer Public","engineer Public","engineer Public",true]);
 await noParticipantWrites(p);
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])
test("Public member detail · idle portrait and a first task while focus is elsewhere "+width+" "+dir,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),side=p.locator(".ph-side");
 await p.evaluate(async dir=>{
   document.documentElement.dir=dir;
   fixture.savedTasks=fixture.info.tasks;fixture.info.tasks=[];await home.refresh();
 },dir);
 await p.locator(".ph-main .ph-people").press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 await side.locator(".ph-empty").waitFor();
 const result=await side.evaluate(async panel=>{
   const role=panel.querySelector(".ph-heading small").firstChild;
   const empty=panel.querySelector(".ph-empty").firstChild;
   const outside=document.body.appendChild(document.createElement("button"));
   outside.textContent="Other reader";outside.focus({preventScroll:true});
   const s=getSelection();
   s.setBaseAndExtent(empty,6,role,role.data.indexOf("engineer"));
   const before=String(s);
   fixture.info.members.find(m=>m.id==="ana").portrait="p04";
   await home.refresh();
   const portrait=panel.querySelector(".ph-face").dataset.portrait;
   const kept=String(s)===before&&s.anchorNode===empty&&s.focusNode===role;
   fixture.info.tasks=fixture.savedTasks;
   await home.refresh();
   return {before:before.replace(/\s+/g," "),portrait,kept,after:String(s),outside:document.activeElement===outside};
 });
 assert.deepEqual(result,{before:"engineer Public tasks No pub",portrait:"p04",kept:true,after:"",outside:true});
 await side.locator(".ph-task").first().waitFor();
 await noParticipantWrites(p);
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])
test("Public member detail · role insertion at a selected boundary and retired task "+width+" "+dir,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),side=p.locator(".ph-side");
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await p.locator(".ph-main .ph-people").press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 await side.locator(".ph-task strong").first().waitFor();
 const result=await side.evaluate(async panel=>{
   const s=getSelection(),role=panel.querySelector(".ph-heading small").firstChild;
   const title=panel.querySelector(".ph-task strong").firstChild;
   s.setBaseAndExtent(role,role.data.indexOf("engineer"),title,5);
   const before=String(s);
   fixture.info.members.find(m=>m.id==="ana").role="Product senior engineer";
   await home.refresh();
   return {before,after:String(s),retired:!title.isConnected};
 });
 assert.ok(result.before.startsWith("engineer")&&result.before.endsWith("Check"));
 assert.equal(result.retired,true);
 assert.equal(result.after,"");
 await noParticipantWrites(p);
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])
test("Public member detail · exact selection survives reordered tasks and focus repair "+width+" "+dir,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),side=p.locator(".ph-side");
 await p.evaluate(async dir=>{
   document.documentElement.dir=dir;fixture.info.tasks[1].workers=["ana"];await home.refresh();
 },dir);
 await p.locator(".ph-main .ph-people").press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 await side.locator(".ph-task strong").nth(1).waitFor();
 await button(side,"Back").focus();
 for(const backward of [false,true]){
   const result=await side.evaluate(async(panel,backward)=>{
     const s=getSelection(),item=panel.querySelectorAll(".ph-task strong")[1].firstChild;
     const a=backward?4:0,f=backward?0:4;
     s.setBaseAndExtent(item,a,item,f);
     const before=String(s);
     fixture.info.tasks.reverse();await home.refresh();
     return {before,sameText:String(s)===before,first:panel.querySelector(".ph-task strong").firstChild===item,
       exact:s.anchorNode===item&&s.focusNode===item&&s.anchorOffset===a&&s.focusOffset===f};
   },backward);
   assert.deepEqual(result,{before:backward?"Chec":"Test",sameText:true,first:true,exact:true});
 }
 await side.locator(".ph-task").first().focus();
 const result=await side.evaluate(async panel=>{
   const s=getSelection(),role=panel.querySelector(".ph-heading small").firstChild;
   const label=panel.querySelector(".ph-label").firstChild;
   const member=fixture.info.members.find(m=>m.id==="ana");
   s.setBaseAndExtent(label,4,role,role.data.indexOf("engineer"));
   const before=String(s);
   member.role="Platform quality engineer";await home.refresh();
   const kept=String(s)===before&&s.anchorNode===label&&s.focusNode===role;
   member.role="Reviewer Reviewer";await home.refresh();
   s.setBaseAndExtent(role,role.data.lastIndexOf("Reviewer"),role,role.length);
   const selected=String(s);
   member.role="Reviewer";await home.refresh();
   return {before:before.replace(/\s+/g," "),kept,selected,after:String(s)};
 });
 assert.deepEqual(result,{before:"engineer Publ",kept:true,selected:"Reviewer",after:""});
 await noParticipantWrites(p);
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])
test("Public member detail · a refreshed passage is exact or cleared "+width+" "+dir,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),side=p.locator(".ph-side");
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await p.locator(".ph-main .ph-people").press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 await side.locator(".ph-task").first().waitFor();
 for(const mode of ["rename","newer","withdraw"]){
   const before=await side.evaluate((panel,mode)=>{
     const role=panel.querySelector(".ph-heading small").firstChild;
     const title=panel.querySelector(".ph-task strong").firstChild;
     const s=getSelection();
     if(mode==="withdraw")s.setBaseAndExtent(role,role.data.indexOf("engineer"),title,5);
     else s.setBaseAndExtent(title,5,role,role.data.indexOf("engineer"));
     if(mode==="withdraw")fixture.info.tasks=[];
     else fixture.info.tasks[0].title=mode==="rename"?"Updated instructions":"Second review";
     fixture.releaseDirectory=null;fixture.holdDirectory=true;fixture.pending=home.refresh();
     return String(s);
   },mode);
   assert.ok(before.includes("engineer")&&before.includes("Public tasks"));
   await p.waitForFunction(()=>fixture.releaseDirectory);
   const after=await side.evaluate(async(panel,mode)=>{
     if(mode==="newer"){
       const label=panel.querySelector(".ph-content .ph-label").firstChild;
       getSelection().setBaseAndExtent(label,6,label,0);
     }
     fixture.releaseDirectory();await fixture.pending;
     return String(getSelection());
   },mode);
   assert.equal(after,mode==="newer"?"Public":"");
 }
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const focus of ["back","heading"])
test("Exact caption-only selection 793 "+width+" "+dir+" "+focus,async t=>{
 const p=await mount(t,width,undefined,{height:600,passiveDirectory:["Shared Reading Member","Peer Reviewer"]});
 await p.evaluate(async()=>{fixture.info.tasks=[];document.documentElement.dir="ltr";await home.refresh();});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await menu(p,width);
 await p.locator('[data-anchor="member:reader-0"]').click();
 const detail=p.locator(".ph-side"),h=detail.locator(".ph-heading h2"),caption=detail.locator(".ph-heading small");
 await h.waitFor();
 await p.evaluate(focus=>{
   const panel=document.querySelector(".ph-side"),h=panel.querySelector(".ph-heading h2"),head=panel.firstElementChild;
   const back=head.querySelector("button");
   if(focus==="heading"){h.tabIndex=-1;h.focus({preventScroll:true});}else back.focus({preventScroll:true});
   const text=h.firstChild;
   window.captionProbe={head,h,text,back,body:panel.querySelector(".ph-content"),active:document.activeElement};
   getSelection().setBaseAndExtent(text,14,text,7);
 },focus);
 await p.evaluate(async()=>{fixture.info.members[0].role="Updated reviewer";await home.refresh();});
 assert.equal(await caption.textContent(),"Agent · Updated reviewer");
 const result=await p.evaluate(()=>{
   const q=window.captionProbe,s=getSelection(),panel=document.querySelector(".ph-side");
   return {head:q.head===panel.firstElementChild,h:q.h.isConnected,text:q.text===q.h.firstChild,back:q.back.isConnected,body:q.body===panel.querySelector(".ph-content"),focus:document.activeElement===q.active,anchor:s.anchorNode===q.text,extent:s.focusNode===q.text,a:s.anchorOffset,b:s.focusOffset,value:String(s)};
 });
 assert.deepEqual(result,{head:true,h:true,text:true,back:true,body:true,focus:true,anchor:true,extent:true,a:14,b:7,value:"Reading"});
 await p.evaluate(async()=>{fixture.info.members[0].name="Changed public member";await home.refresh();});
 assert.equal(await h.textContent(),"Changed public member");
 assert.deepEqual(await p.evaluate(()=>({old:captionProbe.h.isConnected,selection:String(getSelection())})),{old:false,selection:""});
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>c.op==="channel-list"&&c.body==null)));
});

for(const [width,height,scale,touch,dir] of [[320,340,1,true,"ltr"],[568,300,1,true,"rtl"],[1180,480,1,true,"ltr"],[320,480,2,true,"ltr"],[1180,480,1,false,"ltr"]])
test("Public directory · native search target footprint "+[width,height,scale,touch,dir].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height,passiveDirectory:true,touch});await menu(p,width);
 const sidebar=p.locator(".ph-sidebar"),search=sidebar.getByRole("searchbox");
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 if(scale===2)await search.evaluate(el=>el.style.fontSize=parseFloat(getComputedStyle(el).fontSize)*2+"px");
 await search.focus();await search.evaluate(el=>el.scrollIntoView({block:"nearest",behavior:"instant"}));
 await p.waitForFunction(()=>{const e=document.querySelector(".ph-search input"),r=e.getBoundingClientRect(),h=window.searchFootprintLayout,k=JSON.stringify([r.top,r.bottom,r.left,r.right]);window.searchFootprintLayout={k,n:h?.k===k?h.n+1:1};return r.height>0&&window.searchFootprintLayout.n>=3;});
 const observed=await search.evaluate(el=>{const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,hit=(x,y)=>el===document.elementFromPoint(x,y)||el.contains(document.elementFromPoint(x,y));return {coarse:matchMedia("(any-pointer:coarse)").matches,width:r.width,height:r.height,focus:el===document.activeElement,full:r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth,edges:[[x,r.top+1.5],[x,r.bottom-1.5],[r.left+1.5,y],[r.right-1.5,y],[x,y]].map(([x,y])=>hit(x,y)),footprint:[[x,y-21],[x,y+21],[x-21,y],[x+21,y]].map(([x,y])=>hit(x,y))};});
 console.log("PUBLIC_SEARCH_FOOTPRINT",JSON.stringify({width,height,scale,touch,dir,observed}));
 assert.ok(observed.coarse===touch&&observed.focus&&observed.full&&observed.edges.every(Boolean),JSON.stringify(observed));
 if(touch)assert.ok(observed.width>=44&&observed.height>=44&&observed.footprint.every(Boolean),JSON.stringify(observed));
 else assert.ok(observed.height<44,JSON.stringify(observed));
 await search.fill("Salma");assert.equal(await sidebar.locator(".ph-member").count(),1);assert.equal(await sidebar.locator(".ph-member strong").textContent(),"Salma Hassan");
 assert.equal(await search.inputValue(),"Salma");assert.ok(await search.evaluate(el=>el===document.activeElement));
 assert.ok(await p.evaluate(()=>fixture.calls.length===1&&fixture.calls.every(c=>c.op==="channel-list"&&c.body==null)));
});

for(const width of [320,1180])for(const mode of ["same","reordered","removed"])test("Public member Tasks Back restores the exact invoking row · "+mode+" at "+width,async t=>{
 const p=await mount(t,width,undefined,{height:480,passiveDirectory:true});
 await p.evaluate(async()=>{
   const id=fixture.info.members[0].id;
   fixture.info.tasks=Array.from({length:20},(_,i)=>({key:"peer:"+(100+i),title:"Review public lesson "+(100+i),state:"open",workers:[id],links:[]}));
   await home.refresh();fixture.calls.length=0;
 });
 await menu(p,width);await p.locator('.ph-list [data-anchor="member:reader-0"]').press("Enter");
 const side=p.locator(".ph-side"),heading=side.locator(".ph-heading h2"),row=side.locator('[data-anchor="task:peer:110"]');
 await heading.getByText("Ana Cruz",{exact:true}).waitFor();await row.waitFor();
 await row.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const geometry=locator=>locator.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),pane=el.closest(".ph-panel").querySelector(".ph-content"),b=pane.getBoundingClientRect();return {focused:el===document.activeElement,full:elementPlacement(el)?.full,scroll:pane.scrollTop,top:r.top,bottom:r.bottom,paneTop:b.top+pane.clientTop,paneBottom:b.top+pane.clientTop+pane.clientHeight,height:innerHeight,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 const before=await geometry(row);assert.ok(before.focused&&before.scroll>0&&before.full&&before.hit,JSON.stringify(before));
 await p.keyboard.press("Enter");await side.locator(".ph-title").getByText("Review public lesson 110",{exact:true}).waitFor();
 const back=side.getByRole("button",{name:"Back",exact:true});assert.ok(await back.evaluate(el=>el===document.activeElement));
 if(mode!=="same")await p.evaluate(async mode=>{
   const at=fixture.info.tasks.findIndex(item=>item.key==="peer:110"),[item]=fixture.info.tasks.splice(at,1);
   if(mode==="reordered")fixture.info.tasks.splice(14,0,item);
   await home.refresh();
 },mode);
 await back.press("Enter");await heading.getByText("Ana Cruz",{exact:true}).waitFor();
 const active=await p.evaluate(()=>({anchor:document.activeElement.dataset.anchor||"",tag:document.activeElement.tagName,label:document.activeElement.getAttribute("aria-label")||document.activeElement.textContent}));
 const after=await geometry(mode==="removed"?heading:row);console.log("PUBLIC_MEMBER_TASK_BACK",JSON.stringify({width,mode,before,active,after}));
 assert.ok(after.focused&&after.full&&after.hit,JSON.stringify({active,before,after}));
 if(mode==="removed"){
   assert.equal(active.tag,"H2");assert.equal(await row.count(),0);
   await p.keyboard.press("Tab");assert.ok(await side.locator('[data-anchor="task:peer:100"]:focus').count());
 }else{
   assert.equal(active.anchor,"task:peer:110");
   await p.keyboard.press("Tab");const next=mode==="same"?"111":"115";
   assert.ok(await side.locator('[data-anchor="task:peer:'+next+'"]:focus').count());
 }
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null])),mode==="same"?[]:[["channel-list",null]]);
});
for(const status of [401,403])test("Participant terminal authorization notice is readable at 320x180 · "+status,async t=>{
 const p=await mount(t,320,undefined,{height:180,passiveDirectory:true});
 await p.evaluate(async status=>{fixture.calls.length=0;fixture.directoryError=status;await home.refresh();},status);
 const notice=p.locator("#participant-home > .ph-notice");await notice.waitFor();
 assert.equal(await notice.innerText(),"This workspace is unavailable.");
 assert.equal(await notice.getAttribute("role"),"status");
 assert.equal(await p.locator("#participant-home > *").count(),1);
 const result=await notice.evaluate(el=>{
  el.style.setProperty("font-size",parseFloat(getComputedStyle(el).fontSize)*3+"px","important");
  scrollTo(0,0);const n=el.firstChild,q=new Range();let total=0,full=0,hit=0,positive=0;
  for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;total++;
   q.setStart(n,i);q.setEnd(n,i+1);let b=q.getBoundingClientRect();positive+=Number(b.width>0&&b.height>0);
   scrollBy({top:b.top+b.height/2-innerHeight/2,behavior:"instant"});b=q.getBoundingClientRect();const r=el.getBoundingClientRect();
   full+=Number(b.left>=Math.max(0,r.left)-.6&&b.right<=Math.min(innerWidth,r.right)+.6&&b.top>=Math.max(0,r.top)-.6&&b.bottom<=Math.min(innerHeight,r.bottom)+.6);
   hit+=Number(el.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2)));
  }
  return {total,positive,full,hit,client:el.clientHeight,scroll:el.scrollHeight,inner:el.scrollTop,doc:document.documentElement.scrollWidth};
 });
 console.log("TERMINAL_WORKSPACE_NOTICE",JSON.stringify({status,result}));
 assert.equal(result.total,27);
 assert.ok(result.positive===27&&result.full===27&&result.hit===27&&result.inner===0&&result.scroll<=result.client+1&&result.doc<=320,JSON.stringify(result));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null])),[["channel-list",null]]);
 assert.equal(await p.locator("#participant-home button").count(),0);
});

for(const width of [320,900,1180])for(const change of ["removed","readded","pending","refused"])test("People return after membership change · "+change+" at "+width,async t=>{
 const p=await mount(t,width,undefined,{height:480});
 const side=p.locator(".ph-side"),people=p.locator(".ph-main .ph-people");
 await people.press("Enter");
 await side.locator('[data-anchor="member:ana"]').press("Enter");
 const back=side.getByRole("button",{name:"Back",exact:true});
 await p.evaluate(change=>{
   fixture.calls.length=0;
   fixture.groupMembers=["kai"];
   fixture.info.channels[0].revision++;
   if(change==="readded"){fixture.groupMembers.push("ana");fixture.info.channels[0].revision++;}
   fixture.wait=change==="pending";
   if(change==="refused")fixture.channelError=403;
   fixture.refreshing=home.refresh();
 },change);
 if(change==="pending")await p.waitForFunction(()=>fixture.release);
 else await p.evaluate(()=>fixture.refreshing);
 assert.ok(await back.evaluate(el=>el===document.activeElement));
 await back.press("Enter");
 if(change==="pending"||change==="refused"){
   assert.ok(await side.isHidden());
   assert.ok(await p.locator("#ph-current").evaluate(el=>el===document.activeElement));
   assert.equal(await people.count(),0);
   if(change==="pending"){
     await p.evaluate(async()=>{fixture.release();await fixture.refreshing;});
   }else{
     await p.getByText("This conversation is no longer available.",{exact:true}).waitFor();
     await p.evaluate(async()=>{fixture.channelError=0;await home.refresh();});
   }
   await people.press("Enter");
 }else{
   const target=change==="removed"?side.locator("h2"):side.locator('[data-anchor="member:ana"]');
   assert.ok(await target.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
   assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list","channel-read"]);
 }
 assert.equal(await side.locator("h2").innerText(),"People");
 const members=await side.locator("button.ph-member").evaluateAll(rows=>rows.map(r=>r.dataset.anchor));
 assert.deepEqual(members,change==="readded"?["member:kai","member:ana"]:["member:kai"]);
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const [surface,mode] of [["task","same"],["task","reordered"],["task","removed"],["people","same"]])test("Nested member Back restores invoking row · "+[surface,mode,width].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height:480,passiveDirectory:surface==="task"});
 await p.evaluate(async surface=>{
  const members=Array.from({length:24},(_,i)=>({id:"member-"+i,name:"Reading member "+i,role:"Educational reviewer"}));
  fixture.info.members=members;
  if(surface==="task")fixture.info.tasks=[{key:"peer:100",title:"Fictional public lesson",state:"open",workers:members.map(m=>m.id),links:[]}];
  else fixture.groupMembers=members.map(m=>m.id);
  await home.refresh();
 },surface);
 const side=p.locator(".ph-side"),heading=side.locator(".ph-heading h2"),row=side.locator('[data-anchor="member:member-18"]');
 if(surface==="task")await p.locator('.ph-main [data-anchor="task:peer:100"]').press("Enter");
 else{await menu(p,width);await p.locator('[data-anchor="channel:1"]').press("Enter");await p.locator(".ph-main .ph-people").press("Enter");}
 await heading.getByText(surface==="task"?"Task":"People",{exact:true}).waitFor();await row.waitFor();
 const geometry=locator=>locator.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),pane=el.closest(".ph-panel").querySelector(".ph-content");return {focused:el===document.activeElement,full:elementPlacement(el)?.full,scroll:pane.scrollTop,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 await row.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const before=await geometry(row);assert.ok(before.focused&&before.scroll>0&&before.full&&before.hit,JSON.stringify(before));
 await p.keyboard.press("Enter");await heading.getByText("Reading member 18",{exact:true}).waitFor();
 const back=side.getByRole("button",{name:"Back",exact:true});assert.ok(await back.evaluate(el=>el===document.activeElement));
 await p.evaluate(()=>fixture.calls.length=0);
 if(mode!=="same")await p.evaluate(async mode=>{const workers=fixture.info.tasks[0].workers,at=workers.indexOf("member-18");workers.splice(at,1);if(mode==="reordered")workers.splice(20,0,"member-18");await home.refresh();},mode);
 await back.press("Enter");await heading.getByText(surface==="task"?"Task":"People",{exact:true}).waitFor();
 const active=await p.evaluate(()=>({anchor:document.activeElement.dataset.anchor||"",tag:document.activeElement.tagName,label:document.activeElement.getAttribute("aria-label")||document.activeElement.textContent}));
 const after=await geometry(mode==="removed"?heading:row);console.log("NESTED_MEMBER_BACK",JSON.stringify({width,surface,mode,before,active,after}));
 assert.ok(after.focused&&after.full&&after.hit,JSON.stringify({active,before,after}));
 if(mode==="removed"){assert.equal(active.tag,"H2");assert.equal(await row.count(),0);await p.keyboard.press("Tab");assert.ok(await side.locator('[data-anchor="member:member-0"]:focus').count());}
 else{assert.equal(active.anchor,"member:member-18");await p.keyboard.press("Tab");const next=mode==="same"?"19":"21";assert.ok(await side.locator('[data-anchor="member:member-'+next+'"]:focus').count());}
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null])),mode==="same"?[]:[["channel-list",null]]);
});

for(const width of [320,1180])test("Participant People exact roster projection lookup bound "+width,async t=>{
 const p=await mount(t,width,undefined,{height:480});
 await p.evaluate(async()=>{const members=Array.from({length:1000},(_,i)=>({id:"scale-member-"+i,name:"Reader "+i,role:"Educational reviewer"}));fixture.info.members=members;fixture.groupMembers=members.slice(-64).map(m=>m.id);await home.refresh();});
 const rosterIds=Array.from({length:1000},(_,i)=>"scale-member-"+i).sort();
 assert.deepEqual(await p.evaluate(()=>fixture.info.members.map(m=>m.id).sort()),rosterIds);
 assert.deepEqual(await p.locator('.ph-list button[data-anchor^="member:"]').evaluateAll(es=>es.map(e=>e.dataset.anchor.slice(7)).sort()),rosterIds);
 await menu(p,width);await p.locator('[data-anchor="channel:1"]').press("Enter");const people=p.locator(".ph-main .ph-people");await people.waitFor();
 // Count roster comparisons, not timing noise; require all supported room rows.
 await p.evaluate(()=>{window.memberChecks=0;window.originalFind=Array.prototype.find;Array.prototype.find=function(fn,thisArg){if(typeof this[0]?.id!=="string"||!this[0].id.startsWith("scale-member-"))return originalFind.call(this,fn,thisArg);return originalFind.call(this,(...args)=>{memberChecks++;return fn.apply(thisArg,args);});};});
 await people.press("Enter");const side=p.locator(".ph-side"),rows=side.locator('button.ph-member[data-anchor]');await rows.last().waitFor();
 const expected=Array.from({length:64},(_,i)=>"member:scale-member-"+(936+i));
 assert.deepEqual(await rows.evaluateAll(es=>es.map(e=>e.dataset.anchor)),expected);const checked=await p.evaluate(()=>memberChecks);console.log("MEMBER_LOOKUPS",JSON.stringify({width,checked}));
 assert.ok(checked<=1000,JSON.stringify({width,checked}));
 await p.evaluate(async()=>{fixture.info.members.at(-1).role="Changed reviewer role";await home.refresh();});
 assert.deepEqual(await rows.evaluateAll(es=>es.map(e=>e.dataset.anchor)),expected);assert.equal(await rows.last().locator("small").textContent(),"Changed reviewer role");
 assert.ok(await p.evaluate(()=>memberChecks)<=1000);
 await p.evaluate(()=>Array.prototype.find=originalFind);assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&c.body==null)));
});

for(const [width,height,scale,dir,touch] of [[1180,180,2,"ltr",false],[1180,180,3,"rtl",false],[568,180,2,"rtl",false],[568,180,3,"ltr",false],[1180,760,1,"ltr",false],[568,760,1,"rtl",false],[568,180,2,"ltr",true],[568,180,3,"rtl",true]])test("Participant populated conversation · recovery notice aperture "+[width,height,scale,dir,touch].join(" "),async t=>{
 const p=await mount(t,width,"UTC",{height,touch});
 const main=p.locator(".ph-main");
 await main.locator('[data-message="42"]').waitFor();
 await p.evaluate(async()=>{fixture.channelError=503;fixture.add(1,43,"ana","A later fictional update.");await home.refresh();});
 const note=main.locator(".ph-chat > .ph-notice"),retry=button(note,"Try again");await retry.waitFor();
 assert.ok(await main.locator('[data-message="42"]').isVisible());
 await p.evaluate(({scale,dir})=>{document.documentElement.dir=dir;const root=document.querySelector("#participant-home"),nodes=[root,...root.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},{scale,dir});
 await retry.focus();
 const geometry=()=>retry.evaluate(async e=>{const g=(await import("/ui.js")).elementPlacement(e),r=e.getBoundingClientRect();return {focus:e===document.activeElement,full:g?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),h:r.height,note:e.parentElement.clientHeight};});
 const initial=await geometry();
 const ink=await note.evaluate(async note=>{
   const text=note.firstChild,chat=note.closest(".ph-chat"),{elementPlacement}=await import("/ui.js"),glyphs=[];
   for(let i=0;i<text.length;i++)if(text.data[i].trim()){
      const range=document.createRange();range.setStart(text,i);range.setEnd(text,i+1);
      for(const port of [note,chat,document.scrollingElement]){
        const r=range.getBoundingClientRect(),b=port===document.scrollingElement?{top:0,bottom:innerHeight}:port.getBoundingClientRect();
        port.scrollTop+=(r.top+r.bottom-b.top-b.bottom)/2;
      }
      const r=range.getBoundingClientRect(),n=note.getBoundingClientRect(),g=elementPlacement(note),clip=g.clip;
      glyphs.push(r.width>0&&r.height>0&&r.top>=Math.max(clip.top,n.top)-.5&&r.bottom<=Math.min(clip.bottom,n.bottom)+.5&&r.left>=Math.max(clip.left,n.left)-.5&&r.right<=Math.min(clip.right,n.right)+.5&&note.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   }
   return {count:glyphs.length,visible:glyphs.filter(Boolean).length};
 });
 await retry.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 const after=await geometry();console.log("PARTICIPANT_RECOVERY_NOTICE",JSON.stringify({width,height,scale,dir,touch,initial,ink,after}));
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),touch);
 assert.ok(initial.focus&&initial.full&&initial.hit&&after.focus&&after.full&&after.hit,JSON.stringify({initial,after}));
 assert.ok(ink.count>0&&ink.visible===ink.count,JSON.stringify(ink));
 assert.equal(await main.locator("textarea").count(),1);
 await noParticipantWrites(p);
});

for(const kind of ["member","task"])for(const mode of ["same","reordered","removed"])
test("Desktop participant Search Back restores the exact root result · "+kind+" "+mode,async t=>{
 const p=await mount(t,1180,undefined,{height:480});
 const draft=typed(p,"Message #Release planning");
 await draft.fill("An unsent thought");
 await p.evaluate(async()=>{
   fixture.info.members.push(...Array.from({length:20},(_,i)=>({id:"reader-"+i,name:"Reading member "+i,role:"Educational reviewer"})));
   fixture.info.tasks.push(...Array.from({length:20},(_,i)=>({key:"peer:"+(100+i),title:"Reading task "+i,state:"open",workers:[],links:[]})));
   await home.refresh();
 });
 const sidebar=p.locator(".ph-sidebar"),search=sidebar.getByRole("searchbox"),side=p.locator(".ph-side");
 const anchor=kind==="member"?"member:reader-10":"task:peer:110",row=sidebar.locator('[data-anchor="'+anchor+'"]');
 await search.fill("Reading");
 const placement=locator=>locator.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect();
   return {focused:el===document.activeElement,full:elementPlacement(el)?.full,
     hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 await row.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 assert.deepEqual(await placement(row),{focused:true,full:true,hit:true});
 await p.keyboard.press("Enter");
 const back=side.getByRole("button",{name:"Back",exact:true});await back.waitFor();
 assert.ok(await back.evaluate(e=>e===document.activeElement));
 if(mode!=="same")await p.evaluate(async ({kind,mode})=>{
   const rows=kind==="member"?fixture.info.members:fixture.info.tasks;
   const at=rows.findIndex(row=>kind==="member"?row.id==="reader-10":row.key==="peer:110");
   const [item]=rows.splice(at,1);
   if(mode==="reordered")rows.push(item);
   await home.refresh();
 },{kind,mode});
 await back.press("Enter");await side.waitFor({state:"hidden"});
 const actual=await p.evaluate(()=>({anchor:document.activeElement.dataset.anchor??null,
   label:document.activeElement.getAttribute("aria-label"),cls:document.activeElement.className}));
 const target=mode==="removed"?search:row;
 console.log("ROOT_SEARCH_BACK",JSON.stringify({kind,mode,actual}));
 assert.deepEqual(await placement(target),{focused:true,full:true,hit:true},JSON.stringify(actual));
 if(mode==="removed")assert.equal(await row.count(),0);
 assert.equal(await search.inputValue(),"Reading");
 assert.equal(await draft.inputValue(),"An unsent thought");
 await noParticipantWrites(p);
});

for(const [width,opening,returning] of [[320,"keyboard","keyboard"],[1180,"pointer","keyboard"],[1180,"keyboard","pointer"]])
test("Participant root Search Back retains compact and pointer navigation · "+[width,opening,returning].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height:480});
 await menu(p,width);
 const sidebar=p.locator(".ph-sidebar"),search=sidebar.getByRole("searchbox"),side=p.locator(".ph-side");
 await search.fill("engineer");
 const row=sidebar.locator('[data-anchor="member:ana"]');
 if(opening==="keyboard")await row.press("Enter");else await row.click();
 const back=side.getByRole("button",{name:"Back",exact:true});await back.waitFor();
 if(returning==="keyboard")await back.press("Enter");else await back.click();
 await side.waitFor({state:"hidden"});
 assert.ok(await p.locator(".ph-main .ph-people").evaluate(el=>el===document.activeElement));
 assert.equal(await sidebar.locator(".ph-search input").inputValue(),"engineer");
 if(width===320)assert.ok(await sidebar.isHidden());
 await noParticipantWrites(p);
});

// An already-open channel must keep one consistent local calendar after a
// browser timezone change, including a cached message and its next update.
for(const width of [320,1180])test("Participant channel local dates after a timezone change "+width,async t=>{
  const p=await mount(t,width);
  const first=42,second=43,at=Date.parse("2027-01-17T00:30:00Z")/1000;
  // Keep all existing data before the distinctive date and use a real
  // channel refresh to install the final original message before the switch.
  await p.evaluate(async({first,at})=>{
    fixture.messages[1].find(m=>m.id===first).created_at=at;
    fixture.info.channels[0].revision++;
    await home.refresh("chat");
  },{first,at});
  const beforeRow=p.locator(".ph-main [data-message='"+first+"'] time");
  await beforeRow.waitFor();
  const expected=()=>p.evaluate(({at})=>{
    const options={weekday:"short",month:"short",day:"numeric",year:"numeric"};
    const short={hour:"numeric",minute:"2-digit"};
    const one=new Date(at*1000),two=new Date((at+60)*1000);
    return {heading:new Intl.DateTimeFormat([],options).format(one),times:[one,two].map(date=>date.toLocaleTimeString([],short)),titles:[one,two].map(date=>date.toLocaleString()),zone:Intl.DateTimeFormat().resolvedOptions().timeZone};
  },{at});
  const before=await expected();
  const measure=()=>p.evaluate(({first,second})=>{
    const feed=document.querySelector(".ph-main .ph-feed"),row=id=>feed.querySelector("[data-message='"+id+"'] time");
    const rows=[row(first),row(second)];
    return {headings:[...feed.querySelectorAll(".ph-day")].map(e=>e.textContent),times:rows.map(e=>e?.textContent),titles:rows.map(e=>e?.title),dateTimes:rows.map(e=>e?.dateTime)};
  },{first,second});
  const initial=await measure();assert.ok(initial.headings.includes(before.heading));assert.equal(initial.times[0],before.times[0]);
  await beforeRow.evaluate(e=>{window._timezoneOriginalTime=e;window._timezoneOriginalRow=e.closest("[data-message]");});
  const draft=typed(p,"Message #Release planning");await draft.fill("Retain my fictional draft");
  const client=await p.context().newCDPSession(p);
  const west=await p.evaluate(at=>new Intl.DateTimeFormat([], {weekday:"short",month:"short",day:"numeric",year:"numeric",timeZone:"America/Los_Angeles"}).format(new Date(at*1000)),at);
  await client.send("Emulation.setTimezoneOverride",{timezoneId:before.heading===west?"UTC":"America/Los_Angeles"});
  const after=await expected();assert.notEqual(after.heading,before.heading);assert.notEqual(after.times[0],before.times[0]);
  await p.evaluate(async({second,at})=>{
    fixture.add(1,second,"kai","Fictional timezone followup");
    fixture.messages[1].find(m=>m.id===second).created_at=at+60;
    await home.refresh("chat");
  },{second,at});
  await p.getByText("Fictional timezone followup",{exact:true}).waitFor();
  const actual=await measure();console.log("PARTICIPANT_TZ",JSON.stringify({width,before,initial,after,actual}));
  assert.ok(actual.headings.includes(after.heading),"Day header uses current local timezone");
  assert.ok(!actual.headings.includes(before.heading),"Stale former-zone day heading must not survive");
  assert.deepEqual(actual.times,after.times,"Both existing and new rows use current local time");
  assert.deepEqual(actual.titles,after.titles);assert.deepEqual(actual.dateTimes,[new Date(at*1000).toISOString(),new Date((at+60)*1000).toISOString()]);
  assert.ok(await beforeRow.evaluate(e=>e===window._timezoneOriginalTime&&e.closest("[data-message]")===window._timezoneOriginalRow),"Existing message and timestamp nodes remain attached");
  assert.equal(await draft.inputValue(),"Retain my fictional draft");
  assert.ok(await draft.evaluate(e=>e===document.activeElement),"Current draft retains keyboard focus");
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),0);
  await client.detach();
});

test("Participant cached channel regroups days on a zone change without reading again",async t=>{
  const p=await mount(t,1180),client=await p.context().newCDPSession(p);
  await client.send("Emulation.setTimezoneOverride",{timezoneId:"UTC"});
  await p.evaluate(async()=>{
    fixture.messages[1].find(m=>m.id===42).created_at=Date.parse("2027-01-16T00:30:00Z")/1000;
    fixture.info.channels[0].revision++;
    await home.refresh("chat");
  });
  const days=p.locator(".ph-main .ph-day");
  const stamp=await p.locator(".ph-main [data-message='42'] time").elementHandle();
  const reads=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read").length);
  const prior=await reads();
  assert.equal(await days.count(),2);
  for(const timezoneId of ["America/Los_Angeles","UTC"]){
    await client.send("Emulation.setTimezoneOverride",{timezoneId});
    await p.evaluate(()=>home.refresh("chat"));
    assert.equal(await days.count(),timezoneId==="UTC"?2:1);
    assert.ok(await stamp.evaluate(el=>el.isConnected&&el.title===new Date(el.dateTime).toLocaleString()));
    assert.equal(await reads(),prior);
  }
  await client.detach();
});

test("Participant channel retained times follow a locale change in the same zone",async t=>{
  const p=await mount(t,320,"UTC"),client=await p.context().newCDPSession(p);
  const stamp=p.locator(".ph-main [data-message='42'] time");
  const saved=await stamp.elementHandle(),instant=await stamp.getAttribute("datetime");
  const draft=typed(p,"Message #Release planning");
  await draft.fill("Keep this draft");
  for(const locale of ["fr-FR","ar-EG","en-US"]){
    await client.send("Emulation.setLocaleOverride",{locale:locale.replace("-","_")});
    const expected=await p.evaluate(async iso=>{
      await home.refresh("chat");
      const d=new Date(iso),{locale,timeZone}=Intl.DateTimeFormat().resolvedOptions();
      return {locale,timeZone,title:d.toLocaleString(),text:d.toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})};
    },instant);
    assert.equal(expected.locale,locale);assert.equal(expected.timeZone,"UTC");
    assert.deepEqual(await saved.evaluate(el=>[el.isConnected,el.dateTime,el.title,el.textContent]),
      [true,instant,expected.title,expected.text]);
    assert.ok(await draft.evaluate(el=>document.activeElement===el&&el.value==="Keep this draft"));
  }
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),0);
  await client.detach();
});

for(const width of [320,1180])for(const mode of ["composer","message action","thread composer","newer search"])
test("Participant channel withdrawal keeps neutral focus · "+mode+" at "+width,async t=>{
 const p=await mount(t,width,"UTC",{height:640});p.setDefaultTimeout(10000);
 const main=p.locator(".ph-main"),side=p.locator(".ph-side"),draft=main.locator("textarea"),search=p.getByRole("searchbox");
 const text="Fictional private draft for first channel";
 await draft.fill(text);await draft.evaluate(e=>e.setSelectionRange(3,10,"backward"));
 const initial=await draft.elementHandle();
 let target=draft;
 if(mode==="message action"){
  target=main.locator('[data-message="42"] .message-more');await target.focus();await target.scrollIntoViewIfNeeded();
 }else if(mode==="thread composer"){
  await main.locator('[data-message="40"] .ph-reply').press("Enter");
  target=side.locator("textarea");await target.waitFor();await target.fill("Fictional thread draft");
 }
 const geometry=el=>el.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),at=elementPlacement(e),r=at?.rect;return {active:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:!!at?.full,hit:!!r&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),tag:e.tagName,id:e.id};});
 const before=await geometry(target);assert.ok(before.active&&before.keyboard&&before.full&&before.hit,JSON.stringify(before));
 const retired=await target.elementHandle();
 if(mode==="newer search"){
  // The authoritative response is held across a later explicit focus.
  await p.evaluate(()=>{fixture.calls.length=0;fixture.info.channels.shift();fixture.holdDirectory=true;fixture.pendingWithdrawal=home.refresh();});
  await p.waitForFunction(()=>fixture.releaseDirectory);
  if(width===320)await button(p,"Workspace").press("Enter");
  await search.fill("Design");await search.evaluate(e=>e.setSelectionRange(1,4,"backward"));
  assert.ok(await search.evaluate(e=>e===document.activeElement));
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pendingWithdrawal;});
 }else await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.channels.shift();await home.refresh();});
 const heading=main.locator("#ph-current");await heading.waitFor({state:mode==="newer search"&&width===320?"attached":"visible"});
 assert.equal(await heading.textContent(),"# Design");await main.locator("textarea").waitFor({state:mode==="newer search"&&width===320?"attached":"visible"});
 assert.equal(await main.locator("textarea").inputValue(),"");
 assert.ok(!await initial.evaluate(e=>e.isConnected)&&!await retired.evaluate(e=>e.isConnected));
 assert.equal(await p.evaluate(()=>home.hasDraft()),false);
 assert.equal(await p.getByText(text,{exact:true}).count(),0);
 const after=await geometry(mode==="newer search"?search:heading);
 console.log("PARTICIPANT_WITHDRAW_FOCUS",JSON.stringify({width,mode,before,after,actualFocus:await p.evaluate(()=>({tag:document.activeElement.tagName,id:document.activeElement.id,className:document.activeElement.className}))}));
 assert.ok(after.active&&after.keyboard&&after.full&&after.hit,JSON.stringify(after));
 if(mode==="newer search")assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Design",1,4,"backward"]);
 else{
  // The neutral heading must not activate the different channel's editor.
  await p.keyboard.press("Enter");assert.ok(await heading.evaluate(e=>e===document.activeElement));
  assert.equal(await main.locator("textarea").inputValue(),"");
 }
 await noParticipantWrites(p);
 assert.ok(!(await p.evaluate(()=>fixture.calls)).some(c=>c.op==="channel-read"&&c.query.includes("group:1")));
});

for(const width of [320,1180])for(const mode of ["target","newer search"])test("Independent participant revoked nested thread retires current person focus "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{height:640});p.setDefaultTimeout(10000);
 const main=p.locator(".ph-main"),side=p.locator(".ph-side"),search=p.getByRole("searchbox");
 await menu(p,width);
 await p.locator(".ph-list .ph-nav").filter({hasText:"Design"}).press("Enter");
 await main.locator("textarea").waitFor();
 await menu(p,width);
 await search.fill("Check the release notes");
 await p.locator('.ph-list [data-anchor="task:peer:3"]').press("Enter");
 await side.getByRole("button",{name:/Discussion in #Release planning/}).press("Enter");
 await side.getByText("Thread",{exact:true}).waitFor();
 await side.locator('[data-message="40"] .ph-author').press("Enter");
 const back=side.getByRole("button",{name:"Back",exact:true});await back.waitFor();
 assert.ok(await back.evaluate(e=>e===document.activeElement));
 const old=await back.elementHandle();
 if(mode==="newer search"){
  await p.evaluate(()=>{fixture.calls.length=0;fixture.info.channels.shift();fixture.holdDirectory=true;fixture.pendingWithdrawal=home.refresh();});
  await p.waitForFunction(()=>fixture.releaseDirectory);
  if(width===320){for(let n=0;n<3;n++)await side.getByRole("button",{name:"Back",exact:true}).press("Enter");await menu(p,width);}
  await search.fill("Design");await search.evaluate(e=>e.setSelectionRange(1,4,"backward"));
  assert.ok(await search.evaluate(e=>e===document.activeElement));
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pendingWithdrawal;});
 }else await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.channels.shift();await home.refresh();});
 await side.waitFor({state:"hidden"});
 const result=await p.evaluate(()=>({tag:document.activeElement.tagName,id:document.activeElement.id,text:document.activeElement.textContent.slice(0,40),main:document.querySelector("#ph-current").textContent}));
 console.log("NESTED_WITHDRAW",JSON.stringify({width,mode,result}));
 assert.ok(!await old.evaluate(e=>e.isConnected));
 assert.equal(result.main,"# Design");
 if(mode==="newer search"){
  assert.ok(await search.evaluate(e=>e===document.activeElement));
  assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Design",1,4,"backward"]);
 }else assert.equal(result.id,"ph-current");
 assert.ok(!(await p.evaluate(()=>fixture.calls)).some(c=>c.op==="channel-read"&&c.query.includes("group:1")));
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["same","reordered","removed","pointer back"])
test("Participant task discussion keyboard Back restores exact current opener · "+width+" "+mode,async t=>{
 const p=await mount(t,width,undefined,{height:480}),side=p.locator(".ph-side");
 await p.evaluate(async()=>{
   fixture.info.tasks[0].links=[{thread:"group:1",id:39},{thread:"group:1",id:40}];
   await home.refresh("work");
 });
 await menu(p,width);
 await p.locator('.ph-nav[data-anchor="tasks"]').press("Enter");
 await p.locator('.ph-main [data-anchor="task:peer:3"]').press("Enter");
 const anchor="discussion:1:40",row=side.locator('[data-anchor="'+anchor+'"]'),other=side.locator('[data-anchor="discussion:1:39"]');
 await row.waitFor();await other.waitFor();
 const placement=locator=>locator.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect();
   return {focused:el===document.activeElement,full:elementPlacement(el)?.full,
     hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 await row.focus();await row.scrollIntoViewIfNeeded();
 assert.deepEqual(await placement(row),{focused:true,full:true,hit:true});
 await p.keyboard.press("Enter");const draft=typed(p,"Reply in thread");await draft.waitFor();
 const route=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read").at(-1).query);
 const q=new URLSearchParams(route);assert.equal(q.get("member"),"group:1");assert.equal(q.get("root"),"40");
 await draft.fill("Unsent exact discussion draft");
 if(mode==="reordered"||mode==="removed")await p.evaluate(async mode=>{
   const links=fixture.info.tasks[0].links;
   if(mode==="removed")links.splice(links.findIndex(l=>l.thread==="group:1"&&l.id===40),1);
   else links.reverse();
   await home.refresh("work");
 },mode);
 const back=side.getByRole("button",{name:"Back",exact:true});
 if(mode==="pointer back")await back.click();else await back.press("Enter");
 await side.getByRole("heading",{name:"Task",exact:true}).waitFor();await other.waitFor();
 const target=mode==="removed"?side.locator(".ph-heading h2"):mode==="pointer back"?back:row;
 const actual=await p.evaluate(()=>({anchor:document.activeElement.dataset.anchor??null,
   label:document.activeElement.getAttribute("aria-label"),cls:document.activeElement.className}));
 console.log("PARTICIPANT_DISCUSSION_BACK",JSON.stringify({width,mode,actual}));
 assert.deepEqual(await placement(target),{focused:true,full:true,hit:true},JSON.stringify(actual));
 if(mode==="removed")assert.equal(await row.count(),0);
 else{
   await row.press("Enter");await draft.waitFor();
   assert.equal(await draft.inputValue(),"Unsent exact discussion draft");
 }
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const dir of ["ltr","rtl"])
test("Public task identity · exact collision, literal marker, filtered detail and removal "+width+" "+dir,async t=>{
 const p=await mount(t,width,undefined,{height:600}),title="Review educational notes",
   rows=[{key:"peer:3",title,state:"open",workers:["ana"],links:[{id:39,thread:"group:1"}]},
     {key:"peer:4",title,state:"open",workers:["ana"],links:[{id:40,thread:"group:1"}]},
     {key:"peer:5",title:title+" · peer:3",state:"open",workers:["kai"],links:[]},
     {key:"peer:6",title:"Read the glossary",state:"open",workers:[],links:[]}];
 await p.evaluate(async ({rows,dir})=>{document.documentElement.dir=dir;fixture.info.tasks=rows;await home.refresh();fixture.calls.length=0;},{rows,dir});
 await menu(p,width);await p.locator('.ph-list [data-anchor="tasks"]').press("Enter");
 const main=p.locator(".ph-main"),side=p.locator(".ph-side"),sidebar=p.locator(".ph-sidebar"),task=(pane,id)=>pane.locator('[data-anchor="task:peer:'+id+'"]');
 await task(main,3).waitFor();
 const titles=await main.locator(".ph-task strong").allTextContents(),expected=[title+" · peer:3",title+" · peer:4",title+" · peer:3 · peer:5","Read the glossary"];
 const ax=await main.ariaSnapshot();
 console.log("PUBLIC_TASK_IDENTITY",JSON.stringify({width,dir,titles,ax}));
 assert.deepEqual(titles,expected);
 for(const [index,id] of [3,4,5].entries()){
   const strong=task(main,id).locator("strong");
   assert.equal(await strong.locator("bdi").first().textContent(),rows[index].title);
   assert.equal(await strong.locator("bdi").last().textContent(),"peer:"+id);
   assert.equal(await strong.locator("bdi").last().getAttribute("dir"),"ltr");
   assert.equal(await main.getByRole("button",{name:"Open "+expected[index]+" "+(id===5?"Kai Lee":"Ana Cruz"),exact:true}).count(),1);
 }
 assert.equal(await task(main,6).locator("strong bdi").count(),0);
 for(const [id,link] of [[3,39],[4,40]]){
   const row=task(main,id);
   await row.press("Enter");await side.locator(".ph-title").waitFor();
   assert.equal(await side.locator(".ph-title").textContent(),title+" · peer:"+id);
   assert.equal(await side.locator(".ph-link").getAttribute("data-anchor"),"discussion:1:"+link);
   await side.getByRole("button",{name:"Back",exact:true}).press("Enter");
   assert.ok(await row.evaluate(el=>el===document.activeElement));
 }
 // The member's filtered subset must reserve an authored collision
 // outside that subset, including the other member's literal suffix.
 await menu(p,width);await sidebar.locator('[data-anchor="member:ana"]').press("Enter");
 assert.deepEqual(await side.locator(".ph-task strong").allTextContents(),expected.slice(0,2));
 await task(side,3).press("Enter");await side.locator(".ph-title").waitFor();
 assert.equal(await side.locator(".ph-title").textContent(),expected[0]);
 const back=side.getByRole("button",{name:"Back",exact:true});assert.ok(await back.evaluate(el=>el===document.activeElement));
 await p.evaluate(async()=>{fixture.info.tasks=fixture.info.tasks.filter(t=>t.key!=="peer:4");await home.refresh();});
 assert.equal(await side.locator(".ph-title").textContent(),title);assert.ok(await back.evaluate(el=>el===document.activeElement));
 await back.press("Enter");
 assert.equal(await task(side,3).locator("strong").textContent(),title);
 assert.ok(await task(side,3).evaluate(el=>el===document.activeElement));
 await side.getByRole("button",{name:"Back",exact:true}).press("Enter");
 await menu(p,width);const search=sidebar.getByRole("searchbox");await search.fill(title);
 assert.equal(await task(sidebar,3).locator("strong").textContent(),title);
 assert.equal(await task(sidebar,5).locator("strong").textContent(),rows[2].title);
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&c.body==null)));
});

for(const width of [320,1180])test("Public task identity · distinct rendered letters and preserved emoji "+width,async t=>{
 const p=await mount(t,width,undefined,{height:580}),make=(i,title)=>({key:"peer:"+i,title,state:"open",workers:["ana"],links:[]});
 const a="Review A\ufe0f",b="Review B\ufe0f",emoji="Check \u2708\ufe0f";
 const show=rows=>p.evaluate(async tasks=>{fixture.info.tasks=tasks;await home.refresh();},rows);
 await show([make(3,a),make(4,b),make(5,emoji)]);
 await menu(p,width);await p.locator('.ph-list [data-anchor="tasks"]').press("Enter");
 const main=p.locator(".ph-main"),first=main.locator('[data-anchor="task:peer:3"]'),label=first.locator("strong");
 await first.waitFor();
 assert.deepEqual(await main.locator(".ph-task strong").allTextContents(),["Review A","Review B",emoji]);
 const shot=()=>first.screenshot({animations:"disabled",scale:"css"});
 const before=await shot(),repeat=await shot();
 await show([make(3,b),make(4,a),make(5,emoji)]);
 assert.equal(await label.textContent(),"Review B");
 const {rasterChange}=require("./support/static_raster.cjs");
 assert.equal((await rasterChange(p,before,repeat)).changed,0);
 assert.ok((await rasterChange(p,before,await shot())).changed>0);
 await show([make(3,b),make(4,"Review B"),make(5,emoji)]);
 assert.equal(await label.textContent(),"Review B · peer:3");
 await first.press("Enter");
 const title=p.locator(".ph-side .ph-title");await title.waitFor();
 assert.equal(await title.textContent(),"Review B · peer:3");
 assert.deepEqual(await p.evaluate(()=>fixture.info.tasks.map(t=>t.title)),[b,"Review B",emoji]);
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["stationary","unrelated","literal collision","changed target","withdrawn","newer focus"])
test("Public task discussion held native Space · "+width+" "+mode,async t=>{
 const p=await mount(t,width,undefined,{height:600}),side=p.locator(".ph-side");
 if(mode==="literal collision")await p.evaluate(async()=>{
   fixture.info.channels[0].title="Release planning · Channel #2";
   fixture.info.channels[1].title="Release planning";
   fixture.info.channels.push({id:3,title:"Other channel",latest:0,revision:1,updated_at:0});
   fixture.messages[3]=[];await home.refresh();
 });
 await menu(p,width);await p.locator('.ph-list [data-anchor="tasks"]').press("Enter");
 await p.locator('.ph-main [data-anchor="task:peer:3"]').press("Enter");
 const link=side.locator('[data-anchor="discussion:1:40"]'),back=side.getByRole("button",{name:"Back",exact:true});
 await link.waitFor();await link.focus();
 const old=await link.elementHandle(),oldLabel=await link.textContent();
 await p.evaluate(()=>fixture.calls.length=0);
 await p.keyboard.down("Space");
 if(mode==="newer focus")await back.focus();
 if(mode!=="stationary")await p.evaluate(async mode=>{
   if(mode==="literal collision")fixture.info.channels[2].title="Release planning";
   else if(mode==="changed target")fixture.info.tasks[0].links[0].id=39;
   else if(mode==="withdrawn")fixture.info.channels.splice(0,1);
   else fixture.info.channels[1].title="Unrelated design change";
   await home.refresh();
 },mode);
 const same=["stationary","unrelated","newer focus"].includes(mode),
   observed=await old.evaluate(el=>({attached:el.isConnected,active:el===document.activeElement}));
 const live=await side.locator(".ph-link").allTextContents();
 console.log("PUBLIC_TASK_HELD_DISCUSSION",JSON.stringify({width,mode,observed,oldLabel,live}));
 assert.equal(observed.attached,same);
 if(same){
   assert.equal(live[0],oldLabel);assert.equal(observed.active,mode!=="newer focus");
 }else if(mode==="literal collision"){
   assert.notEqual(live[0],oldLabel);assert.equal(await link.count(),1);
 }else if(mode==="changed target"){
   assert.equal(await link.count(),0);assert.equal(await side.locator('[data-anchor="discussion:1:39"]').count(),1);
 }else assert.equal(await side.locator(".ph-link").count(),0);
 await p.keyboard.up("Space");
 const opened=["stationary","unrelated"].includes(mode);
 if(opened)await side.locator(".ph-chat").waitFor({state:"visible"});
 else{
   assert.equal(await side.locator(".ph-chat").count(),0);
   if(mode==="newer focus")assert.ok(await back.evaluate(el=>el===document.activeElement));
 }
 const reads=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&new URLSearchParams(c.query).has("root")).map(c=>new URLSearchParams(c.query).get("root")));
 assert.deepEqual(await reads(),opened?["40"]:[]);
 if(mode==="changed target"){
   await side.locator('[data-anchor="discussion:1:39"]').press("Enter");
   await side.locator(".ph-chat").waitFor({state:"visible"});
   assert.deepEqual(await reads(),["39"]);
 }
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&c.body==null)));
});
for(const width of [1030,900,320])for(const mode of ["main composer","main action","main reader","side newer","search newer"])
test("Participant detail breakpoint transfers only retiring main focus · "+width+" "+mode,async t=>{
 const p=await mount(t,1180,"UTC",{height:640,mouse:true});p.setDefaultTimeout(10000);
 const main=p.locator(".ph-main"),side=p.locator(".ph-side"),search=p.getByRole("searchbox");
 const draft=main.locator("textarea"),feed=main.locator(".ph-feed"),action=main.locator('[data-message="42"] .message-more');
 await main.locator('[data-message="40"] .ph-reply').press("Enter");
 const back=side.getByRole("button",{name:"Back",exact:true}),sideDraft=side.locator("textarea");
 await sideDraft.waitFor();
 const mainText="Fictional private channel draft.\nSecond line remains selected.\nThird line remains unsubmitted.";
 const threadText="Unrelated fictional thread draft.";
 await sideDraft.fill(threadText);await draft.fill(mainText);
 await draft.evaluate(e=>e.setSelectionRange(11,29,"backward"));
 const saved=()=>draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection,e.scrollTop]);
 const beforeDraft=await saved();
 let target=draft;
 if(mode==="main action"){target=action;await action.focus();await action.scrollIntoViewIfNeeded();}
 else if(mode==="main reader"){target=feed;await feed.focus();}
 else if(mode==="side newer"){target=back;await back.focus();}
 else if(mode==="search newer"){target=search;await search.fill("Design");await search.evaluate(e=>e.setSelectionRange(1,4,"backward"));}
 const before=await target.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),at=elementPlacement(e),r=at?.rect;
  return {same:e===document.activeElement,full:!!at?.full,hit:!!r&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 assert.ok(before.same&&before.full&&before.hit,JSON.stringify(before));
 const prior=await target.elementHandle();
 await p.evaluate(()=>fixture.calls.length=0);
 await p.setViewportSize({width,height:640});
 await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
 const heading=side.locator(".ph-heading h2"),next=mode.startsWith("main ")?heading:target;
 const after=await next.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),at=elementPlacement(e),r=at?.rect;
  return {same:e===document.activeElement,full:!!at?.full,hit:!!r&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 console.log("PARTICIPANT_MAIN_DETAIL_RETIRE",JSON.stringify({width,mode,before,after,
  actual:await p.evaluate(()=>({tag:document.activeElement.tagName,id:document.activeElement.id,cls:document.activeElement.className})),
  draft:await saved()}));
 assert.ok(after.same&&after.full&&after.hit,JSON.stringify(after));
 assert.ok(await prior.evaluate(e=>e.isConnected));
 if(mode.startsWith("main ")){
  assert.ok(await main.isHidden());
  await p.keyboard.press("Enter");assert.ok(await heading.evaluate(e=>e===document.activeElement));
 }
 if(mode==="search newer")assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Design",1,4,"backward"]);
 assert.deepEqual((await saved()).slice(0,4),beforeDraft.slice(0,4));
 assert.equal(await sideDraft.inputValue(),threadText);
 await p.setViewportSize({width:1180,height:640});
 await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
 assert.ok(await next.evaluate(e=>e===document.activeElement));
 assert.deepEqual(await saved(),beforeDraft);
 assert.equal(await sideDraft.inputValue(),threadText);
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const surface of ["Tasks","member","search"])
for(const mode of surface==="Tasks"?["timestamp"]:surface==="member"?["timestamp","links","label","role","marker","withdrawn","newer focus"]:["timestamp","links","label","marker","withdrawn","newer focus"])
test("Public task row held native Space · "+width+" "+surface+" "+mode,async t=>{
 const p=await mount(t,width,undefined,{height:600}),sidebar=p.locator(".ph-sidebar"),side=p.locator(".ph-side"),main=p.locator(".ph-main"),
   title="Check the release notes",search=sidebar.getByRole("searchbox");
 await p.evaluate(async()=>{fixture.info.tasks[0].updated=1800000011;await home.refresh();});
 await menu(p,width);
 if(surface==="Tasks")await sidebar.locator('[data-anchor="tasks"]').press("Enter");
 else if(surface==="member")await sidebar.locator('[data-anchor="member:ana"]').press("Enter");
 else await search.fill(title);
 const pane=surface==="Tasks"?main:surface==="member"?side:sidebar,row=pane.locator('[data-anchor="task:peer:3"]');
 await row.waitFor();await row.focus();const old=await row.elementHandle(),before=await row.innerText();
 const newer=surface==="member"?side.getByRole("button",{name:"Back",exact:true}):search;
 await p.evaluate(()=>fixture.calls.length=0);
 await p.keyboard.down("Space");
 if(mode==="newer focus")await newer.focus();
 await p.evaluate(async mode=>{
   const task=fixture.info.tasks[0];
   task.updated++;
   if(mode==="links")task.links[0].id=39;
   if(mode==="label")fixture.info.members.find(m=>m.id==="ana").name="Ana Updated";
   if(mode==="role")fixture.info.members.find(m=>m.id==="ana").role="Updated educational reviewer";
   if(mode==="marker")fixture.info.tasks.push({key:"peer:99",title:task.title,state:task.state,workers:["kai"],links:[],updated:task.updated});
   if(mode==="withdrawn")fixture.info.tasks.splice(0,1);
   await home.refresh();
 },mode);
 const observed=await old.evaluate(el=>({attached:el.isConnected,active:el===document.activeElement})),
   live=await row.allTextContents(),same=["timestamp","links","newer focus"].includes(mode);
 console.log("PUBLIC_TASK_ROW_HELD",JSON.stringify({width,surface,mode,observed,before,live}));
 await p.keyboard.up("Space");
 const opened=["timestamp","links"].includes(mode);
 if(opened){
   await side.locator(".ph-title").waitFor({state:"visible",timeout:1000});
   assert.equal(await side.locator(".ph-title").textContent(),title);
   assert.equal(await side.locator(".ph-link").getAttribute("data-anchor"),"discussion:1:"+(mode==="links"?39:40));
 }else{
   assert.equal(await side.locator(".ph-title").count(),0);
   if(mode==="newer focus")assert.ok(await newer.evaluate(el=>el===document.activeElement));
   if(mode==="withdrawn")assert.equal(await row.count(),0);
   if(mode==="label")assert.equal(await row.locator("small").textContent(),"Ana Updated");
   if(mode==="role")assert.match(await side.locator(".ph-heading small").textContent(),/Updated educational reviewer/);
   if(mode==="marker")assert.equal(await row.locator("strong").textContent(),title+" · peer:3");
 }
 assert.equal(observed.attached,same);
 if(same)assert.equal(observed.active,mode!=="newer focus");
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&c.body==null)));
});

for(const width of [320,1280])for(const route of ["denial","verify"])for(const mode of ["current","newer"])
test("Public preview denial retires only current keyboard focus "+width+" "+route+" "+mode,async t=>{
 const p=await mount(t,width);await visualPost(p);
 const row=p.locator(".ph-main [data-message='39']"),toggle=button(row,"Image 1 of 4 · Message #39"),draft=typed(p,"Message #Release planning");
 await draft.fill("Keep this draft");
 if(route==="denial")await p.evaluate(()=>{fixture.delayPreview=true;fixture.failedPreview=409;});
 await toggle.focus();await p.keyboard.press("Enter");
 if(route==="denial")await p.waitForFunction(()=>!!fixture.finishPreview);
 else await row.locator(".ph-frame img").waitFor();
 const before=await toggle.evaluate(async e=>{const {elementPlacement}=await import("/ui.js");return {focused:e===document.activeElement,full:elementPlacement(e)?.full};});
 assert.ok(before.focused&&before.full,JSON.stringify(before));
 if(mode==="newer")await draft.focus();
 const count=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&new URLSearchParams(c.query).get("before")==="40").length);
 if(route==="denial")await p.evaluate(()=>fixture.finishPreview());
 else await p.evaluate(async()=>{fixture.withdrawPreviewCheck=true;await home.refresh("chat");});
 await row.getByText("This preview is no longer available.",{exact:true}).waitFor();
 assert.equal(await toggle.count(),0);assert.equal(await urls(p),0);
 const state=await row.evaluate(e=>{const a=document.activeElement,r=a.getBoundingClientRect();return {tag:a.tagName,role:a.getAttribute("role"),text:a===document.body?"":a.textContent,contained:e.contains(a),focusedBody:a===document.body,hit:a.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 console.log("PARTICIPANT_PREVIEW_DENIED",JSON.stringify({width,route,mode,state}));
 if(mode==="current")assert.ok(state.contained&&state.role==="status"&&state.text==="This preview is no longer available."&&state.hit,JSON.stringify(state));
 else assert.ok(await draft.evaluate(e=>e===document.activeElement));
 assert.equal(await draft.inputValue(),"Keep this draft");assert.equal((await previewCalls(p)).length,1);
 assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&new URLSearchParams(c.query).get("before")==="40").length),count+(route==="verify"?1:0));
});

for(const width of [320,1280])test("Public preview denial preserves a parked keyboard reader "+width,async t=>{
 const p=await mount(t,width,undefined,{height:440,mouse:true});await visualPost(p);
 const row=p.locator(".ph-main [data-message='39']"),toggle=button(row,"Image 1 of 4 · Message #39"),feed=p.locator(".ph-main .ph-feed"),draft=typed(p,"Message #Release planning");
 await draft.fill("Keep this draft");await p.evaluate(()=>{fixture.delayPreview=true;fixture.failedPreview=403;});
 await toggle.focus();await p.keyboard.press("Enter");await p.waitForFunction(()=>!!fixture.finishPreview);
 const origin=await feed.evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2,scroll:e.scrollTop};});
 await feed.evaluate(e=>{window.previewWheel=false;window.previewScrollEnd=false;e.addEventListener("wheel",ev=>{if(ev.isTrusted)previewWheel=true;},{once:true,passive:true});function end(){if(previewWheel){previewScrollEnd=true;e.removeEventListener("scrollend",end);}}e.addEventListener("scrollend",end);});
 await p.mouse.move(origin.x,origin.y);await p.mouse.wheel(0,-500);await p.waitForFunction(()=>previewScrollEnd);
 const before=await feed.evaluate((e,origin)=>{const row=document.elementFromPoint(origin.x,origin.y)?.closest("article[data-message]");return {scroll:e.scrollTop,marker:row?.dataset.message,top:row?.getBoundingClientRect().top};},origin);
 assert.ok(before.marker&&before.marker!=="39"&&before.scroll<origin.scroll-100,JSON.stringify({origin,before}));
 assert.ok(await toggle.evaluate(async e=>{const {elementPlacement}=await import("/ui.js");return e===document.activeElement&&!elementPlacement(e)?.visible;}));
 await p.evaluate(()=>fixture.finishPreview());const note=row.getByText("This preview is no longer available.",{exact:true});await note.waitFor({state:"attached"});
 const after=await feed.evaluate((e,origin)=>{const row=document.elementFromPoint(origin.x,origin.y)?.closest("article[data-message]");return {scroll:e.scrollTop,marker:row?.dataset.message,top:row?.getBoundingClientRect().top};},origin);
 assert.ok(await note.evaluate(e=>e===document.activeElement));assert.equal(after.marker,before.marker);assert.ok(Math.abs(after.top-before.top)<=1,JSON.stringify({before,after}));
 assert.equal(await toggle.count(),0);assert.equal(await urls(p),0);assert.equal((await previewCalls(p)).length,1);assert.equal(await draft.inputValue(),"Keep this draft");
});

for(const width of [320,1280])for(const refocus of [false,true])test("Preview retirement pressure current reader motion "+width+" "+refocus,async t=>{
 const p=await mount(t,width,undefined,{height:440,mouse:true});await visualPost(p);
 const row=p.locator(".ph-main [data-message='39']"),toggle=button(row,"Image 1 of 4 · Message #39"),feed=p.locator(".ph-main .ph-feed"),draft=typed(p,"Message #Release planning");
 await draft.fill("Keep this draft");await draft.evaluate(e=>e.setSelectionRange(2,6));await p.evaluate(()=>{fixture.delayPreview=true;fixture.failedPreview=403;});
 await toggle.focus();await p.keyboard.press("Enter");await p.waitForFunction(()=>!!fixture.finishPreview);
 if(refocus){await draft.focus();await toggle.focus();}
 const geometry=()=>toggle.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),p=elementPlacement(e);return {full:p.full,top:p.rect.top,bottom:p.rect.bottom,clip:p.clip,distance:p.clip.bottom-p.rect.bottom};});
 // Ensure the selected toggle is fully visible but make the reader actually
 // scroll so that the focus must not drag the viewport over to a new status.
 await toggle.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 const initial=await geometry();
 const origin=await feed.evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2,scroll:e.scrollTop};});
 const dy=-Math.floor(initial.distance-3);
 console.log("REF_PREVIEW_BEFORE",JSON.stringify({width,refocus,initial,origin,dy}));
 assert.ok(initial.full&&dy<0);
 await feed.evaluate(e=>{window.previewWheel=false;window.previewScrollEnd=false;e.addEventListener("wheel",ev=>{if(ev.isTrusted)previewWheel=true;},{once:true,passive:true});function end(){if(previewWheel){previewScrollEnd=true;e.removeEventListener("scrollend",end);}}e.addEventListener("scrollend",end);});
 await p.mouse.move(origin.x,origin.y);await p.mouse.wheel(0,dy);await p.waitForFunction(()=>previewScrollEnd);
 const before=await feed.evaluate(e=>({scroll:e.scrollTop,outer:scrollY})),g=await geometry();
 console.log("REF_PREVIEW_WHEEL",JSON.stringify({width,refocus,before,g}));
 assert.ok(g.full&&before.scroll!==origin.scroll);
 await p.evaluate(()=>fixture.finishPreview());const note=row.getByText("This preview is no longer available.",{exact:true});await note.waitFor({state:"attached"});
 const after=await feed.evaluate(e=>({scroll:e.scrollTop,outer:scrollY}));
 const status=await note.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),p=elementPlacement(e);return {active:document.activeElement===e,full:p.full,top:p.rect.top,bottom:p.rect.bottom,clip:p.clip};});
 console.log("REF_PREVIEW_AFTER",JSON.stringify({width,refocus,before,after,status}));
 assert.ok(status.active&&!status.full);assert.deepEqual(after,before);
 assert.equal(await draft.inputValue(),"Keep this draft");
 assert.deepEqual(await draft.evaluate(e=>[e.selectionStart,e.selectionEnd]),[2,6]);
 assert.equal(await toggle.count(),0);assert.equal(await urls(p),0);assert.equal((await previewCalls(p)).length,1);
});


// A terminal directory read retires the current workspace, not a newer
// header focus. Its noninteractive status is the safe keyboard landing.
for(const width of [320,1180])for(const status of [401,403])for(const mode of ["owned","newer"])
test("Participant terminal workspace · passive focus "+mode+" "+status+" at "+width,async t=>{
 const p=await mount(t,width,undefined,{height:340,passiveDirectory:true});
 await menu(p,width);
 const search=p.getByRole("searchbox"),outside=button(p,"Sign out"),notice=p.locator("#participant-home > .ph-notice");
 // Start at the real drawer/search keyboard stop without activating a row.
 await search.focus();
 await p.keyboard.press("Tab");await p.keyboard.press("Shift+Tab");
 const measure=locator=>locator.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect();return {
   focus:el===document.activeElement,visible:el.matches(":focus-visible"),full:elementPlacement(el)?.full,
   hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 const before=await measure(search);assert.ok(before.focus&&before.visible&&before.full&&before.hit,JSON.stringify(before));
 await p.evaluate(status=>{fixture.calls.length=0;fixture.directoryError=status;fixture.holdDirectory=true;fixture.pendingTerminal=home.refresh();},status);
 await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 if(mode==="newer"){await outside.focus();assert.ok((await measure(outside)).focus);}
 await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pendingTerminal;});
 await notice.waitFor();assert.equal(await notice.innerText(),"This workspace is unavailable.");
 assert.equal(await notice.getAttribute("role"),"status");
 const after=await measure(mode==="newer"?outside:notice);
 console.log("TERMINAL_WORKSPACE_FOCUS",JSON.stringify({width,status,mode,before,after,active:await p.evaluate(()=>document.activeElement.className||document.activeElement.tagName)}));
 assert.ok(after.focus&&after.full&&after.hit,JSON.stringify(after));
 assert.equal(await notice.getAttribute("tabindex"),mode==="owned"?"-1":null);
 assert.equal(await p.locator("#participant-home > *").count(),1);
 assert.equal(await p.locator("#participant-home button").count(),0);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null])),[["channel-list",null]]);
});

for(const width of [320,1180])for(const status of [401,403])for(const mode of ["owned","newer denial","newer recovery","prior retry",...(width===320?["visible outside denial","visible outside recovery"]:[])])
test("Participant terminal workspace · retry focus "+mode+" "+status+" at "+width,async t=>{
 const p=await mount(t,width,undefined,{height:340,passiveDirectory:true});
 await menu(p,width);
 const search=p.getByRole("searchbox"),notice=p.locator("#participant-home > .ph-notice");
 const heading=p.locator(".ph-main .ph-heading h2");
 const surviving=mode.startsWith("visible outside"),denial=mode.endsWith("denial"),recovery=mode.endsWith("recovery");
 let outside=button(p,"Sign out"),outsideNode;
 const focused=locator=>locator.evaluate(e=>e===document.activeElement);
 const exactOutside=()=>outsideNode.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();
   return e.isConnected&&e===document.activeElement&&elementPlacement(e)?.full&&
     e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
 });
 async function focusOutside(){
   // Keep the actual Sign out retirement cases. Separately exercise a
   // visible external control that survives compact workspace recovery.
   if(surviving){
     await p.evaluate(()=>{
       const alert=document.querySelector("#alert"),action=document.createElement("button");
       action.id="fixture-outside-action";action.textContent="Review access notice";
       alert.replaceChildren(action);alert.hidden=false;
     });
     outside=p.locator("#fixture-outside-action");
   }
   outsideNode=await outside.elementHandle();await outside.focus();
   assert.ok(await exactOutside());
 }
 await search.focus();await p.keyboard.press("Tab");await p.keyboard.press("Shift+Tab");
 assert.ok(await focused(search));
 async function begin(error){
   await p.evaluate(error=>{
     fixture.calls.length=0;delete fixture.releaseDirectory;
     if(error)fixture.directoryError=error;else delete fixture.directoryError;
     fixture.holdDirectory=true;fixture.pendingTerminal=home.refresh();
   },error);
   await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 }
 async function finish(){
   await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pendingTerminal;});
   assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null])),[["channel-list",null]]);
 }
 if(mode==="prior retry"){
   await begin(500);await finish();
   assert.ok(await focused(search));assert.ok(await button(p,"Try again").isEnabled());
 }
 await begin(status);await finish();
 assert.equal(await notice.innerText(),"This workspace is unavailable.");
 assert.ok(await focused(notice));assert.equal(await notice.getAttribute("tabindex"),"-1");
 const original=await notice.elementHandle();
 await begin(status);
 assert.ok(await original.evaluate(e=>e.isConnected&&e===document.activeElement));
 if(denial)await focusOutside();
 await finish();
 assert.equal(await notice.innerText(),"This workspace is unavailable.");
 assert.ok(await focused(denial?outside:notice));
 assert.equal(await notice.getAttribute("tabindex"),denial?null:"-1");
 assert.equal(await p.locator("#participant-home > *").count(),1);
 assert.equal(await p.locator("#participant-home button").count(),0);
 await begin(null);
 assert.ok(await focused(denial?outside:notice));
 if(recovery)await focusOutside();
 await finish();
 assert.equal(await heading.innerText(),"Tasks");
 assert.equal(await notice.getAttribute("tabindex"),null);
 const hiddenHeader=outsideNode&&!surviving&&width===320;
 const landing=!outsideNode||hiddenHeader?heading:outside;
 assert.ok(await focused(landing));
 if(hiddenHeader)assert.ok(await outsideNode.evaluate(e=>e.isConnected&&!e.getClientRects().length&&e!==document.activeElement));
 else if(outsideNode)assert.ok(await exactOutside());
 assert.ok(await landing.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();
   return elementPlacement(e)?.full&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
 }));
});

for(const width of [320,1180])for(const mode of ["edge marker","length limit","raw control","uncertain receipt"])test("Participant message · plain text "+mode+" at "+width,async t=>{
  const p=await mount(t,width,"UTC"),draft=typed(p,"Message #Release planning"),send=button(p,"Send message");
  const calls=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  const raw=mode==="edge marker"?"\ufeffHello\ufeff":mode==="length limit"?"\u0085"+"a".repeat(1200)+"\u0085":
    mode==="raw control"?"\u000bHello":"\ufeffCheck this draft\ufeff";
  await draft.focus();await p.keyboard.insertText(raw);
  assert.equal(await draft.inputValue(),raw);
  await p.evaluate(()=>home.refresh());
  assert.equal(await draft.inputValue(),raw);
  if(mode==="raw control"){
    assert.equal(await send.isEnabled(),false);
    await p.keyboard.press(width===320?"Control+Enter":"Enter");
    assert.deepEqual(await calls(),[]);assert.equal(await draft.inputValue(),raw);
    return;
  }
  assert.equal(await send.isEnabled(),true);
  if(mode==="uncertain receipt")await p.evaluate(()=>fixture.lost=true);
  await send.click();
  await p.waitForFunction(()=>fixture.calls.some(c=>c.op==="channel-post"));
  const expected=mode==="length limit"?"a".repeat(1200):raw;
  assert.equal((await calls())[0].body,expected);
  if(mode==="uncertain receipt"){
    const retry=button(p,"Retry same message");await retry.waitFor();
    await retry.click();
    await p.waitForFunction(()=>fixture.calls.filter(c=>c.op==="channel-post").length===2);
    const sent=await calls();assert.deepEqual(sent[0],sent[1]);
    assert.equal(await p.evaluate(()=>fixture.saved.size),1);
  }
  await p.waitForFunction(()=>document.querySelector(".ph-main textarea").value==="");
});


for(const width of [320,1180])test("Public Tasks · parked reader survives prepended rows "+width,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 const p=await passiveTaskDirectory(t,width,true),pane=p.locator(".ph-main .ph-content"),selected=pane.locator('[data-anchor="task:peer:10"]');
 await selected.evaluate(e=>{e.scrollIntoView({block:"center",behavior:"instant"});e.focus({preventScroll:true});});
 const first=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]');assert.ok(first.focused&&first.top>=first.paneTop&&first.bottom<=Math.min(first.paneBottom,first.height),JSON.stringify(first));
 // Real, settled wheel movement away from the current keyboard row.
 const exact=await selected.elementHandle();await wheelReader(p,pane,310);
 const before=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]');
 assert.ok(before.focused&&before.bottom<before.paneTop&&before.scroll>first.scroll,JSON.stringify({first,before}));
 const marker=await pane.evaluate(e=>{
   const b=e.getBoundingClientRect(),top=Math.max(0,b.top+e.clientTop),bottom=Math.min(innerHeight,b.top+e.clientTop+e.clientHeight),middle=(top+bottom)/2;
   const rows=[...e.querySelectorAll(":scope > [data-anchor]")].map(x=>({x,r:x.getBoundingClientRect()})).filter(({x,r})=>r.top>=top&&r.bottom<=bottom&&x.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   rows.sort((a,b)=>Math.abs((a.r.top+a.r.bottom)/2-middle)-Math.abs((b.r.top+b.r.bottom)/2-middle));
   const mark=rows[0];return mark&&{key:mark.x.dataset.anchor,top:mark.r.top,text:mark.x.textContent};
 });assert.ok(marker&&marker.key!=="task:peer:10",JSON.stringify(marker));
 const same=await pane.locator('[data-anchor="'+marker.key+'"]').elementHandle();
 await p.evaluate(async()=>{
   fixture.calls.length=0;
   fixture.info.tasks.unshift(...Array.from({length:4},(_,i)=>({key:"peer:"+(101+i),title:"New public task "+i,state:"open",workers:[],links:[]})));
   await home.refresh();
 });
 const after=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]'),current=await same.evaluate(e=>{
   const r=e.getBoundingClientRect();return {connected:e.isConnected,text:e.textContent,top:r.top,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 console.log("PUBLIC_TASK_PARKED_PREPEND",JSON.stringify({width,first,before,after,marker,current}));
 assert.ok(await exact.evaluate(e=>e.isConnected&&e===document.activeElement));
 assert.ok(after.bottom<after.paneTop&&current.connected&&current.text===marker.text&&current.hit&&Math.abs(current.top-marker.top)<=1,JSON.stringify({before,after,marker,current}));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);await noParticipantWrites(p);
});

for(const width of [320,1180])test("Public Tasks · repeated parked reader anchor and fresh wheel "+width,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 const p=await passiveTaskDirectory(t,width,true),pane=p.locator(".ph-main .ph-content"),selected=pane.locator('[data-anchor="task:peer:10"]');
 await selected.evaluate(e=>{e.scrollIntoView({block:"center",behavior:"instant"});e.focus({preventScroll:true});});
 const first=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]');assert.ok(first.focused&&first.top>=first.paneTop&&first.bottom<=Math.min(first.paneBottom,first.height),JSON.stringify(first));
 const exact=await selected.elementHandle();await wheelReader(p,pane,310);
 const pick=()=>pane.evaluate(e=>{
   const b=e.getBoundingClientRect(),top=Math.max(0,b.top+e.clientTop),bottom=Math.min(innerHeight,b.top+e.clientTop+e.clientHeight),middle=(top+bottom)/2;
   const rows=[...e.querySelectorAll(":scope > [data-anchor]")].map(x=>({x,r:x.getBoundingClientRect()})).filter(({x,r})=>r.top>=top&&r.bottom<=bottom&&x.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   rows.sort((a,b)=>Math.abs((a.r.top+a.r.bottom)/2-middle)-Math.abs((b.r.top+b.r.bottom)/2-middle));
   const mark=rows[0];return mark&&{key:mark.x.dataset.anchor,top:mark.r.top,text:mark.x.textContent};
 });
 const tracks=[];
 for(const phase of ["initial","fresh wheel"]){
  if(phase==="fresh wheel"){
   const old=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]');await wheelReader(p,pane,160);
   const moved=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]');assert.ok(moved.scroll>old.scroll+100,JSON.stringify({old,moved}));
  }
  const parked=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]');
  assert.ok(parked.focused&&parked.bottom<parked.paneTop&&parked.scroll>first.scroll,JSON.stringify(parked));
  const marker=await pick();assert.ok(marker&&marker.key!=="task:peer:10",JSON.stringify(marker));
  const same=await pane.locator('[data-anchor="'+marker.key+'"]').elementHandle(),steps=[];
  await p.evaluate(()=>fixture.calls.length=0);
  for(let i=0;i<8;i++)for(const prepend of [true,false]){
   await p.evaluate(async({prepend,i})=>{
    if(prepend)fixture.info.tasks.unshift(...Array.from({length:4},(_,j)=>({key:"peer:"+(101+i*4+j),title:"New public task "+j,state:"open",workers:[],links:[]})));
    else fixture.info.tasks.splice(0,4);
    await home.refresh();
   },{prepend,i});
   const state=await taskGeometry(p,'.ph-main [data-anchor="task:peer:10"]'),current=await same.evaluate(e=>{const r=e.getBoundingClientRect();return {connected:e.isConnected,text:e.textContent,top:r.top,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
   steps.push({i,prepend,scroll:state.scroll,delta:current.top-marker.top,hit:current.hit});
   assert.ok(await exact.evaluate(e=>e.isConnected&&e===document.activeElement));
   assert.ok(state.bottom<state.paneTop&&current.connected&&current.text===marker.text&&current.hit,JSON.stringify({phase,marker,state,current,steps}));
  }
  tracks.push({phase,marker,steps});
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),Array(16).fill("channel-list"));await noParticipantWrites(p);
 }
 console.log("PUBLIC_TASK_ANCHOR_CYCLES",JSON.stringify({width,tracks}));
 assert.ok(tracks.every(track=>track.steps.every(s=>Math.abs(s.delta)<=1)),JSON.stringify(tracks));
});


for(const width of [320,1180])for(const mode of ["parked","same","visible","removed","renamed","newer"])test("Public task member detail reader after update "+width+" "+mode,async t=>{
  const {wheelReader}=require("./support/draft_reader.cjs");
  const p=await mount(t,width,"UTC",{height:480,passiveDirectory:true,mouse:mode!=="visible"});
  await p.evaluate(async()=>{
    const members=Array.from({length:28},(_,i)=>({id:"member-"+i,name:"Reading member "+i,role:"Educational reviewer"}));
    fixture.info.members=members;
    fixture.info.tasks=[{key:"peer:100",title:"Fictional public lesson",state:"open",workers:members.slice(0,24).map(m=>m.id),links:[]}];
    await home.refresh();
  });
  await p.locator('.ph-main [data-anchor="task:peer:100"]').press("Enter");
  const side=p.locator(".ph-side"),pane=side.locator(".ph-content"),row=pane.locator('[data-anchor="member:member-10"]');
  const measure=()=>row.evaluate(e=>{const p=e.parentElement,r=e.getBoundingClientRect(),b=p.getBoundingClientRect();return {
    focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),top:r.top,bottom:r.bottom,paneTop:b.top+p.clientTop,paneBottom:b.top+p.clientTop+p.clientHeight,scroll:p.scrollTop,max:p.scrollHeight-p.clientHeight,viewport:innerHeight};});
  await pane.locator('[data-anchor="member:member-9"]').focus();await p.keyboard.press("Tab");
  await row.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  const start=await measure();assert.ok(start.focus&&start.keyboard&&start.top>=start.paneTop&&start.bottom<=Math.min(start.paneBottom,start.viewport),JSON.stringify(start));
  if(mode!=="visible")await wheelReader(p,pane,300);
  const before=await measure();assert.ok(before.focus&&(mode==="visible"?before.top>=before.paneTop:before.bottom<before.paneTop&&before.scroll>start.scroll),JSON.stringify({start,before}));
  const marker=await pane.evaluate(e=>{
    const b=e.getBoundingClientRect(),top=Math.max(0,b.top+e.clientTop),bottom=Math.min(innerHeight,b.top+e.clientTop+e.clientHeight);
    return [...e.querySelectorAll("button[data-anchor]")].map(el=>({el,r:el.getBoundingClientRect()})).filter(({el,r})=>r.top>=top&&r.bottom<=bottom&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))).map(({el,r})=>({key:el.dataset.anchor,top:r.top,text:el.textContent}))[0];
  });assert.ok(marker&&(mode==="visible"||marker.key!=="member:member-10"),JSON.stringify(marker));
  await p.evaluate(mode=>{
    fixture.calls.length=0;
    const task=fixture.info.tasks[0];
    if(mode==="same")task.state="working";else task.workers.unshift(...fixture.info.members.slice(24).map(m=>m.id));
    if(mode==="removed")task.workers=task.workers.filter(id=>id!=="member-10");
    if(mode==="renamed")fixture.info.members[10].name="Updated reading member";
    fixture.holdDirectory=true;fixture.pending=home.refresh();
  },mode);
  await p.waitForFunction(()=>fixture.releaseDirectory);
  const back=side.getByRole("button",{name:"Back",exact:true});
  if(mode==="newer"){await back.focus();assert.ok(await back.evaluate(e=>e===document.activeElement));}
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
  const after=mode==="removed"?null:await measure(),current=await pane.locator('[data-anchor="'+marker.key+'"]').evaluate(e=>{const r=e.getBoundingClientRect();return {top:r.top,text:e.textContent,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
  console.log("PUBLIC_MEMBER_DETAIL_UPDATE",JSON.stringify({width,mode,start,before,after,marker,current}));
  if(mode==="parked"||mode==="same")assert.ok(after.focus&&after.bottom<after.paneTop&&current.text===marker.text&&current.hit&&Math.abs(current.top-marker.top)<=1,JSON.stringify({before,after,marker,current}));
  else if(mode==="visible")assert.ok(after.focus&&after.top>=after.paneTop&&after.bottom<=Math.min(after.paneBottom,after.viewport),JSON.stringify(after));
  else if(mode==="removed"){assert.equal(await row.count(),0);assert.ok(await side.locator("h2").evaluate(e=>e===document.activeElement));}
  else if(mode==="renamed"){assert.ok(after.focus);assert.equal(after.scroll,before.scroll);assert.equal(await row.getAttribute("aria-label"),"Updated reading member");}
  else assert.ok(await back.evaluate(e=>e===document.activeElement));
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);await noParticipantWrites(p);
});


for(const width of [320,1180])for(const kind of ["list","detail"])test("Public Tasks · near-bottom fractional anchor and rebound "+kind+" "+width,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 let p,pane,key,extras;
 if(kind==="list"){
   p=await passiveTaskDirectory(t,width,true);pane=p.locator(".ph-main .ph-content");key="task:peer:10";
 }else{
   p=await mount(t,width,"UTC",{height:480,passiveDirectory:true,mouse:true});
   await p.evaluate(async()=>{
     fixture.info.members=Array.from({length:36},(_,i)=>({id:"member-"+i,name:"Reading member "+i,role:"Reviewer"}));
     fixture.info.tasks=[{key:"peer:100",title:"Fictional public task",state:"open",workers:fixture.info.members.slice(0,24).map(m=>m.id),links:[]}];
     await home.refresh();
   });
   await p.locator('.ph-main [data-anchor="task:peer:100"]').press("Enter");
   pane=p.locator(".ph-side .ph-content");key="member:member-10";
 }
 const row=pane.locator('[data-anchor="'+key+'"]');
 await row.evaluate(e=>{e.scrollIntoView({block:"center",behavior:"instant"});e.focus({preventScroll:true});});
 const position=()=>pane.evaluate((e,key)=>{
   const b=e.getBoundingClientRect(),top=Math.max(0,b.top+e.clientTop),bottom=Math.min(innerHeight,b.top+e.clientTop+e.clientHeight),active=e.querySelector('[data-anchor="'+key+'"]'),r=active.getBoundingClientRect();
   return {scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight,focus:active===document.activeElement,parked:r.bottom<top,full:r.top>=top&&r.bottom<=bottom,top,bottom};
 },key);
 const start=await position();assert.ok(start.focus&&start.full,JSON.stringify(start));
 await wheelReader(p,pane,10000);let edge=await position();assert.ok(edge.focus&&edge.parked&&edge.max-edge.scroll<=1,JSON.stringify(edge));
 await wheelReader(p,pane,-30);const parked=await position();assert.ok(parked.focus&&parked.parked&&parked.max-parked.scroll>=25&&parked.max-parked.scroll<=35,JSON.stringify(parked));
 const exact=kind==="list"?await row.elementHandle():null;
 const pick=()=>pane.evaluate(e=>{
   const b=e.getBoundingClientRect(),top=Math.max(0,b.top+e.clientTop),bottom=Math.min(innerHeight,b.top+e.clientTop+e.clientHeight),middle=(top+bottom)/2;
   const rows=[...e.querySelectorAll(":scope > [data-anchor]")].map(x=>({x,r:x.getBoundingClientRect()})).filter(({x,r})=>r.top>=top&&r.bottom<=bottom&&x.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   rows.sort((a,b)=>Math.abs((a.r.top+a.r.bottom)/2-middle)-Math.abs((b.r.top+b.r.bottom)/2-middle));const mark=rows[0];
   return mark&&{key:mark.x.dataset.anchor,top:mark.r.top,text:mark.x.textContent};
 });
 const readMarker=async marker=>pane.locator('[data-anchor="'+marker.key+'"]').evaluate(e=>{const r=e.getBoundingClientRect();return {top:r.top,text:e.textContent,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 const change=(prepend,index)=>p.evaluate(async({kind,prepend,index})=>{
   if(kind==="list"){
     if(prepend)fixture.info.tasks.unshift(...Array.from({length:4},(_,j)=>({key:"peer:"+(101+index*4+j),title:"New public task "+j,state:"open",workers:[],links:[]})));
     else fixture.info.tasks.splice(0,4);
   }else{
     const workers=fixture.info.tasks[0].workers;
     if(prepend)workers.unshift("member-"+(24+index));else workers.shift();
   }
   await home.refresh();
 },{kind,prepend,index});
 await p.evaluate(()=>fixture.calls.length=0);
 const marker=await pick();assert.ok(marker&&marker.key!==key,JSON.stringify(marker));
 const steps=[];
 async function verify(mark,phase){
   const state=await position(),current=await readMarker(mark);steps.push({phase,scroll:state.scroll,max:state.max,delta:current.top-mark.top,hit:current.hit});
   assert.ok(state.focus&&state.parked&&current.text===mark.text&&current.hit,JSON.stringify({state,mark,current,steps}));
   if(exact)assert.ok(await exact.evaluate(e=>e.isConnected&&document.activeElement===e));
   return {state,current};
 }
 if(kind==="list"){
   // Rollback repeatedly clamps the temporary old offset above the new end.
   // The final target still lies inside the pane, so the residue is useful.
   for(let i=0;i<8;i++){await change(true,i);await verify(marker,"prepend "+i);await change(false,i);await verify(marker,"rollback "+i);}
 }else{
   // The member row carries a 54.796875px fractional native height at
   // ordinary text. Successive additions must not accumulate that remainder.
   for(let i=0;i<8;i++){await change(true,i);await verify(marker,"prepend "+i);}
   for(let i=7;i>=0;i--){await change(false,i);await verify(marker,"rollback "+i);}
 }
 // Leave a nonzero fractional correction, then make an actual round trip
 // that settles in each direction at distinct offsets and returns exactly.
 await change(true,0);const beforeWheel=await verify(marker,"before rebound");
 await wheelReader(p,pane,12);const away=await position();assert.ok(away.focus&&away.scroll>=beforeWheel.state.scroll+10,JSON.stringify({beforeWheel,away}));
 await wheelReader(p,pane,-12);const returned=await position();assert.equal(returned.scroll,beforeWheel.state.scroll,JSON.stringify({beforeWheel,away,returned}));
 const rebound=await pick();assert.ok(rebound&&rebound.key!==key);
 // Compare the next actual scroll to the engine's independent native
 // rounding of the physical marker movement, with no old fractional carry.
 await change(false,0);const after=await verify(rebound,"after rebound");
 const ideal=after.current.top+after.state.scroll-rebound.top;
 assert.ok(ideal>0&&ideal<after.state.max,JSON.stringify({ideal,after}));
 const expected=await p.evaluate(ideal=>{
   const probe=document.createElement("div"),child=document.createElement("div");
   Object.assign(probe.style,{position:"fixed",left:"-100px",top:"0",width:"50px",height:"50px",overflow:"auto",visibility:"hidden"});
   child.style.height=Math.ceil(ideal+100)+"px";probe.append(child);document.body.append(probe);probe.scrollTop=ideal;
   const actual=probe.scrollTop;probe.remove();return actual;
 },ideal);
 console.log("PUBLIC_TASK_NEAR_BOTTOM_ANCHOR",JSON.stringify({kind,width,marker,parked,steps,beforeWheel,away,returned,rebound,ideal,expected,after}));
 assert.ok(steps.every(s=>Math.abs(s.delta)<=1),JSON.stringify(steps));
 // The original content and exact scroll offset are both representable
 // again after rollback. An intermediate clamp must not lose that carry.
 const returnedOffsets=kind==="list"?steps.filter(s=>s.phase.startsWith("rollback")):[steps[15]];
 assert.ok(returnedOffsets.every(s=>s.scroll===parked.scroll),JSON.stringify({parked,returnedOffsets}));
 assert.equal(after.state.scroll,expected,JSON.stringify({ideal,expected,after,beforeWheel,away,returned}));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),Array(18).fill("channel-list"));await noParticipantWrites(p);
});

// Current channel name selection should not be retired by a fresh roster
// description when the authorized channel and exact title stay unchanged.
for(const width of [320,1180])for(const mode of ["sibling","rename","newer"])test("Channel title selection on passive read "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{mouse:true}),main=p.locator(".ph-main"),head=main.locator(".ph-heading h2"),draft=main.locator("textarea");
 await head.waitFor();await draft.fill("Fictional current draft");
 const people=main.locator(".ph-people"),priorPeople=await people.elementHandle(),priorLabel=await people.getAttribute("aria-label");
 const point=await head.evaluate(el=>{const n=el.firstChild,index=n.data.indexOf("Release")+2,r=new Range();r.setStart(n,index);r.setEnd(n,index+1);const b=r.getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2,hit:el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))};});
 assert.ok(point.hit,JSON.stringify(point));await p.mouse.dblclick(point.x,point.y);
 await head.evaluate(el=>window.oldChannelTitle=el.firstChild);
 const selection=()=>p.evaluate(()=>{const s=getSelection();return {text:s.toString(),anchor:s.anchorOffset,focus:s.focusOffset,owned:s.anchorNode===window.oldChannelTitle&&s.focusNode===window.oldChannelTitle,connected:window.oldChannelTitle.isConnected,collapsed:s.isCollapsed};});
 let before=await selection();assert.ok(before.owned&&!before.collapsed&&before.text==="Release",JSON.stringify(before));
 if(mode==="newer"){
   const body=main.getByText("We can ship once both checks pass.",{exact:true});
   await body.evaluate(el=>{window.oldChannelTitle=el.firstChild;getSelection().setBaseAndExtent(el.firstChild,3,el.firstChild,0);});
   before=await selection();assert.ok(before.owned&&!before.collapsed&&before.anchor===3&&before.focus===0,JSON.stringify(before));
 }
 await p.evaluate(async mode=>{fixture.calls.length=0;fixture.info.members[1].role="Updated fictional role";
  if(mode==="rename")fixture.info.channels[0].title="Updated channel name";
  fixture.add(1,43,"kai","Fictional new public status");await home.refresh();
 },mode);
 await main.getByText("Fictional new public status",{exact:true}).waitFor();
 const after=await selection();console.log("CHANNEL_TITLE_SELECTION",JSON.stringify({width,mode,before,after}));
 if(mode==="rename")assert.ok(!after.owned&&after.text!==before.text);
 else assert.deepEqual(after,before);
 assert.ok(!await priorPeople.evaluate(el=>el.isConnected));assert.equal(await people.getAttribute("aria-label"),priorLabel);
 assert.equal(await people.count(),1);assert.equal(await draft.inputValue(),"Fictional current draft");assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list","channel-read"]);await noParticipantWrites(p);
});


// A compact keyboard visit can outlive the compact drawer. Once the
// directory is visible again, Back returns to its exact current result.
for(const [width,wide] of [[320,1180],[568,900]])for(const mode of ["same","reordered","removed"])
test("Public task directory · compact origin then wide Back "+width+" "+mode,async t=>{
 const p=await mount(t,width,undefined,{height:760,passiveDirectory:true,mouse:true});
 const title="Review public map north",key="peer:11";
 await p.evaluate(title=>{fixture.info.tasks=[{key:"peer:11",title,state:"working",workers:[],links:[]},{key:"peer:12",title:"Review public map south",state:"open",workers:[],links:[]}];return home.refresh();},title);
 await menu(p,width);
 const search=p.locator(".ph-search input"),row=p.locator('.ph-list [data-anchor="task:'+key+'"]'),side=p.locator(".ph-side"),back=side.getByRole("button",{name:"Back",exact:true});
 await search.fill("Review public");await row.waitFor();await search.focus();await p.keyboard.press("Tab");
 const measure=locator=>locator.evaluate(el=>{const r=el.getBoundingClientRect();return {focused:el===document.activeElement,keyboard:el.matches(":focus-visible"),full:r.width>0&&r.height>0&&r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),active:document.activeElement?.textContent?.slice(0,70)};});
 const initial=await measure(row);assert.ok(initial.focused&&initial.keyboard&&initial.full&&initial.hit,JSON.stringify(initial));
 await p.keyboard.press("Enter");await side.locator(".ph-title").waitFor();assert.equal(await side.locator(".ph-title").innerText(),title);assert.ok(await back.evaluate(el=>el===document.activeElement));
 await p.locator(".ph-sidebar").waitFor({state:"hidden"});
 await p.setViewportSize({width:wide,height:640});await p.locator(".ph-sidebar").waitFor();
 await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
 await p.evaluate(()=>fixture.calls.length=0);
 if(mode!=="same"){
  await p.evaluate(async mode=>{if(mode==="reordered")fixture.info.tasks.reverse();else fixture.info.tasks=fixture.info.tasks.filter(t=>t.key!=="peer:11");await home.refresh();},mode);
  if(mode==="removed")await row.waitFor({state:"detached"});
  else assert.equal(await p.locator(".ph-list [data-anchor]").first().getAttribute("data-anchor"),"task:peer:12");
 }
 assert.equal(await search.inputValue(),"Review public");assert.ok(await back.evaluate(el=>el===document.activeElement));
 await p.keyboard.press("Enter");await side.waitFor({state:"hidden"});
 const after=await measure(mode==="removed"?search:row);
 console.log("PARTICIPANT_COMPACT_WIDE_BACK",JSON.stringify({width,wide,mode,initial,after}));
 assert.ok(after.focused&&after.full&&after.hit,JSON.stringify(after));assert.equal(await search.inputValue(),"Review public");
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),mode==="same"?[]:["channel-list"]);await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["closed","open","parked","newer","changed metadata"])test("Participant preview focus survives exact message update "+width+" "+mode,async t=>{
 const p=await mount(t,width,undefined,{height:760,mouse:mode==="parked"});await visualPost(p);
 const main=p.locator(".ph-main"),row=main.locator("[data-message='39']"),toggle=button(row,"Image 1 of 4 · Message #39"),draft=main.locator("textarea").first();
 await toggle.focus();await toggle.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 const first=await toggle.elementHandle();
 const placement=locator=>locator.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();return {focus:e===document.activeElement,full:elementPlacement(e)?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),top:r.top,bottom:r.bottom};});
 assert.ok((await placement(toggle)).focus&&(await placement(toggle)).full);
 let src;
 if(mode==="open"||mode==="parked"||mode==="newer"){
   await p.keyboard.press("Enter");const picture=row.getByRole("img",{name:"Image preview 1 of 4"});await picture.waitFor();src=await picture.getAttribute("src");
   await toggle.evaluate(e=>e.scrollIntoView({block:"nearest",behavior:"instant"}));assert.ok((await placement(toggle)).focus);
 }
 if(mode==="parked"){
   const feed=main.locator(".ph-feed");const before=await feed.evaluate(e=>e.scrollTop);
   await feed.evaluate(e=>{window.previewWheel=false;window.previewEnd=false;e.addEventListener("wheel",ev=>{if(ev.isTrusted)previewWheel=true;},{once:true,passive:true});function end(){if(previewWheel){previewEnd=true;e.removeEventListener("scrollend",end);}}e.addEventListener("scrollend",end);});
   const box=await feed.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(0,-600);
   await p.waitForFunction(()=>window.previewEnd);assert.ok(await feed.evaluate((e,y)=>e.scrollTop<y,before));
   const parked=await placement(toggle);assert.ok(parked.focus&&!parked.full&&!parked.hit,JSON.stringify(parked));
 }
 if(mode==="newer"){await draft.fill("Retain my private draft.");await draft.focus();await draft.evaluate(e=>e.setSelectionRange(3,9,"backward"));}
 const beforeCalls=await previewCalls(p);
 await p.evaluate(async mode=>{
   if(mode==="changed metadata")fixture.owner.previews[0]={...fixture.owner.previews[0],preview:"a".repeat(64)};
   fixture.add(1,43,"kai","Fictional new reply about the image",39);await home.refresh("chat");
 },mode);
 await row.getByRole("button",{name:/View thread/}).waitFor();
 const active=await p.evaluate(()=>({tag:document.activeElement.tagName,cls:document.activeElement.className,label:document.activeElement.getAttribute("aria-label")}));
 const after=await placement(toggle);
 console.log("PARTICIPANT_PREVIEW_VISIT",JSON.stringify({width,mode,active,after,retained:await first.evaluate(e=>e.isConnected)}));
 if(mode==="newer"){
   assert.ok(await draft.evaluate(e=>e===document.activeElement));assert.equal(await draft.inputValue(),"Retain my private draft.");
   assert.deepEqual(await draft.evaluate(e=>[e.selectionStart,e.selectionEnd,e.selectionDirection]),[3,9,"backward"]);
 }else if(mode==="changed metadata"){
   assert.equal(active.label,"Channel messages","A different preview must not inherit the old action's focus");
 }else if(mode==="parked")assert.ok(after.focus&&!after.full&&!after.hit,JSON.stringify({after,active}));
 else assert.ok(after.focus&&after.full&&after.hit,JSON.stringify({after,active}));
 if(src){assert.equal(await row.getByRole("img",{name:"Image preview 1 of 4"}).getAttribute("src"),src);assert.equal(await urls(p),1);}
 else assert.equal(await urls(p),0);
 assert.deepEqual(await previewCalls(p),beforeCalls);
 assert.equal(await p.evaluate(()=>fixture.calls.filter(x=>x.op==="channel-post").length),0);
});

// A member's public task detail is another current parked reading pane.
// The member identity and selected task remain exact as earlier tasks arrive.
for(const width of [320,1180])for(const mode of ["parked","same","visible","removed","renamed","newer"])test("Public member task detail parked reader after refresh "+width+" "+mode,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 const p=await mount(t,width,"UTC",{height:480,passiveDirectory:true,mouse:mode!=="visible"});
 await p.evaluate(async()=>{
   fixture.info.tasks=Array.from({length:24},(_,i)=>({key:"peer:"+(i+1),title:"Fictional reading task "+(i+1),state:"open",workers:["reader-0"],links:[]}));
   await home.refresh();
 });
 await menu(p,width);await p.locator('.ph-sidebar [data-anchor="member:reader-0"]').press("Enter");
 const side=p.locator(".ph-side"),pane=side.locator(".ph-content"),row=pane.locator('[data-anchor="task:peer:10"]');
 const measure=()=>row.evaluate(e=>{const p=e.parentElement,r=e.getBoundingClientRect(),b=p.getBoundingClientRect();return {
   focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),top:r.top,bottom:r.bottom,paneTop:b.top+p.clientTop,paneBottom:b.top+p.clientTop+p.clientHeight,scroll:p.scrollTop,max:p.scrollHeight-p.clientHeight,viewport:innerHeight};});
 await pane.locator('[data-anchor="task:peer:9"]').focus();await p.keyboard.press("Tab");
 await row.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 const start=await measure();assert.ok(start.focus&&start.keyboard&&start.top>=start.paneTop&&start.bottom<=Math.min(start.paneBottom,start.viewport),JSON.stringify(start));
 if(mode!=="visible")await wheelReader(p,pane,300);
 const before=await measure();assert.ok(before.focus&&(mode==="visible"?before.top>=before.paneTop:before.bottom<before.paneTop&&before.scroll>start.scroll),JSON.stringify({start,before}));
 const marker=await pane.evaluate(e=>{
   const b=e.getBoundingClientRect(),top=Math.max(0,b.top+e.clientTop),bottom=Math.min(innerHeight,b.top+e.clientTop+e.clientHeight);
   return [...e.querySelectorAll("button[data-anchor]")].map(el=>({el,r:el.getBoundingClientRect()})).filter(({el,r})=>r.top>=top&&r.bottom<=bottom&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))).map(({el,r})=>({key:el.dataset.anchor,top:r.top,text:el.textContent}))[0];
 });assert.ok(marker&&(mode==="visible"||marker.key!=="task:peer:10"),JSON.stringify(marker));
 await p.evaluate(mode=>{
   fixture.calls.length=0;
   if(mode==="same")fixture.info.tasks.push({key:"peer:99",title:"Unrelated fictional task",state:"open",workers:["reader-1"],links:[]});
   else fixture.info.tasks.unshift(...Array.from({length:4},(_,i)=>({key:"peer:"+(101+i),title:"New fictional reading task "+i,state:"open",workers:["reader-0"],links:[]})));
   if(mode==="removed")fixture.info.tasks=fixture.info.tasks.filter(task=>task.key!=="peer:10");
   if(mode==="renamed")fixture.info.tasks.find(task=>task.key==="peer:10").title="Updated fictional task";
   fixture.holdDirectory=true;fixture.pending=home.refresh();
 },mode);
 await p.waitForFunction(()=>fixture.releaseDirectory);
 const back=side.getByRole("button",{name:"Back",exact:true});
 if(mode==="newer"){await back.focus();assert.ok(await back.evaluate(e=>e===document.activeElement));}
 await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
 const after=mode==="removed"?null:await measure(),current=await pane.locator('[data-anchor="'+marker.key+'"]').evaluate(e=>{const r=e.getBoundingClientRect();return {top:r.top,text:e.textContent,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 console.log("PERSON_TASK_DETAIL_ANCHOR",JSON.stringify({width,mode,start,before,after,marker,current}));
 if(mode==="parked"||mode==="same")assert.ok(after.focus&&after.bottom<after.paneTop&&current.text===marker.text&&current.hit&&Math.abs(current.top-marker.top)<=1,JSON.stringify({before,after,marker,current}));
 else if(mode==="visible")assert.ok(after.focus&&after.top>=after.paneTop&&after.bottom<=Math.min(after.paneBottom,after.viewport),JSON.stringify(after));
 else if(mode==="removed"){assert.equal(await row.count(),0);assert.ok(await side.locator("h2").evaluate(e=>e===document.activeElement));}
 else if(mode==="renamed"){assert.ok(after.focus);assert.equal(after.scroll,before.scroll);assert.match(await row.innerText(),/Updated fictional task/);}
 else assert.ok(await back.evaluate(e=>e===document.activeElement));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["forward","backward","newer","cross","removed","held","edited"])test("Native participant text selection during a new reply "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{mouse:true}),main=p.locator(".ph-main"),body=main.locator('[data-message="40"] .ph-body'),other=main.locator('[data-message="41"] .ph-body');
 await body.waitFor();await body.scrollIntoViewIfNeeded();
 const point=(target,start,end=start)=>target.evaluate((e,[start,end])=>{
   const r=new Range();r.setStart(e.firstChild,start);r.setEnd(e.firstChild,end);const b=r.getBoundingClientRect();
   return {x:b.x+b.width/2,y:b.y+b.height/2,hit:e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))};
 },[start,end]);
 const double=async(target,start,end)=>{await target.scrollIntoViewIfNeeded();const q=await point(target,start,end);assert.ok(q.hit);await p.mouse.dblclick(q.x,q.y);};
 const drag=async(from,to)=>{assert.ok(from.hit&&to.hit,JSON.stringify({from,to}));await p.mouse.move(from.x,from.y);await p.mouse.down();await p.mouse.move(to.x,to.y,{steps:10});await p.mouse.up();};
 const read=target=>target.evaluate(e=>{const s=getSelection();return {selected:String(s),a:s.anchorOffset,b:s.focusOffset,same:s.anchorNode===e.firstChild&&s.focusNode===e.firstChild};});
 if(mode==="backward")await drag(await point(body,5),await point(body,2));
 else if(mode==="cross"){await other.scrollIntoViewIfNeeded();await drag(await point(body,5),await point(other,3));}
 else await double(body,2,5);
 const prior=await read(body);
 if(mode==="backward")assert.ok(prior.selected==="ran"&&prior.same&&prior.a===5&&prior.b===2,JSON.stringify(prior));
 else if(mode==="cross")assert.ok(prior.selected&&!prior.same&&await p.evaluate(()=>{const s=getSelection();return s.anchorNode.parentElement.closest("[data-message]").dataset.message==="40"&&s.focusNode.parentElement.closest("[data-message]").dataset.message==="41";}),JSON.stringify(prior));
 else assert.deepEqual(prior,{selected:"ran",a:2,b:5,same:true});
 const old=await body.elementHandle(),oldAction=await main.locator('[data-message="40"] .ph-reply').elementHandle();
 await p.evaluate(async mode=>{
   if(mode==="removed"){for(let i=43;i<=83;i++)fixture.add(1,i,"kai","Later standalone update "+i);}
   else if(mode==="held"){
     // Participant visibility excludes held roots and their descendants.
     fixture.messages[1]=fixture.messages[1].filter(m=>m.id!==40&&m.reply?.id!==40);
     fixture.add(1,43,"kai","A new standalone update.");
   }else{
     fixture.add(1,43,"kai","The notes are checked.",40);
     if(mode==="edited"){const row=fixture.messages[1].find(m=>m.id===40);row.body="The text was changed.";for(const reply of fixture.messages[1])if(reply.reply?.id===40)reply.reply.body=row.body;}
   }
   if(mode==="newer"){fixture.wait=true;fixture.pending=home.refresh();}
   else await home.refresh();
 },mode);
 let newer;
 if(mode==="newer"){
   await p.waitForFunction(()=>fixture.release);
   // Use a different still-current plain message (not an updated reply row).
   const third=main.locator('[data-message="42"] .ph-body');await double(third,0,2);newer=await read(third);assert.ok(newer.selected&&newer.same);
   await p.evaluate(async()=>{fixture.release();await fixture.pending;});
 }
 await main.locator('[data-message="'+(mode==="removed"?83:43)+'"]').waitFor();
 const connected=await old.evaluate(e=>e.isConnected),oldActionConnected=await oldAction.evaluate(e=>e.isConnected);
 assert.ok(!oldActionConnected);
 if(mode==="removed"||mode==="held"){
   assert.equal(await body.count(),0);assert.ok(!connected);assert.equal(await p.evaluate(()=>String(getSelection())),"");
 }else{
   const action=main.locator('[data-message="40"] .ph-reply');assert.equal(await action.textContent(),"2 replies");assert.equal(await action.getAttribute("data-post-action"),"ph-reply:40");
   const after=await read(body);
   console.log("MESSAGE_SELECTION",JSON.stringify({width,mode,prior,after,connected}));
   if(["forward","backward"].includes(mode)){
     assert.deepEqual(after,prior);assert.ok(connected);
   }else if(mode==="newer"){
     assert.ok(!connected);assert.deepEqual(await read(main.locator('[data-message="42"] .ph-body')),newer);
   }else{
     assert.ok(!connected&&!after.same);if(mode==="edited")assert.equal(await body.textContent(),"The text was changed.");
   }
 }
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list","channel-read","channel-list","channel-read"]);await noParticipantWrites(p);
 if(["forward","backward"].includes(mode)){
   await main.locator('[data-message="40"] .ph-reply').press("Enter");
   await p.locator('.ph-side [data-message="43"]').waitFor();
   assert.equal(await p.evaluate(()=>fixture.calls.at(-1).query),"&member=group:1&root=40");await noParticipantWrites(p);
 }
});

// A terminal fictional Earlier page read can withdraw the current message
// reader. Retire only its actual keyboard-owned pager to the named feed.
for(const width of [320,1180])for(const mode of ["404","409","success","newer"])
test("Participant earlier page · refused pager reader "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{height:480}),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
 const earlier=button(main,"Earlier messages"),notice=main.locator(".ph-chat > .ph-notice"),draft=main.locator("textarea");
 await earlier.waitFor();const original=await earlier.elementHandle();
 await earlier.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
 const placement=locator=>locator.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),g=elementPlacement(el);
   return {focused:el===document.activeElement,keyboard:el.matches(":focus-visible"),full:g?.full,visible:g?.visible,
     hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),outer:scrollY,inner:el.closest(".ph-feed")?.scrollTop};
 });
 const before=await placement(earlier);assert.ok(before.focused&&before.keyboard&&before.full&&before.hit,JSON.stringify(before));
 await p.evaluate(()=>{fixture.calls.length=0;fixture.wait=true;fixture.release=null;});
 await p.keyboard.press("Enter");await p.waitForFunction(()=>typeof fixture.release==="function");
 assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
 let search;
 if(mode==="newer"){
   await menu(p,width);search=p.getByRole("searchbox");
   await search.fill("Release");await search.evaluate(el=>el.setSelectionRange(1,5,"backward"));
   const current=await placement(search);assert.ok(current.focused&&current.full&&current.hit,JSON.stringify(current));
 }
 await p.evaluate(mode=>{fixture.channelError=mode==="success"?null:mode==="404"?404:409;fixture.release();},mode);
 if(mode==="success"){
   await feed.locator('[data-message="1"]').waitFor();assert.ok(await feed.evaluate(el=>el===document.activeElement));
   assert.ok(await draft.isVisible());
 }else{
   await notice.getByText("This conversation is no longer available.",{exact:true}).waitFor({state:mode==="newer"&&width===320?"attached":"visible"});
   assert.ok(await draft.isHidden());assert.equal(await feed.locator("[data-message]").count(),0);
   const actual=await p.evaluate(()=>({active:document.activeElement.className||document.activeElement.tagName,
      label:document.activeElement.getAttribute("aria-label")||"",note:document.querySelector(".ph-main .ph-chat > .ph-notice")?.textContent}));
   console.log("PARTICIPANT_EARLIER_REFUSAL",JSON.stringify({width,mode,before,actual}));
   if(mode==="newer"){
     assert.deepEqual(await search.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection,el===document.activeElement]),["Release",1,5,"backward",true]);
   }else{
     assert.equal(actual.label,"Channel messages");assert.ok(await feed.evaluate(el=>el===document.activeElement));
     const status=await placement(notice);assert.ok(status.full&&status.hit,JSON.stringify(status));
     await p.keyboard.press("Enter");assert.ok(await feed.evaluate(el=>el===document.activeElement));
   }
 }
 assert.equal(await original.evaluate(el=>el.isConnected),false);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null,c.query])),[["channel-read",null,"&member=group:1&before=3"]]);
 await noParticipantWrites(p);
});

// Reopening a local passive directory must re-arm its actual reader-motion
// lifetime. All names and current list snapshots are fictional.
for(const width of [320,1180])for(const mode of ["fresh wheel","remount wheel","twice wheel","remount stationary"])
test("Participant directory remount · owned reader "+width+" "+mode,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 const names=Array.from({length:50},(_,i)=>"Fictional reader "+i);
 const p=await mount(t,width,"UTC",{height:480,passiveDirectory:names,mouse:true});
 const times=mode.startsWith("twice")?2:mode.startsWith("remount")?1:0;
 for(let i=0;i<times;i++)await p.evaluate(async()=>{home.clear();await home.refresh();});
 await menu(p,width);
 await p.waitForFunction(()=>{
   const root=document.querySelector("#participant-home"),pane=document.querySelector(".ph-list");
   const header=document.querySelector("body > header"),r=pane.getBoundingClientRect(),top=Math.ceil(root.getBoundingClientRect().top+scrollY);
   const mark=JSON.stringify([top,r.top,r.bottom,pane.clientHeight,header.getBoundingClientRect().height]);
   const prev=window.remountDirectoryLayout;window.remountDirectoryLayout={mark,frames:prev?.mark===mark?prev.frames+1:1};
   return root.style.getPropertyValue("--ph-top")===top+"px"&&r.height>0&&window.remountDirectoryLayout.frames>=3;
 });
 const pane=p.locator(".ph-list"),key="member:reader-20",selected=pane.locator('[data-anchor="'+key+'"]');
 await selected.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
 const geometry=selector=>pane.locator(selector).evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),b=el.getBoundingClientRect(),pane=el.closest(".ph-list");
   return {focus:el===document.activeElement,keyboard:el.matches(":focus-visible"),full:elementPlacement(el)?.full,
     hit:el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),scroll:pane.scrollTop,top:b.top,bottom:b.bottom};
 });
 const selector='[data-anchor="'+key+'"]',initial=await geometry(selector);
 assert.ok(initial.focus&&initial.keyboard&&initial.full&&initial.hit&&initial.scroll>0,JSON.stringify(initial));
 if(mode.endsWith("wheel")){
   await wheelReader(p,pane,24);
   const moved=await geometry(selector);assert.ok(moved.scroll>=initial.scroll+23,JSON.stringify({initial,moved}));
 }
 const before=await geometry(selector);
 assert.ok(before.focus&&before.full&&before.hit,JSON.stringify(before));
 const marker=await pane.evaluate((el,key)=>{
   const b=el.getBoundingClientRect(),top=Math.max(0,b.top+el.clientTop),bottom=Math.min(innerHeight,b.top+el.clientTop+el.clientHeight),mid=(top+bottom)/2;
   const rows=[...el.querySelectorAll("[data-anchor]")].filter(e=>e.dataset.anchor==="member:reader-19").map(e=>({e,r:e.getBoundingClientRect()})).filter(({e,r})=>r.top>=top&&r.bottom<=bottom&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   rows.sort((a,b)=>Math.abs((a.r.top+a.r.bottom)/2-mid)-Math.abs((b.r.top+b.r.bottom)/2-mid));
   const m=rows[0];return m&&{key:m.e.dataset.anchor,top:m.r.top,text:m.e.textContent};
 },key);
 assert.ok(marker&&marker.key!==key,JSON.stringify(marker));
 await p.evaluate(async()=>{
   fixture.calls.length=0;const members=fixture.info.members,idx=members.findIndex(m=>m.id==="reader-20");
   members.push(...members.splice(idx,1));await home.refresh();
 });
 const after=await geometry(selector),current=await pane.locator('[data-anchor="'+marker.key+'"]').evaluate(e=>{
   const r=e.getBoundingClientRect();return {text:e.textContent,top:r.top,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 console.log("DIRECTORY_REMOUNT_READER",JSON.stringify({width,mode,initial,before,after,marker,current}));
 assert.ok(after.focus&&after.keyboard);
 if(mode.endsWith("wheel"))assert.ok(!after.full&&after.scroll===before.scroll&&current.hit&&current.text===marker.text&&Math.abs(current.top-marker.top)<=1,JSON.stringify({before,after,marker,current}));
 else assert.ok(after.full&&after.hit&&after.scroll>initial.scroll,JSON.stringify({initial,after}));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null])),[["channel-list",null]]);
 await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant reply and thread launchers identify their exact message "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   fixture.add(1,43,"kai","First fictional choice.");
   fixture.add(1,44,"kai","Second fictional choice.");
   fixture.add(1,45,"kai","A different fictional discussion.");
   fixture.add(1,46,"ana","One fictional reply.",45);
   await home.refresh("chat");
 });
 const main=p.locator(".ph-main"),side=p.locator(".ph-side");
 const action=id=>main.locator('[data-message="'+id+'"] .ph-reply');
 const descriptors=[];
 for(const id of [43,44,40,45,46]){
   if(id===43||id===44)await participantMenu(main.locator('[data-message="'+id+'"]'));
   const el=action(id);await el.waitFor();
   descriptors.push({id,label:await el.getAttribute("aria-label"),title:await el.getAttribute("title"),visible:await el.innerText(),
     marker:await el.getAttribute("data-post-action"),ax:await el.ariaSnapshot()});
   if(id===43||id===44)await p.keyboard.press("Escape");
 }
 console.log("PARTICIPANT_THREAD_ACTION_LABELS",JSON.stringify({width,descriptors}));
 assert.deepEqual(descriptors.map(d=>d.label),["Reply to Kai Lee · Message #43","Reply to Kai Lee · Message #44",
   "View thread · 1 reply · Message #40","View thread · 1 reply · Message #45","View thread · Message #45"]);
 assert.deepEqual(descriptors.map(d=>d.visible),["Reply","Reply","1 reply","1 reply","View thread"]);
 assert.ok(descriptors.every(d=>d.title===d.label&&d.ax.includes(d.label)));
 for(const [id,target] of [[44,44],[45,45],[46,45]]){
   if(id===44)await participantMenu(main.locator('[data-message="44"]'));
   await action(id).focus();assert.ok(await action(id).evaluate(e=>e===document.activeElement));
   await p.keyboard.press("Enter");await side.locator('.ph-original[data-message="'+target+'"]').waitFor();
   assert.equal(await side.locator(".ph-original").count(),1);
   await button(p,"Back").click();
   await (id===44?main.locator('[data-message="44"] .message-more'):action(id)).waitFor();
 }
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&new URLSearchParams(c.query).has("root")).map(c=>new URLSearchParams(c.query).get("root"))),["44","45","45"]);
 assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").length),0);
});

// A held passive workspace read may place a warning above the same
// directory. A settled user scroll owns that reader, not its focused row.
for(const width of [320,1180])for(const mode of ["stationary","parked","newer"])
test("Participant directory warning · "+width+" "+mode,async t=>{
 const p=await mount(t,width,undefined,{height:680,passiveDirectory:true,mouse:true});
 await p.evaluate(async()=>{
   fixture.info.tasks=Array.from({length:40},(_,i)=>({key:"reading-"+i,title:"Public note "+i,state:"open",workers:[],links:[]}));
   await home.refresh();fixture.calls.length=0;
 });
 await menu(p,width);
 const search=p.getByRole("searchbox"),list=p.locator(".ph-list"),notice=p.locator("#participant-home>.ph-notice");
 await search.fill("Public note");
 const row=list.locator("button[data-anchor]").nth(18),marker=list.locator("button[data-anchor]").nth(17);
 await row.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
 await p.waitForFunction(()=>{
   const root=document.querySelector("#participant-home"),pane=document.querySelector(".ph-list"),r=pane.getBoundingClientRect();
   const mark=JSON.stringify([r.top,r.bottom,pane.clientHeight,root.style.getPropertyValue("--ph-top")]);
   const last=window.noticeLayout;window.noticeLayout={mark,frames:last?.mark===mark?last.frames+1:1};return window.noticeLayout.frames>=3;
 });
 const geo=async()=>row.evaluate(async(e,markerKey)=>{
   const {elementPlacement}=await import("/ui.js"),l=e.closest(".ph-list"),r=e.getBoundingClientRect(),box=l.getBoundingClientRect(),g=elementPlacement(e);
   const m=[...l.querySelectorAll("button[data-anchor]")].find(el=>el.dataset.anchor===markerKey),mr=m.getBoundingClientRect(),mg=elementPlacement(m);
   const hit=(el,r)=>el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
   return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:g?.full,visible:g?.visible,hit:hit(e,r),top:r.top,bottom:r.bottom,clip:g?.clip,
     y:l.scrollTop,outer:scrollY,sidebar:l.parentElement.scrollTop,listTop:box.top,listBottom:box.bottom,marker:{top:mr.top,relative:mr.top-box.top,full:mg?.full,hit:hit(m,mr)}};
 },await marker.getAttribute("data-anchor"));
 // Setup only: place the exact focused row 32px above the lower clip edge.
 // The actual 24px negative native wheel below is the user's chosen move.
 await row.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),l=e.closest(".ph-list");
   l.scrollTop+=g.rect.bottom-(g.clip.bottom-32);
 });
 let chosen=await geo();
 assert.ok(chosen.focus&&chosen.keyboard&&chosen.full&&chosen.hit&&chosen.y>100,JSON.stringify(chosen));
 await p.evaluate(()=>{fixture.holdDirectory=true;fixture.pendingNotice=home.refresh();});
 await p.waitForFunction(()=>fixture.releaseDirectory);
 if(mode==="parked"){
   const before=chosen.y;
   await list.evaluate(l=>{
     window.noticeWheel=[];window.noticeScrollEnd=[];
     l.addEventListener("wheel",e=>noticeWheel.push([e.isTrusted,e.deltaY]),{once:true,passive:true});
     l.addEventListener("scrollend",function end(e){if(e.isTrusted&&noticeWheel.some(([trusted,dy])=>trusted&&dy===-24)){noticeScrollEnd.push(l.scrollTop);l.removeEventListener("scrollend",end);}});
   });
   const box=await row.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(0,-24);
   await p.waitForFunction(y=>Math.abs(document.querySelector(".ph-list").scrollTop-y)<=1&&noticeScrollEnd.some(at=>Math.abs(at-y)<=1),before-24);
   assert.deepEqual(await p.evaluate(()=>noticeWheel),[[true,-24]]);
   chosen=await geo();
   assert.ok(chosen.focus&&chosen.full&&chosen.hit&&chosen.marker.full&&chosen.marker.hit,JSON.stringify(chosen));
 }else if(mode==="newer"){await search.focus();assert.ok(await search.evaluate(e=>e===document.activeElement));}
 await p.evaluate(async()=>{fixture.directoryError=503;fixture.releaseDirectory();await fixture.pendingNotice;});
 await notice.getByRole("button",{name:"Try again",exact:true}).waitFor();
 const after=await geo();console.log("PARTICIPANT_DIRECTORY_NOTICE",JSON.stringify({width,mode,chosen,after}));
 if(mode==="parked"){
   assert.ok(after.focus&&!after.full&&after.marker.full&&after.marker.hit,JSON.stringify({chosen,after}));
   assert.equal(after.y,chosen.y);assert.ok(Math.abs(after.marker.relative-chosen.marker.relative)<=1);
 }else if(mode==="stationary")assert.ok(after.focus&&after.full&&after.hit,JSON.stringify(after));
 else assert.ok(await search.evaluate(e=>e===document.activeElement&&e.value==="Public note"));
 const retry=await notice.getByRole("button",{name:"Try again",exact:true}).elementHandle();
 await p.evaluate(()=>home.refresh());
 assert.ok(await retry.evaluate(e=>e.isConnected));
 if(mode==="parked")assert.equal((await geo()).y,after.y);
 await p.evaluate(async()=>{fixture.directoryError=null;await home.refresh();});
 assert.equal(await notice.getByRole("button",{name:"Try again",exact:true}).count(),0);
 if(mode==="newer")assert.ok(await search.evaluate(e=>e===document.activeElement&&e.value==="Public note"));
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>c.op==="channel-list"&&c.body==null)));
});

for(const width of [320,1180])for(const mode of ["retired former agent","retired former agent pending","still active former agent"])test("Participant older authorized history rechecks globally retired former author · "+mode+" at "+width,async t=>{
 const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
 await feed.locator('[data-message="42"]').waitFor();
 await p.evaluate(async()=>{
   // The owner removes Ana from the channel, but she remains an active
   // Studio member. This fresh group revision does not revoke the guest.
   fixture.groupMembers=["kai"];fixture.info.channels[0].revision++;
   for(let i=43;i<=90;i++)fixture.add(1,i,"kai","Later independent public note "+i);
   await home.refresh();
 });
 await feed.locator('[data-message="90"]').waitFor();
 const before=()=>fixture.info.channels[0].revision;
 const revision=await p.evaluate(before);
 assert.equal(await feed.locator('[data-message="40"]').count(),0);
 assert.equal(await feed.locator('[data-message="41"]').count(),0);
 await feed.getByRole("button",{name:"Earlier messages",exact:true}).press("Enter");
 const old=feed.locator('[data-message="40"]'),child=feed.locator('[data-message="41"]');
 await old.waitFor();await child.waitFor();
 assert.match(await old.locator(".ph-body").textContent(),/I ran a clean install on both machines/);
 assert.match(await child.locator(".ph-body").textContent(),/On it/);
 assert.equal(await p.evaluate(()=>fixture.info.members.some(m=>m.id==="ana")&&!fixture.groupMembers.includes("ana")),true);
 assert.ok(await p.evaluate(()=>fixture.calls.some(c=>c.op==="channel-read"&&c.query.includes("&before=51"))));
 const draft=main.locator("textarea"),text="Keep this unsent current channel draft.";
 if(mode==="retired former agent pending"){await draft.fill(text);await draft.evaluate(e=>e.setSelectionRange(2,9,"backward"));assert.ok(await draft.evaluate(e=>e===document.activeElement));}
 await p.evaluate(async mode=>{
   fixture.calls.length=0;
   if(mode.startsWith("retired former agent")){
     // Actual org_roster.retire changes active membership, not a channel
     // that the worker already left; participant _visible excludes that
     // author and Discussions excludes dependent replies. Model the new
     // authorized wire by removing those rows, not their original source.
     fixture.info.members=fixture.info.members.filter(m=>m.id!=="ana");
     const excluded=new Set(fixture.messages[1].filter(m=>m.member_id==="ana").map(m=>m.id));
     for(const row of fixture.messages[1])if(excluded.has(row.reply?.id))excluded.add(row.id);
     fixture.messages[1]=fixture.messages[1].filter(m=>!excluded.has(m.id));
   }else fixture.add(1,91,"kai","One later independent public note.");
   if(mode==="retired former agent pending"){fixture.wait=true;fixture.pending=home.refresh();}
   else await home.refresh();
 },mode);
 if(mode==="retired former agent pending"){
   await p.waitForFunction(()=>fixture.release);
   const pending={old:await old.count(),child:await child.count()};
   console.log("FORMER_AUTHOR_CACHE_PENDING",JSON.stringify({width,pending}));
   await p.evaluate(async()=>{fixture.release();await fixture.pending;});
   assert.deepEqual(pending,{old:0,child:0});
   assert.deepEqual(await draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection,e===document.activeElement]),[text,2,9,"backward",true]);
 }
 await feed.locator('[data-message="'+(mode.startsWith("retired former agent")?90:91)+'"]').waitFor();
 assert.equal(await p.evaluate(before),revision);
 const observed={old:await old.count(),child:await child.count(),current:await feed.locator('[data-message="90"]').count(),
   calls:await p.evaluate(()=>fixture.calls.map(({op,query})=>[op,query]))};
 console.log("FORMER_AUTHOR_CACHE",JSON.stringify({width,mode,observed}));
 assert.deepEqual(observed.calls,[["channel-list",""],["channel-read","&member=group:1"]]);
 await noParticipantWrites(p);
 if(mode.startsWith("retired former agent")){
   assert.equal(await p.evaluate(()=>fixture.info.members.some(m=>m.id==="ana")||fixture.messages[1].some(m=>m.id===40||m.id===41)),false);
   assert.equal(observed.old,0);assert.equal(observed.child,0);
   assert.equal(await feed.getByText("On it. I’ll post an update here.",{exact:true}).count(),0);
 }else{
   assert.equal(observed.old,1);assert.equal(observed.child,1);
 }
 assert.equal(observed.current,1);
});

for(const width of [320,1180])test("Participant standalone unrelated cached history survives global roster withdrawal at "+width,async t=>{
 const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
 await p.evaluate(async()=>{
   for(let i=101;i<=180;i++)fixture.add(2,i,"owner","Standalone authorized message "+i);
   await home.refresh();
 });
 await menu(p,width);await p.locator('.ph-list [data-anchor="channel:2"]').press("Enter");await feed.locator('[data-message="180"]').waitFor();
 await feed.getByRole("button",{name:"Earlier messages",exact:true}).press("Enter");
 const old=feed.locator('[data-message="110"]');await old.waitFor();const exact=await old.elementHandle();
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.members=fixture.info.members.filter(m=>m.id!=="ana");await home.refresh();});
 assert.ok(await exact.evaluate(e=>e.isConnected));assert.equal(await old.locator(".ph-body").textContent(),"Standalone authorized message 110");
 assert.equal(await feed.locator('[data-message="180"]').count(),1);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(({op,query})=>[op,query])),[["channel-list",""],["channel-read","&member=group:2"]]);await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant cached descendant rechecks an unloaded retired ancestor without naming that author at "+width,async t=>{
 const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
 await p.evaluate(async()=>{
   // Legal deeper branch: root and the final immediate parent are active.
   // The retired intermediate author is absent from the loaded page and
   // the last-three participant labels, so direct author checks cannot suffice.
   fixture.add(1,43,"kai","Independent branch root.");
   fixture.add(1,44,"ana","Intermediate answer.",43);
   fixture.add(1,45,"owner","Next parent.",44);
   fixture.add(1,46,"kai","Later parent.",45);
   for(let i=47;i<100;i++)fixture.add(1,i,"kai","Standalone note "+i);
   fixture.add(1,100,fixture.info.id,"Dependent far descendant.",46);
   for(let i=101;i<=160;i++)fixture.add(1,i,"kai","Standalone note "+i);
   const discussion={root:43,member_id:"kai",count:4,latest:100,updated_at:1800000100,participants:[fixture.info.id,"kai","owner"]};
   for(const row of fixture.messages[1])if([43,44,45,46,100].includes(row.id))row.discussion=discussion;
   fixture.groupMembers=["kai"];fixture.info.channels[0].revision++;
   await home.refresh();
 });
 await feed.locator('[data-message="160"]').waitFor();
 await feed.getByRole("button",{name:"Earlier messages",exact:true}).press("Enter");
 const descendant=feed.locator('[data-message="100"]');await descendant.waitFor();
 assert.equal(await feed.locator('[data-message="44"]').count(),0);
 assert.equal(await descendant.locator(".ph-body").textContent(),"Dependent far descendant.");
 await p.evaluate(async()=>{
   fixture.calls.length=0;fixture.info.members=fixture.info.members.filter(m=>m.id!=="ana");
   const excluded=new Set(fixture.messages[1].filter(m=>m.member_id==="ana").map(m=>m.id));
   for(const row of fixture.messages[1])if(excluded.has(row.reply?.id))excluded.add(row.id);
   fixture.messages[1]=fixture.messages[1].filter(m=>!excluded.has(m.id));
   const root=fixture.messages[1].find(m=>m.id===43);delete root.discussion;
   await home.refresh();
 });
 assert.equal(await feed.locator('[data-message="160"]').count(),1);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(({op,query})=>[op,query])),[["channel-list",""],["channel-read","&member=group:1"]]);await noParticipantWrites(p);
 assert.equal(await descendant.count(),0);
});

for(const width of [320,1180])test("Participant pending old page response cannot restore retired former author at "+width,async t=>{
 const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
 await p.evaluate(async()=>{
   fixture.groupMembers=["kai"];fixture.info.channels[0].revision++;
   for(let i=43;i<=90;i++)fixture.add(1,i,"kai","Later independent public note "+i);
   await home.refresh();
 });
 await feed.locator('[data-message="90"]').waitFor();
 await p.evaluate(()=>fixture.wait=true);
 await feed.getByRole("button",{name:"Earlier messages",exact:true}).press("Enter");
 await p.waitForFunction(()=>fixture.release);
 await p.evaluate(async()=>{
   fixture.calls.length=0;fixture.info.members=fixture.info.members.filter(m=>m.id!=="ana");
   const excluded=new Set(fixture.messages[1].filter(m=>m.member_id==="ana").map(m=>m.id));
   for(const row of fixture.messages[1])if(excluded.has(row.reply?.id))excluded.add(row.id);
   fixture.messages[1]=fixture.messages[1].filter(m=>!excluded.has(m.id));
   fixture.pending=home.refresh();
 });
 // The old synthetic response was captured before retirement. Let its
 // already requested promise settle; do not request that page again.
 await p.evaluate(async()=>{fixture.release();await fixture.pending;});
 await p.waitForFunction(()=>fixture.calls.some(c=>c.op==="channel-read"&&c.query==="&member=group:1"));
 await feed.locator('[data-message="90"]').waitFor();
 assert.equal(await feed.locator('[data-message="40"]').count(),0);assert.equal(await feed.locator('[data-message="41"]').count(),0);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(({op,query})=>[op,query])),[["channel-list",""],["channel-read","&member=group:1"]]);await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant current-page overlap cannot retain newly retired former author at "+width,async t=>{
 const p=await mount(t,width,"UTC"),feed=p.locator(".ph-main .ph-feed");
 await p.evaluate(async()=>{fixture.groupMembers=["ana"];fixture.info.channels[0].revision++;await home.refresh();});
 const old=feed.locator('[data-message="38"]');await old.waitFor();assert.equal(await feed.locator('[data-message="1"]').count(),0);
 await p.evaluate(async()=>{
   fixture.calls.length=0;fixture.info.members=fixture.info.members.filter(m=>m.id!=="kai");
   fixture.messages[1]=fixture.messages[1].filter(m=>m.member_id!=="kai");
   const group=fixture.info.channels[0],latest=fixture.messages[1].at(-1);group.latest=latest.id;group.updated_at=latest.created_at;
   await home.refresh();
 });
 assert.equal(await feed.locator('[data-message="41"]').count(),1);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(({op,query})=>[op,query])),[["channel-list",""],["channel-read","&member=group:1"]]);await noParticipantWrites(p);
 assert.equal(await old.count(),0);assert.equal(await feed.locator('[data-message="42"]').count(),0);
});

for(const width of [320,1180])test("Participant open nested thread cannot restore retired former root from pending response at "+width,async t=>{
 const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),side=p.locator(".ph-side");
 await p.evaluate(async()=>{fixture.groupMembers=["kai"];fixture.info.channels[0].revision++;await home.refresh();});
 await main.locator('[data-message="40"] .ph-reply').press("Enter");
 const root=side.locator('[data-message="40"]'),child=side.locator('[data-message="41"]');await root.waitFor();await child.waitFor();
 await p.evaluate(()=>{fixture.wait=fixture.waitForThread=true;fixture.add(1,43,"kai","A later independent note.");fixture.oldThread=home.refresh();});
 await p.waitForFunction(()=>fixture.release);
 await p.evaluate(async()=>{
   fixture.calls.length=0;fixture.info.members=fixture.info.members.filter(m=>m.id!=="ana");
   fixture.blockedRoots=[40];
   fixture.messages[1]=fixture.messages[1].filter(m=>m.id!==40&&m.id!==41);
   fixture.afterRetire=home.refresh();
 });
 // The open thread's old read was already captured; retirement must
 // remove its old body before that response can complete.
 const pending=await p.evaluate(()=>document.querySelectorAll(".ph-side [data-message='40'],.ph-side [data-message='41']").length);
 console.log("FORMER_NESTED_PENDING",JSON.stringify({width,pending}));
 await p.evaluate(async()=>{fixture.release();await fixture.oldThread;await fixture.afterRetire;});
 await side.getByText("This conversation is no longer available.",{exact:true}).waitFor();
 assert.equal(await root.count(),0);assert.equal(await child.count(),0);assert.equal(pending,0);
 const calls=await p.evaluate(()=>fixture.calls.map(({op,query})=>[op,query]));
 assert.deepEqual(calls,width===320?[["channel-list",""],["channel-read","&member=group:1&root=40"]]:[["channel-list",""],["channel-read","&member=group:1"],["channel-read","&member=group:1&root=40"]]);await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["parked","same","visible","newer","changed","removed","refocus"])test("Participant People reader across current role expansion · "+mode+" "+width,async t=>{
 const p=await mount(t,width,"UTC",{height:480,mouse:true}),main=p.locator(".ph-main"),side=p.locator(".ph-side"),pane=side.locator(".ph-content");
 const longRole="Educational research and cross-team review coordinator for learning and operational evidence",id=i=>"member-"+(i+1).toString(16).padStart(32,"0");
 assert.ok(longRole.length<=100);
 await p.evaluate(async()=>{
   const additions=Array.from({length:26},(_,i)=>({id:"member-"+(i+1).toString(16).padStart(32,"0"),name:"Reading member "+i,role:"Reviewer"}));
   fixture.info.members.push(...additions);fixture.groupMembers=fixture.info.members.map(m=>m.id);fixture.info.channels[0].revision++;
   await home.refresh();
 });
 await main.locator(".ph-people").press("Enter");
 const target=side.locator('[data-anchor="member:'+id(2)+'"]');await target.waitFor();await target.scrollIntoViewIfNeeded();await target.focus();
 const position=el=>el.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect(),pane=e.closest(".ph-content"),pr=pane.getBoundingClientRect();return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),visible:elementPlacement(e)?.visible,full:elementPlacement(e)?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),top:r.top,bottom:r.bottom,paneTop:pr.top,paneBottom:pr.bottom,scroll:pane.scrollTop};});
 const before=await position(target);assert.ok(before.focus&&before.keyboard&&before.full&&before.hit,JSON.stringify(before));
 let parked=before,marker;
 if(mode!=="visible"){
   await pane.evaluate(e=>{window.peopleWheel=[];window.peopleEnd=[];e.addEventListener("wheel",ev=>peopleWheel.push([ev.isTrusted,ev.deltaY]),{capture:true,passive:true});e.addEventListener("scrollend",ev=>peopleEnd.push([ev.isTrusted,e.scrollTop]));});
   const box=await pane.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+Math.min(box.height/2,100));await p.mouse.wheel(0,760);
   await p.waitForFunction(()=>peopleEnd.some(([trusted,y])=>trusted&&y>0)&&peopleWheel.some(([trusted,d])=>trusted&&d===760));
   parked=await position(target);assert.ok(parked.focus&&parked.keyboard&&!parked.visible&&parked.bottom<=parked.paneTop,JSON.stringify(parked));
   marker=await pane.evaluate(e=>{const b=e.getBoundingClientRect();return [...e.querySelectorAll("button[data-anchor]")].map(el=>({el,r:el.getBoundingClientRect()})).filter(({el,r})=>/^member:member-[0-9a-f]{32}$/.test(el.dataset.anchor)&&parseInt(el.dataset.anchor.split("-").at(-1),16)>=13&&r.top>=b.top&&r.bottom<=Math.min(innerHeight,b.bottom)&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))).map(({el,r})=>({key:el.dataset.anchor,top:r.top,text:el.textContent}))[0];});
   assert.ok(marker,JSON.stringify(marker));
 }
 if(mode==="refocus"){
   await p.keyboard.press("Tab");assert.ok(await side.locator('[data-anchor="member:'+id(3)+'"]').evaluate(e=>e===document.activeElement));
   await p.keyboard.press("Shift+Tab");const current=await position(target);assert.ok(current.focus&&current.keyboard&&current.full&&current.hit,JSON.stringify(current));
 }
 const old=await target.elementHandle(),revision=await p.evaluate(()=>fixture.info.channels[0].revision);
 await p.evaluate(async ({role,mode})=>{
   const id=i=>"member-"+(i+1).toString(16).padStart(32,"0");
   fixture.calls.length=0;
   if(mode!=="same")for(let i=0;i<12;i++)if(i!==2||mode==="changed")fixture.info.members.find(m=>m.id===id(i)).role=role;
   if(mode==="removed"){fixture.groupMembers=fixture.groupMembers.filter(key=>key!==id(2));fixture.info.channels[0].revision++;}
   if(mode==="newer"){fixture.holdDirectory=true;fixture.pending=home.refresh();}
   else await home.refresh();
 },{role:longRole,mode});
 const back=side.getByRole("button",{name:"Back",exact:true});
 if(mode==="newer"){
   await p.waitForFunction(()=>fixture.releaseDirectory);await back.focus();assert.ok(await back.evaluate(e=>e===document.activeElement));
   await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
 }
 if(mode==="removed"){
   await side.waitFor({state:"hidden"});const heading=main.locator("#ph-current");assert.ok(await heading.evaluate(e=>e===document.activeElement));assert.ok(!await old.evaluate(e=>e.isConnected));
   assert.equal(await p.evaluate(()=>fixture.info.channels[0].revision),revision+1);
   assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list","channel-read"]);
 }else{
   assert.equal(await p.evaluate(()=>fixture.info.channels[0].revision),revision);assert.equal(await side.locator("h2").textContent(),"People");
   assert.equal(await side.locator('[data-anchor="member:'+id(0)+'"] small').textContent(),mode==="same"?"Reviewer":longRole);
   const after=await position(target),current=marker&&await pane.locator('[data-anchor="'+marker.key+'"]').evaluate(e=>{const r=e.getBoundingClientRect();return {top:r.top,text:e.textContent,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
   console.log("PEOPLE_PARKED_ROLE",JSON.stringify({width,mode,before,parked,marker,after,current}));
   if(mode==="parked"||mode==="same")assert.ok(after.focus&&after.keyboard&&!after.visible&&current.text===marker.text&&current.hit&&Math.abs(current.top-marker.top)<=1,JSON.stringify({parked,marker,after,current}));
   else if(mode==="visible"||mode==="refocus")assert.ok(after.focus&&after.keyboard&&after.full&&after.hit,JSON.stringify(after));
   else if(mode==="changed"){assert.ok(after.focus&&after.keyboard&&!after.visible&&after.scroll===parked.scroll);assert.equal(await target.locator("small").textContent(),longRole);}
   else assert.ok(await back.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
   assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
 }
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["stationary","other role","self role","removed","newer focus"])
test("Participant People held native Space after a role update · "+width+" "+mode,async t=>{
 const p=await mount(t,width),side=p.locator(".ph-side"),draft=p.locator(".ph-main textarea");
 await draft.fill("Keep this channel draft");
 await p.locator(".ph-main .ph-people").click();
 const contact=side.locator('[data-anchor="member:ana"]'),other=side.locator('[data-anchor="member:kai"]'),back=button(side,"Back");
 await contact.focus();const old=await contact.elementHandle(),before=await contact.innerText();
 await p.evaluate(()=>fixture.calls.length=0);
 await p.keyboard.down("Space");
 if(mode!=="stationary")await p.evaluate(async mode=>{
   if(mode==="removed"){fixture.groupMembers=["kai"];fixture.info.channels[0].revision++;}
   else fixture.info.members.find(m=>m.id===(mode==="self role"?"ana":"kai")).role="Updated educational reviewer";
   if(mode==="newer focus"){fixture.holdDirectory=true;fixture.pending=home.refresh();}
   else await home.refresh();
 },mode);
 if(mode==="newer focus"){
  await p.waitForFunction(()=>!!fixture.releaseDirectory);await back.focus();assert.ok(await back.evaluate(e=>e===document.activeElement));
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
 }
 if(mode==="removed")await side.waitFor({state:"hidden"});
 else if(mode==="self role")assert.match(await contact.innerText(),/Updated educational reviewer/);
 else if(mode!=="stationary")assert.match(await other.innerText(),/Updated educational reviewer/);
 if(mode!=="self role"&&mode!=="removed")assert.equal(await contact.innerText(),before);
 const observed=await old.evaluate(e=>({connected:e.isConnected,active:e===document.activeElement}));
 console.log("PEOPLE_HELD_ROLE",JSON.stringify({width,mode,observed}));
 await p.keyboard.up("Space");
 const opened=["stationary","other role"].includes(mode);
 if(opened)await side.getByRole("heading",{name:"Ana Cruz",exact:true}).waitFor({timeout:1000});
 else if(mode==="removed"){
   assert.equal(await side.locator(".ph-panel").count(),0);
   assert.ok(await p.locator(".ph-main #ph-current").evaluate(e=>e===document.activeElement));
 }else{
   assert.equal(await side.getByRole("heading",{name:"People",exact:true}).count(),1);
   if(mode==="newer focus")assert.ok(await back.evaluate(e=>e===document.activeElement));
 }
 if(opened)assert.ok(observed.connected&&observed.active);
 if(["self role","removed"].includes(mode))assert.ok(!observed.connected);
 assert.equal(await draft.inputValue(),"Keep this channel draft");
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),mode==="stationary"?[]:mode==="removed"?["channel-list","channel-read"]:["channel-list"]);
 await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant workspace · significant Unicode search markers "+width,async t=>{
 const p=await mount(t,width,undefined,{height:760,passiveDirectory:true});
 const marker="\ufeff",nel="\u0085";
 await p.evaluate(marker=>{
  fixture.info.channels=[{id:71,title:marker+"Review",latest:0,revision:1,updated_at:0},{id:72,title:"Review",latest:0,revision:1,updated_at:0},{id:73,title:"Alex Reed",latest:0,revision:1,updated_at:0}];
  fixture.info.tasks=[{key:"peer:11",title:marker+"Review",state:"working",workers:[],links:[]},{key:"peer:12",title:"Review",state:"open",workers:[],links:[]},{key:"peer:13",title:"Alex Reed notes",state:"open",workers:[],links:[]}];
  fixture.info.members=[{id:"ana",name:"Alex Reed",role:"Engineer"},{id:"kai",name:"Kai Lee",role:"Coordinator"}];
  return home.refresh();
 },marker);
 await menu(p,width);
 await p.evaluate(()=>fixture.calls.length=0);
 const field=p.getByRole("searchbox"),rows=p.locator(".ph-list button[data-anchor]");
 const cases=[
  [marker+"Review",["channel:71","task:peer:11"]],
  [marker,["channel:71","task:peer:11"]],
  [nel+"Review"+nel,["channel:71","channel:72","task:peer:11","task:peer:12"]],
  ["Alex"+nel+"Reed",["channel:73","member:ana","task:peer:13"]],
  [nel,["tasks","channel:71","channel:72","channel:73","member:ana","member:kai"]],
  ["  Review  ",["channel:71","channel:72","task:peer:11","task:peer:12"]],
  ["Alex Reed",["channel:73","member:ana","task:peer:13"]]
 ];
 const results=[];
 for(const [raw,expected] of cases){
  await field.fill("");await field.focus();await p.keyboard.insertText(raw);
  assert.equal(await field.inputValue(),raw);
  const actual=await rows.evaluateAll(es=>es.map(e=>e.dataset.anchor));
  console.log("PARTICIPANT_SEARCH_MARKERS",JSON.stringify({width,raw:[...raw].map(c=>c.codePointAt(0)),actual,expected}));
  results.push({raw,actual,expected});assert.ok(await field.evaluate(e=>e===document.activeElement));
 }
 assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
 for(const {raw,actual,expected} of results)assert.deepEqual(actual,expected,JSON.stringify([...raw].map(c=>c.codePointAt(0))));
});

for(const width of [320,1180])for(const [title,query,expected] of [["Straße","STRASSE",true],["οσ","ΟΣ",true],["ᲂ","О",true],["Café","CAFE",true],["ı","I",false]])test("Participant single workspace search treats channel member and task names consistently · "+title+" at "+width,async t=>{
 const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),list=p.locator(".ph-list"),search=p.getByRole("searchbox");
 await p.evaluate(async title=>{
   fixture.info.channels[0].title=title;
   Object.assign(fixture.info.members.find(m=>m.id==="ana"),{name:title,role:"Lead"});
   Object.assign(fixture.info.tasks[0],{title,state:"open"});
   await home.refresh();fixture.calls.length=0;
 },title);
 await menu(p,width);
 const keys=["channel:1","member:ana","task:peer:3"],read=()=>list.locator("button[data-anchor]").evaluateAll(rows=>rows.map(r=>({key:r.dataset.anchor,text:r.textContent})));
 // The authored raw query finds the same exact three identities.
 await search.fill(title);let literal=await read();for(const key of keys)assert.ok(literal.some(r=>r.key===key&&r.text.includes(title)),JSON.stringify(literal));
 await search.fill(query);const observed=await read(),found=keys.map(key=>observed.some(r=>r.key===key&&r.text.includes(title)));
 console.log("PARTICIPANT_CROSS_SEARCH_FOLD",JSON.stringify({width,title,query,found}));
 assert.equal(await search.inputValue(),query);
 assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);await noParticipantWrites(p);
 assert.deepEqual(found,keys.map(()=>expected),JSON.stringify(observed));
 if(expected){
   const side=p.locator(".ph-side");
   await list.locator('[data-anchor="member:ana"]').press("Enter");assert.equal(await side.locator("h2").textContent(),title);
   await side.getByRole("button",{name:"Back",exact:true}).press("Enter");
   await menu(p,width);
   await list.locator('[data-anchor="task:peer:3"]').press("Enter");assert.equal(await side.locator(".ph-title").textContent(),title);
   await side.getByRole("button",{name:"Back",exact:true}).press("Enter");
   await menu(p,width);
   await list.locator('[data-anchor="channel:1"]').press("Enter");assert.ok((await main.locator("#ph-current").textContent()).includes(title));
   assert.equal(await p.locator(".ph-sidebar input[type=search]").inputValue(),query);await noParticipantWrites(p);
 }
});

// A passive latest-page response can retire a current reader action even
// when the previous accepted channel directory still contains the channel.
for(const width of [320,1180])for(const mode of ["404 author","409 reply","newer search","success","503"])
test("Participant latest read · terminal post focus "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{height:600,mouse:true}),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
 const notice=main.locator(".ph-chat > .ph-notice"),row=feed.locator('[data-message="42"]');
 const launcher=row.locator(mode==="409 reply"?".message-more":".ph-author");
 await launcher.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
 assert.ok(await launcher.evaluate(el=>el===document.activeElement));
 const control=mode==="409 reply"?row.locator(".message-actions .ph-reply"):launcher;
 if(mode==="409 reply"){
   await p.keyboard.press("Enter");await control.waitFor();
   for(let i=0;i<3&&!await control.evaluate(el=>el===document.activeElement);i++)await p.keyboard.press("ArrowDown");
 }
 const original=await control.elementHandle();
 const placement=locator=>locator.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),g=elementPlacement(el);
   return {focused:el===document.activeElement,keyboard:el.matches(":focus-visible"),full:g?.full,visible:g?.visible,
     hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 const before=await placement(control);
 assert.ok(before.focused&&before.keyboard&&before.full&&before.hit,JSON.stringify(before));
 await p.evaluate(()=>{fixture.calls.length=0;fixture.add(1,43,"kai","Fictional later status");
   fixture.wait=true;fixture.release=null;fixture.pendingTerminal=home.refresh();});
 await p.waitForFunction(()=>typeof fixture.release==="function");
 assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
 let search;
 if(mode==="newer search"){
   await menu(p,width);search=p.getByRole("searchbox");
   await search.fill("Release");await search.evaluate(el=>el.setSelectionRange(1,5,"backward"));
   const newer=await placement(search);assert.ok(newer.focused&&newer.full&&newer.hit,JSON.stringify(newer));
 }
 await p.evaluate(async mode=>{
   fixture.channelError=mode==="success"?null:mode==="409 reply"?409:mode==="503"?503:404;
   fixture.release();await fixture.pendingTerminal;
 },mode);
 const actual=await p.evaluate(()=>({active:document.activeElement.className||document.activeElement.tagName,
   label:document.activeElement.getAttribute("aria-label")||""}));
 console.log("PARTICIPANT_LATEST_TERMINAL_POST",JSON.stringify({width,mode,before,actual}));
 if(mode==="success"||mode==="503"){
   if(mode==="success")await feed.getByText("Fictional later status",{exact:true}).waitFor();
   else await notice.getByText("Messages couldn’t load.",{exact:false}).waitFor();
   assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
 }else{
   await notice.getByText("This conversation is no longer available.",{exact:true}).waitFor({state:mode==="newer search"&&width===320?"attached":"visible"});
   assert.equal(await original.evaluate(el=>el.isConnected),false);
   assert.equal(await feed.locator("[data-message]").count(),0);
   assert.ok(await main.locator("textarea").isHidden());
   if(mode==="newer search"){
     assert.deepEqual(await search.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection,el===document.activeElement]),["Release",1,5,"backward",true]);
   }else{
     assert.equal(actual.label,"Channel messages");
     assert.ok(await feed.evaluate(el=>el===document.activeElement));
     const read=await placement(notice);assert.ok(read.full&&read.hit,JSON.stringify(read));
     await p.keyboard.press("Enter");assert.ok(await feed.evaluate(el=>el===document.activeElement));
   }
 }
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null,c.query])),[["channel-list",null,""],["channel-read",null,"&member=group:1"]]);
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const mode of ["author","reply","parked","newer"])
test("Participant current message keyboard stop during terminal channel read · "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{height:480,mouse:true}),main=p.locator(".ph-main"),feed=main.locator(".ph-feed"),note=main.locator(".ph-chat > .ph-notice");
 const draft=main.locator("textarea");await draft.fill("Keep this channel draft until authority is checked");
 const action=feed.locator('[data-message="40"] '+(mode==="author"?".ph-author":".ph-reply"));
 const geometry=loc=>loc.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect(),g=elementPlacement(e);return {focused:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:g?.full,visible:g?.visible,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),outer:scrollY,inner:e.closest(".ph-feed")?.scrollTop};});
 await action.focus();await action.scrollIntoViewIfNeeded();const initial=await geometry(action);
 assert.ok(initial.focused&&initial.keyboard&&initial.full&&initial.hit,JSON.stringify(initial));
 const old=await action.elementHandle();let parked;
 if(mode==="parked"){
   await feed.evaluate(e=>{window.terminalWheel=[];window.terminalEnd=[];e.addEventListener("wheel",ev=>terminalWheel.push([ev.isTrusted,ev.deltaY]),{capture:true,passive:true});e.addEventListener("scrollend",ev=>{if(ev.target===e&&terminalWheel.some(([trusted,d])=>trusted&&d===-760))terminalEnd.push([ev.isTrusted,e.scrollTop]);});});
   const box=await feed.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+Math.min(box.height/2,100));await p.mouse.wheel(0,-760);
   await p.waitForFunction(start=>terminalEnd.some(([trusted,y])=>trusted&&y<start&&y===document.querySelector(".ph-main .ph-feed").scrollTop)&&terminalWheel.some(([trusted,d])=>trusted&&d===-760),initial.inner);
   parked=await geometry(action);assert.ok(parked.focused&&parked.keyboard&&!parked.visible&&parked.inner<initial.inner,JSON.stringify(parked));
 }
 await p.evaluate(()=>{fixture.calls.length=0;fixture.wait=true;fixture.release=null;fixture.add(1,43,"kai","A new current message.");fixture.pendingTerminal=home.refresh();});
 await p.waitForFunction(()=>typeof fixture.release==="function");
 assert.ok(await old.evaluate(e=>e.isConnected&&e===document.activeElement));
 let search;
 if(mode==="newer"){
   await menu(p,width);search=p.getByRole("searchbox");await search.fill("Release");await search.evaluate(e=>e.setSelectionRange(1,5,"backward"));
   assert.ok((await geometry(search)).focused);
 }
 // The list was authorized when captured; the human's grant to room 1 is
 // withdrawn before the separate read. Room 2 preserves the same session.
 await p.evaluate(async()=>{
   fixture.info.channels.splice(0,1);fixture.channelError=403;
   fixture.release();await fixture.pendingTerminal;
 });
 await note.getByText("This conversation is no longer available.",{exact:true}).waitFor({state:mode==="newer"&&width===320?"attached":"visible"});
   assert.ok(await draft.isHidden());assert.equal(await feed.locator("[data-message]").count(),0);assert.ok(!await old.evaluate(e=>e.isConnected));
   const active=await p.evaluate(()=>({tag:document.activeElement.tagName,label:document.activeElement.getAttribute("aria-label"),text:document.activeElement===document.body?"":document.activeElement.textContent}));
   console.log("PARTICIPANT_READ_RETIRE",JSON.stringify({width,mode,initial,parked,active}));
   if(mode==="newer")assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection,e===document.activeElement]),["Release",1,5,"backward",true]);
   else{
     assert.equal(active.label,"Channel messages");assert.ok(await feed.evaluate(e=>e===document.activeElement));
     if(mode!=="parked"){const status=await geometry(note);assert.ok(status.full&&status.hit,JSON.stringify(status));}
     await p.keyboard.press("Enter");assert.ok(await feed.evaluate(e=>e===document.activeElement));
   }
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null,c.query])),[["channel-list",null,""],["channel-read",null,"&member=group:1"]]);await noParticipantWrites(p);
});

for(const [width,size] of [[320,100],[1180,300]])test("Participant open audience review reuses unchanged recipient projection · "+width+" "+size,async t=>{
 const p=await mount(t,width,"UTC",{height:600}),main=p.locator(".ph-main"),draft=main.locator("textarea"),prompt=main.locator(".ph-prompt");
 const text="Review current exact audience without sending.";
 await p.evaluate(async size=>{
   const people=Array.from({length:size},(_,i)=>({id:"member-"+(i+1).toString(16).padStart(32,"0"),name:"Reviewer "+(i+1),role:"Educational reviewer"}));
   fixture.info.members.push(...people);fixture.groupMembers=fixture.info.members.map(m=>m.id);fixture.info.channels[0].revision++;
   await home.refresh();
 },size);
 await draft.fill(text);
 await p.evaluate(async()=>{
   const newcomer={id:"member-"+"f".repeat(32),name:"New reviewer",role:"Educational reviewer"};
   fixture.info.members.push(newcomer);fixture.groupMembers.push(newcomer.id);fixture.info.channels[0].revision++;
   await home.refresh();
 });
 const approve=await reviewRecipients(main),list=prompt.locator(".recipient-list"),rows=list.getByRole("listitem");
 await prompt.focus();await p.keyboard.press("End");
 const original=await list.elementHandle(),last=await rows.last().elementHandle(),before=await rows.allTextContents();
 assert.equal(before.length,size+5);assert.equal(before.at(-1),"New reviewer");assert.ok(before.includes("Reviewer 1")&&before.includes("Reviewer "+size));
 const reading=()=>prompt.evaluate(e=>({focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),end:e.scrollTop+e.clientHeight>=e.scrollHeight-1}));
 assert.deepEqual(await reading(),{focus:true,keyboard:true,end:true});
 const receipt=await p.evaluate(async()=>{
   let entries=0,lists=new Set();
   const append=Element.prototype.append;
   Element.prototype.append=function(...nodes){
     if(!this.isConnected&&this.classList.contains("recipient-list"))for(const n of nodes)if(n?.role==="listitem"){entries++;lists.add(this);}
     return append.apply(this,nodes);
   };
   fixture.calls.length=0;
   const started=performance.now();
   try{for(let i=0;i<4;i++){fixture.add(1,43+i,"kai","Unrelated current report "+i);await home.refresh();}}
   finally{Element.prototype.append=append;}
   return {entries,lists:lists.size,elapsed:performance.now()-started,calls:fixture.calls.map(c=>[c.op,c.body??null])};
 });
 assert.deepEqual(await rows.allTextContents(),before);
 assert.ok(await original.evaluate(e=>e.isConnected&&e===document.querySelector(".ph-main .recipient-list")));
 assert.ok(await last.evaluate(e=>e.isConnected&&e===document.querySelector(".ph-main .recipient-list").lastElementChild));
 assert.deepEqual(await reading(),{focus:true,keyboard:true,end:true});assert.equal(await draft.inputValue(),text);
 assert.deepEqual(receipt.calls,Array.from({length:4},()=>[["channel-list",null],["channel-read",null]]).flat());
 console.log("PARTICIPANT_REVIEW_ALLOC",JSON.stringify({width,size,...receipt,recipients:before.length}));
 // The current owner then changes the real ordered membership: a removal and
 // a remove/re-add move to the last ordinal. The prior same labels cannot
 // authorize this different current audience.
 await p.evaluate(async()=>{
   const first=fixture.groupMembers[2],removed=fixture.groupMembers.at(-1);
   fixture.groupMembers=fixture.groupMembers.filter(id=>id!==first&&id!==removed);fixture.groupMembers.push(first);
   fixture.info.channels[0].revision+=3;await home.refresh();
 });
 const nowApprove=await reviewRecipients(main),after=await rows.allTextContents();
 assert.deepEqual(after,[...before.filter(name=>name!=="Reviewer 1"&&name!=="New reviewer"),"Reviewer 1"]);
 assert.ok(!await last.evaluate(e=>e.isConnected));assert.equal(await draft.inputValue(),text);
 await nowApprove.press("Enter");assert.ok(await main.getByRole("button",{name:"Send message",exact:true}).isEnabled());
 assert.equal(await draft.inputValue(),text);await noParticipantWrites(p);
 assert.equal(receipt.entries,0);assert.equal(receipt.lists,0);
});

test("Participant audience label comparison preserves literal row boundaries",async t=>{
 const p=await mount(t,1180);
 const results=await p.evaluate(async()=>{
   const {recipientList,recipientLines}=await import("/ui.js");
   // A helper-only adversarial projection, not a fabricated server roster.
   const sets=[["Review · One","Review | Two"],["Review | Two","Review · One"],["Review · One","Review · One"],["Review · One"],["A B","C"],["A","B C"],["A\nB","C"],["A","B","C"],["",""],[""],[]];
   return sets.flatMap(a=>sets.map(b=>{
     const list=recipientList(a),next=recipientList(b);
     const equal=list.childElementCount===b.length&&b.every((label,i)=>list.children[i].textContent===recipientLines([label]));
     return {a,b,equal,expected:list.isEqualNode(next)};
   }));
 });
 assert.equal(results.length,121);
 for(const row of results)assert.equal(row.equal,row.expected,JSON.stringify(row));
 await noParticipantWrites(p);
});

for(const width of [320,1180])test("Participant open audience review rebuilds current collision-qualified label · "+width,async t=>{
 const p=await mount(t,width,"UTC",{height:600}),main=p.locator(".ph-main"),draft=main.locator("textarea"),list=main.locator(".recipient-list");
 const raw="Review · Analyst",memberId="member-"+"1".repeat(32),otherId="member-"+"2".repeat(32),text="Review the current exact audience.";
 await p.evaluate(async ({raw,memberId})=>{
   fixture.info.members.push({id:memberId,name:raw,role:"Educational reviewer"});
   fixture.groupMembers=["ana",memberId];fixture.info.channels[0].revision++;await home.refresh();
 },{raw,memberId});
 await draft.fill(text);
 await p.evaluate(async()=>{fixture.groupMembers.push("kai");fixture.info.channels[0].revision++;await home.refresh();});
 await reviewRecipients(main);
 const before=await list.getByRole("listitem").allTextContents(),old=await list.getByRole("listitem").filter({hasText:raw}).elementHandle();
 assert.ok(before.includes(raw));assert.equal(before.length,5);
 const receipt=await p.evaluate(async ({otherId})=>{
   const original=Element.prototype.append;let entries=0;
   Element.prototype.append=function(...nodes){if(!this.isConnected&&this.classList.contains("recipient-list"))entries+=nodes.filter(n=>n?.role==="listitem").length;return original.apply(this,nodes);};
   fixture.calls.length=0;const revision=fixture.info.channels[0].revision,ids=[...fixture.groupMembers];
   try{
     // A current directory arrival is not a change of the room's grant.
     // U+2800 is printable and has a distinct backend name key from space.
     fixture.info.members.push({id:otherId,name:"Review\u2800·\u2800Analyst",role:"Educational reviewer"});
     await home.refresh();
   }finally{Element.prototype.append=original;}
   return {entries,revision,afterRevision:fixture.info.channels[0].revision,ids,afterIds:fixture.groupMembers,calls:fixture.calls.map(c=>[c.op,c.body??null])};
 },{otherId});
 const after=await list.getByRole("listitem").allTextContents();
 console.log("PARTICIPANT_AUDIENCE_COLLISION",JSON.stringify({width,before,after,receipt}));
 assert.deepEqual(after,before.map(label=>label===raw?raw+" · "+memberId:label));
 assert.equal(receipt.entries,after.length);assert.equal(receipt.revision,receipt.afterRevision);assert.deepEqual(receipt.ids,receipt.afterIds);
 assert.deepEqual(receipt.calls,[["channel-list",null],["channel-read",null]]);assert.ok(!await old.evaluate(e=>e.isConnected));
 await button(main,"Confirm recipients").press("Enter");assert.equal(await draft.inputValue(),text);
 assert.ok(await main.getByRole("button",{name:"Send message",exact:true}).isEnabled());await noParticipantWrites(p);
});

// A participant portrait picker is part of the current directory visit.
// Native modal focus is outside the sidebar when the compact breakpoint
// changes; explicit dismissal must return to a reachable keyboard control.
for(const [width,height,method] of [[320,180,"Escape"],[568,340,"Cancel"],[1180,760,"Escape"]])
test("Participant portrait explicit dismiss across compact resize "+width+" "+method,async t=>{
 const p=await mount(t,1180,"UTC",{height:760});
 await p.evaluate(async()=>{fixture.info.portrait="";await home.refresh();});
 const opener=await button(p,"Change your portrait").elementHandle(),search=p.locator(".ph-search input");
 await search.fill("Fictional reader filter");
 await opener.focus();
 await checkNavigationFocus(opener);
 const before=await opener.evaluate(e=>({rect:e.getBoundingClientRect().toJSON(),scroll:scrollY,side:e.closest(".ph-sidebar").scrollTop}));
 await p.keyboard.press("Enter");const dialog=p.locator(".portrait-picker[open]");await dialog.waitFor();
 const selected=await dialog.locator("input:checked").getAttribute("value");
 await dialog.locator('input[value="p01"]').press("Space");assert.notEqual(await dialog.locator("input:checked").getAttribute("value"),selected);
 await p.setViewportSize({width,height});await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const underlying=await opener.evaluate(e=>({hidden:e.closest(".ph-sidebar").hidden,rect:e.getBoundingClientRect().toJSON(),active:document.activeElement.tagName}));
 if(method==="Escape")await p.keyboard.press("Escape");else await dialog.getByRole("button",{name:"Cancel",exact:true}).press("Enter");
 await dialog.waitFor({state:"detached"});
 const sample=()=>opener.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=g?.rect;return {active:e===document.activeElement,full:!!g?.full,hit:!!r&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),rect:r?.toJSON(),scroll:scrollY,side:e.closest(".ph-sidebar").scrollTop,hidden:e.closest(".ph-sidebar").hidden,focusTag:document.activeElement.tagName,focusText:document.activeElement.getAttribute("aria-label")};});
 const immediate=await sample();await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));const settled=await sample();
 console.log("PARTICIPANT_PORTRAIT_RESIZE_RETURN",JSON.stringify({width,height,method,before,underlying,immediate,settled}));
 assert.ok(immediate.active&&immediate.full&&immediate.hit&&settled.active&&settled.full&&settled.hit,JSON.stringify({immediate,settled}));
 assert.ok(!settled.hidden);assert.equal(await search.inputValue(),"Fictional reader filter");
 if(width===1180){assert.deepEqual(immediate.rect,before.rect);assert.equal(immediate.scroll,before.scroll);assert.equal(immediate.side,before.side);}
 await noParticipantWrites(p);
});

for(const mode of ["retired editor","newer pane"])
test("Participant portrait explicit dismiss across compact resize "+mode,async t=>{
 const p=await mount(t,1180,"UTC",{height:760});
 await p.evaluate(async()=>{fixture.info.portrait="";await home.refresh();});
 const opener=await button(p,"Change your portrait").elementHandle();
 const drawer=p.locator(".ph-sidebar");
 await opener.focus();await checkNavigationFocus(opener);
 await p.keyboard.press("Enter");const dialog=p.locator(".portrait-picker[open]");await dialog.waitFor();
 await p.setViewportSize({width:320,height:180});await p.waitForFunction(()=>document.querySelector(".ph-sidebar").hidden);
 await p.evaluate(async mode=>{
   if(mode==="retired editor")delete fixture.info.portrait;
   else fixture.info.channels.splice(0,1);
   await home.refresh();
 },mode);
 assert.ok(await drawer.evaluate(el=>el.hidden));
 if(mode==="retired editor")assert.ok(await opener.evaluate(e=>!e.isConnected));
 else assert.equal(await p.locator(".ph-main .ph-heading h2").textContent(),"# Design");
 await p.keyboard.press("Escape");await dialog.waitFor({state:"detached"});
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 assert.ok(await drawer.evaluate(el=>el.hidden));
 assert.ok(await opener.evaluate(e=>e!==document.activeElement));
 if(mode==="newer pane")assert.equal(await p.locator(".ph-main .ph-heading h2").textContent(),"# Design");
 await noParticipantWrites(p);
});

// The native search field changes, but equal filtered directory projections
// must retain their current members, task labels and exact paging controls.
for(const width of [320,1180])for(const size of [50,100])
test("Participant directory · equivalent input retains exact current projection "+width+" "+size,async t=>{
 const prefix="Fictional directory reader",names=Array.from({length:size},(_,i)=>prefix+" "+(i<2?"shared":String(i).padStart(3,"0")));
 const p=await mount(t,width,"UTC",{height:600,passiveDirectory:names,mouse:true});
 await p.evaluate(async prefix=>{
   const tasks=[201,202].map(id=>({key:"peer:"+id,title:prefix+" task",state:"open",workers:["reader-0"],links:[]}));
   fixture.pages={first:{tasks,before:"older:key"},"next:key":{tasks:[{key:"peer:203",title:prefix+" earlier",state:"open",workers:["reader-1"],links:[]}],before:null}};
   await home.refresh();
 },prefix);
 await menu(p,width);
 const search=p.getByRole("searchbox"),list=p.locator(".ph-list"),members=list.locator('[data-anchor^="member:"]'),taskRows=list.locator('[data-anchor^="task:peer:"]'),older=list.getByRole("button",{name:"Older tasks",exact:true});
 await search.focus();await p.keyboard.press("F");await older.waitFor();
 assert.equal(await members.count(),size);assert.equal(await taskRows.count(),2);
 const rows=list.locator(":scope > [data-anchor], :scope > .ph-label, :scope > .ph-pages"),projection=()=>rows.evaluateAll(es=>es.map(e=>({key:e.dataset.anchor||"",text:e.textContent,label:e.getAttribute("aria-label"),description:e.getAttribute("aria-description"),html:e.outerHTML})));
 const initial=await projection(),old=await rows.elementHandles(),oldPager=await older.elementHandle();
 const collision=list.locator('[data-anchor="member:reader-0"]'),collisionLabel=await collision.getAttribute("aria-label");
 assert.ok(collisionLabel.includes(prefix+" shared")&&collisionLabel!==prefix+" shared");
 assert.notEqual(await taskRows.nth(0).textContent(),await taskRows.nth(1).textContent());
 assert.deepEqual(await older.evaluate(e=>JSON.parse(e.dataset.pageKey)),["Older tasks",["older:key"]]);
 const count=await p.evaluate(()=>fixture.calls.length);
 // A local edit deliberately resets a scrolled search list. Retention must
 // not cancel that existing behavior when the actual results are unchanged.
 await list.evaluate(el=>el.scrollTop=120);assert.ok(await list.evaluate(el=>el.scrollTop>0));
 await p.keyboard.press("i");assert.equal(await list.evaluate(e=>e.scrollTop),0);
 for(const char of ["c","t","i","o","n","a","l"])await p.keyboard.press(char);
 await search.fill(prefix);assert.deepEqual(await projection(),initial);
 // Unicode whitespace changes the input representation, not its result.
 await search.fill("\u0085Fictional\u0085directory reader\u0085");assert.deepEqual(await projection(),initial);
 assert.ok(await search.evaluate(e=>e===document.activeElement));
 assert.equal(await p.evaluate(()=>fixture.calls.length),count);
 assert.ok((await Promise.all(old.map(e=>e.evaluate(n=>n.isConnected)))).every(Boolean),"Equivalent filtered results must keep their exact current rows attached");
 assert.ok(await oldPager.evaluate(e=>e.isConnected));
 // A genuinely different query removes old rows, even when one result is
 // a namesake. Current visible identity comes from the full roster.
 await search.fill("reader-0");assert.deepEqual(await members.evaluateAll(es=>es.map(e=>e.dataset.anchor)),["member:reader-0"]);
 assert.equal(await collision.getAttribute("aria-label"),collisionLabel);
 const originalCollision=await collision.elementHandle();
 await p.evaluate(async()=>{fixture.info.members[1].name="Fictional directory reader renamed";fixture.info.members[0].role="Current fictional reviewer";await home.refresh();});
 assert.equal(await originalCollision.evaluate(e=>e.isConnected),false);
 assert.equal(await collision.getAttribute("aria-label"),prefix+" shared");assert.equal(await collision.getAttribute("aria-description"),"Current fictional reviewer");
 assert.ok(await search.evaluate(e=>e===document.activeElement));assert.equal(await p.evaluate(()=>fixture.calls.length),count+1);
 await search.fill("no-current-result-zz");assert.equal(await members.count(),0);assert.equal(await taskRows.count(),0);
 assert.equal(await list.locator(".ph-empty").textContent(),"No matches on this page.");assert.ok(await older.isVisible());
 await search.fill(prefix);assert.equal(await members.count(),size);assert.equal(await taskRows.count(),2);
 // A changed cursor must retire the exact old pagination control, even
 // though the same query and every visible member/task still match.
 const priorPager=await older.elementHandle();
 await p.evaluate(async()=>{fixture.pages.first.before="next:key";await home.refresh();});
 assert.equal(await priorPager.evaluate(e=>e.isConnected),false);
 assert.deepEqual(await older.evaluate(e=>JSON.parse(e.dataset.pageKey)),["Older tasks",["next:key"]]);
 assert.ok(await search.evaluate(e=>e===document.activeElement));assert.equal(await p.evaluate(()=>fixture.calls.length),count+2);
 await older.press("Enter");await list.locator('[data-anchor="task:peer:203"]').waitFor();
 assert.deepEqual(await p.evaluate(()=>fixture.calls.slice(-1)),[{op:"channel-list",body:null,query:"&before=next%3Akey"}]);
 assert.equal(await list.getByRole("button",{name:"Newer tasks",exact:true}).count(),1);
 await search.fill("");assert.equal(await members.count(),size);assert.equal(await list.locator('[data-anchor="tasks"]').count(),1);
 assert.equal(await taskRows.count(),0);assert.equal(await list.locator(".ph-pages").count(),0);assert.ok(await search.evaluate(e=>e===document.activeElement));
 assert.equal(await p.evaluate(()=>fixture.calls.length),count+3);await noParticipantWrites(p);
});

// The authorized directory may be captured before a separate latest read
// refuses the room. The current composer is then retired, not a reason to
// send, switch rooms, or move a later independent workspace focus.
for(const width of [320,1180])for(const mode of ["draft","mention","newer search","503"])
test(`Participant terminal composer keyboard retirement ${width} ${mode}`,async t=>{
 const p=await mount(t,width,"UTC",{height:640,mouse:true}),main=p.locator(".ph-main"),feed=main.locator(".ph-feed"),draft=main.locator("textarea"),note=main.locator(".ph-chat > .ph-notice");
 const text="Fictional exact private draft";await draft.fill(text);await draft.evaluate(e=>e.setSelectionRange(3,9,"backward"));
 const active=mode==="mention"?main.getByRole("button",{name:"Mention an agent",exact:true}):draft;
 await active.focus();await active.scrollIntoViewIfNeeded();
 const geometry=loc=>loc.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),a=elementPlacement(e),r=e.getBoundingClientRect();return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:a?.full,visible:a?.visible,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),rect:r.toJSON(),clip:a?.clip};});
 const before=await geometry(active);assert.ok(before.focus&&before.keyboard&&before.full&&before.hit,JSON.stringify(before));
 const exact=await active.elementHandle();
 await p.evaluate(()=>{fixture.calls.length=0;fixture.add(1,43,"kai","Fictional later report");fixture.wait=true;fixture.release=null;fixture.pendingComposerTerminal=home.refresh();});
 await p.waitForFunction(()=>typeof fixture.release==="function");assert.ok(await exact.evaluate(e=>e===document.activeElement&&e.isConnected));
 let search;
 if(mode==="newer search"){await menu(p,width);search=p.getByRole("searchbox");await search.fill("Release");await search.evaluate(e=>e.setSelectionRange(1,5,"backward"));assert.ok((await geometry(search)).focus);}
 // The directory intentionally still includes the same room. Only the
 // separately awaited current channel read returns a terminal refusal.
 await p.evaluate(async mode=>{fixture.channelError=mode==="503"?503:404;fixture.release();await fixture.pendingComposerTerminal;},mode);
 await note.getByText(mode==="503"?"Messages couldn’t load.":"This conversation is no longer available.",{exact:mode!=="503"}).waitFor({state:mode==="newer search"&&width===320?"attached":"visible"});
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const actual=await p.evaluate(()=>({tag:document.activeElement.tagName,cls:document.activeElement.className,label:document.activeElement.getAttribute("aria-label")}));
 const after=await geometry(mode==="newer search"?search:mode==="503"?active:feed);
 console.log("PARTICIPANT_TERMINAL_COMPOSER",JSON.stringify({width,mode,before,actual,after,old:await exact.evaluate(e=>({connected:e.isConnected,hidden:!e.getClientRects().length,focus:e===document.activeElement}))}));
 if(mode==="503"){
   assert.ok(after.focus&&await exact.evaluate(e=>e.isConnected&&e===document.activeElement));assert.deepEqual(await draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),[text,3,9,"backward"]);
 }else{
   assert.ok(await draft.isHidden());assert.equal(await draft.inputValue(),"");assert.equal(await feed.locator("[data-message]").count(),0);
   if(mode==="newer search")assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection,e===document.activeElement]),["Release",1,5,"backward",true]);
   else{
     assert.equal(actual.label,"Channel messages");assert.ok(after.focus&&after.keyboard,JSON.stringify(after));
     const status=await geometry(note);assert.ok(status.full&&status.hit,JSON.stringify(status));
     await p.keyboard.press("Enter");assert.ok(await feed.evaluate(e=>e===document.activeElement));
   }
 }
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.body??null,c.query])),[["channel-list",null,""],["channel-read",null,"&member=group:1"]]);await noParticipantWrites(p);
});

// The preview is a synthetic local swatch. An earlier metadata-only check
// must not retire the same preview after a newer accepted page verified it.
for(const width of [320,1180])for(const mode of ["newer failure","newer mismatch","changed current","current failure","current mismatch"])
test("Participant preview · obsolete verification after accepted page "+width+" "+mode,async t=>{
  const p=await mount(t,width);await visualPost(p);
  const main=p.locator(".ph-main"),row=main.locator("[data-message='39']"),toggle=button(row,"Image 1 of 4 · Message #39"),draft=typed(p,"Message #Release planning");
  await toggle.focus();await p.keyboard.press("Enter");
  const image=row.locator(".ph-frame img");await image.waitFor();
  const original=await image.elementHandle(),opener=await toggle.elementHandle(),src=await image.getAttribute("src"),before=await previewCalls(p);
  assert.ok(src.startsWith("blob:")&&await urls(p)===1);assert.equal(before.length,1);
  await draft.fill("Fictional current local draft");
  await draft.focus();await draft.evaluate(e=>e.setSelectionRange(3,9,"backward"));
  const checks=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&new URLSearchParams(c.query).get("before")==="40").length);
  const count=await checks();
  await p.evaluate(mode=>{
    fixture.heldPreviewVerification=mode.endsWith("mismatch")?"mismatch":"failure";
    fixture.verificationRead=home.refresh("chat");
  },mode);
  await p.waitForFunction(()=>typeof fixture.releasePreviewVerification==="function");
  let released=false;
  try{
    if(mode.startsWith("newer")||mode==="changed current"){
      await p.evaluate(async changed=>{
        if(changed)fixture.owner.previews[0]={...fixture.owner.previews[0],preview:"a".repeat(64)};
        fixture.add(1,43,"kai","Fictional newer accepted page");
        await home.refresh("chat");
      },mode==="changed current");
      await main.getByText("Fictional newer accepted page",{exact:true}).waitFor();
      if(mode==="changed current"){
        assert.ok(await original.evaluate(e=>!e.isConnected));
        assert.equal(await urls(p),0);
      }else{
        assert.ok(await original.evaluate(e=>e.isConnected));assert.equal(await image.getAttribute("src"),src);
        assert.equal(await toggle.getAttribute("aria-expanded"),"true");
      }
    }
    await p.evaluate(async()=>{fixture.releasePreviewVerification();await fixture.verificationRead;});released=true;
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const state={retained:await original.evaluate(e=>e.isConnected),opener:await opener.evaluate(e=>e.isConnected),
      images:await image.count(),urls:await urls(p),active:await draft.evaluate(e=>e===document.activeElement),
      notes:await row.locator(".ph-visuals > small").allTextContents(),checks:await checks()};
    console.log("PARTICIPANT_PREVIEW_VERIFICATION",JSON.stringify({width,mode,state,before}));
    if(mode.startsWith("newer")){
      assert.ok(state.retained&&state.opener&&state.images===1&&state.urls===1,JSON.stringify(state));
      assert.equal(await image.getAttribute("src"),src);assert.equal(await toggle.getAttribute("aria-expanded"),"true");
    }else{
      assert.ok(!state.retained&&state.images===0&&state.urls===0,JSON.stringify(state));
      if(mode==="current failure")assert.match(await row.innerText(),/Couldn’t verify access/);
      if(mode==="current mismatch")assert.match(await row.innerText(),/This preview is no longer available/);
    }
    assert.equal(state.checks,count+1);assert.ok(state.active);
    assert.equal(await draft.inputValue(),"Fictional current local draft");
    assert.deepEqual(await draft.evaluate(e=>[e.selectionStart,e.selectionEnd,e.selectionDirection]),[3,9,"backward"]);
    assert.deepEqual(await previewCalls(p),before);
    assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read","channel-preview"].includes(c.op))));
  }finally{
    if(!released)await p.evaluate(()=>fixture.releasePreviewVerification?.());
  }
});

// A same-generation ordinary read may have started before the separate
// verification. Its positive response does not invalidate a later check.
for(const width of [320,1180])for(const mode of ["failure","mismatch"])
test("Participant preview · obsolete verification same-generation later check "+width+" "+mode,async t=>{
 const p=await mount(t,width);await visualPost(p);
 const main=p.locator(".ph-main"),row=main.locator("[data-message='39']"),toggle=button(row,"Image 1 of 4 · Message #39"),draft=typed(p,"Message #Release planning");
 await toggle.focus();await p.keyboard.press("Enter");
 const image=row.locator(".ph-frame img");await image.waitFor();
 const original=await image.elementHandle(),src=await image.getAttribute("src"),before=await previewCalls(p);
 assert.ok(src.startsWith("blob:"));assert.equal(await urls(p),1);assert.equal(before.length,1);
 // Keep the actual current preview through a single failed latest-page
 // read. Its separate metadata check still succeeds.
 await p.evaluate(async()=>{
   fixture.latestPreviewReadError=503;
   fixture.add(1,43,"kai","Fictional page accepted on retry");
   await home.refresh("chat");
   fixture.latestPreviewReadError=0;
 });
 const retry=main.getByRole("button",{name:"Try again",exact:true});await retry.waitFor();
 assert.ok(await original.evaluate(e=>e.isConnected));
 const start=await p.evaluate(()=>fixture.calls.length);
 // The next workspace read increments the generation before the directory
 // response. Start a genuine retry while that directory read is pending.
 await p.evaluate(()=>{
   fixture.holdDirectory=true;fixture.pendingOverview=home.refresh("chat");
 });
 await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 let directoryReleased=false,pageReleased=false,verificationReleased=false;
 try{
   await p.evaluate(()=>{fixture.wait=true;delete fixture.release;});
   await retry.press("Enter");await p.waitForFunction(()=>typeof fixture.release==="function");
   await p.evaluate(mode=>{
     fixture.heldPreviewVerification=mode;fixture.releaseDirectory();
   },mode);directoryReleased=true;
   await p.waitForFunction(()=>typeof fixture.releasePreviewVerification==="function");
   // The ordinary page was issued before the metadata-only check, but
   // both belong to this same workspace generation. Settle them in order.
   assert.deepEqual(await p.evaluate(start=>fixture.calls.slice(start).map(c=>[c.op,c.query]),start),[
     ["channel-list",""],["channel-read","&member=group:1"],["channel-read","&member=group:1&before=40"]
   ]);
   await draft.fill("Fictional later reader");await draft.focus();await draft.evaluate(e=>e.setSelectionRange(3,9,"backward"));
   await p.evaluate(()=>fixture.release());pageReleased=true;
   await main.getByText("Fictional page accepted on retry",{exact:true}).waitFor();
   assert.ok(await original.evaluate(e=>e.isConnected));assert.equal(await image.getAttribute("src"),src);
   await p.evaluate(async()=>{fixture.releasePreviewVerification();await fixture.pendingOverview;});verificationReleased=true;
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   const state={retained:await original.evaluate(e=>e.isConnected),images:await image.count(),urls:await urls(p),active:await draft.evaluate(e=>e===document.activeElement),notes:await row.locator(".ph-visuals > small").allTextContents()};
   console.log("PARTICIPANT_PREVIEW_SAME_GENERATION",JSON.stringify({width,mode,state}));
   assert.ok(!state.retained&&state.images===0&&state.urls===0&&state.active,JSON.stringify(state));
   assert.match(await row.innerText(),mode==="failure"?/Couldn’t verify access/:/This preview is no longer available/);
   assert.equal(await draft.inputValue(),"Fictional later reader");
   assert.deepEqual(await draft.evaluate(e=>[e.selectionStart,e.selectionEnd,e.selectionDirection]),[3,9,"backward"]);
   assert.deepEqual(await previewCalls(p),before);
   assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read","channel-preview"].includes(c.op))));
 }finally{
   if(!directoryReleased)await p.evaluate(()=>fixture.releaseDirectory?.());
   if(!pageReleased)await p.evaluate(()=>fixture.release?.());
   if(!verificationReleased)await p.evaluate(()=>fixture.releasePreviewVerification?.());
 }
});

for(const width of [320,1280])test("Participant preview actions identify exact visible event and ordinal at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   const f=fixture,digest="a".repeat(64),multi=[{slot:0,mime:"image/png",preview:digest},{slot:2,mime:"video/mp4",preview:digest}],single=[{slot:0,mime:"image/png",preview:digest}];
   f.messages[1].find(m=>m.id===39).previews=multi;
   for(const [id,previews] of [[43,multi],[44,single],[45,single]]){
     f.add(1,id,"owner","Fictional visual attachment.");f.messages[1].at(-1).previews=previews;
   }
   f.info.channels[0].updated_at++;await home.refresh("chat");
 });
 const panel=p.locator(".ph-main"),buttons=panel.locator(".ph-preview");await buttons.nth(5).waitFor();
 const read=()=>buttons.evaluateAll(es=>es.map(e=>({event:e.closest("[data-message]").dataset.message,visible:e.textContent,name:e.ariaLabel,expanded:e.getAttribute("aria-expanded")})));
 const actual=await read();console.log("PARTICIPANT_PREVIEW_LABELS",JSON.stringify({width,actual}));
 const expected=[39,43].flatMap(event=>["Image 1","Video still 2"].map(visible=>({event:String(event),visible,name:visible+" of 2 · Message #"+event,expanded:"false"})))
   .concat([44,45].map(event=>({event:String(event),visible:"Image preview",name:"Image preview · Message #"+event,expanded:"false"})));
 assert.deepEqual(actual,expected);
 for(const item of expected){
   const exact=button(panel,item.name);assert.equal(await exact.count(),1);assert.match(await exact.ariaSnapshot(),new RegExp("Message #"+item.event));
   await exact.focus();assert.ok(await exact.evaluate(e=>{const r=e.getBoundingClientRect();return e===document.activeElement&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
   if(item.visible==="Image 1"){await p.keyboard.press("Tab");assert.ok(await button(panel,"Video still 2 of 2 · Message #"+item.event).evaluate(e=>e===document.activeElement));await p.keyboard.press("Shift+Tab");assert.ok(await exact.evaluate(e=>e===document.activeElement));}
 }
 assert.deepEqual(await previewCalls(p),[]);
 // The fixture refuses before any photo bytes are provided. Separate
 // failed previews retain their exact read-only event/ordinal identity.
 await p.evaluate(()=>fixture.failedPreview=503);
 for(const event of [39,43]){
   const open=button(panel,"Image 1 of 2 · Message #"+event);await open.focus();await p.keyboard.press("Enter");
   const retry=button(panel,"Try again · Image 1 of 2 · Message #"+event);await retry.waitFor();
   assert.ok(await retry.evaluate(e=>e===document.activeElement&&e.textContent==="Try again"&&e.getAttribute("aria-expanded")==="false"));
 }
 assert.deepEqual((await previewCalls(p)).map(({event,slot})=>[event,slot]),[[39,0],[43,0]]);
 assert.equal(await panel.locator(".ph-frame img").count(),0);assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read","channel-preview"].includes(c.op))));
});

// The current workspace already supplies agent and account portraits. Only a
// changed channel projection (including its other-human portrait revision)
// needs another signed-off conversation read. No user operation occurs.
const portraitSyncCalls=p=>p.evaluate(()=>fixture.calls.map(({op,query})=>[op,query]));
const portraitOnlyRefresh=(p,kind)=>p.evaluate(async kind=>{
  fixture.calls.length=0;
  if(kind==="outside")fixture.info.members.find(m=>m.id==="outside").portrait="p03";
  else if(kind==="visible"){
    fixture.info.members.find(m=>m.id==="ana").portrait="p04";
    fixture.info.owner_portrait="p05";fixture.info.portrait="p06";
  }else if(kind==="remove"){
    delete fixture.info.members.find(m=>m.id==="ana").portrait;
    delete fixture.info.owner_portrait;delete fixture.info.portrait;
  }else if(kind==="older"){
    fixture.info.members.find(m=>m.id==="kai").portrait="p08";
  }else if(kind==="guest"){
    fixture.people.find(m=>m.id===fixture.joined.id).portrait="p07";
    fixture.info.channels[0].portrait_revision="new-guest-image";
  }else if(kind==="rename"){
    fixture.info.members.find(m=>m.id==="outside").name="Ana Cruz";
  }
  await home.refresh();
},kind);
test("Participant portrait-only overview · unrelated image does not reread either visible conversation",async t=>{
  const p=await mount(t,1280,"UTC"),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await p.evaluate(async()=>{
    fixture.info.members.push({id:"outside",name:"Outside member",role:"Independent agent"});
    await home.refresh();
  });
  await main.locator('[data-message="40"] .ph-reply').click();
  const root=side.locator('[data-message="40"]'),message=main.locator('[data-message="40"]');
  await root.waitFor();
  const prior=await root.elementHandle(),original=await message.elementHandle(),draft=side.locator("textarea");
  await draft.fill("Unsaved exact reply");await draft.focus();
  await draft.evaluate(e=>e.setSelectionRange(2,8,"backward"));
  await portraitOnlyRefresh(p,"outside");
  assert.ok(await prior.evaluate(e=>e.isConnected)&&await original.evaluate(e=>e.isConnected));
  assert.ok(await draft.evaluate(e=>e===document.activeElement));
  assert.deepEqual(await draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Unsaved exact reply",2,8,"backward"]);
  assert.deepEqual(await portraitSyncCalls(p),[["channel-list",""]]);
});
for(const width of [320,1280])test("Participant portrait-only overview · repaint exact retained authors without another read at "+width,async t=>{
  const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  const ana=main.locator('[data-message="40"] .ph-face'),owner=main.locator('[data-message="39"] .ph-face'),me=main.locator('[data-message="41"] .ph-face');
  await ana.waitFor();const original=await ana.elementHandle();
  if(width===1280){await main.locator('[data-message="40"] .ph-reply').click();await side.locator('[data-message="40"] .ph-face').waitFor();}
  const faces=width===1280?[ana,owner,me,side.locator('[data-message="40"] .ph-face'),side.locator('[data-message="41"] .ph-face')]:[ana,owner,me];
  const values=()=>Promise.all(faces.map(face=>face.getAttribute("data-portrait")));
  await portraitOnlyRefresh(p,"visible");
  assert.deepEqual(await values(),width===1280?["p04","p05","p06","p04","p06"]:["p04","p05","p06"]);
  assert.ok(await original.evaluate(e=>e.isConnected));
  assert.deepEqual(await portraitSyncCalls(p),[["channel-list",""]]);
  await portraitOnlyRefresh(p,"remove");
  assert.deepEqual(await values(),faces.map(()=>null));
  assert.deepEqual(await portraitSyncCalls(p),[["channel-list",""]]);
});
test("Participant portrait-only overview · other-human revision and global name change still reread authorized panes",async t=>{
  const p=await mount(t,1280,"UTC"),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await p.evaluate(async()=>{
    fixture.info.members.push({id:"outside",name:"Outside member",role:"Independent agent"});
    fixture.people.push(fixture.joined);
    fixture.info.channels[0].revision++;
    fixture.add(1,43,fixture.joined.id,"Guest note");
    await home.refresh();
  });
  await main.locator('[data-message="40"] .ph-reply').click();
  await side.locator('[data-message="40"]').waitFor();
  await portraitOnlyRefresh(p,"guest");
  assert.equal(await main.locator('[data-message="43"] .ph-face').getAttribute("data-portrait"),"p07");
  const changed=[["channel-list",""],["channel-read","&member=group:1"],["channel-read","&member=group:1&root=40"]];
  assert.deepEqual(await portraitSyncCalls(p),changed);
  await portraitOnlyRefresh(p,"rename");
  assert.deepEqual(await portraitSyncCalls(p),changed);
  // The newly identical global name must still change both displayed author labels.
  assert.match(await main.locator('[data-message="40"] .ph-author').textContent(),/Ana Cruz · ana/);
  assert.match(await side.locator('[data-message="40"] .ph-author').textContent(),/Ana Cruz · ana/);
});

test("Participant portrait-only overview · repaint older mounted history without latest-page reread",async t=>{
  const p=await mount(t,1280,"UTC"),feed=p.locator(".ph-main .ph-feed");
  await feed.getByRole("button",{name:"Earlier messages",exact:true}).press("Enter");
  const old=feed.locator('[data-message="1"] .ph-face'),latest=feed.locator('[data-message="42"] .ph-face');
  await old.waitFor();const prior=await old.elementHandle();
  await portraitOnlyRefresh(p,"older");
  assert.equal(await old.getAttribute("data-portrait"),"p08");
  assert.equal(await latest.getAttribute("data-portrait"),"p08");
  assert.ok(await prior.evaluate(e=>e.isConnected));
  assert.deepEqual(await portraitSyncCalls(p),[["channel-list",""]]);
});
for(const width of [320,1280])test("Participant portrait-only overview · retained author changes during failed history read at "+width,async t=>{
  const p=await mount(t,width,"UTC"),main=p.locator(".ph-main"),feed=main.locator(".ph-feed");
  const refresh=portrait=>p.evaluate(async portrait=>{
    fixture.info.members.find(m=>m.id==="kai").portrait=portrait;
    await home.refresh();
  },portrait);
  const face=feed.locator('[data-message="42"] .ph-face');
  await refresh("p04");
  assert.equal(await face.getAttribute("data-portrait"),"p04");
  const prior=await face.elementHandle();
  await p.evaluate(()=>{fixture.calls.length=0;fixture.wait=true;});
  await button(feed,"Earlier messages").press("Enter");
  await p.waitForFunction(()=>!!fixture.release);
  await refresh("p06");
  assert.equal(await face.getAttribute("data-portrait"),"p06");
  await p.evaluate(()=>{fixture.channelError=503;fixture.release();});
  const retry=button(main.locator(".ph-chat > .ph-notice"),"Try again");
  await retry.waitFor();
  assert.equal(await face.getAttribute("data-portrait"),"p06");
  await p.evaluate(()=>{fixture.channelError=null;});
  await retry.press("Enter");
  const earlier=feed.locator('[data-message="1"] .ph-face');
  await earlier.waitFor();
  assert.equal(await earlier.getAttribute("data-portrait"),"p06");
  assert.equal(await face.getAttribute("data-portrait"),"p06");
  assert.ok(await prior.evaluate(e=>e.isConnected));
  const read=["channel-read","&member=group:1&before=3"];
  assert.deepEqual(await portraitSyncCalls(p),[read,["channel-list",""],read]);
  await noParticipantWrites(p);
});
test("Participant portrait-only overview · re-exposed phone conversation repaints while retaining draft",async t=>{
  const p=await mount(t,320,"UTC"),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  const ana=main.locator('[data-message="40"] .ph-face'),draft=main.locator("textarea"),original=await ana.elementHandle();
  await draft.fill("Saved only in this browser");
  await main.locator('[data-message="40"] .ph-reply').click();
  await side.locator('[data-message="40"] .ph-face').waitFor();
  await portraitOnlyRefresh(p,"visible");
  assert.equal(await side.locator('[data-message="40"] .ph-face').getAttribute("data-portrait"),"p04");
  assert.deepEqual(await portraitSyncCalls(p),[["channel-list",""]]);
  await button(side,"Back").click();
  await ana.waitFor();
  assert.equal(await ana.getAttribute("data-portrait"),"p04");
  assert.ok(await original.evaluate(e=>e.isConnected));
  assert.equal(await draft.inputValue(),"Saved only in this browser");
  assert.deepEqual(await portraitSyncCalls(p),[["channel-list",""]]);
});

for(const width of [320,1180])for(const moved of [false,true])
test("Participant thread · first reply on Back "+(moved?"respects newer typing":"returns to the same thread")+" at "+width,async t=>{
  const p=await mount(t,width),main=p.locator(".ph-main"),side=p.locator(".ph-side"),draft=main.locator("textarea");
  await p.evaluate(async()=>{
    fixture.add(1,44,"kai","Can we publish the notes?");
    await home.refresh();
  });
  const row=main.locator('[data-message="44"]'),reply=side.locator('[data-message="45"]');
  await draft.fill("Keep my draft");
  const actions=await participantMenu(row);
  await p.keyboard.press("ArrowDown");
  await actions.locator(".ph-reply:focus").waitFor();
  await p.keyboard.press("Enter");
  await side.locator('.ph-original[data-message="44"]').waitFor();
  // Desktop reads both panes together. The phone starts its channel read on Back.
  await p.evaluate(async({width,moved})=>{
    fixture.add(1,45,"ana","Yes, the notes are ready.",44);
    fixture.wait=width===1180&&moved;
    fixture.arrival=home.refresh();
    if(width===320||!moved)await fixture.arrival;
    if(width===320)fixture.wait=true;
  },{width,moved});
  await reply.waitFor();
  await button(side,"Back").press("Enter");
  await draft.waitFor();
  if(width===320||moved){
    await p.waitForFunction(()=>!!fixture.release);
    if(moved){
      await draft.press(lineEndKey);
      await p.keyboard.type("!");
    }
    await p.evaluate(()=>{fixture.release();return fixture.arrival;});
  }
  const summary=row.locator(".ph-reply");
  await summary.waitFor();
  assert.equal(await summary.textContent(),"1 reply");
  if(moved)assert.ok(await draft.evaluate(el=>el===document.activeElement));
  else{
    await row.locator(".ph-reply:focus").waitFor();
    await p.keyboard.press("Enter");
    await side.locator('.ph-original[data-message="44"]').waitFor();
    await reply.waitFor();
  }
  assert.equal(await draft.inputValue(),moved?"Keep my draft!":"Keep my draft");
  await noParticipantWrites(p);
});

for(const [width,mode] of [[320,"quote"],[1180,"quote"],[320,"reply"],[1180,"reply"],[1180,"retired"],[1180,"rotate"]])
test("Participant thread · exact originating keyboard return "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{height:640,mouse:true}),main=p.locator(".ph-main"),side=p.locator(".ph-side"),feed=main.locator(".ph-feed");
 await p.evaluate(async()=>{
   fixture.add(1,43,"ana","Fictional identical question.");
   fixture.add(1,44,"kai","First distinct reply.",43);
   fixture.add(1,45,"ana","Fictional identical question.");
   fixture.add(1,46,"kai","Second distinct reply.",45);
   await home.refresh("chat");
 });
 const draft=main.locator("textarea");await draft.fill("Fictional unsent channel draft");
 const source=id=>feed.locator('[data-message="'+id+'"] '+(mode==="reply"?".ph-reply":".ph-quote"));
 const names=[];
 for(const id of [44,46]){const a=source(id);await a.waitFor();names.push((await a.ariaSnapshot()).split("\n")[0]);}
 const observed=[];
 for(const [message,root] of mode==="retired"||mode==="rotate"?[[44,43]]:[[44,43],[46,45]]){
   const button=source(message);await button.focus();await button.scrollIntoViewIfNeeded();
   await p.keyboard.press("Enter");await side.locator('.ph-original[data-message="'+root+'"]').waitFor();
   assert.equal(await p.evaluate(()=>new URLSearchParams(fixture.calls.filter(c=>c.op==="channel-read"&&c.query.includes("root=")).at(-1).query).get("root")),String(root));
   if(mode==="retired"){
     await p.evaluate(async()=>{
       const rows=fixture.messages[1];rows.splice(rows.findIndex(x=>x.id===44),1);
       fixture.add(1,47,"kai","Fictional later post.");await home.refresh("chat");
     });
     await source(44).waitFor({state:"detached"});
   }
   if(mode==="rotate")await p.setViewportSize({width:320,height:640});
   const back=side.getByRole("button",{name:"Back",exact:true});await back.focus();await p.keyboard.press("Enter");
   await draft.waitFor();
   const placement=await p.evaluate(async()=>{
     const active=document.activeElement,{elementPlacement}=await import("/ui.js"),g=elementPlacement(active),r=active.getBoundingClientRect();
     return {message:active.closest("article[data-message]")?.dataset.message,action:active.dataset.postAction,feed:active.classList.contains("ph-feed"),
      label:active.getAttribute("aria-label"),full:g?.full,visible:g?.visible,hit:active.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
   });
   observed.push({message,root,placement});
   assert.equal(await draft.inputValue(),"Fictional unsent channel draft");
 }
 console.log("PARTICIPANT_THREAD_EXACT_RETURN",JSON.stringify({width,mode,names,observed}));
 assert.ok(names[0].includes("Message #43")&&names[1].includes("Message #45")&&names[0]!==names[1]);
 if(mode==="retired")assert.ok(observed[0].placement.feed&&observed[0].placement.visible);
 else for(const {message,root,placement} of observed){
   assert.equal(placement.message,String(message));
   assert.equal(placement.action,(mode==="reply"?"ph-reply":"ph-quote")+":"+root);
   assert.ok(placement.full&&placement.hit);
 }
 await noParticipantWrites(p);
});

// The local directory search keeps keyboard focus in the field. Result
// feedback must be exposed as a live status, including an empty current page,
// without changing the rendered rows or making any remote read.
for(const dir of ["ltr","rtl"])for(const paged of [false,true])
test("Participant local search · live result scope through keyboard rotation "+dir+" "+paged,async t=>{
 const p=await mount(t,1440,"UTC",{height:760,passiveDirectory:["Ana Cruz","Kai Lee"]});p.setDefaultTimeout(10000);
 await p.evaluate(async({paged,dir})=>{
   document.documentElement.dir=dir;
   fixture.info.tasks=[{key:"reader-1",title:"Current public notes",state:"open",workers:[],links:[]}];
   if(paged){fixture.info.before="older:1";fixture.pages={first:{tasks:fixture.info.tasks,before:"older:1"},"older:1":{tasks:[{key:"reader-2",title:"Earlier note",state:"open",workers:[],links:[]}],before:null}};}
   await home.refresh();fixture.calls.length=0;
 },{paged,dir});
 const field=p.getByRole("searchbox"),list=p.locator(".ph-list"),live=p.locator(".ph-directory-status");
 await field.focus();await p.keyboard.insertText("missing-zz");
 await list.locator(".ph-empty").waitFor();
 const emptyText=paged?"0 matches on this page.":"0 matches.";
 const result=await p.evaluate(()=>{
  const e=document.querySelector(".ph-directory-status"),status=document.querySelector(".ph-search input");
  return {exists:!!e,role:e?.getAttribute("role"),atomic:e?.getAttribute("aria-atomic"),text:e?.textContent,focused:status===document.activeElement,visual:e?{width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height}:null};
 });
 assert.deepEqual(result,{exists:true,role:"status",atomic:"true",text:emptyText,focused:true,visual:{width:1,height:1}});
 assert.match(await live.ariaSnapshot(),/status: 0 matches/);
 const element=await live.elementHandle();
 await p.evaluate(()=>{const e=document.querySelector(".ph-directory-status");window.statusMutations=0;window.statusObserver=new MutationObserver(records=>window.statusMutations+=records.length);statusObserver.observe(e,{childList:true,characterData:true,subtree:true});});
 // Rapid zoom/rotation preserves the same result announcement and field.
 await p.setViewportSize({width:320,height:240});await p.setViewportSize({width:568,height:320});await p.setViewportSize({width:1180,height:560});
 await p.waitForTimeout(150);
 assert.ok(await element.evaluate(e=>e.isConnected&&document.querySelector(".ph-directory-status")===e));
 assert.equal(await live.textContent(),emptyText);
 assert.equal(await p.evaluate(()=>statusMutations),0);
 await field.press("ControlOrMeta+A");await p.keyboard.insertText("missing-zz extra");await p.waitForTimeout(50);
 // Same empty result should not retrigger an identical announcement.
 assert.equal(await p.evaluate(()=>statusMutations),0);assert.equal(await live.textContent(),emptyText);
 await field.press("ControlOrMeta+A");await p.keyboard.insertText("Current public notes");
 const row=list.locator('[data-anchor="task:reader-1"]');await row.waitFor();
 assert.equal(await live.textContent(),paged?"1 match on this page.":"1 match.");
 assert.match(await live.ariaSnapshot(),/status: 1 match/);
 assert.ok(await field.evaluate(e=>e===document.activeElement));
 await nextAction(p);assert.ok(await row.evaluate(e=>e===document.activeElement),"native Tab reaches exact task");
 await nextAction(p,true);assert.ok(await field.evaluate(e=>e===document.activeElement));
 await field.press("ControlOrMeta+A");await p.keyboard.press("Backspace");
 await list.locator('[data-anchor="tasks"]').waitFor();
 assert.equal(await live.textContent(),"Workspace search cleared.");
 assert.match(await live.ariaSnapshot(),/status: Workspace search cleared/);
 assert.ok(await element.evaluate(e=>e.isConnected&&document.querySelector(".ph-directory-status")===e));
 assert.equal(await p.evaluate(()=>fixture.calls.length),0);
});

// Two threads in one channel may have identical root and reply content.
// Retain the exact accepted root in ordinary metadata and native heading.
for(const width of [320,1180])test("Participant thread · exact opened root identity "+width,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),main=p.locator(".ph-main"),side=p.locator(".ph-side");
 await p.evaluate(async()=>{
   fixture.add(1,43,"ana","Fictional identical question.");
   fixture.add(1,44,"kai","Fictional identical reply.",43);
   fixture.add(1,45,"ana","Fictional identical question.");
   fixture.add(1,46,"kai","Fictional identical reply.",45);
   const rows=fixture.messages[1];
   rows.find(x=>x.id===45).created_at=rows.find(x=>x.id===43).created_at;
   rows.find(x=>x.id===46).created_at=rows.find(x=>x.id===44).created_at;
   await home.refresh("chat");
 });
 const draft=main.locator("textarea");await draft.fill("Fictional unsent main draft");
 const observed=[];
 for(const [child,root] of [[44,43],[46,45]]){
   const launch=main.locator('[data-message="'+child+'"] .ph-quote');await launch.waitFor();
   assert.ok((await launch.ariaSnapshot()).includes("Message #"+root));await launch.focus();await p.keyboard.press("Enter");
   const original=side.locator('.ph-original[data-message="'+root+'"]'),head=side.locator(".ph-head h2");await original.waitFor();
   const marker=original.locator(".ph-thread-root");
   observed.push({root,heading:await head.ariaSnapshot(),reader:await side.locator(".ph-feed").innerText(),
     marker:await marker.count()?await marker.textContent():null});
   const back=side.getByRole("button",{name:"Back",exact:true});await back.focus();await p.keyboard.press("Enter");
   await draft.waitFor();assert.ok(await launch.evaluate(el=>el===document.activeElement));
   assert.equal(await draft.inputValue(),"Fictional unsent main draft");
 }
 console.log("PARTICIPANT_EXACT_THREAD_ROOT",JSON.stringify({width,observed}));
 assert.notEqual(observed[0].reader,observed[1].reader);
 assert.deepEqual(observed.map(x=>x.marker),["Message #43","Message #45"]);
 assert.ok(observed.every(x=>x.heading.includes("Message #"+x.root)));
 await noParticipantWrites(p);
});

// Follow exact public task/member details and their native Back path without
// opening a discussion, sending a message, or requesting new private data.
for(const [width,height,scale,dir] of [[320,600,1,"ltr"],[390,640,1,"rtl"],[320,240,3,"ltr"],[390,280,3,"rtl"]])test("Participant public detail keyboard aperture "+[width,height,scale,dir].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height:640,mouse:true}),main=p.locator(".ph-main"),side=p.locator(".ph-side");
 await p.evaluate(async()=>{fixture.info.members[0].role="Independent review coordinator for operational evidence";fixture.info.tasks[0].title="Review release evidence";fixture.info.tasks[0].links=[];await home.refresh();});
 await menu(p,width);await p.locator('.ph-list [data-anchor="tasks"]').press("Enter");const task=main.locator('[data-anchor="task:peer:3"]');
 await task.press("Enter");await side.locator(".ph-title").waitFor();await p.evaluate(dir=>document.documentElement.dir=dir,dir);await p.setViewportSize({width,height});
 const enlarge=()=>p.evaluate(scale=>{const root=document.getElementById("participant-home"),nodes=[root,...root.querySelectorAll("*")];nodes.forEach(n=>n.style.removeProperty("font-size"));const sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));if(scale!==1)nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 await enlarge();
 const back=()=>side.getByRole("button",{name:"Back",exact:true}),member=()=>side.locator('[data-anchor="member:ana"]'),records=[];
 const sample=(control,part)=>control.evaluate(async(e,part)=>{
  const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect(),s=getComputedStyle(e),text=part?e.querySelector(part):e,glyphs=[];
  if(part){const n=text.firstChild;for(const m of n.textContent.matchAll(/\S/gu)){const q=new Range;q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const b=q.getBoundingClientRect();glyphs.push({ch:m[0],full:b.width>0&&b.height>0&&b.left>=g.clip.left-.5&&b.right<=g.clip.right+.5&&b.top>=g.clip.top-.5&&b.bottom<=g.clip.bottom+.5,hit:e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))});}}
  return {key:e.dataset.anchor||e.ariaLabel,focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:g?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),rect:r.toJSON(),clip:g?.clip,glyphs,outline:[s.outlineStyle,parseFloat(s.outlineWidth),parseFloat(s.outlineOffset)]};
 },part);
 await back().focus();records.push(await sample(back(),null));
 await p.keyboard.press("Tab");records.push(await sample(member(),"strong"));
 await p.keyboard.press("Enter");await side.getByRole("heading",{name:"Ana Cruz",exact:true}).waitFor();await enlarge();
 // Read the first role glyph and a task title by natural scroll access.
 const role=side.locator(".ph-heading small");assert.equal(await role.textContent(),"Agent · Independent review coordinator for operational evidence");
 await role.evaluate(e=>e.scrollIntoView({block:"start",behavior:"instant"}));
 const caption=await role.evaluate(e=>{const n=e.firstChild,q=new Range();q.setStart(n,0);q.setEnd(n,1);const g=q.getBoundingClientRect();return {ink:g.width>0&&g.height>0&&g.top>=0&&g.bottom<=innerHeight,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))};});
 assert.ok(caption.ink&&caption.hit,JSON.stringify(caption));
 await back().focus();records.push(await sample(back(),null));
 await p.keyboard.press("Tab");const profileTask=side.locator('[data-anchor="task:peer:3"]');records.push(await sample(profileTask,"strong"));
 // Back returns to the actual member launcher of the previous Task.
 await back().focus();await p.keyboard.press("Enter");await side.getByRole("heading",{name:"Task",exact:true}).waitFor();await enlarge();records.push(await sample(member(),"strong"));
 await back().focus();await p.keyboard.press("Enter");await side.waitFor({state:"hidden"});await enlarge();records.push(await sample(task,"strong"));
 console.log("PARTICIPANT_PUBLIC_DETAIL_APERTURE",JSON.stringify({width,height,scale,dir,records}));
 for(const r of records)assert.ok(r.focus&&r.keyboard&&r.outline[0]!=="none"&&r.outline[1]>0&&(r.full&&r.hit||r.rect.height>r.clip.bottom-r.clip.top&&r.glyphs.some(g=>g.full&&g.hit)),JSON.stringify(r));
 assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
 await noParticipantWrites(p);
});

// A held Tab is not permission to undo a later deliberate reader movement
// or newer focus. Test the actual keydown and keyup as separate events.
for(const [width,dir] of [[320,"ltr"],[390,"rtl"]])for(const mode of ["wheel","newer focus"])test("Participant public detail held Tab reader intent "+[width,dir,mode].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height:640,mouse:true}),side=p.locator(".ph-side");
 await p.evaluate(async()=>{for(const m of fixture.info.members)m.role="Independent review coordinator for operational evidence";fixture.info.tasks[0].title="Review release evidence";fixture.info.tasks[0].workers=["ana","kai"];fixture.info.tasks[0].links=[];await home.refresh();});
 await menu(p,width);await p.locator('.ph-list [data-anchor="tasks"]').press("Enter");await p.locator('.ph-main [data-anchor="task:peer:3"]').press("Enter");
 await side.locator(".ph-title").waitFor();await p.setViewportSize({width,height:width===320?240:280});
 await p.evaluate(dir=>{document.documentElement.dir=dir;const root=document.getElementById("participant-home"),nodes=[root,...root.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*3+"px","important"));},dir);
 const back=side.getByRole("button",{name:"Back",exact:true}),first=side.locator('[data-anchor="member:ana"]'),second=side.locator('[data-anchor="member:kai"]'),pane=side.locator(".ph-content");
 const measure=control=>control.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),name=e.querySelector("strong"),r=name.getBoundingClientRect(),g=elementPlacement(name),port=e.closest(".ph-content");return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),key:e.dataset.anchor,scroll:port.scrollTop,panel:port.parentElement.scrollTop,page:scrollY,nameFull:g?.full,nameTop:r.top,clip:g?.clip};});
 await back.focus();await p.keyboard.down("Tab");await p.waitForTimeout(80);const landed=await measure(first);assert.ok(landed.focus&&landed.keyboard&&!landed.nameFull,JSON.stringify(landed));
 let chosen=first;
 if(mode==="wheel"){
  await pane.evaluate(e=>{window.publicHeldWheel=[];e.addEventListener("wheel",ev=>publicHeldWheel.push([ev.isTrusted,ev.deltaY]),{capture:true,passive:true});});
  const b=await pane.boundingBox();await p.mouse.move(b.x+b.width/2,Math.min((width===320?240:280)-10,b.y+b.height/2));await p.mouse.wheel(0,90);
  await p.waitForFunction(({y,panel,page})=>{const port=document.querySelector(".ph-side .ph-content");return publicHeldWheel.some(([trusted,d])=>trusted&&d===90)&&(port.scrollTop!==y||port.parentElement.scrollTop!==panel||scrollY!==page);},{y:landed.scroll,panel:landed.panel,page:landed.page});
  await pane.evaluate(async e=>{let prior="",stable=0;for(let i=0;i<90&&stable<4;i++){await new Promise(requestAnimationFrame);const now=[e.scrollTop,e.parentElement.scrollTop,scrollY].join("/");stable=now===prior?stable+1:0;prior=now;}if(stable<4)throw Error("Wheel did not settle");});
 }else{
  await second.focus();chosen=second;
  await chosen.evaluate(e=>{const port=e.closest(".ph-content"),name=e.querySelector("strong"),b=port.getBoundingClientRect(),r=name.getBoundingClientRect();port.scrollTop+=r.bottom-Math.max(b.top,0)+18;});
 }
 const parked=await measure(chosen);assert.ok(parked.focus&&parked.keyboard&&!parked.nameFull,JSON.stringify(parked));
 await p.keyboard.up("Tab");const after=await measure(chosen);
 console.log("PARTICIPANT_HELD_TAB_INTENT",JSON.stringify({width,dir,mode,landed,parked,after}));
 assert.deepEqual(after,parked);await noParticipantWrites(p);
});

for(const width of [320,1180])for(const driver of ["Space","pointer"])
for(const surface of ["member","channel"])for(const mode of ["stationary","sibling","changed","removed","newer focus",...(surface==="channel"?["reorder"]:[])])
test("Participant directory held exact navigation · "+[width,driver,surface,mode].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height:600,mouse:true}),list=p.locator(".ph-list"),main=p.locator(".ph-main"),side=p.locator(".ph-side");
 const key=surface==="member"?"member:ana":"channel:2",row=list.locator('[data-anchor="'+key+'"]'),search=p.getByRole("searchbox");
 if(mode==="reorder")await p.evaluate(async()=>{
   fixture.info.channels.push({id:3,title:"Training",latest:0,updated_at:0,revision:1});fixture.messages[3]=[];
   fixture.add(2,43,"owner","Earlier plan");fixture.add(1,44,"owner","Initial release note");
   for(const g of fixture.info.channels)if(g.latest)g.updated_at=1800000000+g.latest;
   await home.refresh();
 });
 await menu(p,width);await row.waitFor();
 const order=()=>list.locator('[data-anchor^="channel:"]').evaluateAll(es=>es.map(e=>e.dataset.anchor));
 if(mode==="reorder")assert.deepEqual(await order(),["channel:1","channel:2","channel:3"]);
 await p.waitForFunction(()=>{
   const root=document.querySelector("#participant-home"),pane=document.querySelector(".ph-list"),header=document.querySelector("body > header");
   const top=Math.ceil(root.getBoundingClientRect().top+scrollY),r=pane.getBoundingClientRect();
   const mark=JSON.stringify([top,r.top,r.bottom,pane.clientHeight,header.getBoundingClientRect().height]),previous=window.heldDirectoryLayout;
   window.heldDirectoryLayout={mark,frames:previous?.mark===mark?previous.frames+1:1};
   return root.style.getPropertyValue("--ph-top")===top+"px"&&r.height>0&&header.getClientRects().length&&window.heldDirectoryLayout.frames>=3;
 });
 await row.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const old=await row.elementHandle(),before=await row.innerText();
 const point=await row.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
   return {x,y,rect:r.toJSON(),full:elementPlacement(el)?.full,hit:el.contains(document.elementFromPoint(x,y)),focus:el===document.activeElement};
 });
 assert.ok(point.full&&point.hit&&point.focus,JSON.stringify(point));
 const originalHeading=await main.locator("#ph-current").textContent();
 assert.equal(originalHeading,"# Release planning");
 await p.evaluate(()=>{
   fixture.calls.length=0;window.heldDirectoryClicks=[];
   document.addEventListener("click",event=>{
     const target=event.target.closest(".ph-list [data-anchor]");
     if(event.isTrusted&&target)heldDirectoryClicks.push(target.dataset.anchor);
   },true);
 });
 if(driver==="Space")await p.keyboard.down("Space");
 else{await p.mouse.move(point.x,point.y);await p.mouse.down();}
 if(mode==="newer focus"){
   await search.focus();
   if(driver==="pointer"){const r=await search.boundingBox();await p.mouse.move(r.x+r.width/2,r.y+r.height/2);}
 }
 await p.evaluate(async ({mode,surface})=>{
   const sibling=fixture.info.members.find(m=>m.id==="kai");
   if(mode==="sibling"||mode==="newer focus")sibling.role="Reviewer";
   if(mode==="changed"){
     if(surface==="member")fixture.info.members.find(m=>m.id==="ana").role="Updated role";
     else fixture.info.channels.find(c=>c.id===2).title="Updated Design";
   }
   if(mode==="reorder"){
     fixture.add(2,45,"owner","Current design note");fixture.add(3,46,"owner","Workshop");
     for(const g of fixture.info.channels)g.updated_at=1800000000+g.latest;
     fixture.info.channels.sort((a,b)=>b.latest-a.latest);
   }
   if(mode==="removed"){
     if(surface==="member")fixture.info.members.splice(fixture.info.members.findIndex(m=>m.id==="ana"),1);
     else fixture.info.channels.splice(fixture.info.channels.findIndex(c=>c.id===2),1);
   }
   await home.refresh();
 },{mode,surface});
 if(mode==="reorder")assert.deepEqual(await order(),["channel:3","channel:2","channel:1"]);
 if(mode==="sibling"||mode==="newer focus")assert.match(await list.locator('[data-anchor="member:kai"]').innerText(),/Reviewer/);
 if(mode==="changed")assert.match(await row.innerText(),surface==="member"?/Updated role/:/Updated Design/);
 if(mode==="removed")await row.waitFor({state:"detached"});
 const observed=await old.evaluate(el=>({connected:el.isConnected,active:el===document.activeElement}));
 const after=await row.count()?await row.evaluate((el,point)=>({sameHit:el.contains(document.elementFromPoint(point.x,point.y)),rect:el.getBoundingClientRect().toJSON()}),point):null;
 const priorReads=await p.evaluate(()=>fixture.calls.length);
 if(driver==="Space")await p.keyboard.up("Space");else await p.mouse.up();
 const clicks=await p.evaluate(()=>heldDirectoryClicks);
 console.log("PARTICIPANT_DIRECTORY_HELD",JSON.stringify({width,driver,surface,mode,key,observed,point,after,clicks}));
 const opened=mode==="stationary"||mode==="sibling"||mode==="reorder";
 if(opened){
   assert.ok(observed.connected&&observed.active&&after?.sameHit,JSON.stringify({observed,after,point}));
   assert.deepEqual(after.rect,point.rect);assert.deepEqual(clicks,[key]);
   if(surface==="member")await side.getByRole("heading",{name:"Ana Cruz",exact:true}).waitFor();
   else await main.getByRole("heading",{name:"# Design",exact:true}).waitFor();
   if(mode==="reorder")assert.equal(await main.locator('[data-message="45"] .ph-body').textContent(),"Current design note");
   const reads=await p.evaluate(n=>fixture.calls.slice(n),priorReads);
   if(surface==="member")assert.deepEqual(reads,[]);
   else assert.deepEqual(reads.map(r=>[r.op,new URLSearchParams(r.query).get("member")]),[["channel-read","group:2"]]);
 }else{
   assert.deepEqual(clicks,[]);
   assert.equal(await main.locator("#ph-current").textContent(),originalHeading);
   assert.equal(await side.getByRole("heading",{name:"Ana Cruz",exact:true}).count(),0);
   assert.deepEqual(await p.evaluate(n=>fixture.calls.slice(n),priorReads),[]);
   if(mode==="changed"||mode==="removed")assert.equal(observed.connected,false);
   if(mode==="newer focus"||mode==="removed")assert.ok(await search.evaluate(el=>el===document.activeElement));
 }
 assert.equal(await p.evaluate(()=>fixture.calls.filter(r=>r.op==="channel-list").length),1);
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const driver of ["Space","pointer"])for(const mode of ["stationary","sibling","ambiguous sibling","changed","removed","newer focus"])
test("Public task inner discussion held exact action · "+[width,driver,mode].join(" "),async t=>{
 const p=await mount(t,width,undefined,{height:600,mouse:true}),main=p.locator(".ph-main"),side=p.locator(".ph-side");
 // Event 38 is a distinct older current channel event, not a duplicate or a prejoin event.
 // Initially only event 40 is explicitly linked; later the owner links event 38.
 await p.evaluate(async()=>{
   fixture.messages[1].splice(fixture.messages[1].findIndex(m=>m.id===38),1);
   fixture.add(2,38,"owner","Older fictional Design discussion");
   await home.refresh();
 });
 await menu(p,width);await p.locator('.ph-list [data-anchor="tasks"]').press("Enter");
 await main.locator('[data-anchor="task:peer:3"]').press("Enter");
 const link=side.locator('[data-anchor="discussion:1:40"]'),older=side.locator('[data-anchor="discussion:2:38"]'),back=side.getByRole("button",{name:"Back",exact:true});
 await link.waitFor();
 await p.waitForFunction(()=>{
   const root=document.querySelector("#participant-home"),pane=document.querySelector(".ph-side .ph-content"),r=pane.getBoundingClientRect(),el=document.querySelector('.ph-side [data-anchor="discussion:1:40"]'),b=el.getBoundingClientRect();
   const mark=JSON.stringify([r.top,r.bottom,b.top,b.bottom,pane.clientHeight]),old=window.heldInnerLayout;
   window.heldInnerLayout={mark,frames:old?.mark===mark?old.frames+1:1};
   return root.style.getPropertyValue("--ph-top")===Math.ceil(root.getBoundingClientRect().top+scrollY)+"px"&&r.height>0&&heldInnerLayout.frames>=3;
 });
 await link.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const old=await link.elementHandle(),label=await link.innerText();
 assert.equal(label,"Discussion in #Release planning");assert.equal(await older.count(),0);
 const point=await link.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
   return {x,y,rect:r.toJSON(),full:elementPlacement(el)?.full,hit:el.contains(document.elementFromPoint(x,y)),focus:el===document.activeElement};
 });
 assert.ok(point.full&&point.hit&&point.focus,JSON.stringify(point));
 await p.evaluate(()=>{
   fixture.calls.length=0;window.heldInnerClicks=[];
   document.addEventListener("click",event=>{
     const target=event.target.closest(".ph-side .ph-link[data-anchor]");
     if(event.isTrusted&&target)heldInnerClicks.push(target.dataset.anchor);
   },true);
 });
 if(driver==="Space")await p.keyboard.down("Space");
 else{await p.mouse.move(point.x,point.y);await p.mouse.down();}
 if(mode==="newer focus"){
   await back.focus();
   if(driver==="pointer"){const r=await back.boundingBox();await p.mouse.move(r.x+r.width/2,r.y+r.height/2);}
 }
 await p.evaluate(async mode=>{
   const links=fixture.info.tasks[0].links;
   if(mode==="sibling"||mode==="newer focus")links.push({id:38,thread:"group:2"});
   if(mode==="ambiguous sibling")links.push({id:39,thread:"group:1"});
   if(mode==="changed")links[0].id=39;
   if(mode==="removed")links.length=0;
   await home.refresh();
 },mode);
 if(mode==="sibling"||mode==="newer focus"){
   assert.equal(await older.innerText(),"Discussion in #Design");
   assert.deepEqual(await side.locator(".ph-link").allTextContents(),[label,"Discussion in #Design"]);
 }
 if(mode==="ambiguous sibling"){
   assert.deepEqual(await side.locator(".ph-link").allTextContents(),[label+" · Message #40",label+" · Message #39"]);
 }
 if(mode==="changed")assert.equal(await side.locator('[data-anchor="discussion:1:39"]').innerText(),label);
 if(mode==="removed")assert.equal(await side.locator(".ph-link").count(),0);
 const observed=await old.evaluate(el=>({connected:el.isConnected,active:el===document.activeElement}));
 const after=await link.count()?await link.evaluate((el,point)=>({sameHit:el.contains(document.elementFromPoint(point.x,point.y)),rect:el.getBoundingClientRect().toJSON(),label:el.innerText}),point):null;
 const prior=await p.evaluate(()=>fixture.calls.length);
 if(driver==="Space")await p.keyboard.up("Space");else await p.mouse.up();
 const clicks=await p.evaluate(()=>heldInnerClicks),opened=mode==="stationary"||mode==="sibling";
 const reads=()=>p.evaluate(n=>fixture.calls.slice(n).map(r=>[r.op,new URLSearchParams(r.query).get("member"),new URLSearchParams(r.query).get("root")]),prior);
 if(opened&&clicks.length)await side.locator(".ph-chat").waitFor({state:"visible"});
 console.log("PUBLIC_TASK_INNER_HELD",JSON.stringify({width,driver,mode,observed,point,after,clicks,reads:await reads()}));
 if(opened){
   assert.ok(observed.connected&&observed.active&&after?.sameHit,JSON.stringify({observed,after,point}));
   assert.deepEqual(after.rect,point.rect);assert.equal(after.label,label);assert.deepEqual(clicks,["discussion:1:40"]);
   assert.ok(await side.locator(".ph-chat").isVisible());
   assert.deepEqual(await reads(),[["channel-read","group:1","40"]]);
 }else{
   assert.deepEqual(clicks,[]);assert.equal(await side.locator(".ph-chat").count(),0);assert.deepEqual(await reads(),[]);
   if(["ambiguous sibling","changed","removed"].includes(mode))assert.equal(observed.connected,false);
   if(mode==="newer focus")assert.ok(await back.evaluate(el=>el===document.activeElement));
 }
 assert.equal(await p.evaluate(()=>fixture.calls.filter(r=>r.op==="channel-list").length),1);
 await noParticipantWrites(p);
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])test("Participant People · visible label and exact current count "+width+" "+dir,async t=>{
 const p=await mount(t,width,"UTC",{height:640}),people=p.locator(".ph-main .ph-people"),side=p.locator(".ph-side"),draft=p.locator(".ph-main textarea");
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await people.waitFor();assert.equal((await people.innerText()).trim(),"People");
 await draft.fill("Keep this fictional channel draft");
 await p.locator(".ph-main .ph-feed").focus();for(let i=0;i<14&&!await people.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
 await checkNavigationFocus(people);
 const first=await people.ariaSnapshot();
 assert.equal(await people.getAttribute("aria-label"),"People · 4 channel members",first);
 assert.match(first,/button "People · 4 channel members"/u);
 await p.keyboard.press("Enter");await side.getByRole("heading",{name:"People",exact:true}).waitFor();
 assert.equal(await side.locator(".ph-member").count(),4);
 await button(side,"Back").press("Enter");await people.waitFor();
 assert.ok(await people.evaluate(el=>el===document.activeElement));assert.equal(await draft.inputValue(),"Keep this fictional channel draft");
 await noParticipantWrites(p);
});

// A current passive directory recovery must not advertise an active retry
// or an old failure while the exact requested page is already being read.
for(const width of [320,1180])for(const mode of ["success","refusal","newer"])
test("Participant workspace · held automatic directory recovery "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{height:620,passiveDirectory:true});
 await p.clock.install();await menu(p,width);
 const search=p.getByRole("searchbox"),notice=p.locator("#participant-home > .ph-notice"),retry=button(p,"Try again");
 await search.focus();
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.directoryError=503;await home.refresh();});
 await retry.waitFor();await retry.focus();
 const original=await retry.elementHandle();
 assert.ok(await original.evaluate(e=>e===document.activeElement));
 await p.evaluate(mode=>{
   if(mode==="refusal")fixture.directoryError=503;else delete fixture.directoryError;
   fixture.holdDirectory=true;delete fixture.releaseDirectory;fixture.pending=home.refresh();
 },mode);
 await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 try{
   const pending={text:await notice.innerText(),disabled:await retry.getAttribute("aria-disabled"),
     focused:await original.evaluate(e=>e===document.activeElement),count:await p.evaluate(()=>fixture.calls.length)};
   // Activate the still-focused control by native keyboard even in the
   // baseline, where it can dispatch an unnecessary second read.
   await p.keyboard.press("Enter");await p.waitForTimeout(40);
   const after=await p.evaluate(()=>fixture.calls.length);
   console.log("PARTICIPANT_DIRECTORY_PENDING",JSON.stringify({width,mode,pending,after}));
   assert.match(pending.text,/Checking your workspace…/);assert.equal(pending.disabled,"true");
   assert.ok(pending.focused);assert.equal(pending.count,2);assert.equal(after,2);
   await p.clock.fastForward(2100);await notice.getByText("Still checking your workspace…",{exact:true}).waitFor();
   if(mode==="newer"){await search.focus();await search.fill("Ana");}
 }finally{
   await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
 }
 if(mode==="refusal"){
   assert.ok(await original.evaluate(e=>e.isConnected&&e===document.activeElement));
   assert.equal(await retry.getAttribute("aria-disabled"),null);
   assert.match(await notice.innerText(),/Couldn’t update your workspace/);
   await p.evaluate(()=>{delete fixture.directoryError;});await p.keyboard.press("Enter");
   await retry.waitFor({state:"detached"});
   assert.ok(await search.evaluate(e=>e===document.activeElement));
   assert.equal(await p.evaluate(()=>fixture.calls.length),3);
 }else{
   await retry.waitFor({state:"detached"});
   assert.ok(await search.evaluate(e=>e===document.activeElement));
   if(mode==="newer")assert.equal(await search.inputValue(),"Ana");
   else{
     await p.evaluate(()=>{fixture.holdDirectory=true;delete fixture.releaseDirectory;fixture.pending=home.refresh();});
     await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
     assert.equal(await notice.textContent(),"");
     await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
     assert.equal(await notice.textContent(),"");
     assert.equal(await p.evaluate(()=>fixture.calls.length),3);
   }
 }
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>c.op==="channel-list"&&c.body==null)));
});

for(const width of [320,1180])for(const key of [false,true])
test("Participant workspace · release after disabled Retry "+width+" "+(key?"Space":"pointer"),async t=>{
 const p=await mount(t,width,"UTC",{height:640,passiveDirectory:true});
 await menu(p,width);
 const retry=button(p.locator("#participant-home > .ph-notice"),"Try again");
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.directoryError=503;await home.refresh();});
 await retry.focus();
 const initial=await retry.boundingBox(),original=await retry.elementHandle();
 await retry.evaluate((el,key)=>{
   fixture.press=[];
   for(const event of key?["keydown","keyup"]:["pointerdown","pointerup"])
     el.addEventListener(event,e=>{if(e.isTrusted)fixture.press.push([e.type,el.getAttribute("aria-disabled")]);});
 },key);
 await p.evaluate(()=>{fixture.holdDirectory=true;delete fixture.releaseDirectory;fixture.pending=home.refresh();});
 await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 assert.equal(await retry.getAttribute("aria-disabled"),"true");
 if(key)await p.keyboard.down("Space");
 else{
   // Press a point shared by both layouts so the release hits the same button.
   const pending=await retry.boundingBox();
   const middle=(pos,size)=>(Math.max(initial[pos],pending[pos])+
     Math.min(initial[pos]+initial[size],pending[pos]+pending[size]))/2;
   const at={x:middle("x","width"),y:middle("y","height")};
   assert.ok(await retry.evaluate((el,{x,y})=>el.contains(document.elementFromPoint(x,y)),at));
   await p.mouse.move(at.x,at.y);await p.mouse.down();
 }
 await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});
 assert.ok(await original.evaluate(el=>el.isConnected&&!el.hasAttribute("aria-disabled")));
 if(key)await p.keyboard.up("Space");else await p.mouse.up();
 assert.deepEqual(await p.evaluate(()=>fixture.press),[[key?"keydown":"pointerdown","true"],[key?"keyup":"pointerup",null]]);
 assert.equal(await p.evaluate(()=>fixture.calls.length),2);
 await p.evaluate(()=>{delete fixture.directoryError;});
 await retry.click();await retry.waitFor({state:"detached"});
 assert.equal(await p.evaluate(()=>fixture.calls.length),3);
});

// The pending action keeps its keyboard stop, so never dim that focus ring.
for(const width of [320,1180])for(const forced of ["none","active"])
test("Participant pending Retry native focus paint "+width+" "+forced,async t=>{
 const p=await mount(t,width,"UTC",{height:640,passiveDirectory:true});
 await p.emulateMedia({forcedColors:forced,colorScheme:"light"});await menu(p,width);
 const search=p.getByRole("searchbox"),notice=p.locator("#participant-home > .ph-notice"),retry=button(notice,"Try again");
 await search.focus();
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.directoryError=503;await home.refresh();});
 await retry.waitFor();
 async function focusRetry(){
   for(let i=0;i<16&&!await retry.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Shift+Tab");
   assert.ok(await retry.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 }
 await focusRetry();
 const original=await retry.elementHandle();
 async function measurePaint(){
   const before=await retry.evaluate(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,opacity:Number(s.opacity),outline:s.outlineStyle,outlineWidth:parseFloat(s.outlineWidth),offset:parseFloat(s.outlineOffset),focus:e===document.activeElement,visible:e.matches(":focus-visible"),forced:matchMedia("(forced-colors:active)").matches,scroll:[scrollX,scrollY]};});
   assert.ok(before.focus&&before.visible&&before.outline!=="none"&&before.outlineWidth>=2&&Number.isFinite(before.offset),JSON.stringify(before));
   assert.equal(before.forced,forced==="active");
   const left=Math.max(0,Math.floor(before.x)-8),top=Math.max(0,Math.floor(before.y)-8);
   const right=Math.min(width,Math.ceil(before.x+before.w)+8),bottom=Math.min(640,Math.ceil(before.y+before.h)+8);
   const clip={x:left+before.scroll[0],y:top+before.scroll[1],width:right-left,height:bottom-top};
   assert.ok(clip.width>0&&clip.height>0&&before.w>0&&before.h>0);
   const shoot=()=>p.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});
   const on=await shoot();await p.keyboard.press("Tab");
   const after=await retry.evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,focus:e===document.activeElement,scroll:[scrollX,scrollY]};});
   assert.ok(!after.focus);assert.deepEqual([after.x,after.y,after.w,after.h,after.scroll],[before.x,before.y,before.w,before.h,before.scroll]);
   const off=await shoot();await focusRetry();
   const paint=await p.evaluate(async({on,off,before,left,top})=>{
     async function decode(bytes){const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const x=c.getContext("2d");x.drawImage(im,0,0);im.close();return {w:c.width,h:c.height,data:x.getImageData(0,0,c.width,c.height).data};}
     const [a,b]=await Promise.all([decode(on),decode(off)]);if(a.w!==b.w||a.h!==b.h)throw Error("Focus changed raster size");
     const lum=v=>[.2126,.7152,.0722].reduce((z,k,i)=>{const c=v[i]/255;return z+k*(c<=.04045?c/12.92:((c+.055)/1.055)**2.4)},0);
     const x0=before.x-left,x1=x0+before.w,y0=before.y-top,y1=y0+before.h;
     const offset=before.offset,edge=offset+before.outlineWidth;let maximum=0,qualifying=0,changed=0;
     for(let y=0;y<a.h;y++)for(let x=0;x<a.w;x++){
       const px=x+.5,py=y+.5,horizontal=px>x0+before.w*.2&&px<x1-before.w*.2&&((py>=y0-edge&&py<=y0-offset)||(py>=y1+offset&&py<=y1+edge)),vertical=py>y0+before.h*.2&&py<y1-before.h*.2&&((px>=x0-edge&&px<=x0-offset)||(px>=x1+offset&&px<=x1+edge));
       if(!horizontal&&!vertical)continue;
       const i=4*(y*a.w+x),u=a.data.slice(i,i+3),v=b.data.slice(i,i+3),l=lum(u),m=lum(v),contrast=(Math.max(l,m)+.05)/(Math.min(l,m)+.05);
       if(Math.max(...[0,1,2].map(k=>Math.abs(u[k]-v[k])))>10){changed++;maximum=Math.max(maximum,contrast);if(contrast>=3)qualifying++;}
     }
     return {maximum,qualifying,changed};
   },{on:[...on],off:[...off],before,left,top});
   return {before,paint};
 }
 const enabled=await measurePaint();
 await p.evaluate(()=>{fixture.holdDirectory=true;delete fixture.releaseDirectory;fixture.pending=home.refresh();});
 await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 let pending;
 try{
   assert.ok(await original.evaluate(e=>e.isConnected&&e===document.activeElement));
   assert.equal(await retry.getAttribute("aria-disabled"),"true");
   pending=await measurePaint();
   await p.keyboard.press("Enter");
   assert.equal(await p.evaluate(()=>fixture.calls.length),2);
 }finally{await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});}
 console.log("PARTICIPANT_PENDING_RETRY_PAINT",JSON.stringify({width,forced,enabled,pending}));
 assert.ok(await original.evaluate(e=>e.isConnected&&e===document.activeElement));
 assert.equal(await retry.getAttribute("aria-disabled"),null);
 await p.evaluate(()=>{delete fixture.directoryError;});await p.keyboard.press("Enter");await retry.waitFor({state:"detached"});
 assert.equal(await p.evaluate(()=>fixture.calls.length),3);await noParticipantWrites(p);
 assert.ok(enabled.paint.qualifying>0&&enabled.paint.maximum>=3,JSON.stringify(enabled));
 assert.ok(pending.paint.qualifying>0&&pending.paint.maximum>=3,JSON.stringify(pending));
 assert.equal(pending.before.opacity,1);
});

for(const [width,height,scale,touch,dir] of [[320,240,3,true,"rtl"],[568,220,3,false,"ltr"],[1180,220,3,false,"rtl"],[1180,640,1,false,"ltr"]])
test("Pass161 public directory passive Retry label and notice aperture "+[width,height,scale,touch,dir].join(" "),async t=>{
 const p=await mount(t,width,"UTC",{height,passiveDirectory:true,touch});await menu(p,width);await p.emulateMedia({forcedColors:"active",colorScheme:"light"});
 const search=p.getByRole("searchbox"),notice=p.locator("#participant-home > .ph-notice"),retry=button(notice,"Try again");
 await search.focus();await p.evaluate(async()=>{fixture.calls.length=0;fixture.directoryError=503;await home.refresh();});await retry.waitFor();
 await notice.evaluate((root,{scale,dir})=>{document.documentElement.dir=dir;const nodes=[root,...root.querySelectorAll("*")],sizes=nodes.map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);for(const [e,size] of sizes)e.style.setProperty("font-size",size*scale+"px","important");},{scale,dir});
 for(let i=0;i<16&&!await retry.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Shift+Tab");
 const sample=()=>retry.evaluate(async e=>{
  const {rect:r,clip}= (await import("/ui.js")).elementPlacement(e),s=getComputedStyle(e),range=document.createRange();range.selectNodeContents(e);
  const lines=[...range.getClientRects()].filter(q=>q.width&&q.height).map(q=>({rect:q.toJSON(),full:q.left>=clip.left-1&&q.right<=clip.right+1&&q.top>=clip.top-1&&q.bottom<=clip.bottom+1,hit:e.contains(document.elementFromPoint((q.left+q.right)/2,(q.top+q.bottom)/2))}));
  return {focus:e===document.activeElement&&e.matches(":focus-visible"),disabled:e.getAttribute("aria-disabled"),full:r.left>=clip.left-1&&r.right<=clip.right+1&&r.top>=clip.top-1&&r.bottom<=clip.bottom+1,hit:e.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)),lines,outline:[s.outlineStyle,s.outlineWidth,s.outlineOffset],rect:r.toJSON(),clip,notice:e.parentElement.getBoundingClientRect().toJSON(),scroll:e.parentElement.scrollTop,horizontal:document.documentElement.scrollWidth-innerWidth};
 });
 const failed=await sample();
 await p.evaluate(()=>{fixture.holdDirectory=true;delete fixture.releaseDirectory;fixture.pending=home.refresh();});await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 let pending;
 try{pending=await sample();assert.match(await notice.innerText(),/Checking your workspace/);assert.equal(pending.disabled,"true");}
 finally{await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});}
 console.log("PASS161_DIRECTORY_RETRY",JSON.stringify({width,height,scale,touch,dir,failed,pending}));
 assert.ok([failed,pending].every(s=>s.focus&&s.full&&s.hit&&s.lines.length&&s.lines.every(q=>q.full&&q.hit)&&s.outline[0]==="solid"&&s.horizontal===0),JSON.stringify({failed,pending}));
 assert.ok(await p.evaluate(()=>fixture.calls.length===2&&fixture.calls.every(c=>c.op==="channel-list"&&c.body==null)));
});

for(const width of [320,1280])test("Participant passive preview same-context source identity "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   const f=fixture;
   for(const [id,body,digit] of [[43,"Matching visual note","a"],[44,"Matching visual note","b"],[45,"Other visual note","c"]]){
     f.add(1,id,"owner",body);const row=f.messages[1].at(-1);row.created_at=1800000043;
     row.previews=[{slot:0,mime:"image/png",preview:digit.repeat(64)}];
   }
   f.info.channels[0].updated_at++;await home.refresh("chat");
 });
 const panel=p.locator(".ph-main"),buttons=panel.locator(".ph-preview");await buttons.nth(2).waitFor();
 const observed=[];
 for(const id of [43,44,45]){
  const row=panel.locator('[data-message="'+id+'"]'),preview=row.locator(".ph-preview");await row.scrollIntoViewIfNeeded();
  const context=await row.innerText(),caption=await preview.innerText(),ax=(await preview.ariaSnapshot()).split("\n")[0];
  const marker=await row.evaluate(e=>{const m=e.querySelector(".ph-preview-source");if(!m)return null;const n=m.firstChild,r=document.createRange(),glyph=[];for(let i=0;i<n.length;i++){r.setStart(n,i);r.setEnd(n,i+1);for(const box of r.getClientRects())if(box.width&&box.height)glyph.push(e.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2)));}return {text:m.textContent,count:glyph.length,all:glyph.every(Boolean)};});
  observed.push({id,context,caption,ax,marker});
 }
 console.log("PARTICIPANT_PASSIVE_PREVIEW_IDENTITY",JSON.stringify({width,observed}));
 const [a,b,c]=observed;
 assert.equal(a.context.replace(/Message #43\n?/u,""),b.context.replace(/Message #44\n?/u,""));
 assert.notEqual(a.context.replace(/Message #43\n?/u,""),c.context);
 assert.deepEqual(observed.map(x=>x.caption),["Image preview","Image preview","Image preview"]);
 assert.ok(observed.every(x=>x.ax.includes("Image preview · Message #"+x.id)));assert.deepEqual(await previewCalls(p),[]);
 assert.equal(await panel.locator(".ph-frame img").count(),0);assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op))));
 assert.ok([a,b].every(x=>x.marker?.text==="Message #"+x.id&&x.marker.count>=10&&x.marker.all),JSON.stringify(observed));
 assert.equal(c.marker,null);
});

test("Participant preview labels distinguish matching captions without changing authored text",async t=>{
 const p=await mount(t,320),bodies=["Café","Cafe\u0301","Ca\u200bfé","Cafe"];
 await p.evaluate(async bodies=>{
   bodies.forEach((body,i)=>{
     fixture.add(1,43+i,"owner",body);
     const row=fixture.messages[1].at(-1);row.created_at=1800000043;
     row.previews=[{slot:0,mime:"image/png",preview:"abcd"[i].repeat(64)}];
   });
   fixture.info.channels[0].updated_at++;await home.refresh("chat");
 },bodies);
 const panel=p.locator(".ph-main");
 await panel.locator(".ph-preview").nth(3).waitFor();
 for(const [i,body] of bodies.entries()){
   const row=panel.locator('[data-message="'+(43+i)+'"]');
   assert.equal(await row.locator(".ph-body").textContent(),body);
   assert.deepEqual(await row.locator(".ph-preview-source").allTextContents(),i<3?["Message #"+(43+i)]:[]);
 }
 assert.deepEqual(await previewCalls(p),[]);
});

for(const width of [320,1280])test("Participant preview labels follow matching posts through a pending read and a new reply "+width,async t=>{
 const p=await mount(t,width),panel=p.locator(".ph-main");
 const add=id=>p.evaluate(async id=>{
   const f=fixture;
   f.add(1,id,"owner","Matching visual note");
   const row=f.messages[1].at(-1);row.created_at=1800000043;
   row.previews=[{slot:0,mime:"image/png",preview:(id===43?"a":"b").repeat(64)}];
   f.info.channels[0].updated_at++;await home.refresh("chat");
 },id);
 const markers=()=>panel.locator(".ph-preview-source").allTextContents();
 await add(43);await p.evaluate(()=>fixture.delayPreview=true);
 const first=button(panel,"Image preview · Message #43");
 await first.click();await p.waitForFunction(()=>!!fixture.finishPreview);
 try{await add(44);await first.click();}
 finally{await p.evaluate(()=>fixture.finishPreview());}
 assert.deepEqual(await markers(),["Message #43","Message #44"]);
 await p.evaluate(async()=>{fixture.add(1,45,"kai","Seen",43);await home.refresh("chat");});
 await panel.locator('[data-message="43"] .ph-message>.ph-reply').waitFor();
 assert.deepEqual(await markers(),[]);
 assert.deepEqual((await previewCalls(p)).map(({event,slot})=>[event,slot]),[[43,0]]);
});

for(const width of [320,1180])for(const role of ["participant","viewer"])
test("Participant portrait choice passive roster sharing is current "+width+" "+role,async t=>{
 const p=await mount(t,width,"UTC",{passiveDirectory:role==="viewer"});
 const first=await p.evaluate(async()=>{
   fixture.info.portrait="p01";
   for(const member of fixture.info.members)member.portrait="p01";
   await home.refresh();
   return fixture.info.members[0].name;
 });
 await menu(p,width);
 const opener=button(p,"Change your portrait");await opener.press("Enter");
 const dialog=p.locator(".portrait-picker[open]"),radio=dialog.locator('input[value="p02"]'),note=dialog.locator(".portrait-note"),preview=dialog.locator(".portrait-preview");
 await dialog.waitFor();await dialog.locator('input[value="p01"]').press("ArrowRight");
 assert.ok(await radio.isChecked());assert.ok(await radio.evaluate(e=>e===document.activeElement));
 assert.equal(await note.textContent(),"Portrait 2");
 const exactRadio=await radio.elementHandle(),exactPreview=await preview.elementHandle(),exactNote=await note.elementHandle();
 const initialStyle=await preview.getAttribute("style");
 const refresh=async(index,portrait)=>p.evaluate(async({index,portrait})=>{
   const before=fixture.calls.filter(c=>c.op==="channel-list").length;
   fixture.info.members[index].portrait=portrait;
   await home.refresh();
   return fixture.calls.filter(c=>c.op==="channel-list").length-before;
 },{index,portrait});
 assert.equal(await refresh(0,"p02"),1);
 const shared=await note.textContent();
 await note.evaluate(e=>window.participantPortraitNote=e.firstChild);
 assert.equal(await refresh(1,"p03"),1);
 const unchanged=await note.evaluate(e=>e.firstChild===window.participantPortraitNote&&e.textContent);
 assert.equal(await refresh(0,"p01"),1);
 const unique=await note.textContent();
 const current=await exactRadio.evaluate(e=>({connected:e.isConnected,active:e===document.activeElement,checked:e.checked}));
 assert.equal(shared,"Portrait 2 · Also used by "+first);
 assert.equal(unchanged,shared);assert.equal(unique,"Portrait 2");
 assert.deepEqual(current,{connected:true,active:true,checked:true});
 assert.ok(await exactPreview.evaluate(e=>e.isConnected&&e===document.querySelector(".portrait-picker .portrait-preview")));
 assert.ok(await exactNote.evaluate(e=>e.isConnected&&e===document.querySelector(".portrait-picker .portrait-note")));
 assert.equal(await preview.getAttribute("style"),initialStyle);
 assert.ok(!await dialog.locator('input[value="p03"]').isChecked());
 await dialog.getByRole("button",{name:"Cancel",exact:true}).press("Enter");
 await dialog.waitFor({state:"detached"});await noParticipantWrites(p);
});

for(const width of [320,1180])for(const role of ["participant","viewer"])
test("Participant portrait denial returns focus to terminal workspace notice "+width+" "+role,async t=>{
 const p=await mount(t,width,"UTC");
 await p.evaluate(async role=>{
   Object.assign(fixture.auth,{role,channels:true});
   fixture.info.portrait="p01";await home.refresh();fixture.calls.length=0;
 },role);
 await menu(p,width);
 await button(p,"Change your portrait").press("Enter");
 const dialog=p.locator(".portrait-picker[open]");
 await dialog.locator('input[value="p01"]').press("ArrowRight");
 assert.ok(await dialog.locator('input[value="p02"]').evaluate(e=>e.checked&&e===document.activeElement));
 await p.evaluate(async()=>{fixture.directoryError=403;await home.refresh();});
 await dialog.waitFor({state:"detached"});
 const notice=p.locator("#participant-home > .ph-notice");
 assert.equal(await notice.innerText(),"This workspace is unavailable.");
 await noParticipantWrites(p);
 const target=await notice.evaluate(e=>e===document.activeElement?"notice":document.activeElement.tagName);
 await p.evaluate(async()=>{delete fixture.directoryError;fixture.info.portrait="p03";await home.refresh();});
 await menu(p,width);
 await button(p,"Change your portrait").press("Enter");
 assert.ok(await dialog.locator('input[value="p03"]').isChecked());
 await p.keyboard.press("Escape");await noParticipantWrites(p);
 assert.equal(target,"notice");
});

for(const [width,dir] of [[320,"rtl"],[1280,"ltr"]])
test("Participant preview · equivalent mixed-direction captions within one minute "+dir,async t=>{
 const p=await mount(t,width,"UTC");
 const bodies=["Café","Cafe\u0301","Ca\u200bfé","Cafe","café","Café"].map(s=>dir==="rtl"?s+" · مرحبا!":"مرحبا · "+s+"!");
 await p.evaluate(async({dir,bodies})=>{
   document.documentElement.dir=dir;
   bodies.forEach((body,i)=>{
     fixture.add(1,43+i,"owner",body);
     const row=fixture.messages[1].at(-1);
     row.created_at=1800000043+i+(i===5?60:0);
     row.previews=[{slot:0,mime:"image/png",preview:"abcdef"[i].repeat(64)}];
   });
   fixture.info.channels[0].updated_at++;await home.refresh("chat");
 },{dir,bodies});
 const panel=p.locator(".ph-main"),times=[];
 await panel.locator(".ph-preview").nth(bodies.length-1).waitFor();
 for(const [i,body] of bodies.entries()){
   const id=43+i,row=panel.locator('[data-message="'+id+'"]'),source=row.locator(".ph-preview-source");
   const text=row.locator(".ph-body");
   assert.equal(await text.textContent(),body);
   assert.equal(await text.evaluate(el=>getComputedStyle(el).direction),dir==="rtl"?"ltr":"rtl");
   times.push(await row.locator(".ph-meta time").textContent());
   assert.equal(await button(row,"Image preview · Message #"+id).count(),1);
   assert.deepEqual(await source.allTextContents(),i<3?["Message #"+id]:[]);
   if(i<3)assert.equal(await source.evaluate(el=>getComputedStyle(el).direction),"ltr");
 }
 assert.equal(new Set(times.slice(0,5)).size,1);
 assert.notEqual(times[5],times[0]);
 assert.deepEqual(await previewCalls(p),[]);
});

for(const [width,height,scale,dir] of [[544,208,2.5,"rtl"],[1024,196,3,"ltr"]])
test("Participant enlarged Retry returns to the filtered namesakes after two failures "+width,async t=>{
  const name="María Fernanda García de la Cruz Calderón";
  const p=await mount(t,width,"UTC",{height,passiveDirectory:[name,name,"Mei Lee"],touch:false});
  await menu(p,width);
  await p.emulateMedia({forcedColors:"active",colorScheme:"light",reducedMotion:"reduce"});
  const search=p.getByRole("searchbox"),notice=p.locator("#participant-home > .ph-notice"),retry=button(notice,"Try again");
  await search.fill("Fernanda");
  await p.evaluate(async()=>{fixture.calls.length=0;fixture.directoryError=503;await home.refresh();});
  await retry.waitFor();
  await notice.evaluate((root,{dir,scale})=>{
    document.documentElement.dir=dir;
    const sizes=[root,...root.querySelectorAll("*")].map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
    for(const [e,size] of sizes)e.style.setProperty("font-size",size*scale+"px","important");
  },{dir,scale});
  for(let i=0;i<16&&!await retry.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Shift+Tab");
  const handle=await retry.elementHandle();
  const sample=()=>handle.evaluate(async e=>{
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    const {clip,rect}=(await import("/ui.js")).elementPlacement(e),s=getComputedStyle(e),range=document.createRange();
    range.selectNodeContents(e);
    const check=r=>({box:[r.left,r.top,r.width,r.height],inside:r.left>=clip.left-1&&r.right<=clip.right+1&&r.top>=clip.top-1&&r.bottom<=clip.bottom+1,
      hit:e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))});
    return {forced:matchMedia("(forced-colors:active)").matches,focused:document.activeElement===e&&e.matches(":focus-visible"),
      disabled:e.getAttribute("aria-disabled"),outline:s.outlineStyle,clip,button:check(rect),
      lines:[...range.getClientRects()].filter(r=>r.width&&r.height).map(check),overflow:document.documentElement.scrollWidth-innerWidth};
  });
  const first=await sample();
  await p.evaluate(()=>{fixture.holdDirectory=true;delete fixture.releaseDirectory;fixture.pending=home.refresh();});
  await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
  let pending;
  try{
    pending=await sample();
    await p.keyboard.press("Enter");
    assert.equal(await p.evaluate(()=>fixture.calls.length),2);
  }finally{await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});}
  const second=await sample();
  console.log("PT748_RETRY",JSON.stringify({width,height,scale,dir,first,pending,second}));
  assert.deepEqual([first,pending,second].map(s=>s.disabled),[null,"true",null]);
  assert.ok(second.focused);
  await p.evaluate(()=>{delete fixture.directoryError;});
  await p.keyboard.press("Enter");await retry.waitFor({state:"detached"});
  assert.ok(await search.evaluate(e=>e===document.activeElement&&e.value==="Fernanda"));
  await p.setViewportSize({width,height:640});
  const names=()=>p.locator(".ph-list button.ph-member").evaluateAll(rows=>rows.map(r=>({
    anchor:r.dataset.anchor,name:r.querySelector("strong").textContent,detail:r.querySelector("small").textContent,label:r.ariaLabel
  })));
  const before=await names();
  await search.evaluate(e=>e.setSelectionRange(1,6));
  await p.evaluate(async()=>{fixture.info.members.reverse();await home.refresh();});
  const after=await names();
  console.log("PT748_NAMES",JSON.stringify({width,before,after}));
  assert.deepEqual(before.map(row=>row.anchor),["member:reader-0","member:reader-1"]);
  assert.ok(before.every(row=>row.name===name&&row.label.includes(row.anchor.slice(7))&&row.detail.includes(row.anchor.slice(7))));
  assert.deepEqual(after,[...before].reverse());
  assert.deepEqual(await search.evaluate(e=>[e===document.activeElement,e.value,e.selectionStart,e.selectionEnd]),[true,"Fernanda",1,6]);
  assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),Array(4).fill("channel-list"));
  for(const s of [first,pending,second])assert.ok(s.focused&&s.outline==="solid"&&s.lines.length&&s.overflow===0&&
    [s.button,...s.lines].every(r=>r.inside&&r.hit),JSON.stringify(s));
});
for(const width of [320,1180])test("Participant document quote · show filename and open the original thread at "+width,async t=>{
 const p=await mount(t,width),url=origin+"/#chat=group%3A1&message=40&file=0";
 await p.evaluate(async body=>{
   fixture.add(1,43,"ana",body);fixture.add(1,44,"kai","Checked.",43);
   await home.refresh();
 },"[QA\\_1.md]("+url+")");
 const quote=p.locator('.ph-main [data-message="44"] button.ph-quote');
 await quote.waitFor();
 assert.equal(await quote.innerText(),"Ana Cruz · QA_1.md");
 assert.equal(await quote.getAttribute("aria-label"),"View thread · Message #43 · Ana Cruz · QA_1.md");
 assert.equal(await quote.locator("a").count(),0);
 await quote.press("Enter");
 assert.equal(await p.locator('.ph-side .ph-original[data-message="43"] .ph-body a').getAttribute("href"),url);
 await noParticipantWrites(p);
});

for(const width of [320,1280])test("Participant passive quote same-context exact thread source "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(async()=>{
   const f=fixture;
   f.add(1,43,"ana","Fictional matching question.");
   f.add(1,44,"kai","Fictional matching reply.",43);
   f.add(1,45,"ana","Fictional matching question.");
   f.add(1,46,"kai","Fictional matching reply.",45);
   f.add(1,47,"kai","Fictional matching reply.",43);
   f.add(1,48,"ana","Fictional matching question.");
   f.add(1,49,"kai","Fictional distinct reply.",48);
   for(const row of f.messages[1])if(row.id>=43)row.created_at=1800000043;
   f.info.channels[0].updated_at++;await home.refresh("chat");
 });
 const panel=p.locator(".ph-main"),row=id=>panel.locator('[data-message="'+id+'"]');
 const before=[];
 for(const id of [44,46,47,49]){
   const article=row(id),quote=article.locator("button.ph-quote");await quote.waitFor();await quote.scrollIntoViewIfNeeded();
   const context=await article.innerText(),caption=await quote.innerText(),ax=(await quote.ariaSnapshot()).split("\n")[0];
   const marker=await article.evaluate(e=>{
     const m=e.querySelector(".ph-quote-source");if(!m)return null;
     const n=m.firstChild,r=document.createRange(),glyph=[];
     for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);
       for(const b of r.getClientRects())if(b.width&&b.height)glyph.push(e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)));}
     return {text:m.textContent,count:glyph.length,all:glyph.every(Boolean)};
   });
   before.push({id,context,caption,ax,marker,exact:await quote.getAttribute("data-post-action")});
 }
 const [a,b,c,d]=before,clean=x=>x.context.replace(/Thread · Message #\d+\n?/u,"");
 const old=await row(44).locator("button.ph-quote").elementHandle();await row(44).locator("button.ph-quote").focus();
 await p.evaluate(async()=>{
   const f=fixture,rows=f.messages[1];rows.splice(rows.findIndex(x=>x.id===46),1);
   f.info.channels[0].updated_at++;await home.refresh("chat");
 });
 await row(46).waitFor({state:"detached"});
 const settled=await panel.locator(".ph-quote-source").allTextContents();
 console.log("PARTICIPANT_PASSIVE_QUOTE_SOURCE",JSON.stringify({width,before,settled}));
 assert.equal(clean(a),clean(b));assert.equal(clean(a),clean(c));assert.notEqual(clean(a),clean(d));
 assert.deepEqual(before.map(x=>x.exact),["ph-quote:43","ph-quote:45","ph-quote:43","ph-quote:48"]);
 assert.ok(before.every(x=>x.ax.includes("View thread · Message #"+x.exact.split(":")[1])));
 assert.equal(a.caption,b.caption);assert.equal(a.caption,c.caption);
 assert.deepEqual([a,b,c].map(x=>x.marker?.text),["Thread · Message #43","Thread · Message #45","Thread · Message #43"]);
 assert.ok([a,b,c].every(x=>x.marker?.count>=16&&x.marker.all));assert.equal(d.marker,null);
 assert.deepEqual(settled,[]);assert.ok(await old.evaluate(e=>e.isConnected&&e===document.activeElement));
 assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&!new URLSearchParams(c.query).has("root"))));
});

for(const [mode,a,b] of [["spelling","Café","Cafe\u0301"],["narrow","This release is ready for the regional review in Rome","This release is ready for the regional review in Paris"]])
test("Participant quote · distinct roots with the same displayed caption · "+mode,async t=>{
  const p=await mount(t,1280);
  await p.evaluate(async([a,b])=>{
    const f=fixture;
    f.add(1,43,"ana",a);f.add(1,44,"kai","Confirmed",43);
    f.add(1,45,"ana",b);f.add(1,46,"kai","Confirmed",45);
    f.add(1,47,"kai","Different reply",45);
    for(const row of f.messages[1])if(row.id>=43)row.created_at=1800000043;
    f.info.channels[0].updated_at++;await home.refresh("chat");
  },[a,b]);
  const main=p.locator(".ph-main"),markers=main.locator(".ph-quote-source");
  const quote=id=>main.locator('[data-message="'+id+'"] button.ph-quote');
  const clipped=el=>el.scrollWidth>el.clientWidth;
  const held=await quote(44).elementHandle();await quote(44).focus();
  if(mode==="narrow"){
    assert.ok(!await held.evaluate(clipped));assert.equal(await markers.count(),0);
    await p.setViewportSize({width:320,height:760});
    assert.ok(await held.evaluate(clipped)&&await quote(46).evaluate(clipped));
  }
  await markers.first().waitFor();
  assert.deepEqual(await markers.allTextContents(),["Thread · Message #43","Thread · Message #45"]);
  assert.ok((await held.textContent()).endsWith(a));assert.ok((await quote(46).textContent()).endsWith(b));
  if(mode==="narrow"){
    await p.setViewportSize({width:1280,height:760});
    await markers.first().waitFor({state:"detached"});
  }
  assert.ok(await held.evaluate(e=>e===document.activeElement));
  assert.ok(await p.evaluate(()=>fixture.calls.every(c=>["channel-list","channel-read"].includes(c.op)&&!new URLSearchParams(c.query).has("root"))));
});

test("Participant thread · revisiting an open root by keyboard remembers the latest action",async t=>{
  const p=await mount(t,1280,"UTC",{mouse:true}),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await p.evaluate(async()=>{
    fixture.add(1,43,"ana","Please check.");
    fixture.add(1,44,"kai","Confirmed.",43);
    fixture.add(1,45,"kai","Confirmed.",43);
    fixture.info.channels[0].updated_at++;await home.refresh("chat");
  });
  const launch=(id,kind)=>main.locator('[data-message="'+id+'"] button.ph-'+kind);
  const back=button(side,"Back"),draft=side.locator("textarea");
  await launch(44,"quote").press("Enter");
  await side.locator('.ph-original[data-message="43"]').waitFor();
  await draft.fill("Keep this reply");
  for(const action of [launch(45,"quote"),launch(45,"reply")]){
    await action.press("Enter");
    assert.ok(await back.evaluate(el=>el===document.activeElement));
    assert.equal(await draft.inputValue(),"Keep this reply");
  }
  await back.press("Enter");await side.waitFor({state:"hidden"});
  assert.ok(await launch(45,"reply").evaluate(el=>el===document.activeElement));
  assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read")
    .map(c=>new URLSearchParams(c.query).get("root")).filter(Boolean)),["43"]);
  await noParticipantWrites(p);
});

// Fictional first-read states only. Count actual native AX status roles in
// the exact notice subtree, without inferring what any screen reader says.
async function participantStatusRoots(p,selector){
 const cdp=await p.context().newCDPSession(p);
 try{
  const {root}=await cdp.send("DOM.getDocument");
  const {nodeId}=await cdp.send("DOM.querySelector",{nodeId:root.nodeId,selector});assert.ok(nodeId,selector);
  const {node}=await cdp.send("DOM.describeNode",{nodeId,depth:-1});
  const ids=new Set(),visit=n=>{ids.add(n.backendNodeId);for(const child of n.children||[])visit(child)};visit(node);
  const {nodes}=await cdp.send("Accessibility.getFullAXTree");
  return {root:node.backendNodeId,roles:nodes.filter(n=>!n.ignored&&ids.has(n.backendDOMNodeId)&&n.role?.value==="status").map(n=>n.backendDOMNodeId)};
 }finally{await cdp.detach();}
}
for(const [width,mode] of [[320,"success"],[1180,"failure"]])
test("Participant first workspace · one native live status root "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC",{passiveDirectory:true});await p.clock.install();
 await p.evaluate(mode=>{home.clear();fixture.calls.length=0;fixture.holdDirectory=true;fixture.directoryError=mode==="failure"?503:null;fixture.pending=home.refresh();},mode);
 await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");
 const sel="#participant-home > .ph-notice",notice=p.locator(sel),samples=[];
 try{
  await notice.getByText("Loading workspace…",{exact:true}).waitFor();samples.push(await participantStatusRoots(p,sel));
  await p.clock.fastForward(2100);await notice.getByText("Still loading workspace…",{exact:true}).waitFor();samples.push(await participantStatusRoots(p,sel));
 }finally{await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pending;});}
 if(mode==="failure"){
  const retry=notice.getByRole("button",{name:"Try again",exact:true});await retry.waitFor();assert.equal(await retry.getAttribute("aria-disabled"),null);
  const settled=await participantStatusRoots(p,sel);assert.deepEqual(settled.roles,[settled.root]);
  await p.evaluate(()=>fixture.directoryError=null);await retry.press("Enter");await retry.waitFor({state:"detached"});
 }else assert.equal(await notice.textContent(),"");
 assert.ok(await p.locator(".ph-space").isVisible());await noParticipantWrites(p);
 console.log("PARTICIPANT_FIRST_STATUS_AX",JSON.stringify({width,mode,samples}));
 assert.ok(samples.every(s=>s.roles.length===1&&s.roles[0]===s.root),JSON.stringify(samples));
});
for(const [width,mode] of [[320,"success"],[1180,"failure"]])
test("Participant first channel · one native live status root "+width+" "+mode,async t=>{
 const p=await mount(t,width,"UTC");await p.clock.install();
 await p.evaluate(mode=>{home.clear();fixture.calls.length=0;fixture.wait=true;delete fixture.release;fixture.channelError=mode==="failure"?503:null;fixture.pending=home.refresh();},mode);
 await p.waitForFunction(()=>typeof fixture.release==="function");
 const sel=".ph-main .ph-chat > .ph-notice",note=p.locator(sel),samples=[];
 try{
  await note.getByText("Loading messages…",{exact:true}).waitFor();samples.push(await participantStatusRoots(p,sel));
  await p.clock.fastForward(2100);await note.getByText("Still loading messages…",{exact:true}).waitFor();samples.push(await participantStatusRoots(p,sel));
 }finally{await p.evaluate(async()=>{fixture.release();await fixture.pending;});}
 if(mode==="failure"){
  const retry=note.getByRole("button",{name:"Try again",exact:true});await retry.waitFor();
  const settled=await participantStatusRoots(p,sel);assert.deepEqual(settled.roles,[settled.root]);
  await p.evaluate(()=>fixture.channelError=null);await retry.press("Enter");await retry.waitFor({state:"detached"});
 }
 await p.locator(".ph-main .ph-feed article").first().waitFor();assert.equal(await note.textContent(),"");await noParticipantWrites(p);
 console.log("PARTICIPANT_FIRST_STATUS_AX",JSON.stringify({width,mode,samples}));
 assert.ok(samples.every(s=>s.roles.length===1&&s.roles[0]===s.root),JSON.stringify(samples));
});

test("Participant thread · wrapping quote references preserve the channel reading position",async t=>{
  const p=await mount(t,1040,"UTC",{mouse:true}),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await p.evaluate(async()=>{
    fixture.info.members.find(m=>m.id==="kai").name="María Fernanda García de la Cruz";
    for(let id=43;id<55;id++)fixture.add(1,id,"ana","Please confirm the revised delivery schedule for the regional meeting in hall "+id);
    for(let id=43;id<55;id++){
      fixture.add(1,id+12,"kai","Confirmed.",id);
      fixture.messages[1].at(-1).created_at=1800000060;
    }
    fixture.info.channels[0].updated_at++;await home.refresh();
  });
  const row=main.locator('article[data-message="59"]'),quote=row.locator("button.ph-quote");
  const markers=main.locator(".ph-quote-source"),back=button(side,"Back");
  const position=()=>row.evaluate(el=>el.getBoundingClientRect().top-el.closest(".ph-feed").getBoundingClientRect().top);
  await quote.focus();
  // Start partway through the reply, with earlier replies above it and room below.
  await row.evaluate(el=>{
    const feed=el.closest(".ph-feed");
    feed.scrollTop+=el.getBoundingClientRect().top-feed.getBoundingClientRect().top+8;
  });
  const before=await position();
  assert.ok(before<0&&before>-10);
  assert.ok(await quote.evaluate(el=>el===document.activeElement&&el.scrollWidth<=el.clientWidth));
  assert.equal(await markers.count(),0);
  await p.keyboard.press("Enter");
  await side.locator('.ph-original[data-message="47"]').waitFor();
  await row.locator(".ph-quote-source").waitFor();
  assert.ok(await back.evaluate(el=>el===document.activeElement));
  assert.ok(await quote.evaluate(el=>el.scrollWidth>el.clientWidth));
  assert.ok(await main.locator('article[data-message="58"] .ph-quote-source').evaluate(el=>
    el.getBoundingClientRect().top>=el.parentElement.querySelector("time").getBoundingClientRect().bottom));
  const narrow=await position();
  assert.ok(Math.abs(narrow-before)<=1,JSON.stringify({before,narrow}));

  // A passive thread read finishing after Back must leave the returned action alone.
  await p.evaluate(()=>{
    fixture.wait=fixture.waitForThread=true;fixture.info.channels[0].updated_at++;
    fixture.pending=home.refresh();
  });
  await p.waitForFunction(()=>!!fixture.release);
  await back.press("Enter");
  await markers.first().waitFor({state:"detached"});
  await p.evaluate(async()=>{fixture.release();await fixture.pending;});
  assert.ok(await side.isHidden());
  assert.ok(await quote.evaluate(el=>el===document.activeElement&&el.scrollWidth<=el.clientWidth));
  const after=await position();
  assert.ok(Math.abs(after-before)<=1,JSON.stringify({before,after}));

  // Reopen from the returned action without resetting the scroll. A small
  // rounding error on each resize must not accumulate over several visits.
  for(let visit=2;visit<=4;visit++){
    await p.keyboard.press("Enter");
    await side.locator('.ph-original[data-message="47"]').waitFor();
    await row.locator(".ph-quote-source").waitFor();
    const open=await position();
    assert.ok(await back.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");
    await markers.first().waitFor({state:"detached"});
    const closed=await position();
    assert.ok(await quote.evaluate(el=>el===document.activeElement));
    assert.ok(Math.abs(open-before)<=1&&Math.abs(closed-before)<=1,JSON.stringify({visit,before,open,closed}));
  }
  await noParticipantWrites(p);
});

for(const width of [320,1180])for(const driver of ["Space","pointer"])test("Member task sibling refresh holds exact native action "+width+" "+driver,async t=>{
 const p=await mount(t,width,undefined,{height:760,mouse:driver==="pointer"}),side=p.locator(".ph-side");
 await p.evaluate(async()=>{
   const first=fixture.info.tasks[0];
   fixture.info.tasks=[first,...Array.from({length:23},(_,i)=>({key:"peer:"+(100+i),title:"Fictional sibling "+i,state:"open",workers:["ana"],links:[]}))];
   await home.refresh();
 });
 await menu(p,width);await p.locator('.ph-sidebar [data-anchor="member:ana"]').press("Enter");
 const pane=side.locator(".ph-content"),row=pane.locator('[data-anchor="task:peer:3"]');
 await row.waitFor();await row.focus();assert.equal(await pane.locator("button[data-anchor]").count(),24);
 await pane.evaluate(e=>{window.memberTaskRows=[...e.querySelectorAll("button[data-anchor]")];fixture.calls.length=0;});
 if(driver==="Space")await p.keyboard.down("Space");
 else {const b=await row.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.down();}
 await p.evaluate(async()=>{fixture.info.tasks.at(-1).title="Updated fictional sibling";await home.refresh();});
 const observed=await pane.evaluate(e=>({kept:memberTaskRows.filter(x=>x.isConnected).length,active:memberTaskRows[0]===document.activeElement,changed:!memberTaskRows.at(-1).isConnected,current:e.querySelectorAll("button[data-anchor]").length}));
 console.log("MEMBER_TASK_SIBLING_HELD",JSON.stringify({width,driver,...observed}));
 if(driver==="Space")await p.keyboard.up("Space");else await p.mouse.up();
 assert.deepEqual(observed,{kept:23,active:true,changed:true,current:24});
 await side.locator(".ph-title").waitFor({state:"visible",timeout:1000});
 assert.equal(await side.locator(".ph-title").textContent(),"Check the release notes");
 assert.equal(await side.locator(".ph-link").getAttribute("data-anchor"),"discussion:1:40");
 await noParticipantWrites(p);
});

for(const width of [320,1180])for(const recovery of ["removed","retry"])for(const driver of ["Space","pointer"])
test("Member task sibling refresh after recovered heading "+width+" "+recovery+" "+driver,async t=>{
 const p=await mount(t,width,undefined,{height:760,mouse:driver==="pointer"}),side=p.locator(".ph-side");
 await p.evaluate(async recovery=>{
   const first=fixture.info.tasks[0];
   fixture.info.tasks=[first,...Array.from({length:recovery==="removed"?24:23},(_,i)=>({key:"peer:"+(100+i),title:"Fictional sibling "+i,state:"open",workers:["ana"],links:[]}))];
   await home.refresh();
 },recovery);
 await menu(p,width);await p.locator('.ph-sidebar [data-anchor="member:ana"]').press("Enter");
 const pane=side.locator(".ph-content"),row=pane.locator('[data-anchor="task:peer:3"]'),heading=side.locator(".ph-heading h2");
 await row.waitFor();
 if(recovery==="removed"){
   const retired=pane.locator('[data-anchor="task:peer:123"]');
   await retired.focus();
   await p.evaluate(async()=>{fixture.info.tasks.pop();await home.refresh();});
   assert.equal(await retired.count(),0);
 }else{
   await row.focus();
   const retry=button(p.locator("#participant-home > .ph-notice"),"Try again");
   await p.evaluate(async()=>{fixture.directoryError=503;await home.refresh();});
   await retry.waitFor();await retry.focus();
   await p.evaluate(()=>{delete fixture.directoryError;});
   await p.keyboard.press("Enter");await retry.waitFor({state:"detached"});
 }
 assert.ok(await heading.evaluate(e=>e===document.activeElement&&e.getAttribute("tabindex")==="-1"));
 const mountedHeading=await heading.elementHandle();
 await row.focus();await row.evaluate(e=>e.scrollIntoView({block:"nearest",behavior:"instant"}));
 assert.equal(await pane.locator("button[data-anchor]").count(),24);
 await pane.evaluate(e=>{window.memberTaskRows=[...e.querySelectorAll("button[data-anchor]")];fixture.calls.length=0;});
 if(driver==="Space")await p.keyboard.down("Space");
 else {const b=await row.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.down();}
 await p.evaluate(async()=>{fixture.info.tasks.at(-1).title="Updated fictional sibling";await home.refresh();});
 const observed=await pane.evaluate(e=>({kept:memberTaskRows.filter(x=>x.isConnected).length,active:memberTaskRows[0]===document.activeElement,changed:!memberTaskRows.at(-1).isConnected,current:e.querySelectorAll("button[data-anchor]").length}));
 console.log("MEMBER_RECOVERED_HEADING_HELD",JSON.stringify({width,recovery,driver,...observed}));
 if(driver==="Space")await p.keyboard.up("Space");else await p.mouse.up();
 assert.deepEqual(observed,{kept:23,active:true,changed:true,current:24});
 await side.locator(".ph-title").waitFor({state:"visible",timeout:1000});
 assert.equal(await side.locator(".ph-title").textContent(),"Check the release notes");
 assert.equal(await side.locator(".ph-link").getAttribute("data-anchor"),"discussion:1:40");
 assert.equal(await mountedHeading.evaluate(e=>e.getAttribute("tabindex")),"-1");
 await noParticipantWrites(p);
});

for(const [width,height] of [[360,640],[820,640],[1180,760]])
test("Public participant directory native retained member allocation "+width,async t=>{
 const names=Array.from({length:64},(_,i)=>(i%2?"Alpha":"Beta")+" Member "+i);
 const p=await mount(t,width,"UTC",{height,passiveDirectory:names});await menu(p,width);
 await p.evaluate(async()=>{fixture.info.members.forEach(m=>m.role="Team contributor");await home.refresh();fixture.calls.length=0;});
 const search=p.getByRole("searchbox");await search.focus();await p.keyboard.insertText("team");
 const members=p.locator('.ph-list [data-anchor^="member:"]');await p.waitForFunction(()=>document.querySelectorAll('.ph-list [data-anchor^="member:"]').length===64);
 await p.evaluate(()=>{window.savedRows=new Map([...document.querySelectorAll('.ph-list [data-anchor^="member:"]')].map(e=>[e.dataset.anchor,e]));window.created=[];const original=document.createElement;document.createElement=function(tag,...args){created.push(tag);return original.call(this,tag,...args)};});
 await p.keyboard.insertText(" alpha");
 const state=await p.evaluate(()=>({count:document.querySelectorAll('.ph-list [data-anchor^="member:"]').length,
  order:[...document.querySelectorAll('.ph-list [data-anchor^="member:"]')].map(e=>e.dataset.anchor),retained:[...document.querySelectorAll('.ph-list [data-anchor^="member:"]')].every(e=>savedRows.get(e.dataset.anchor)===e),created:[...created],
  focused:document.activeElement.matches('input[type="search"]'),caret:[document.activeElement.selectionStart,document.activeElement.selectionEnd]}));
 console.log("PASS312_NATIVE_DIRECTORY_ALLOC",JSON.stringify({width,...state}));
 assert.equal(state.count,32);assert.ok(state.retained&&state.focused);assert.deepEqual(state.caret,[10,10]);
 assert.deepEqual(state.order,Array.from({length:32},(_,i)=>"member:reader-"+(2*i+1)));
 await p.evaluate(async()=>{fixture.info.members[0].name=fixture.info.members[1].name;fixture.info.members[0].role="Other contributor";await home.refresh();});
 const collision=await p.evaluate(()=>{const a=document.querySelector('[data-anchor="member:reader-1"]'),b=document.querySelector('[data-anchor="member:reader-3"]');return {label:a?.getAttribute("aria-label"),changed:a!==savedRows.get("member:reader-1"),sibling:b===savedRows.get("member:reader-3"),count:document.querySelectorAll('.ph-list [data-anchor^="member:"]').length,focus:document.activeElement.matches('input[type="search"]'),caret:[document.activeElement.selectionStart,document.activeElement.selectionEnd]};});
 assert.match(collision.label,/reader-1/);assert.ok(collision.changed&&collision.sibling&&collision.focus);assert.equal(collision.count,32);assert.deepEqual(collision.caret,[10,10]);
 await search.press("Control+a");await p.keyboard.press("Backspace");assert.equal(await members.count(),64);assert.equal(await search.inputValue(),"");assert.ok(await search.evaluate(e=>e===document.activeElement));
 assert.ok(await p.evaluate(()=>fixture.calls.every(x=>x.op==="channel-list")));assert.equal(await p.evaluate(()=>fixture.calls.length),1);
 console.log("PASS312_NATIVE_DIRECTORY_COLLISION",JSON.stringify({width,...collision}));
 assert.deepEqual(state.created,["div","strong","small","span","h3"],"Only the existing profile presentation and section heading are constructed");
});

for(const [width,height] of [[360,640],[820,640],[1180,760]])
test("Public participant task directory native retained row allocation "+width,async t=>{
 const p=await mount(t,width,"UTC",{height,passiveDirectory:["Fictional reader A","Fictional reader B"]});await menu(p,width);
 await p.evaluate(async()=>{fixture.info.tasks=Array.from({length:64},(_,i)=>({key:"task:"+i,title:"Review "+(i%2?"Alpha":"Beta")+" reference "+i,state:"open",workers:["reader-0"],links:[]}));await home.refresh();fixture.calls.length=0;});
 const search=p.getByRole("searchbox");await search.focus();await p.keyboard.insertText("review");
 const rows=p.locator('.ph-list [data-anchor^="task:"]');await p.waitForFunction(()=>document.querySelectorAll('.ph-list [data-anchor^="task:"]').length===64);
 await p.evaluate(()=>{window.savedRows=new Map([...document.querySelectorAll('.ph-list [data-anchor^="task:"]')].map(e=>[e.dataset.anchor,e]));window.created=[];const original=document.createElement;document.createElement=function(tag,...args){created.push(tag);return original.call(this,tag,...args)};});
 await p.keyboard.insertText(" alpha");
 const state=await p.evaluate(()=>({count:document.querySelectorAll('.ph-list [data-anchor^="task:"]').length,
  order:[...document.querySelectorAll('.ph-list [data-anchor^="task:"]')].map(e=>e.dataset.anchor),retained:[...document.querySelectorAll('.ph-list [data-anchor^="task:"]')].every(e=>savedRows.get(e.dataset.anchor)===e),created:[...created],
  focused:document.activeElement.matches('input[type="search"]'),caret:[document.activeElement.selectionStart,document.activeElement.selectionEnd]}));
 console.log("PASS317_NATIVE_TASK_ALLOC",JSON.stringify({width,...state}));
 assert.equal(state.count,32);assert.ok(state.retained&&state.focused);assert.deepEqual(state.caret,[12,12]);assert.deepEqual(state.order,Array.from({length:32},(_,i)=>"task:task:"+(2*i+1)));
 await p.evaluate(async()=>{fixture.info.tasks[1].workers=[...fixture.info.tasks[1].workers];fixture.info.tasks[3].title="Review Alpha revised sibling";fixture.info.tasks[3].workers=["reader-1"];await home.refresh();});
 const changed=await p.evaluate(()=>{const a=document.querySelector('[data-anchor="task:task:1"]'),b=document.querySelector('[data-anchor="task:task:3"]'),c=document.querySelector('[data-anchor="task:task:5"]');return {a:a===savedRows.get("task:task:1"),b:b!==savedRows.get("task:task:3"),c:c===savedRows.get("task:task:5"),text:b.textContent,focus:document.activeElement.matches('input[type="search"]'),caret:[document.activeElement.selectionStart,document.activeElement.selectionEnd]};});
 assert.ok(changed.a&&changed.b&&changed.c&&changed.focus);assert.match(changed.text,/Review Alpha revised sibling.*Fictional reader B/);assert.deepEqual(changed.caret,[12,12]);
 await p.evaluate(async()=>{fixture.info.tasks[3].title=fixture.info.tasks[1].title;await home.refresh();});
 const collision=await p.evaluate(()=>{const a=document.querySelector('[data-anchor="task:task:1"]'),b=document.querySelector('[data-anchor="task:task:3"]'),c=document.querySelector('[data-anchor="task:task:5"]');return {a:a.textContent,b:b.textContent,changed:a!==savedRows.get("task:task:1"),sibling:c===savedRows.get("task:task:5"),count:document.querySelectorAll('.ph-list [data-anchor^="task:"]').length,focus:document.activeElement.matches('input[type="search"]'),caret:[document.activeElement.selectionStart,document.activeElement.selectionEnd]};});
 assert.ok(collision.changed&&collision.sibling&&collision.focus);assert.match(collision.a,/task:1/);assert.match(collision.b,/task:3/);assert.equal(collision.count,32);assert.deepEqual(collision.caret,[12,12]);
 await search.press("Control+a");await p.keyboard.press("Backspace");assert.equal(await rows.count(),0);assert.equal(await search.inputValue(),"");assert.ok(await search.evaluate(e=>e===document.activeElement));assert.ok(await p.locator('[data-anchor="tasks"]').isVisible());
 assert.ok(await p.evaluate(()=>fixture.calls.every(x=>x.op==="channel-list"&&x.body==null)));assert.equal(await p.evaluate(()=>fixture.calls.length),2);
 console.log("PASS317_NATIVE_TASK_COLLISION",JSON.stringify({width,changed,collision}));
 assert.deepEqual(state.created,["div","strong","small","span","h3"],"Only existing profile and section heading are constructed");
});

for(const width of [320,1180])test("Public task discussion · native parked reader survives a sibling at "+width,async t=>{
 const p=await mount(t,width,"UTC",{height:width===320?240:280,mouse:true}),side=p.locator(".ph-side"),pane=side.locator(".ph-content");
 await p.evaluate(async()=>{const task=fixture.info.tasks[0];task.title="Review the fictional release notes and document the current educational planning checklist";task.workers.push("kai");task.links.push({thread:"group:1",id:39});await home.refresh();});
 await menu(p,width);await p.locator('.ph-nav[data-anchor="tasks"]').press("Enter");
 await p.locator('.ph-main [data-anchor="task:peer:3"]').press("Enter");
 await nextAction(p);await nextAction(p);await nextAction(p);
 const link=side.locator('[data-anchor="discussion:1:40"]'),original=await link.elementHandle();
 const placed=()=>link.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),pl=elementPlacement(el),pane=el.parentElement;return {focus:el===document.activeElement&&el.matches(":focus-visible"),visible:pl.visible,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),offset:pane.scrollTop,page:scrollY};});
 const initial=await placed();assert.ok(initial.focus&&initial.visible&&initial.hit,JSON.stringify(initial));
 await pane.evaluate(el=>{window.discussionWheel=[];window.discussionEnd=[];el.addEventListener("wheel",e=>discussionWheel.push([e.isTrusted,e.deltaY]),{capture:true,passive:true});el.addEventListener("scrollend",e=>{if(e.target===el&&discussionWheel.some(([trusted,dy])=>trusted&&dy===-360))discussionEnd.push(el.scrollTop);});});
 const b=await pane.boundingBox();await p.mouse.move(b.x+b.width/2,Math.min((width===320?240:280)-10,b.y+b.height/2));await p.mouse.wheel(0,-360);
 await p.waitForFunction(()=>discussionEnd.length>0);
 const parked=await placed();assert.ok(parked.focus&&!parked.visible&&!parked.hit&&parked.offset<initial.offset,JSON.stringify({initial,parked}));
 await p.evaluate(async()=>{fixture.calls.length=0;window.discussionReveals=[];
   const originalBy=window.scrollBy,originalInto=Element.prototype.scrollIntoView,originalLocal=Element.prototype.scrollBy;
   window.scrollBy=function(...args){discussionReveals.push("page");return originalBy.apply(this,args);};
   Element.prototype.scrollIntoView=function(...args){discussionReveals.push("into");return originalInto.apply(this,args);};
   Element.prototype.scrollBy=function(...args){discussionReveals.push("local");return originalLocal.apply(this,args);};
   try{fixture.info.tasks[0].links.unshift({thread:"group:1",id:41});await home.refresh();}
   finally{window.scrollBy=originalBy;Element.prototype.scrollIntoView=originalInto;Element.prototype.scrollBy=originalLocal;}
 });
 const current=await placed();assert.ok(current.focus&&!current.visible&&!current.hit,JSON.stringify({parked,current}));
 assert.equal(current.offset,parked.offset);assert.equal(current.page,parked.page);assert.deepEqual(await p.evaluate(()=>discussionReveals),[]);
 console.log("PARKED_DISCUSSION",JSON.stringify({width,initial,parked,current}));
 assert.ok(await original.evaluate(el=>el.isConnected&&el===document.activeElement));
 assert.deepEqual(await side.locator(".ph-link").evaluateAll(rows=>rows.map(row=>row.dataset.anchor)),["discussion:1:41","discussion:1:40","discussion:1:39"]);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
 await noParticipantWrites(p);
});
for(const [width,height] of [[360,640],[820,640],[1180,760]])for(const mode of ["member removed from match","task added to match"])
test("Pass333 Integrated mixed local member task result keyboard continuity "+[width,height,mode].join(" "),async t=>{
 const memberCount=10,focusKey="task:peer:107";
 const p=await mount(t,width,"UTC",{height,passiveDirectory:Array.from({length:memberCount},(_,i)=>"Review "+(i%2?"Beta":"Alpha")+" member "+i)});await menu(p,width);await p.emulateMedia({reducedMotion:"reduce"});
 await p.evaluate(async()=>{fixture.info.tasks=Array.from({length:8},(_,i)=>({key:"peer:"+(108-i),updated:1800000000,title:"Review "+(i%2?"Alpha":"Beta")+" note "+i,state:"open",workers:[],links:[]}));await home.refresh();fixture.calls.length=0;});
 const search=p.getByRole("searchbox"),list=p.locator(".ph-list"),members=list.locator("[data-anchor^=member]"),tasks=list.locator("[data-anchor^='task:']"),current=list.locator('[data-anchor="'+focusKey+'"]');
 await search.focus();await p.keyboard.insertText("review");assert.equal(await members.count(),memberCount);assert.equal(await tasks.count(),8);
 await p.evaluate(()=>window.pass333Rows=new Map([...document.querySelectorAll(".ph-list [data-anchor]")].map(e=>[e.dataset.anchor,e])));
 await p.keyboard.insertText(" alpha");assert.equal(await members.count(),memberCount/2);assert.equal(await tasks.count(),4);
 const narrow=await p.evaluate(()=>({kept:[...document.querySelectorAll(".ph-list [data-anchor]")].every(e=>pass333Rows.get(e.dataset.anchor)===e),order:[...document.querySelectorAll(".ph-list [data-anchor]")].map(e=>e.dataset.anchor),selection:[document.activeElement.selectionStart,document.activeElement.selectionEnd],input:document.activeElement.matches('input[type="search"]')}));
 assert.deepEqual(narrow,{kept:true,order:[...Array.from({length:memberCount/2},(_,i)=>"member:reader-"+2*i),"task:peer:107","task:peer:105","task:peer:103","task:peer:101"],selection:[12,12],input:true});
 for(let i=0;i<18&&!await current.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 const sample=()=>current.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),at=elementPlacement(e),r=at.rect;return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:at.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),label:e.textContent,same:e===pass333Rows.get(e.dataset.anchor)};});
 await p.waitForTimeout(250);const geometry=()=>current.evaluate(async e=>{const {elementPlacement,fullyInReader,readerBounds}=await import("/ui.js"),p=e.closest(".ph-list"),at=elementPlacement(e);return {rect:at.rect.toJSON(),clip:at.clip,scroll:p.scrollTop,max:p.scrollHeight-p.clientHeight,reader:readerBounds(p),fullyInReader:fullyInReader(e,p)};});const before=await sample();const shapeBefore=await geometry();console.log("PASS333_PRE",JSON.stringify({width,height,mode,before,shapeBefore}));await p.evaluate(()=>{window.pass333Input=[];for(const type of ["wheel","touchmove","pointerdown","keydown","focusin"])document.querySelector(".ph-list").addEventListener(type,e=>{if(e.isTrusted)pass333Input.push({type,key:e.key||""});},true);});assert.ok(before.focus&&before.keyboard&&before.full&&before.hit&&before.same,JSON.stringify(before));assert.match(before.label,/No listed members/);
 await p.evaluate(async mode=>{if(mode==="member removed from match")fixture.info.members[2].name="Review Beta member three";else fixture.info.tasks.unshift({key:"peer:109",title:"Review Alpha newly listed reference",updated:1800000000,state:"open",workers:[],links:[]});await home.refresh();},mode);
 await p.waitForTimeout(250);const after=await sample();console.log("PASS333_GEOMETRY",JSON.stringify({width,height,mode,before,after,shapeBefore,shapeAfter:await geometry(),input:await p.evaluate(()=>pass333Input)}));assert.deepEqual(await p.evaluate(()=>pass333Input),[]);assert.deepEqual(after,before);assert.equal(await members.count(),mode==="member removed from match"?memberCount/2-1:memberCount/2);assert.equal(await tasks.count(),mode==="member removed from match"?4:5);
 const expected=mode==="member removed from match"?"member:reader-"+(memberCount-2):"task:peer:109";
 if(mode==="task added to match")assert.deepEqual(await tasks.evaluateAll(es=>es.map(e=>e.dataset.anchor)),["task:peer:109","task:peer:107","task:peer:105","task:peer:103","task:peer:101"]);
 await p.keyboard.press("Shift+Tab");assert.ok(await list.locator('[data-anchor="'+expected+'"]').evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));if(mode==="task added to match"){const newest=list.locator('[data-anchor="task:peer:109"]');assert.match(await newest.textContent(),/Review Alpha newly listed reference/);assert.match(await newest.textContent(),/No listed members/);}await p.keyboard.press("Tab");await p.waitForTimeout(250);assert.deepEqual(await sample(),before);
 for(let i=0;i<18&&!await search.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Shift+Tab");
 assert.ok(await search.evaluate(e=>e===document.activeElement));assert.equal(await search.inputValue(),"review alpha");await search.press("Control+a");await p.keyboard.press("Backspace");
 assert.equal(await search.inputValue(),"");assert.equal(await tasks.count(),0);assert.equal(await members.count(),memberCount);assert.ok(await list.locator('[data-anchor="tasks"]').isVisible());
 const calls=await p.evaluate(()=>fixture.calls.map(c=>({op:c.op,body:c.body??null})));assert.deepEqual(calls,[{op:"channel-list",body:null}]);
 console.log("PASS333_MIXED_DIRECTORY",JSON.stringify({width,height,mode,narrow,before,after,expected,calls}));
});

for(const [width,height] of [[360,640],[820,640]])test("Pass333 mixed directory trusted parked task reader survives sibling insertion "+width,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 const p=await mount(t,width,"UTC",{height,mouse:true,passiveDirectory:["Review Alpha member one","Review Beta member two"]});await menu(p,width);await p.emulateMedia({reducedMotion:"reduce"});
 await p.evaluate(async()=>{fixture.info.tasks=Array.from({length:24},(_,i)=>({key:"peer:"+(124-i),updated:1800000000,title:"Review "+(i%2?"Alpha":"Beta")+" note "+i,state:"open",workers:[],links:[]}));await home.refresh();fixture.calls.length=0;});
 const search=p.getByRole("searchbox"),list=p.locator(".ph-list"),current=list.locator('[data-anchor="task:peer:121"]');
 await search.focus();await p.keyboard.insertText("review alpha");
 for(let i=0;i<10&&!await current.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 await current.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));await p.waitForTimeout(250);assert.ok(await current.evaluate(async e=>e===document.activeElement&&(await import("/ui.js")).elementPlacement(e)?.full));
 const exact=await current.elementHandle();
 const g=()=>current.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),a=elementPlacement(e),r=a.rect,port=e.closest(".ph-list");return {focus:e===document.activeElement,full:a.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),top:r.top,bottom:r.bottom,clip:a.clip,scroll:port.scrollTop};});
 const first=await g();await p.evaluate(()=>{window.trustedWheel=0;document.querySelector(".ph-list").addEventListener("wheel",event=>{if(event.isTrusted)trustedWheel++;});});
 await wheelReader(p,list,600);const parked=await g();assert.ok(parked.focus&&!parked.full&&!parked.hit&&parked.bottom<parked.clip.top&&parked.scroll>first.scroll+200,JSON.stringify({first,parked}));
 const marker=await list.evaluate(e=>{const b=e.getBoundingClientRect(),top=b.top+e.clientTop,bottom=top+e.clientHeight;return Array.from(e.querySelectorAll("[data-anchor^='task:']")).map(row=>({key:row.dataset.anchor,top:row.getBoundingClientRect().top,bottom:row.getBoundingClientRect().bottom})).find(r=>r.top>=top&&r.bottom<=bottom);});assert.ok(marker);
 await p.evaluate(async()=>{fixture.info.tasks.unshift({key:"peer:125",title:"Review Alpha newly listed reference",updated:1800000000,state:"open",workers:[],links:[]});await home.refresh();});
 await p.waitForTimeout(250);const after=await g(),currentMarker=await list.locator('[data-anchor="'+marker.key+'"]').evaluate(e=>({top:e.getBoundingClientRect().top,hit:e.contains(document.elementFromPoint(e.getBoundingClientRect().x+e.getBoundingClientRect().width/2,e.getBoundingClientRect().y+e.getBoundingClientRect().height/2))}));
 assert.ok(await p.evaluate(()=>trustedWheel>0));assert.ok(await exact.evaluate(e=>e.isConnected&&document.activeElement===e));assert.ok(after.focus&&!after.full&&!after.hit&&after.bottom<after.clip.top);assert.ok(currentMarker.hit&&Math.abs(currentMarker.top-marker.top)<=1,JSON.stringify({marker,currentMarker}));assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);
 console.log("PASS333_TRUSTED_PARKED",JSON.stringify({width,height,first,parked,after,marker,currentMarker}));
});

// Passive public viewer Tasks cache: lawful positive task IDs and ordered
// public page, no task-detail activation, action, or external requests.
for(const width of [390,1180])test("Pass585 public Tasks actual passive changed-row allocation and reader continuity "+width,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 const p=await mount(t,width,"UTC",{height:640,mouse:true,passiveDirectory:["Ana Cruz","Kai Lee"]});await menu(p,width);await p.emulateMedia({reducedMotion:"reduce"});
 await p.evaluate(async()=>{
  fixture.info.members[0].id="ana";fixture.info.members[1].id="kai";
  const tasks=Array.from({length:41},(_,i)=>({key:"peer:"+(41-i),title:"Public outcome "+(41-i),updated:1800000000,state:"open",workers:[],links:[]}));
  Object.assign(tasks[0],{state:"working",workers:["ana"]});
  fixture.info.tasks=tasks.slice(0,40);fixture.info.before="1800000000:2";fixture.pages={first:{tasks:fixture.info.tasks,before:fixture.info.before},"1800000000:2":{tasks:tasks.slice(40)}};
  await home.refresh();
 });
 await p.locator('[data-anchor="tasks"]').press("Enter");
 const pane=p.locator(".ph-main .ph-content"),rows=pane.locator(":scope > button.ph-task"),selected=pane.locator('[data-anchor="task:peer:41"]');
 await selected.waitFor();assert.equal(await rows.count(),40);assert.match(await selected.innerText(),/Ana Cruz/);
 // Keep a distinct unaffected row focused while the changed first row is
 // outside the reading window. A trusted wheel parks this keyboard visit.
 const focused=pane.locator('[data-anchor="task:peer:38"]');await focused.evaluate(e=>{e.scrollIntoView({block:"center",behavior:"instant"});e.focus({preventScroll:true});});
 const first=await taskGeometry(p,'.ph-main [data-anchor="task:peer:38"]');assert.ok(first.focused&&first.top>=first.paneTop&&first.bottom<=Math.min(first.paneBottom,first.height),JSON.stringify(first));
 await wheelReader(p,pane,420);const parked=await taskGeometry(p,'.ph-main [data-anchor="task:peer:38"]');assert.ok(parked.focused&&parked.bottom<parked.paneTop&&parked.scroll>first.scroll,JSON.stringify({first,parked}));
 const before=await pane.evaluate(el=>{
  const b=el.getBoundingClientRect(),top=Math.max(0,b.top+el.clientTop),bottom=Math.min(innerHeight,b.top+el.clientTop+el.clientHeight);
  const marker=[...el.querySelectorAll(':scope > button.ph-task')].find(e=>{const r=e.getBoundingClientRect();return r.top>=top&&r.bottom<=bottom&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));});
  const title=marker?.querySelector('strong')?.firstChild,s=getSelection();
  if(!title)throw Error('No visible passive title');s.setBaseAndExtent(title,title.length,title,0);
  window.pass585Tasks={pane:el,rows:[...el.children],focus:document.activeElement,marker,title,copied:s.toString(),top:marker.getBoundingClientRect().top};
  return {copied:s.toString(),title:title.data,focus:document.activeElement.dataset.anchor,marker:marker.dataset.anchor,top:marker.getBoundingClientRect().top};
 });
 assert.equal(before.copied,before.title);assert.equal(before.focus,"task:peer:38");
 // Instrument detached constructions, including discarded baseline clones.
 // Count only actual task buttons and their elements in the public pane
 // (never synthetic logs, directory rows, or unrelated portal controls).
 const pulse=mutation=>p.evaluate(async mutation=>{
  const f=fixture;f.calls.length=0;const create=document.createElement,created=[];
  document.createElement=function(...args){const node=create.apply(this,args);created.push(node);return node;};
  try{
   if(mutation==="rename")f.info.members[0].name="Ana Reed";
   await home.refresh();
  }finally{document.createElement=create;}
  const built=created.filter(e=>e.matches?.('button.ph-task')&&e.parentElement?.matches('.ph-content'));
  const saved=window.pass585Tasks,s=getSelection(),current=[...saved.pane.children];
  return {buttons:built.length,rowElements:created.filter(e=>built.some(b=>b===e||b.contains(e))).length,
   samePane:saved.pane===document.querySelector('.ph-main .ph-content'),sameFocus:document.activeElement===saved.focus,
   sameRows:current.map((e,i)=>e===saved.rows[i]),marker:saved.marker.isConnected,offset:saved.marker.getBoundingClientRect().top-saved.top,
   copied:s.toString(),sameTitle:s.anchorNode===saved.title&&s.focusNode===saved.title,backward:s.anchorOffset===saved.title.length&&s.focusOffset===0,
   calls:f.calls.map(c=>c.op)};
 },mutation);
 const equal=await pulse("equal"),changed=await pulse("rename");
 console.log("PASS585_PUBLIC_TASK_ALLOCATION",JSON.stringify({width,first,parked,before,equal,changed}));
 assert.equal(equal.buttons,0);assert.equal(equal.rowElements,0);assert.ok(equal.sameRows.every(Boolean)&&equal.samePane&&equal.sameFocus&&equal.marker&&equal.sameTitle&&equal.backward&&equal.copied===before.copied&&Math.abs(equal.offset)<=1);
 assert.equal(changed.buttons,1);assert.equal(changed.rowElements,4);assert.deepEqual(changed.sameRows,[false,...Array(39).fill(true)]);assert.ok(changed.samePane&&changed.sameFocus&&changed.marker&&changed.sameTitle&&changed.backward&&changed.copied===before.copied&&Math.abs(changed.offset)<=1);
 assert.deepEqual(equal.calls,["channel-list"]);assert.deepEqual(changed.calls,["channel-list"]);assert.match(await selected.innerText(),/Ana Reed/);
 const after=await taskGeometry(p,'.ph-main [data-anchor="task:peer:38"]');assert.ok(after.focused&&after.bottom<after.paneTop,JSON.stringify(after));
 // Current state/reorder/collision use the legal snapshot only. No title
 // mutation: introduce a new positive key with the same authored title.
 await p.evaluate(async()=>{getSelection().removeAllRanges();fixture.calls.length=0;const task=fixture.info.tasks.find(t=>t.key==="peer:39");Object.assign(task,{state:"working",workers:["kai"],updated:1800000001});fixture.info.tasks.sort((a,b)=>b.updated-a.updated||Number(b.key.slice(5))-Number(a.key.slice(5)));await home.refresh();});
 assert.equal(await rows.first().getAttribute("data-anchor"),"task:peer:39");assert.match(await rows.first().innerText(),/Kai Lee/);assert.ok(await focused.evaluate(e=>e===document.activeElement));
 await p.evaluate(async()=>{fixture.calls.length=0;const title=fixture.info.tasks.find(t=>t.key==="peer:40").title;fixture.info.tasks.splice(1,0,{key:"peer:42",title,updated:1800000000,state:"open",workers:[],links:[]});fixture.info.tasks.pop();await home.refresh();});
 assert.equal(await rows.count(),40);assert.match(await pane.locator('[data-anchor="task:peer:42"]').innerText(),/peer:42/);assert.match(await pane.locator('[data-anchor="task:peer:40"]').innerText(),/peer:40/);assert.ok(await focused.evaluate(e=>e===document.activeElement));
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.tasks=[];delete fixture.info.before;fixture.pages=null;await home.refresh();});
 assert.equal(await rows.count(),0);assert.equal(await pane.locator('.ph-empty').textContent(),"No public tasks to show yet.");assert.ok(await p.locator('.ph-main #ph-current').evaluate(e=>e===document.activeElement));assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);await noParticipantWrites(p);
});

for(const width of [390,1180])test("Pass585 public Tasks shared directory helper preserves the current local filter "+width,async t=>{
 const p=await mount(t,width,"UTC",{height:640,mouse:true,passiveDirectory:["Ana Cruz","Kai Lee"]});await menu(p,width);await p.emulateMedia({reducedMotion:"reduce"});
 await p.evaluate(async()=>{fixture.info.members[0].id="ana";fixture.info.members[1].id="kai";fixture.info.tasks=Array.from({length:40},(_,i)=>({key:"peer:"+(41-i),title:"Selected reading "+(i%2?"Beta":"Alpha")+" "+(41-i),updated:1800000000,state:"open",workers:[],links:[]}));Object.assign(fixture.info.tasks[0],{state:"working",workers:["ana"]});delete fixture.info.before;await home.refresh();fixture.calls.length=0;});
 const search=p.getByRole("searchbox"),rows=p.locator('.ph-list button.ph-task');await search.focus();await p.keyboard.insertText("selected reading alpha");await search.evaluate(e=>e.setSelectionRange(9,15,"backward"));
 assert.equal(await rows.count(),20);
 await rows.evaluateAll(nodes=>window.pass585FilterRows=new Map(nodes.map(n=>[n.dataset.anchor,n])));
 const before=await search.evaluate(e=>({value:e.value,selection:[e.selectionStart,e.selectionEnd,e.selectionDirection],focused:e===document.activeElement}));assert.deepEqual(before,{value:"selected reading alpha",selection:[9,15,"backward"],focused:true});
 await p.evaluate(async()=>{fixture.calls.length=0;fixture.info.members[0].name="Ana Reed";await home.refresh();});
 assert.equal(await rows.count(),20);assert.match(await rows.first().innerText(),/Ana Reed/);
 assert.deepEqual(await rows.evaluateAll(nodes=>nodes.map(n=>n===window.pass585FilterRows.get(n.dataset.anchor))),[false,...Array(19).fill(true)]);
 assert.deepEqual(await search.evaluate(e=>({value:e.value,selection:[e.selectionStart,e.selectionEnd,e.selectionDirection],focused:e===document.activeElement})),before);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-list"]);await noParticipantWrites(p);
});


// Passive public task list: native selection must never copy unrelated rows
// after an ordinary ordered read-only snapshot changes one task timestamp.
for(const width of [390,1180])for(const backward of [false,true])
for(const mode of ["one-moved","one-stationary","unchanged-passage","contaminated-passage","changed-endpoint","outside"])
test("Pass593 public Tasks exact selection after reorder "+[width,backward?"backward":"forward",mode].join(" "),async t=>{
 const p=await mount(t,width,"UTC",{height:640,mouse:true,passiveDirectory:["Ana Cruz","Kai Lee"]});await menu(p,width);await p.emulateMedia({reducedMotion:"reduce"});
 await p.evaluate(async()=>{
  fixture.info.members[0].id="ana";fixture.info.members[1].id="kai";
  const rows=Array.from({length:41},(_,i)=>({key:"peer:"+(41-i),title:"Public reading "+(41-i),updated:1800000000,state:"open",workers:[],links:[]}));
  fixture.info.tasks=rows.slice(0,40);fixture.info.before="1800000000:2";fixture.pages={first:{tasks:fixture.info.tasks,before:fixture.info.before},"1800000000:2":{tasks:rows.slice(40)}};await home.refresh();
 });
 await p.locator('[data-anchor="tasks"]').press("Enter");
 const pane=p.locator(".ph-main .ph-content"),rows=pane.locator(":scope > button.ph-task");
 await rows.nth(39).waitFor({state:"attached"});assert.equal(await rows.count(),40);
 const before=await pane.evaluate((el,{backward,mode})=>{
  const find=id=>el.querySelector('[data-anchor="task:peer:'+id+'"]'),focused=find(33),
   ids=mode==="one-moved"?[41,41]:(mode==="one-stationary"||mode==="changed-endpoint")?[36,36]:mode==="unchanged-passage"?[38,37]:[36,34],
   first=find(ids[0]),last=find(ids[1]),start=first.querySelector("strong").firstChild,end=last.querySelector("strong").firstChild,
   selection=getSelection(),outside=el.parentElement.querySelector(".ph-heading h2").firstChild,
   anchorStart=mode==="outside"?outside:start,anchorEnd=mode==="outside"?outside:end;
  first.scrollIntoView({block:"center",behavior:"instant"});focused.focus({preventScroll:true});
  if(backward)selection.setBaseAndExtent(anchorEnd,anchorEnd.length,anchorStart,0);else selection.setBaseAndExtent(anchorStart,0,anchorEnd,anchorEnd.length);
  window.pass593Tasks={el,focused,first,last,start,end,anchor:selection.anchorNode,focus:selection.focusNode,a:selection.anchorOffset,f:selection.focusOffset,copy:selection.toString()};
  return {copy:selection.toString(),exact:selection.anchorNode===(backward?anchorEnd:anchorStart)&&selection.focusNode===(backward?anchorStart:anchorEnd),focused:document.activeElement===focused,collapsed:selection.isCollapsed};
 },{backward,mode});
 assert.ok(before.copy&&before.exact&&before.focused&&!before.collapsed);
 const after=await p.evaluate(async mode=>{
  const old=window.pass593Tasks,records=[],observer=new MutationObserver(r=>records.push(...r));observer.observe(old.el,{childList:true});fixture.calls.length=0;
  const row=fixture.info.tasks.find(t=>t.key==="peer:36");row.updated=1800000001;if(mode==="changed-endpoint"){row.state="working";row.workers=["ana"];}
  fixture.info.tasks.sort((a,b)=>b.updated-a.updated||Number(b.key.slice(5))-Number(a.key.slice(5)));
  await home.refresh();records.push(...observer.takeRecords());observer.disconnect();
  const s=getSelection(),moved=records.some(r=>[...r.removedNodes].includes(old.first)&&[...records].some(q=>[...q.addedNodes].includes(old.first)));
  return {first:old.el.firstElementChild.dataset.anchor,focus:document.activeElement===old.focused,
   rows:old.first.isConnected&&old.last.isConnected&&old.el.contains(old.first)&&old.el.contains(old.last),
   texts:old.first.querySelector("strong").firstChild===old.start&&old.last.querySelector("strong").firstChild===old.end,
   moved,copy:s.toString(),exact:s.anchorNode===old.anchor&&s.focusNode===old.focus&&s.anchorOffset===old.a&&s.focusOffset===old.f,collapsed:s.isCollapsed,calls:fixture.calls.map(c=>c.op)};
 },mode);
 console.log("PASS593_PUBLIC_TASKS_SELECTION",JSON.stringify({width,backward,mode,before,after}));
 assert.equal(after.first,"task:peer:36");assert.ok(after.focus);if(mode==="changed-endpoint")assert.ok(!after.rows);else assert.ok(after.rows&&after.texts);assert.deepEqual(after.calls,["channel-list"]);await noParticipantWrites(p);
 if(mode==="one-moved")assert.ok(after.moved);
 if(mode==="one-stationary")assert.ok(!after.moved);
 if(mode==="contaminated-passage"||mode==="changed-endpoint"){assert.ok(after.collapsed);assert.equal(after.copy,"");}
 else{assert.ok(after.exact&&!after.collapsed);assert.equal(after.copy,before.copy);}
});

// Peer-shaped passive public Tasks reader controls. Positive keys, fixed
// authored titles and ordered read-only timestamps; no task operation.
for(const width of [390,1180])for(const backward of [false,true])
for(const mode of ["moved peer31","span peer31 to29","search insert33","focused sibling repair","local heading","newer selection",...(width===390?["local Close"]:[])])
test("Pass593 public Tasks local passage repair "+[width,backward?"backward":"forward",mode].join(" "),async t=>{
 const p=await mount(t,width,"UTC",{height:640,mouse:true,passiveDirectory:["Ana Cruz","Kai Lee"]});await menu(p,width);await p.emulateMedia({reducedMotion:"reduce"});
 const searchMode=mode==="search insert33"||mode==="local Close";
 await p.evaluate(async ({mode})=>{
  fixture.info.members[0].id="ana";fixture.info.members[1].id="kai";
  const row=(id,updated=1800000000)=>({key:"peer:"+id,title:"Public reading "+id,updated,state:"open",workers:[],links:[]});
  fixture.info.tasks=mode==="search insert33"?[row(32,1800000002),row(31)]:[34,33,32,31,30,29].map(id=>row(id));
  if(mode==="focused sibling repair")Object.assign(fixture.info.tasks[0],{state:"working",workers:["ana"]});
  delete fixture.info.before;fixture.pages=null;await home.refresh();fixture.calls.length=0;
 },{mode});
 const search=p.getByRole("searchbox");
 if(searchMode){await search.focus();await p.keyboard.insertText("Public reading");}
 else await p.locator('[data-anchor="tasks"]').press("Enter");
 const pane=p.locator(searchMode?".ph-list":".ph-main .ph-content"),row=id=>pane.locator('[data-anchor="task:peer:'+id+'"]');await row(31).waitFor();
 const expected=mode==="search insert33"?[32,31]:[34,33,32,31,30,29],rows=pane.locator(":scope > button.ph-task");
 assert.deepEqual(await rows.evaluateAll(els=>els.map(e=>Number(e.dataset.anchor.slice(10)))),expected);
 const focusTarget=mode==="search insert33"?search:mode==="local Close"?p.getByRole("button",{name:"Back to workspace",exact:true}):
  mode==="local heading"?p.locator(".ph-main #ph-current"):row(34);
 if(mode==="local heading")await focusTarget.evaluate(e=>e.tabIndex=-1);
 await focusTarget.focus();if(mode==="search insert33"){
  await search.evaluate(e=>e.setSelectionRange(2,5,"backward"));
  assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Public reading",2,5,"backward"]);
 }
 const exactFocus=await focusTarget.elementHandle();assert.ok(exactFocus&&await exactFocus.evaluate(e=>e===document.activeElement));
 const [a,b]=mode==="span peer31 to29"?[31,29]:["search insert33","focused sibling repair"].includes(mode)?[32,31]:[31,31];
 const select=async(a,b)=>pane.evaluate((el,{a,b,backward,searchMode})=>{
  const find=id=>el.querySelector('[data-anchor="task:peer:'+id+'"]'),first=find(a),last=find(b),start=first.querySelector("strong").firstChild,end=last.querySelector("strong").firstChild,s=getSelection();
  if(backward)s.setBaseAndExtent(end,end.length,start,0);else s.setBaseAndExtent(start,0,end,end.length);
  const input=document.querySelector('.ph-sidebar input[type="search"]');
  window.pass593LocalPassage={el,first,last,start,end,anchor:s.anchorNode,a:s.anchorOffset,focus:s.focusNode,f:s.focusOffset,copy:s.toString()};
  return {copy:s.toString(),exact:s.anchorNode===(backward?end:start)&&s.focusNode===(backward?start:end),offsets:[s.anchorOffset,s.focusOffset],
   collapsed:s.isCollapsed,range:s.rangeCount,active:document.activeElement?.dataset.anchor||document.activeElement?.id||document.activeElement?.getAttribute("aria-label"),
   caret:searchMode&&input?[input.value,input.selectionStart,input.selectionEnd,input.selectionDirection]:null};
 },{a,b,backward,searchMode});
 let before=await select(a,b);assert.ok(before.copy&&before.exact&&before.range===1&&!before.collapsed,JSON.stringify(before));
 assert.ok(await exactFocus.evaluate(e=>e===document.activeElement));
 if(mode==="search insert33"){
  // Creating a native document Range can itself collapse an input range.
  // Preserve the actual post-Range caret through the accepted read instead.
  assert.equal(before.caret?.[0],"Public reading");
  assert.ok(Number.isInteger(before.caret[1])&&Number.isInteger(before.caret[2])&&before.caret[1]>=0&&before.caret[2]>=before.caret[1]&&before.caret[2]<=before.caret[0].length&&["forward","backward","none"].includes(before.caret[3]),JSON.stringify(before));
 }
 if(mode==="span peer31 to29")assert.ok(before.copy.includes("Public reading 30"),before.copy);
 let newest=exactFocus;
 if(mode==="newer selection"){
  await p.evaluate(()=>{fixture.info.tasks.find(t=>t.key==="peer:31").updated=1800000001;fixture.info.tasks.sort((a,b)=>b.updated-a.updated||Number(b.key.slice(5))-Number(a.key.slice(5)));fixture.holdDirectory=true;fixture.pass593Pending=home.refresh();});
  await p.waitForFunction(()=>typeof fixture.releaseDirectory==="function");await row(33).focus();newest=await row(33).elementHandle();before=await select(32,32);
  assert.ok(before.copy==="Public reading 32"&&before.exact&&!before.collapsed);assert.ok(await newest.evaluate(e=>e===document.activeElement));
  await p.evaluate(async()=>{fixture.releaseDirectory();await fixture.pass593Pending;});
 }else await p.evaluate(async mode=>{
  if(mode==="search insert33")fixture.info.tasks.splice(1,0,{key:"peer:33",title:"Public reading 33",updated:1800000001,state:"open",workers:[],links:[]});
  else if(mode==="focused sibling repair")fixture.info.members[0].name="Ana Reed";
  else {fixture.info.tasks.find(t=>t.key==="peer:31").updated=1800000001;fixture.info.tasks.sort((a,b)=>b.updated-a.updated||Number(b.key.slice(5))-Number(a.key.slice(5)));}
  await home.refresh();
 },mode);
 const after=await pane.evaluate((el,searchMode)=>{const old=pass593LocalPassage,s=getSelection(),input=document.querySelector('.ph-sidebar input[type="search"]');return {
  order:[...el.querySelectorAll(":scope > button.ph-task")].map(e=>Number(e.dataset.anchor.slice(10))),copy:s.toString(),range:s.rangeCount,collapsed:s.isCollapsed,
  exact:s.anchorNode===old.anchor&&s.focusNode===old.focus&&s.anchorOffset===old.a&&s.focusOffset===old.f,
  rows:old.first.isConnected&&old.last.isConnected,texts:old.start.isConnected&&old.end.isConnected&&old.first.querySelector("strong").firstChild===old.start&&old.last.querySelector("strong").firstChild===old.end,
  caret:searchMode&&input?[input.value,input.selectionStart,input.selectionEnd,input.selectionDirection]:null,calls:fixture.calls.map(c=>c.op)};},searchMode);
 const focused=mode==="focused sibling repair"?await row(34).evaluate(e=>e===document.activeElement&&e.textContent.includes("Ana Reed")):await newest.evaluate(e=>e.isConnected&&e===document.activeElement);
 const oldStill=await exactFocus.evaluate(e=>e.isConnected);console.log("PASS593_TASK_LOCAL_PASSAGE",JSON.stringify({width,backward,mode,before,after,focused,oldStill}));
 assert.deepEqual(after.order,mode==="search insert33"?[32,33,31]:mode==="focused sibling repair"?expected:[31,34,33,32,30,29]);
 assert.ok(focused&&after.rows&&after.texts,JSON.stringify({after,focused}));if(mode==="focused sibling repair")assert.ok(!oldStill);
 assert.deepEqual(after.calls,["channel-list"]);await noParticipantWrites(p);
 if(mode==="search insert33"){
  assert.deepEqual(after.caret.slice(0,3),before.caret.slice(0,3));
  // A collapsed native caret has no selected direction. Clearing a backward
  // document Range can canonicalize that caret to forward; preserve the
  // actual endpoints and require exact direction for a real input range.
  if(before.caret[1]!==before.caret[2])assert.equal(after.caret[3],before.caret[3]);
  else assert.equal(after.caret[1],after.caret[2]);
 }
 if(["span peer31 to29","search insert33"].includes(mode))assert.ok(after.collapsed&&after.copy==="",JSON.stringify(after));
 else assert.ok(after.range===1&&!after.collapsed&&after.exact&&after.copy===before.copy,JSON.stringify(after));
});

async function participantFile(t,width,bytes){
 const p=await mount(t,width);
 if(!bytes){bytes=Buffer.alloc(256*1024+11,65);Buffer.from("<script>inert</script>").copy(bytes);}
 const file={slot:0,filename:"review.json",mime:"application/json",size:bytes.length,sha256:require("node:crypto").createHash("sha256").update(bytes).digest("hex")};
 const split=data=>[data.subarray(0,256*1024).toString("base64"),data.subarray(256*1024).toString("base64")];
 await p.evaluate(async({file,parts,bad})=>{
   fixture.add(1,43,"kai","The result is attached.");
   fixture.messages[1].at(-1).files=[file];
   fixture.fileParts=parts;fixture.badFileParts=bad;fixture.info.channels[0].updated_at++;
   await home.refresh("chat");
 },{file,parts:split(bytes),bad:split(Buffer.alloc(bytes.length,66))});
 const control=p.locator('.ph-main [data-message="43"] .ph-document');await control.waitFor();
 const requests=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-file").map(c=>c.body));
 const read=async download=>{assert.equal(download.suggestedFilename(),file.filename);const parts=[];
   for await(const part of await download.createReadStream())parts.push(part);assert.deepEqual(Buffer.concat(parts),bytes);};
 return {p,file,control,requests,read};
}
for(const width of [320,1180])test("Participant files · long single-line JSON paints and pages without changing the text "+width,async t=>{
 const json=JSON.stringify("A".repeat(256*1024+9));
 const {p}=await participantFile(t,width,Buffer.from(json));
 const open=p.locator('.ph-main [data-message="43"] .document-open');
 await open.press("Enter");
 const text=p.locator("#document-text"),more=p.locator("#document-more");
 for(const end of [128*1024,256*1024,json.length]){
   await p.waitForFunction(size=>document.querySelector("#document-text").textContent.length===size,end);
   assert.equal(await text.textContent(),json.slice(0,end));
   assert.ok(await text.evaluate(async el=>{
     await new Promise(requestAnimationFrame);
     const pane=el.parentElement;
     return el.clientHeight>0&&pane.scrollWidth<=pane.clientWidth+1;
   }));
   if(end<json.length)await more.press("Enter");
 }
 assert.ok(await more.isHidden());
 assert.ok(await text.evaluate(el=>el.parentElement===document.activeElement));
 await p.keyboard.press("Escape");
 assert.equal(await text.textContent(),"");assert.ok(await open.evaluate(e=>e===document.activeElement));
});

test("Participant files · malformed last page leaves the earlier text keyboard accessible",async t=>{
 const prefix="Read this line.\n".repeat(16384);
 const bytes=Buffer.concat([Buffer.from(prefix),Buffer.from([255])]);
 const {p}=await participantFile(t,320,bytes);
 const open=p.locator('.ph-main [data-message="43"] .document-open');
 await open.press("Enter");
 const text=p.locator("#document-text"),more=p.locator("#document-more");
 await more.waitFor();
 assert.equal(await text.textContent(),prefix.slice(0,128*1024));
 await more.press("Enter");
 await p.waitForFunction(n=>document.querySelector("#document-text").textContent.length===n,prefix.length);
 await more.press("Enter");await more.waitFor({state:"hidden"});
 assert.match(await p.locator("#document-status").textContent(),/isn’t valid UTF-8 text/);
 assert.equal(await text.textContent(),prefix);
 const top=await text.evaluate(el=>el.parentElement.scrollTop);
 assert.ok(await text.evaluate(el=>el.parentElement===document.activeElement));
 await p.keyboard.press("PageUp");
 await p.waitForFunction(y=>document.querySelector("#document-text").parentElement.scrollTop<y,top);
 await p.keyboard.press("Escape");assert.ok(await open.evaluate(el=>el===document.activeElement));
});

for(const width of [320,1180])test("Participant files · exact inert download, retry and native target at "+width,async t=>{
 const {p,file,control,requests,read}=await participantFile(t,width);
 const row=control.locator("..");
 assert.equal(await row.locator(".ph-file-name").textContent(),file.filename);
 assert.equal(await row.locator(".ph-file-size").innerText(),"257 KiB · JSON");
 assert.ok(await row.locator(".ph-file-size").evaluate(e=>e.clientHeight>0&&e.scrollWidth<=e.clientWidth+1));
 assert.equal(await control.getAttribute("aria-label"),"Download "+file.filename+" · 257 KiB · application/json · Message #43 · file 1");
 await control.scrollIntoViewIfNeeded();await control.focus();
 assert.ok(await control.evaluate(e=>{const r=e.getBoundingClientRect();return e===document.activeElement&&r.height>=44&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
 assert.deepEqual(await requests(),[]);
 await p.evaluate(()=>fixture.fileCorrupt=true);await control.press("Enter");
 await row.getByText("Try again",{exact:true}).waitFor();
 assert.deepEqual((await requests()).map(c=>c.part),[0,1]);
 await p.evaluate(()=>fixture.fileCorrupt=false);
 const done=p.waitForEvent("download");await control.press("Enter");await read(await done);
 assert.deepEqual((await requests()).map(c=>[c.group_id,c.event,c.slot,c.part,c.sha256]),[0,1,0,1].map(part=>[1,43,0,part,file.sha256]));
 assert.ok(await control.evaluate(e=>e===document.activeElement));
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>!["channel-list","channel-read","channel-file"].includes(c.op))),[]);
});
for(const width of [320,1180])test("Participant files · current stay or message disappearance cancels a pending download at "+width,async t=>{
 const {p,control,requests}=await participantFile(t,width),downloads=[];
 p.on("download",d=>downloads.push(d));
 await p.evaluate(()=>fixture.fileDelay=true);await control.press("Enter");
 await p.waitForFunction(()=>typeof fixture.finishFile==="function");
 try{
   await p.evaluate(async()=>{
     fixture.info.channels[0].revision++;
     fixture.messages[1].find(m=>m.id===43).files=[];
     fixture.info.channels[0].updated_at++;
     await home.refresh("chat");
   });
   await control.waitFor({state:"detached"});
 }finally{await p.evaluate(()=>fixture.finishFile());}
 await p.waitForTimeout(120);
 assert.deepEqual((await requests()).map(c=>c.part),[0]);assert.deepEqual(downloads,[]);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>!["channel-list","channel-read","channel-file"].includes(c.op))),[]);
});
for(const width of [320,1180])test("Participant files · exact authority refusal is not a download or automatic retry at "+width,async t=>{
 const {p,control,requests}=await participantFile(t,width),downloads=[];
 p.on("download",d=>downloads.push(d));await p.evaluate(()=>fixture.fileError=409);
 await control.press("Enter");await control.locator("..").getByText("File unavailable",{exact:true}).waitFor();
 assert.equal(await control.getAttribute("aria-disabled"),"true");
 await control.press("Enter");await p.waitForTimeout(120);
 assert.deepEqual((await requests()).map(c=>c.part),[0]);assert.deepEqual(downloads,[]);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>!["channel-list","channel-read","channel-file"].includes(c.op))),[]);
});

for(const width of [320,1180])test("Participant files · thread root keeps the exact same file source at "+width,async t=>{
 const {p,requests,read}=await participantFile(t,width);
 await p.evaluate(async()=>{fixture.add(1,44,"ana","I can check the attached result.",43);await home.refresh("chat");});
 const row=p.locator('.ph-main [data-message="43"]');await row.locator(".ph-reply").press("Enter");
 const file=p.locator('.ph-side [data-message="43"] .ph-document');await file.waitFor();
 assert.deepEqual(await requests(),[]);
 const done=p.waitForEvent("download");await file.press("Enter");await read(await done);
 assert.deepEqual((await requests()).map(c=>[c.event,c.slot,c.part]),[[43,0,0],[43,0,1]]);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>!["channel-list","channel-read","channel-file"].includes(c.op))),[]);
});

async function participantDraftFiles(t,width,thread=false){
 const p=await mount(t,width),scope=thread?p.locator(".ph-side"):p.locator(".ph-main");
 if(thread)await p.locator('.ph-main [data-message="40"] .ph-reply').press("Enter");
 const draft=scope.locator("textarea"),picker=scope.locator(".document-picker"),send=button(scope,"Send message");
 await draft.waitFor();
 const uploads=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-upload").map(c=>c.body));
 const posts=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
 return {p,scope,draft,picker,send,uploads,posts};
}
for(const thread of [false,true])for(const dir of ["ltr","rtl"])
test("Participant file drafts · reveal only newly added attachments "+dir+" "+thread,async t=>{
  const {p,scope,picker,draft,uploads,posts}=await participantDraftFiles(t,320,thread);
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  await draft.fill("Keep these notes");await draft.evaluate(e=>e.setSelectionRange(1,4));
  const file=name=>({name,mimeType:"text/plain",buffer:Buffer.from("Project notes")});
  await picker.setInputFiles(["Review checklist for Thursday.txt","Notes from the team.txt","Schedule.txt"].map(file));
  const strip=scope.locator(".document-draft-files");
  const full=()=>strip.evaluate(el=>{
    const box=el.getBoundingClientRect(),chip=el.lastElementChild.getBoundingClientRect();
    return el.scrollWidth>el.clientWidth&&Math.abs(chip.left-box.left)<=1&&Math.abs(chip.right-box.right)<=1;
  });
  assert.ok(await full());
  await strip.evaluate(el=>el.scrollLeft=0);await p.evaluate(()=>home.refresh());
  assert.ok(await strip.evaluate(el=>Math.abs(el.scrollLeft)<1));
  await picker.setInputFiles(file("Final notes.txt"));assert.ok(await full());
  assert.deepEqual(await draft.evaluate(e=>[e===document.activeElement,e.value,e.selectionStart,e.selectionEnd]),
    [true,"Keep these notes",1,4]);
  assert.deepEqual(await uploads(),[]);assert.deepEqual(await posts(),[]);
});

for(const width of [320,1180])for(const thread of [false,true])
test("Participant file drafts · file-only exact upload and unknown post retry "+width+" "+thread,async t=>{
 const {p,scope,picker,send,uploads,posts}=await participantDraftFiles(t,width,thread),bytes=Buffer.alloc(256*1024+11,71);
 await picker.setInputFiles({name:"result.json",mimeType:"application/json",buffer:bytes});
 const chip=scope.locator(".document-thumb");await chip.waitFor();
 assert.equal(await chip.locator(".document-name").textContent(),"result.json");assert.deepEqual(await uploads(),[]);
 await p.evaluate(()=>fixture.lost=true);await send.press("Enter");await button(scope,"Retry same message").waitFor();
 const staged=await uploads(),first=await posts();
 assert.equal(staged.length,2);assert.equal(first.length,1);assert.equal(first[0].body,"File attached.");assert.ok(!("mentions" in first[0]));
 assert.equal(first[0].group_id,1);assert.equal(first[0].reply_to,thread?40:undefined);
 assert.deepEqual(first[0].files,[staged[0].id]);assert.equal(staged[0].filename,"result.json");
 assert.equal(staged[0].sha256,require("node:crypto").createHash("sha256").update(bytes).digest("hex"));
 assert.deepEqual(Buffer.concat(staged.map(x=>Buffer.from(x.data,"base64"))),bytes);
 assert.ok(!("preview" in staged[0]));assert.ok(await chip.locator(".remove").isDisabled());
 await button(scope,"Retry same message").press("Enter");await chip.waitFor({state:"detached"});
 assert.deepEqual(await uploads(),staged);assert.deepEqual(await posts(),[first[0],first[0]]);
});
for(const width of [320,1180])test("Participant file drafts · upload-only failure preserves draft and exact retry "+width,async t=>{
 const {p,scope,draft,picker,send,uploads,posts}=await participantDraftFiles(t,width);
 await draft.fill("Keep the text");await picker.setInputFiles({name:"note.txt",mimeType:"text/plain",buffer:Buffer.from("exact")});
 await p.evaluate(()=>fixture.failUpload=true);await send.press("Enter");
 await scope.getByText("Upload receipt unavailable",{exact:true}).waitFor();
 assert.equal(await draft.inputValue(),"Keep the text");assert.ok(await scope.locator(".document-thumb").isVisible());
 assert.deepEqual(await posts(),[]);const before=await uploads();assert.equal(before.length,1);
 await send.press("Enter");await scope.locator(".document-thumb").waitFor({state:"detached"});
 assert.deepEqual(await uploads(),[before[0],before[0]]);assert.deepEqual((await posts())[0].files,[before[0].id]);
});
test("Participant file drafts · expired partial upload restarts on explicit send",async t=>{
 const {p,scope,picker,send,uploads,posts}=await participantDraftFiles(t,1180);
 await picker.setInputFiles({name:"stage.txt",mimeType:"text/plain",buffer:Buffer.alloc(256*1024+7,71)});
 await p.evaluate(()=>fixture.expirePart=1);await send.press("Enter");
 await scope.getByText("Upload expired",{exact:true}).waitFor();
 const before=await uploads();assert.deepEqual(before.map(x=>x.part),[0,1]);assert.deepEqual(await posts(),[]);
 await send.press("Enter");await scope.locator(".document-thumb").waitFor({state:"detached"});
 assert.deepEqual(await uploads(),[...before,...before]);
 const sent=await posts();assert.equal(sent.length,1);assert.deepEqual(sent[0].files,[before[0].id]);
});
for(const width of [320,1180])test("Participant file drafts · changed recipients during upload requires ordinary review "+width,async t=>{
 const {p,scope,picker,send,uploads,posts}=await participantDraftFiles(t,width),bytes=Buffer.alloc(256*1024+7,72);
 await picker.setInputFiles({name:"report.pdf",mimeType:"application/pdf",buffer:bytes});
 await p.evaluate(()=>fixture.holdUpload=true);await send.press("Enter");
 await p.waitForFunction(()=>typeof fixture.finishUpload==="function");
 try{
   await p.evaluate(async()=>{fixture.info.channels[0].revision++;fixture.people.push(fixture.joined);await home.refresh("chat");});
 }finally{await p.evaluate(()=>fixture.finishUpload());}
 const approve=await reviewRecipients(scope);assert.deepEqual(await posts(),[]);assert.equal((await uploads()).length,1);
 assert.ok(await scope.locator(".document-thumb").isVisible());await approve.press("Enter");
 await send.press("Enter");await scope.locator(".document-thumb").waitFor({state:"detached"});
 const staged=await uploads(),actual=await posts();
 assert.equal(staged.length,2);assert.deepEqual(staged.map(u=>u.part),[0,1]);assert.equal(staged[0].id,staged[1].id);
 assert.equal(actual.length,1);assert.deepEqual(actual[0].files,[staged[0].id]);assert.equal(actual[0].revision,3);
});
for(const width of [320,1180])test("Participant file drafts · editing and removing a paste preserves the caption "+width,async t=>{
 const {p,scope,draft,uploads,posts}=await participantDraftFiles(t,width);
 const clip="z".repeat(1000);
 await draft.fill("a".repeat(300));
 await draft.evaluate(e=>e.setSelectionRange(e.value.length,e.value.length));
 // Actual native copy/paste uses the local browser clipboard only.
 await p.evaluate(clip=>{
   const source=document.createElement("textarea");source.id="participant-copy-source";source.value=clip;
   Object.assign(source.style,{position:"fixed",left:"0",top:"0",opacity:"0",width:"1px",height:"1px"});
   document.body.append(source);source.focus();source.select();
   window.participantPaste=null;document.querySelector(".ph-main textarea").addEventListener("paste",e=>{window.participantPaste={trusted:e.isTrusted,value:e.clipboardData.getData("text/plain"),prevented:e.defaultPrevented};},{once:true});
 },clip);
 await p.keyboard.press("Control+c");await p.evaluate(()=>document.getElementById("participant-copy-source").remove());
 await draft.focus();await p.keyboard.press("Control+v");
 await p.waitForFunction(()=>window.participantPaste!==null);
 assert.deepEqual(await p.evaluate(()=>window.participantPaste),{trusted:true,value:clip,prevented:true});
 assert.equal(await draft.inputValue(),"a".repeat(300));
 const chip=scope.locator(".document-thumb");await chip.waitFor();
 await draft.fill("prefix");await draft.evaluate(e=>e.setSelectionRange(0,3,"backward"));
 const edit=chip.getByRole("button",{name:/^Edit Pasted text/});
 await edit.press("Enter");const editor=p.locator("#document-editor");
 assert.equal(await editor.inputValue(),clip);await editor.fill("Shorter");
 await p.locator("#document-save").click();await editor.waitFor({state:"hidden"});
 assert.equal(await draft.inputValue(),"prefix");
 assert.equal(await chip.locator("button").count(),2);
 assert.equal(await chip.locator(".document-size").textContent(),"7 B · text/plain");
 const frame=await chip.evaluate(el=>{
   const visible=[...el.querySelectorAll(".document-name,.document-size")].every(part=>
     part.clientHeight>0&&part.scrollWidth<=part.clientWidth+1&&part.scrollHeight<=part.clientHeight+1);
   const r=el.getBoundingClientRect(),x=el.querySelector(".remove"),area=x.getBoundingClientRect();
   const icon=area.width-2*parseFloat(getComputedStyle(x).borderLeftWidth);
   return {visible,height:r.height,width:area.width,hit:area.height,icon};
 });
 assert.ok(frame.visible&&frame.height>=44&&frame.height<=48&&frame.width>=44&&frame.hit>=44&&frame.icon===24,JSON.stringify(frame));
 await edit.press("Enter");assert.equal(await editor.inputValue(),"Shorter");await editor.press("Escape");
 const remove=chip.getByRole("button",{name:/^Remove Pasted text/});
 p.once("dialog",dialog=>dialog.dismiss());await remove.press("Enter");
 await edit.press("Enter");assert.equal(await editor.inputValue(),"Shorter");await editor.press("Escape");
 p.once("dialog",dialog=>dialog.accept());await remove.press("Enter");
 await chip.waitFor({state:"detached"});assert.equal(await draft.inputValue(),"prefix");
 assert.deepEqual(await uploads(),[]);assert.deepEqual(await posts(),[]);
});

async function openParticipantPaste(draft,scope){
 await draft.evaluate(el=>{
   const clip=new DataTransfer();clip.setData("text/plain","z".repeat(1500));
   el.dispatchEvent(new ClipboardEvent("paste",{clipboardData:clip,bubbles:true,cancelable:true}));
 });
 await scope.locator(".document-thumb .document-open").click();
}

test("Participant file drafts · enlarged Save stays reachable when the keyboard reduces height",async t=>{
 const {p,scope,draft}=await participantDraftFiles(t,320);
 await openParticipantPaste(draft,scope);
 const editor=p.locator("#document-editor");await editor.fill("Edited on a phone");
 const failures=[];
 for(const width of [240,320,390,568,1180])for(const height of [180,260,300,760]){
   await p.setViewportSize({width,height});
   failures.push(...await p.evaluate(()=>{
     const root=document.documentElement,dialog=document.querySelector("#document-reader");
     const save=dialog.querySelector("#document-save"),close=dialog.querySelector(".icon");
     const failed=[];
     for(const scale of [1,2,3])for(const dir of ["ltr","rtl"]){
       root.dir=dir;root.style.fontSize=15*scale+"px";
       const visible=el=>{
         const r=el.getBoundingClientRect(),a=dialog.getBoundingClientRect();
         return r.width>=44&&r.height>=44&&r.left>=a.left&&r.right<=a.right&&r.top>=a.top&&r.bottom<=a.bottom&&
           el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
       };
       const glyph=document.createRange();glyph.selectNodeContents(save);
       const line=glyph.getBoundingClientRect(),button=save.getBoundingClientRect();
       const body=dialog.querySelector("section").clientHeight;
       if(!visible(save)||!visible(close)||glyph.getClientRects().length!==1||
          line.width>button.width+1||body<44||dialog.scrollWidth>dialog.clientWidth+1)
         failed.push([innerWidth,innerHeight,scale,dir,button.width,button.height,body]);
     }
     root.dir="ltr";root.style.fontSize="";
     return failed;
   }));
 }
 assert.deepEqual(failures,[]);
 await p.setViewportSize({width:320,height:180});
 await p.evaluate(()=>document.documentElement.style.fontSize="45px");
 await p.locator("#document-save").press("Enter");
 await editor.waitFor({state:"hidden"});
 assert.equal(await scope.locator(".document-size").textContent(),"17 B · text/plain");
});

for(const width of [320,1180])for(const thread of [false,true])
test("Participant file drafts · roster change keeps the open paste private "+width+" "+thread,async t=>{
 const {p,scope,draft,uploads,posts}=await participantDraftFiles(t,width,thread);
 const chip=scope.locator(".document-thumb"),editor=p.locator("#document-editor");
 await draft.fill("Here are my notes.");
 await openParticipantPaste(draft,scope);await editor.fill("My unfinished edit");
 await editor.evaluate(el=>el.setSelectionRange(3,13,"backward"));
 p.once("dialog",d=>d.dismiss());await editor.press("Escape");assert.ok(await editor.isVisible());
 await p.evaluate(async()=>{fixture.info.channels[0].revision++;fixture.people.push(fixture.joined);await home.refresh("chat");});
 await chip.waitFor();
 assert.ok(await editor.isVisible(),"A membership refresh closed the local edit");
 assert.deepEqual(await editor.evaluate(e=>[e.value,e===document.activeElement,e.selectionStart,e.selectionEnd,e.selectionDirection]),
   ["My unfinished edit",true,3,13,"backward"]);
 assert.equal(await draft.inputValue(),"Here are my notes.");
 assert.deepEqual(await uploads(),[]);assert.deepEqual(await posts(),[]);
 await p.locator("#document-save").click();await editor.waitFor({state:"hidden"});
 assert.equal(await chip.locator(".document-size").textContent(),"18 B · text/plain");
 await chip.locator(".document-open").click();assert.equal(await editor.inputValue(),"My unfinished edit");
 await p.evaluate(()=>fixture.logout());
 await editor.waitFor({state:"hidden"});assert.equal(await editor.inputValue(),"");
 assert.deepEqual(await uploads(),[]);assert.deepEqual(await posts(),[]);
});

for(const width of [320,1180])for(const result of ["retry","withdrawn"])
test("Participant file drafts · interrupted membership read "+result+" "+width,async t=>{
 const {p,scope,draft,uploads,posts}=await participantDraftFiles(t,width);
 const chip=scope.locator(".document-thumb"),editor=p.locator("#document-editor"),save=p.locator("#document-save");
 await draft.fill("My caption");
 await openParticipantPaste(draft,scope);await editor.fill("Private edit");
 await p.evaluate(code=>{fixture.wait=true;fixture.channelError=code;
   fixture.info.channels[0].revision++;fixture.recheck=home.refresh("chat");},result==="retry"?503:403);
 await p.waitForFunction(()=>!!fixture.release);
 try{
   assert.ok(await editor.isVisible());
   await save.click();
   assert.match(await p.locator("#document-status").innerText(),/temporarily unavailable/);
   assert.equal(await editor.inputValue(),"Private edit");
 }finally{await p.evaluate(async()=>{fixture.release();await fixture.recheck;});}
 if(result==="withdrawn"){
   await editor.waitFor({state:"hidden"});
   assert.equal(await editor.inputValue(),"");assert.equal(await chip.count(),0);
 }else{
   assert.equal(await editor.inputValue(),"Private edit");
   await p.evaluate(async()=>{fixture.channelError=0;await home.refresh("chat");});
   await chip.waitFor();await save.click();await editor.waitFor({state:"hidden"});
   assert.equal(await draft.inputValue(),"My caption");
   assert.equal(await chip.locator(".document-size").textContent(),"12 B · text/plain");
 }
 assert.deepEqual(await uploads(),[]);assert.deepEqual(await posts(),[]);
});

for(const width of [320,1180])test("Participant file drafts · file-only draft survives ordinary channel navigation "+width,async t=>{
 const {p,scope,picker,uploads,posts}=await participantDraftFiles(t,width);
 await picker.setInputFiles({name:"draft.txt",mimeType:"text/plain",buffer:Buffer.from("local document")});
 await scope.locator(".document-thumb").waitFor();await menu(p,width);
 await p.locator('.ph-nav[data-anchor="channel:2"]').press("Enter");
 await p.getByRole("textbox",{name:"Message #Design",exact:true}).waitFor();
 assert.equal(await p.locator(".ph-main .document-thumb").count(),0);
 await menu(p,width);await p.locator('.ph-nav[data-anchor="channel:1"]').press("Enter");
 const chip=p.locator(".ph-main .document-thumb");await chip.waitFor();
 assert.equal(await chip.locator(".document-name").textContent(),"draft.txt");
 assert.deepEqual(await uploads(),[]);assert.deepEqual(await posts(),[]);
 await chip.getByRole("button",{name:"Remove draft.txt",exact:true}).press("Enter");
 await chip.waitFor({state:"detached"});assert.deepEqual(await posts(),[]);
});

for(const width of [320,1180])for(const thread of [false,true])
test("Participant attachment caption · file name is not authored mention "+width+" "+thread,async t=>{
 const {p,scope,draft,picker,send,uploads,posts}=await participantDraftFiles(t,width,thread);
 const bytes=Buffer.from("exact raw document"),name="@Ana.txt",chip=scope.locator(".document-thumb");
 await picker.setInputFiles({name,mimeType:"text/plain",buffer:bytes});await chip.waitFor();
 assert.equal(await chip.locator(".document-name").textContent(),name);assert.equal(await draft.inputValue(),"");
 assert.deepEqual(await uploads(),[]);assert.deepEqual(await posts(),[]);
 await send.press("Enter");await chip.waitFor({state:"detached"});
 const staged=await uploads(),first=await posts();
 assert.equal(staged.length,1);assert.equal(first.length,1);assert.equal(staged[0].filename,name);
 assert.deepEqual(Buffer.from(staged[0].data,"base64"),bytes);
 assert.equal(staged[0].sha256,require("node:crypto").createHash("sha256").update(bytes).digest("hex"));
 assert.equal(first[0].body,"File attached.");assert.ok(!("mentions" in first[0]));assert.deepEqual(first[0].files,[staged[0].id]);
 assert.equal(first[0].reply_to,thread?40:undefined);
 await picker.setInputFiles({name:"@Kai.txt",mimeType:"text/plain",buffer:bytes});await chip.waitFor();
 await draft.fill("@An");await mentionOption(p,"@Ana Cruz").click();await p.keyboard.type(" review this.");
 const authored=await draft.inputValue();assert.match(authored,/^@Ana Cruz/);
 await send.press("Enter");await chip.waitFor({state:"detached"});
 const all=await uploads(),sent=await posts();
 assert.equal(all.length,2);assert.equal(sent.length,2);assert.equal(all[1].filename,"@Kai.txt");
 assert.deepEqual(sent[1].files,[all[1].id]);assert.equal(sent[1].body,authored);assert.deepEqual(sent[1].mentions,["ana"]);
 assert.equal(sent[1].reply_to,thread?40:undefined);
});
for(const width of [320,1180]){
 test("Participant files · verified preview and access retirement at "+width,async t=>{
   const {p,file,control,requests}=await participantFile(t,width),downloads=[];
   p.on("download",d=>downloads.push(d));
   const preview=p.locator('.ph-main [data-message="43"] .document-open');
   const dialog=p.getByRole("dialog",{name:file.filename,exact:true});
   assert.equal(await preview.getAttribute("aria-label"),"Preview "+file.filename);
   assert.equal(await preview.getAttribute("type"),"button");
   await preview.scrollIntoViewIfNeeded();await preview.focus();
   assert.ok(await preview.evaluate(e=>{const r=e.getBoundingClientRect();return e===document.activeElement&&
     r.height>=44&&r.width>=44&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
   assert.deepEqual(await requests(),[]);
   await preview.press("Enter");await dialog.waitFor();
   await p.waitForFunction(()=>document.querySelector("#document-text").textContent.startsWith("<script>inert</script>"));
   assert.equal(await dialog.locator("#document-text script").count(),0);
   assert.ok(await dialog.evaluate(e=>e.contains(document.activeElement)&&e.scrollWidth<=e.clientWidth+1));
   assert.deepEqual((await requests()).map(r=>[r.group_id,r.event,r.slot,r.part,r.sha256]),[0,1].map(i=>[1,43,0,i,file.sha256]));
   await p.keyboard.press("Escape");await dialog.waitFor({state:"hidden"});
   assert.ok(await preview.evaluate(e=>e===document.activeElement));
   await preview.press("Enter");await dialog.waitFor();
   await p.evaluate(async()=>{
     fixture.add(1,44,"ana","I can check the attached result.",43);
     await home.refresh("chat");
   });
   assert.ok(await dialog.isVisible());
   await dialog.getByRole("button",{name:"Close preview"}).click();await dialog.waitFor({state:"hidden"});
   assert.ok(await preview.evaluate(e=>e===document.activeElement));
   await preview.press("Enter");await dialog.waitFor();
   // Removing a file need not advance the newest message cursor.
   await p.evaluate(async()=>{fixture.messages[1].find(m=>m.id===43).files=[];await home.refresh("chat");});
   await dialog.waitFor({state:"hidden"});
   assert.equal(await p.locator("#document-text").textContent(),"");
   assert.equal(await preview.getAttribute("aria-disabled"),"true");
   assert.equal(await control.getAttribute("aria-disabled"),"true");
   assert.deepEqual(downloads,[]);
 });
 test("Participant files · delayed preview yields to Download focus at "+width,async t=>{
   const {p,control,requests}=await participantFile(t,width);
   const preview=p.locator('.ph-main [data-message="43"] .document-open');
   await p.evaluate(()=>fixture.fileDelay=true);await preview.press("Enter");
   await p.waitForFunction(()=>typeof fixture.finishFile==="function");
   try{await control.focus();}finally{await p.evaluate(()=>fixture.finishFile());}
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   assert.deepEqual((await requests()).map(r=>r.part),[0]);
   assert.ok(await control.evaluate(e=>e===document.activeElement));
   assert.equal(await preview.getAttribute("aria-disabled"),null);
   assert.equal(await p.locator("#document-reader").isVisible(),false);
 });
}
// Append to tests/participants.cjs, after participantFile.
for(const width of [320,1180]){
 const select=p=>p.locator('.ph-main [data-message="43"] .document-open');
 const current=el=>el.evaluate(e=>e===document.activeElement);
 test("Participant files · same-file reply during loading "+width,async t=>{
   const {p,file,requests}=await participantFile(t,width),preview=select(p);
   const launcher=await preview.elementHandle();
   const draft=p.locator(".ph-main textarea");
   await draft.fill("Keep my unsent note.");
   await p.evaluate(()=>fixture.fileDelay=true);
   await preview.press("Enter");await p.waitForFunction(()=>!!fixture.finishFile);
   let before;
   try{
     await p.evaluate(async()=>{fixture.add(1,44,"ana","I will review this.",43);await home.refresh("chat");});
     before=await launcher.evaluate(e=>({sameSource:e.isConnected,focus:e===document.activeElement,busy:e.getAttribute("aria-disabled")}));
   }finally{await p.evaluate(()=>fixture.finishFile());}
   assert.deepEqual(before,{sameSource:true,focus:true,busy:"true"});
   const dialog=p.getByRole("dialog",{name:file.filename,exact:true});await dialog.waitFor();
   await p.waitForFunction(()=>document.querySelector("#document-text").textContent.startsWith("<script>inert</script>"));
   assert.deepEqual((await requests()).map(c=>[c.event,c.slot,c.part]),[[43,0,0],[43,0,1]]);
   await p.keyboard.press("Escape");await dialog.waitFor({state:"hidden"});
   assert.ok(await current(launcher));assert.equal(await draft.inputValue(),"Keep my unsent note.");
   assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post"||c.op==="channel-upload")),[]);
 });
 test("Participant files · access reset returns to channel reader "+width,async t=>{
   const {p,file,requests}=await participantFile(t,width),preview=select(p);
   const launcher=await preview.elementHandle(),feed=p.locator(".ph-main .ph-feed");
   const dialog=p.getByRole("dialog",{name:file.filename,exact:true});
   await preview.press("Enter");await dialog.waitFor();
   await p.waitForFunction(()=>!!document.querySelector("#document-text").textContent);
   await p.evaluate(()=>{fixture.wait=true;fixture.info.channels[0].revision++;fixture.recheck=home.refresh("chat");});
   await p.waitForFunction(()=>!!fixture.release);
   let state;
   try{
     state=await p.evaluate(()=>({reader:document.activeElement.getAttribute("aria-label"),open:document.querySelector("#document-reader").open,
       body:document.querySelector("#document-text").textContent,stale:!!document.querySelector('.ph-main [data-message="43"] .document-open')}));
   }finally{await p.evaluate(async()=>{fixture.release();await fixture.recheck;});}
   assert.deepEqual(state,{reader:"Channel messages",open:false,body:"",stale:false});
   assert.ok(await current(feed));assert.ok(await launcher.evaluate(e=>!e.isConnected));
   await preview.waitFor();assert.equal(await dialog.isVisible(),false);
   assert.deepEqual((await requests()).map(c=>c.part),[0,1]);
 });
 test("Participant files · finishing a different upload leaves the sent reader in place "+width,async t=>{
   const {p,file,requests}=await participantFile(t,width),preview=select(p),launcher=await preview.elementHandle();
   const main=p.locator(".ph-main"),chip=main.locator(".document-thumb");
   await main.locator(".document-picker").setInputFiles({name:"note.txt",mimeType:"text/plain",buffer:Buffer.from("draft note")});
   await p.evaluate(()=>fixture.holdUpload=true);
   await button(main,"Send message").press("Enter");await p.waitForFunction(()=>!!fixture.finishUpload);
   const dialog=p.getByRole("dialog",{name:file.filename,exact:true});
   try{
     await preview.press("Enter");await dialog.waitFor();
     await p.waitForFunction(()=>!!document.querySelector("#document-text").textContent);
   }finally{await p.evaluate(()=>fixture.finishUpload());}
   await chip.waitFor({state:"detached"});await main.locator('[data-message="101"]').waitFor();
   assert.ok(await dialog.evaluate(d=>d.open&&d.contains(document.activeElement)));
   assert.match(await dialog.locator("#document-text").textContent(),/^<script>inert<\/script>/);
   await p.keyboard.press("Escape");await dialog.waitFor({state:"hidden"});assert.ok(await current(launcher));
   assert.deepEqual((await requests()).map(c=>c.part),[0,1]);
   assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post"||c.op==="channel-upload").map(c=>c.op)),["channel-upload","channel-post"]);
 });
}
// Append to tests/participants.cjs after participantFile.
for(const width of [900,320])for(const pane of ["main","side"])
test("Participant files · responsive reader owns only its visible pane "+width+" "+pane,async t=>{
 const {p,file,requests}=await participantFile(t,1180);
 const main=p.locator(".ph-main"),side=p.locator(".ph-side");
 await (await participantMenu(main.locator('[data-message="43"]'))).locator(".ph-reply").press("Enter");
 await side.locator("textarea").waitFor();
 const source=(pane==="main"?main:side).locator('[data-message="43"] .document-open');
 const dialog=p.getByRole("dialog",{name:file.filename,exact:true});
 await source.press("Enter");await dialog.waitFor();
 await p.waitForFunction(()=>!!document.querySelector("#document-text").textContent);
 await p.setViewportSize({width,height:760});
 await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
 assert.ok(await main.isHidden());
 if(pane==="main"){
   assert.equal(await dialog.isVisible(),false);
   assert.equal(await p.locator("#document-text").textContent(),"");
   assert.ok(await side.locator(".ph-heading h2").evaluate(e=>e===document.activeElement));
 }else{
   assert.ok(await dialog.evaluate(e=>e.open&&e.contains(document.activeElement)));
   await p.keyboard.press("Escape");await dialog.waitFor({state:"hidden"});
   assert.ok(await source.evaluate(e=>e===document.activeElement));
 }
 assert.deepEqual((await requests()).map(r=>[r.event,r.slot,r.part]),[[43,0,0],[43,0,1]]);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post"||c.op==="channel-upload")),[]);
});
for(const width of [320,1180])test("Participant files · compact list, persistent feedback and ZIP "+width,async t=>{
 const {p,file,requests}=await participantFile(t,width);
 await p.evaluate(async file=>{
   const post=fixture.messages[1].find(m=>m.id===43);
   post.files.push({...file,slot:1,mime:"text/plain",filename:"תיק-"+("x".repeat(96))+".txt"},
     {...file,slot:2,mime:"application/octet-stream",filename:"report.zip"});
   fixture.info.channels[0].updated_at++;await home.refresh();
 },file);
 const list=p.locator('.ph-main [data-message="43"] .ph-documents');
 const rows=list.locator(".ph-file"),first=rows.first(),zip=rows.last();
 assert.equal(await list.count(),1);assert.equal(await rows.count(),3);
 assert.equal(await list.locator(".file-icon").count(),3);assert.equal(await list.locator(".download-icon").count(),3);
 assert.equal(await list.locator(".document-open").count(),2);
 assert.ok(await list.evaluate(el=>el.scrollWidth<=el.clientWidth+1&&[...el.querySelectorAll("button")].every(b=>{
   const r=b.getBoundingClientRect();return r.width>=44&&r.height>=44&&b.scrollWidth<=b.clientWidth+1;
 })));
 const launch=first.locator(".document-open"),tray=first.locator(".ph-document");
 const shown=control=>control.evaluate(el=>getComputedStyle(el).opacity==="1");
 const quiet=await p.evaluate(()=>matchMedia("(hover:hover) and (pointer:fine)").matches&&!matchMedia("(any-pointer:coarse)").matches);
 await launch.scrollIntoViewIfNeeded();await p.mouse.move(0,0);
 assert.equal(await shown(tray),!quiet);
 if(quiet){await launch.hover();assert.ok(await shown(tray));}
 await launch.focus();await p.mouse.move(0,0);assert.ok(await shown(tray));
 assert.deepEqual(await requests(),[]);
 await p.evaluate(()=>{fixture.fileDelay=fixture.fileCorrupt=true;});await tray.press("Enter");
 await p.waitForFunction(()=>!!fixture.finishFile);
 try{
   await p.locator(".ph-main textarea").focus();
   assert.ok(await shown(tray));assert.ok(await first.getByText("Downloading…",{exact:true}).isVisible());
   assert.ok(await first.locator(".ph-file-size").isHidden());
 }finally{await p.evaluate(()=>fixture.finishFile());}
 await first.getByText("Try again",{exact:true}).waitFor();assert.ok(await shown(tray));
 assert.equal(await zip.locator("button").count(),1);
 const full=zip.locator(".ph-document");
 assert.ok(await shown(full));assert.ok(await full.evaluate(b=>b.clientWidth>=b.parentElement.clientWidth-10));
 await p.evaluate(()=>fixture.fileCorrupt=false);
 const downloading=p.waitForEvent("download");await full.press("Enter");
 assert.equal((await downloading).suggestedFilename(),"report.zip");
 assert.deepEqual((await requests()).map(r=>[r.slot,r.part]),[[0,0],[0,1],[2,0],[2,1]]);
 assert.equal(await p.locator("#document-reader").isVisible(),false);
});

for(const mode of ["terminal","temporary"])test("Participant People · same-revision read refusal "+mode,async t=>{
 const p=await mount(t,1180,undefined,{height:640});
 const side=p.locator(".ph-side"),people=p.locator(".ph-main .ph-people"),caption=side.locator(".ph-heading small");
 await people.press("Enter");
 await side.locator('[data-anchor="member:ana"]').waitFor();
 const old=await caption.textContent();
 await caption.evaluate(e=>getSelection().setBaseAndExtent(e.firstChild,0,e.firstChild,e.textContent.length));
 assert.equal(await p.evaluate(()=>getSelection().toString()),old);
 const before=await p.evaluate(()=>fixture.info.channels[0].revision);
 await p.evaluate(async mode=>{
   fixture.calls.length=0;
   fixture.channelError=mode==="terminal"?403:503;
   fixture.add(1,43,"ana","A current same-revision update");
   await home.refresh();
 },mode);
 assert.equal(await p.evaluate(()=>fixture.info.channels[0].revision),before);
 assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>[c.op,c.query])),[
   ["channel-list",""],["channel-read","&member=group:1"]]);
 if(mode==="terminal"){
   await p.getByText("This conversation is no longer available.",{exact:true}).waitFor();
   assert.equal(await people.count(),0);
   assert.equal(await side.locator("h2").innerText(),"Details");
   assert.equal(await side.locator(".ph-member").count(),0);
   assert.ok(!(await side.innerText()).includes(old));
   assert.equal(await p.evaluate(()=>getSelection().toString()),"");
 }else{
   await p.getByText("Messages couldn’t load.",{exact:false}).waitFor();
   assert.equal(await side.locator("h2").innerText(),"People");
   assert.equal(await caption.textContent(),old);
   assert.equal(await side.locator('[data-anchor="member:ana"]').count(),1);
   assert.equal(await p.evaluate(()=>getSelection().toString()),old);
 }
 await p.evaluate(async()=>{fixture.channelError=null;await home.refresh();});
 await people.waitFor();
 if(mode==="terminal"){
   assert.equal(await side.locator('[data-anchor="member:ana"]').count(),0);
   await people.press("Enter");
 }
 await side.locator('[data-anchor="member:ana"]').waitFor();
 assert.equal(await side.locator("h2").innerText(),"People");
 assert.equal(await caption.textContent(),old);
 await side.getByRole("button",{name:"Back",exact:true}).press("Enter");
 await p.locator('.ph-nav[data-anchor="channel:2"]').press("Enter");
 await p.getByRole("textbox",{name:"Message #Design",exact:true}).waitFor();
 await noParticipantWrites(p);
});

for(const width of [320,1180]){
 for(const [author,id] of [["human owner",39],["self",41],["human participant",43]])
 test("Participant chat links · "+author+" copy via shortcuts and keyboard "+width,async t=>{
   const p=await mount(t,width),main=p.locator(".ph-main"),draft=main.locator("textarea");
   const body=await p.evaluate(async id=>{
     fixture.copied=[];
     Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async value=>fixture.copied.push(value)}});
     fixture.people.push(fixture.joined);
     fixture.add(1,43,fixture.joined.id,"The notes are ready.\nSee https://example.org/notes.");
     await home.refresh("chat");
     return fixture.messages[1].find(item=>item.id===id).body;
   },id);
   const row=main.locator('[data-message="'+id+'"]'),more=button(row,"More actions for message "+id);
   const bar=row.locator(".response-actions"),copy=row.getByRole("menuitem",{name:"Copy message",exact:true});
   await draft.fill("Unsent draft");await row.scrollIntoViewIfNeeded();
   assert.equal(await row.locator('[aria-label="Copy response"]').count(),0);
   assert.equal(await more.count(),1);
   if(width===320){
     assert.ok(await bar.isHidden());
     await more.tap();await copy.waitFor();
     assert.ok(await copy.evaluate(el=>{
       const r=el.getBoundingClientRect();
       return r.width>=44&&r.height>=44&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
     }));
     await copy.tap();
   }else{
     await draft.hover();assert.ok(await bar.isHidden());
     await row.hover();await bar.waitFor();
     const labels=buttons=>buttons.evaluateAll(list=>list.map(el=>el.ariaLabel));
     assert.deepEqual(await labels(bar.locator("button")),await labels(row.locator(".message-actions button")));
     assert.ok(await bar.evaluate(el=>{
       const icons=[...el.children],rect=el.getBoundingClientRect();
       return rect.top>=el.parentElement.querySelector(".ph-body").getBoundingClientRect().bottom-1&&
         icons.every(b=>b.tabIndex===-1&&b.title===b.ariaLabel&&b.querySelector("svg")&&b.getBoundingClientRect().top===icons[0].getBoundingClientRect().top);
     }));
     await button(bar,"Copy message").click();
   }
   assert.deepEqual(await p.evaluate(()=>fixture.copied),[body]);
   await more.press("Enter");await copy.waitFor();
   assert.ok(await bar.isHidden());
   assert.equal(await row.getByRole("menuitem",{name:"Copy message link",exact:true}).count(),1);
   await p.keyboard.press("Home");assert.ok(await copy.evaluate(el=>el===document.activeElement));
   await p.keyboard.press("Enter");assert.ok(await more.evaluate(el=>el===document.activeElement));
   assert.deepEqual(await p.evaluate(()=>fixture.copied),[body,body]);
   assert.equal(await draft.inputValue(),"Unsent draft");await noParticipantWrites(p);
 });
 test("Participant chat links · copy the completed answer and focus an older file "+width,async t=>{
   const p=await mount(t,width),main=p.locator(".ph-main"),side=p.locator(".ph-side");
   const body="Compare these files.\nSee https://example.org/a?b=c for context.";
   await p.evaluate(async body=>{
     fixture.copied=[];
     Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async value=>fixture.copied.push(value)}});
     fixture.add(1,43,"ana",body,40);
     fixture.messages[1].at(-1).files=[
       {slot:0,filename:"notes",mime:"text/plain",size:12,sha256:"a".repeat(64)},
       {slot:3,filename:"data",mime:"application/octet-stream",size:28,sha256:"b".repeat(64)}
     ];
     await home.refresh("chat");
   },body);
   const draft=main.locator("textarea"),reply=main.locator('[data-message="43"]');
   await draft.fill("Draft for later");
   for(const id of [39,41])assert.equal(await main.locator('[data-message="'+id+'"] [aria-label="Copy response"]').count(),0);
   const more=reply.locator(".message-more"),bar=reply.locator(".response-actions");
   assert.equal(await more.count(),1);
   if(width===320){
     assert.ok(await bar.isHidden());
     await more.tap();
     await reply.getByRole("menuitem",{name:"Copy response",exact:true}).tap();
   }else{
     await reply.hover();await button(bar,"Copy response").click();
   }
   const url=origin+"/#chat=group%3A1&message=43&file=";
   assert.deepEqual(await p.evaluate(()=>fixture.copied),[body+"\n\n[notes]("+url+"0)\n[data]("+url+"3)"]);
   await p.evaluate(async()=>{
     for(let id=44;id<=90;id++)fixture.add(1,id,"kai","Follow-up "+id,40);
     await home.refresh("chat");
   });
   for(const [slot,kind] of [[3,"ph-document"],[0,"document-open"]]){
     assert.equal(await p.evaluate(async hash=>home.openChatLink((await import("/ui.js")).parseChatLink(hash)),new URL(url+slot).hash),true);
     const selected=side.locator('[data-message="43"] .ph-file-main:focus');
     assert.equal(await selected.getAttribute("data-file-slot"),String(slot));
     assert.ok(await selected.evaluate((el,kind)=>el.classList.contains(kind)&&el.tabIndex===0,kind));
     assert.equal(await p.locator("#document-reader[open]").count(),0);
     await button(side,"Back").press("Enter");
     assert.equal(await draft.inputValue(),"Draft for later");
   }
   await noParticipantWrites(p);
 });
 test("Participant chat links · unavailable file and retry retain the exact slot "+width,async t=>{
   const {p}=await participantFile(t,width),draft=p.locator(".ph-main textarea"),side=p.locator(".ph-side");
   const open=slot=>p.evaluate(slot=>home.openChatLink({thread:"group:1",id:43,slot}),slot);
   await draft.fill("Retain my draft");
   await p.evaluate(()=>fixture.calls.length=0);
   for(const invalid of [-1,4,0.5,"0"])assert.equal(await open(invalid),false);
   assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
   assert.equal(await open(2),false);
   await p.getByText("This file isn’t available here.",{exact:false}).waitFor();
   assert.ok(await side.isHidden());assert.ok(await draft.evaluate(el=>el===document.activeElement));
   await p.evaluate(()=>fixture.disconnected=true);
   assert.equal(await open(0),false);
   await p.evaluate(()=>fixture.disconnected=false);
   await button(p,"Try again").press("Enter");
   await side.locator('[data-message="43"] .ph-file-main[data-file-slot="0"]:focus').waitFor();
   await button(side,"Back").press("Enter");
   assert.equal(await draft.inputValue(),"Retain my draft");await noParticipantWrites(p);
 });
 for(const role of ["participant","viewer"])test("Participant chat links · exact older reply and copy "+role+" "+width,async t=>{
   const p=await mount(t,width),main=p.locator(".ph-main"),side=p.locator(".ph-side");
   const body="See (https://example.org/page?a=b). Keep http://user@example.org/ and <b>literal</b>.";
   await p.evaluate(async({role,body})=>{
     fixture.auth.role=role;
     fixture.copied=[];
     Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async value=>fixture.copied.push(value)}});
     fixture.messages[1].find(m=>m.id===41).body=body;
     for(let id=43;id<=90;id++)fixture.add(1,id,"ana","Follow-up "+id,40);
     await home.refresh();fixture.calls.length=0;
   },{role,body});
   const launch=(thread,id)=>p.evaluate(link=>home.openChatLink(link),{thread,id});
   const selected=scope=>scope.evaluate(el=>el===document.activeElement);
   const reads=()=>p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read").map(c=>{
     const q=new URLSearchParams(c.query);return [q.get("member"),q.get("root"),q.get("before")];
   }));
   await main.locator("textarea").fill("Unsent channel draft");
   assert.equal(await launch("group:1",41),true);
   const reply=side.locator('article[data-message="41"]'),original=side.locator('article[data-message="40"]');
   assert.ok(await selected(reply));assert.ok(await original.isVisible());
   assert.deepEqual(await reads(),[["group:1","41",null],["group:1","41","42"]]);
   const text=reply.locator(".ph-body"),url=text.getByRole("link");
   assert.equal(await text.textContent(),body);assert.equal(await text.locator("b").count(),0);
   assert.equal(await url.count(),1);assert.equal(await url.getAttribute("href"),"https://example.org/page?a=b");
   assert.equal(await url.getAttribute("target"),"_blank");
   assert.match(await url.getAttribute("rel"),/noopener/);assert.match(await url.getAttribute("rel"),/noreferrer/);
   await p.evaluate(async()=>{fixture.add(1,91,"kai","Unrelated new post");await home.refresh();});
   assert.ok(await selected(reply));
   for(const row of [reply,original])
     await (await participantMenu(row)).getByRole("menuitem",{name:"Copy message link",exact:true}).press("Enter");
   await p.waitForFunction(()=>fixture.copied.length===2);
   assert.deepEqual(await p.evaluate(()=>fixture.copied),[origin+"/#chat=group%3A1&message=41",origin+"/#chat=group%3A1&message=40"]);
   await button(side,"Latest replies").press("Enter");
   await side.locator('[data-message="90"]').waitFor();assert.ok(await selected(original));
   await button(side,"Back").press("Enter");
   assert.equal(await main.locator("textarea").inputValue(),"Unsent channel draft");
   await button(main,"Copy chat link").press("Enter");await p.waitForFunction(()=>fixture.copied.length===3);
   assert.equal(await p.evaluate(()=>fixture.copied.at(-1)),origin+"/#chat=group%3A1");
   assert.equal(await launch("group:2",0),true);
   assert.ok(await selected(main.locator(".ph-heading h2")));assert.ok(await side.isHidden());
   assert.deepEqual((await reads()).at(-1),["group:2",null,null]);
   assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>!["channel-read","channel-list"].includes(c.op))),[]);
 });
 test("Participant chat links · unavailable target and explicit retry "+width,async t=>{
   const p=await mount(t,width),draft=p.locator(".ph-main textarea"),side=p.locator(".ph-side");
   await draft.fill("Local draft");
   const launch=(thread,id)=>p.evaluate(link=>home.openChatLink(link),{thread,id});
   await p.evaluate(()=>fixture.calls.length=0);
   for(const [thread,id] of [["owner:ana",40],["group:3",40],["group:01",40],["group:1",-1],["group:1",1.5]])
     assert.equal(await launch(thread,id),false);
   assert.deepEqual(await p.evaluate(()=>fixture.calls),[]);
   await p.evaluate(()=>fixture.blockedRoots=[40]);
   assert.equal(await launch("group:1",40),false);assert.ok(await side.isHidden());
   assert.ok(await p.getByText("This link isn’t available here.",{exact:false}).isVisible());
   assert.ok(await draft.evaluate(el=>el===document.activeElement));assert.equal(await draft.inputValue(),"Local draft");
   await p.evaluate(()=>{fixture.blockedRoots=[];fixture.disconnected=true;});
   assert.equal(await launch("group:1",41),false);assert.ok(await side.isHidden());
   await p.evaluate(()=>fixture.disconnected=false);
   await button(p,"Try again").press("Enter");
   await p.waitForFunction(()=>document.activeElement===document.querySelector('.ph-side article[data-message="41"]'));
   assert.deepEqual(await p.evaluate(()=>fixture.calls.map(c=>c.op)),["channel-read","channel-read","channel-read"]);
 });
 for(const mode of ["focus","newer link","revision"])test("Participant chat links · stale answer yields to "+mode+" "+width,async t=>{
   const p=await mount(t,width),side=p.locator(".ph-side"),draft=p.locator(".ph-main textarea");
   await p.evaluate(()=>{fixture.wait=fixture.waitForThread=true;fixture.opening=home.openChatLink({thread:"group:1",id:41});});
   await p.waitForFunction(()=>!!fixture.release);
   try{
     assert.ok(await side.isHidden());
     if(mode==="focus")await draft.fill("I am typing");
     if(mode==="newer link")assert.equal(await p.evaluate(()=>home.openChatLink({thread:"group:1",id:40})),true);
     if(mode==="revision")await p.evaluate(async()=>{fixture.info.channels[0].revision++;await home.refresh();});
   }finally{assert.equal(await p.evaluate(()=>{fixture.release();return fixture.opening;}),false);}
   if(mode==="newer link")assert.ok(await side.locator('article[data-message="40"]').evaluate(el=>el===document.activeElement));
   else assert.ok(await side.isHidden());
   if(mode==="focus")assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.value==="I am typing"));
   assert.deepEqual(await p.evaluate(()=>fixture.calls.filter(c=>!["channel-read","channel-list"].includes(c.op))),[]);
 });
}

test("Participant chat links · typing while copy is pending keeps the draft focused",async t=>{
  const p=await mount(t,1180),main=p.locator(".ph-main"),draft=main.locator("textarea").first();
  await p.evaluate(()=>Object.defineProperty(navigator,"clipboard",{configurable:true,value:{
    writeText:()=>new Promise((_,reject)=>{window.denyLink=reject;})
  }}));
  await button(main,"Copy chat link").press("Enter");
  await p.waitForFunction(()=>!!window.denyLink);
  await draft.fill("New draft");
  await p.evaluate(()=>window.denyLink(Error("Clipboard unavailable")));
  await p.keyboard.type("!");
  assert.equal(await draft.inputValue(),"New draft!");
  assert.equal(await p.locator(".copy-link-dialog").count(),0);
  await noParticipantWrites(p);
});

for(const width of [320,390])for(const dir of ["ltr","rtl"])
test("Participant chat links · short screen copy feedback "+dir+" "+width,async t=>{
  const p=await mount(t,width,"UTC",{height:180}),main=p.locator(".ph-main");
  await p.evaluate(dir=>{
    document.documentElement.dir=dir;
    Object.defineProperty(navigator,"clipboard",{configurable:true,value:{async writeText(){}}});
  },dir);
  for(const kind of ["Chat","Message"]){
    const row=main.locator('[data-message="42"]');
    const source=kind==="Chat"?button(main,"Copy chat link"):row.locator(".message-more");
    if(kind==="Chat")await source.press("Enter");
    else await (await participantMenu(row)).getByRole("menuitem",{name:"Copy message link",exact:true}).press("Enter");
    const status=p.locator(".chat-copy-status[role=status]");
    assert.equal(await status.textContent(),kind+" link copied");
    const layouts=await status.evaluate(el=>{
      const target=document.documentElement,states=[];
      for(const scale of [1,2,3]){
        target.style.fontSize=el.style.fontSize=(scale*15)+"px";
        const box=el.getBoundingClientRect(),range=document.createRange();
        range.selectNodeContents(el);
        const lines=[...range.getClientRects()].filter(r=>r.width&&r.height);
        states.push({scale,top:box.top,height:box.height,
          fits:box.top>=-.5&&box.bottom<=innerHeight+.5&&box.left>=-.5&&box.right<=innerWidth+.5&&
            lines.length>0&&lines.every(r=>r.top>=box.top&&r.bottom<=box.bottom&&r.left>=box.left&&r.right<=box.right),
          inert:getComputedStyle(el).pointerEvents==="none"});
      }
      target.style.fontSize="";
      return states;
    });
    assert.ok(layouts.every(s=>s.fits&&s.inert),JSON.stringify(layouts));
    assert.ok(await source.evaluate(el=>el===document.activeElement));
  }
  await noParticipantWrites(p);
});

for(const width of [320,1180])for(const outcome of ["restored","blocked","newer draft"])
test("Participant chat links · roster refresh of focused reply · "+outcome+" at "+width,async t=>{
  const p=await mount(t,width),side=p.locator(".ph-side"),feed=side.locator(".ph-feed");
  const reply=feed.locator('article[data-message="41"]'),draft=side.locator("textarea");
  assert.ok(await p.evaluate(()=>home.openChatLink({thread:"group:1",id:41})));
  assert.ok(await reply.evaluate(el=>el===document.activeElement));
  await p.evaluate(outcome=>{
    fixture.people.push(fixture.joined);fixture.info.channels[0].revision++;
    if(outcome==="blocked")fixture.blockedRoots=[40,41];
    fixture.holdDirectory=true;fixture.refreshing=home.refresh();
  },outcome);
  await p.waitForFunction(()=>!!fixture.releaseDirectory);
  if(outcome==="newer draft"){
    await draft.fill("Keep reply 1");await p.keyboard.press("Shift+ArrowLeft");
  }
  await p.evaluate(()=>{fixture.releaseDirectory();return fixture.refreshing;});
  if(outcome==="blocked"){
    await side.getByText("This conversation is no longer available.",{exact:true}).waitFor();
    assert.equal(await feed.locator("[data-message]").count(),0);
    assert.ok(await feed.evaluate(el=>el===document.activeElement));
  }else{
    await reply.waitFor();
    if(outcome==="newer draft"){
      assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.selectionStart===el.value.length-1&&el.selectionEnd===el.value.length));
      await p.keyboard.type("2");assert.equal(await draft.inputValue(),"Keep reply 2");
    }else assert.ok(await reply.evaluate(el=>el===document.activeElement));
  }
  await noParticipantWrites(p);
});

for(const width of [320,1180])for(const removed of [false,true])
test("Participant chat links · roster during first reply read · former author "+(removed?"retired":"active")+" at "+width,async t=>{
  const p=await mount(t,width),side=p.locator(".ph-side");
  await p.evaluate(async()=>{
    fixture.groupMembers=["kai"];fixture.info.channels[0].revision++;await home.refresh();
    fixture.wait=fixture.waitForThread=true;
    fixture.opening=home.openChatLink({thread:"group:1",id:41});
  });
  await p.waitForFunction(()=>!!fixture.release);
  // The delayed read has already captured the old root and reply. Retiring a
  // former author changes the directory without changing the channel revision.
  await p.evaluate(async removed=>{
    if(removed){
      fixture.info.members=fixture.info.members.filter(m=>m.id!=="ana");
      fixture.messages[1]=fixture.messages[1].filter(m=>m.id!==40&&m.id!==41);
      fixture.blockedRoots=[40,41];
    }
    await home.refresh();
    fixture.focused=[];fixture.mounted=[];
    new MutationObserver(records=>{
      for(const record of records)for(const node of record.addedNodes){
        if(node.nodeType!==1)continue;
        if(node.matches("article[data-message]"))fixture.mounted.push(node.dataset.message);
        for(const row of node.querySelectorAll("article[data-message]"))fixture.mounted.push(row.dataset.message);
      }
    }).observe(document.querySelector(".ph-side"),{childList:true,subtree:true});
    document.addEventListener("focusin",e=>{
      const row=e.target.closest(".ph-side article[data-message]");
      if(row)fixture.focused.push(row.dataset.message);
    });
  },removed);
  const opened=await p.evaluate(()=>{fixture.release();return fixture.opening;});
  assert.equal(await p.evaluate(()=>fixture.info.channels[0].revision),3);
  const rows=side.locator("article[data-message]");
  if(removed){
    assert.deepEqual(await p.evaluate(()=>[fixture.mounted,fixture.focused]),[[],[]]);
    assert.equal(await rows.count(),0);assert.equal(opened,false);
    await p.getByRole("button",{name:"Try again",exact:true}).click();
    await p.getByText("This link isn’t available here.",{exact:false}).waitFor();
  }else{
    assert.ok(opened);assert.deepEqual(await rows.evaluateAll(es=>es.map(e=>e.dataset.message)),["40","41"]);
    assert.equal(await side.locator("article:focus").getAttribute("data-message"),"41");
  }
  await noParticipantWrites(p);
});

for(const when of ["during","after"])for(const n of [39,40,41])
test("Participant chat links · a full page arriving "+when+" open · "+n,async t=>{
  const p=await mount(t,when==="during"?1180:320),side=p.locator(".ph-side");
  await p.evaluate(()=>{
    fixture.calls.length=0;fixture.wait=fixture.waitForThread=true;
    fixture.opening=home.openChatLink({thread:"group:1",id:41});
  });
  await p.waitForFunction(()=>!!fixture.release);
  const release=()=>p.evaluate(()=>{fixture.release();return fixture.opening;});
  if(when==="after")assert.ok(await release());
  await p.evaluate(async n=>{
    for(let i=0;i<n;i++)fixture.add(1,43+i,"ana","Arrival "+(43+i),40);
    await home.refresh();
  },n);
  if(when==="during")assert.ok(await release());
  const tail=side.locator('[data-message="'+(42+n)+'"]'),latest=button(side,"Latest replies");
  await tail.or(latest).first().waitFor({timeout:3000});
  await p.evaluate(async()=>{await home.refresh();await home.refresh();});
  assert.equal(await side.evaluate(el=>el.querySelector("article:focus")?.dataset.message),"41");
  assert.equal(await tail.isVisible(),n<40);
  assert.equal(await latest.isVisible(),n>=40);
  const seeks=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-read"&&c.query.includes("&before=")).map(c=>c.query));
  assert.deepEqual(seeks,n<40?[]:["&member=group:1&before=42&root=41"]);
  if(n>=40){
    await latest.press("Enter");await tail.waitFor();
    assert.equal(await side.locator("article:focus").getAttribute("data-message"),"40");
    assert.ok(!await latest.isVisible());
  }
  await noParticipantWrites(p);
});

for(const target of ["message","root","latest"])
test("Participant chat links · new reply during a linked "+target+" read",async t=>{
  const p=await mount(t,1180),main=p.locator(".ph-main"),side=p.locator(".ph-side");
  const latest=target==="latest",id=latest?91:43;
  if(latest)await p.evaluate(async()=>{
    for(let i=43;i<=90;i++)fixture.add(1,i,"ana","Later reply "+i,40);
    await home.refresh();
    await home.openChatLink({thread:"group:1",id:41});
  });
  await p.evaluate(target=>{
    fixture.wait=fixture.waitForThread=true;
    if(target!=="latest")fixture.opening=home.openChatLink({thread:"group:1",id:target==="message"?41:40});
  },target);
  if(latest)await button(side,"Latest replies").press("Enter");
  await p.waitForFunction(()=>!!fixture.release);
  const row='[data-message="'+id+'"]';
  try{
    await p.evaluate(async id=>{fixture.add(1,id,"ana","Another reply",40);await home.refresh();},id);
    await main.locator(row).waitFor();
  }finally{await p.evaluate(()=>{fixture.release();return fixture.opening;});}
  await side.locator(row).waitFor();
  assert.equal(await side.locator(row).count(),1);
  assert.equal(await side.locator("article:focus").getAttribute("data-message"),target==="message"?"41":"40");
  await noParticipantWrites(p);
});

for(const outcome of ["sent","lost receipt","declined"])test("Participant chat links · reply from an earlier page · "+outcome,async t=>{
  const p=await mount(t,320),side=p.locator(".ph-side"),draft=side.locator("textarea");
  await p.evaluate(async outcome=>{
    for(let id=43;id<=90;id++)fixture.add(1,id,"ana","Follow-up "+id,40);
    await home.refresh();
    await home.openChatLink({thread:"group:1",id:41});
    fixture.lost=outcome==="lost receipt";
    fixture.conflict=fixture.confirmAudience=outcome==="declined";
  },outcome);
  const latest=button(side,"Latest replies"),send=button(side,"Send message");
  await latest.waitFor();
  await draft.fill("I checked the notes.");await send.press("Enter");
  if(outcome==="declined"){
    await button(side,"Review").waitFor();
    assert.ok(await latest.isVisible());assert.ok(await send.isDisabled());
    assert.equal(await draft.inputValue(),"I checked the notes.");
    assert.equal(await p.evaluate(()=>fixture.saved.size),0);
    return;
  }
  if(outcome==="lost receipt"){
    const retry=button(side,"Retry same message");
    await retry.waitFor();await p.evaluate(()=>home.refresh());
    assert.ok(await latest.isVisible());assert.equal(await draft.inputValue(),"I checked the notes.");
    await retry.press("Enter");
  }
  const reply=side.locator('article[data-message="101"]');
  await reply.waitFor();assert.equal(await reply.locator(".ph-body").textContent(),"I checked the notes.");
  assert.ok(await latest.isHidden());assert.equal(await draft.inputValue(),"");
  assert.equal(await p.evaluate(()=>fixture.saved.size),1);
  const posts=await p.evaluate(()=>fixture.calls.filter(c=>c.op==="channel-post").map(c=>c.body));
  assert.equal(posts[0].reply_to,40);
  assert.deepEqual(posts,outcome==="sent"?[posts[0]]:[posts[0],posts[0]]);
});

test("Participant chat links · first directory Retry preserves the requested reply",async t=>{
  const p=await mount(t,320);
  await p.evaluate(async()=>{
    home.clear();fixture.calls.length=0;fixture.directoryError=503;
    home.queueChatLink({thread:"group:1",id:41});
    await home.refresh();fixture.directoryError=0;
  });
  await button(p,"Try again").press("Enter");
  await p.locator('.ph-side [data-message="41"]:focus').waitFor();
  await p.evaluate(()=>home.refresh());
  assert.equal(await p.evaluate(()=>fixture.calls.filter(c=>c.query.includes("&root=41")).length),1);
});

test("Participant chat links · a newer draft or navigation retires a queued destination",async t=>{
  const p=await mount(t,1180),draft=p.locator(".ph-main textarea");
  await p.evaluate(()=>{
    fixture.holdDirectory=true;fixture.calls.length=0;
    home.queueChatLink({thread:"group:1",id:41});fixture.read=home.refresh();
  });
  await p.waitForFunction(()=>!!fixture.releaseDirectory);
  await draft.fill("A newer draft");
  await p.evaluate(()=>{fixture.releaseDirectory();return fixture.read;});
  assert.equal(await p.evaluate(()=>fixture.calls.some(c=>c.query.includes("&root=41"))),false);
  await p.evaluate(()=>{
    fixture.wait=fixture.waitForThread=true;fixture.read=home.openChatLink({thread:"group:1",id:41});
  });
  await p.waitForFunction(()=>!!fixture.release);
  assert.equal(await p.evaluate(()=>{home.clearLink();fixture.release();return fixture.read;}),false);
  assert.ok(await p.locator(".ph-side").isHidden());
  assert.equal(await draft.inputValue(),"A newer draft");
});

test("Participant chat links · manual copy retires on navigation and membership changes",async t=>{
  const p=await mount(t,320),copy=button(p.locator(".ph-main"),"Copy chat link");
  const address=p.locator(".copy-link-dialog input");
  await p.evaluate(()=>{
    Object.defineProperty(navigator,"clipboard",{configurable:true,value:{
      async writeText(){
        if(fixture.delayCopy)await new Promise(resolve=>{fixture.releaseCopy=resolve;});
        throw Error("Clipboard unavailable");
      }
    }});
    fixture.delayCopy=true;
  });
  await copy.press("Enter");
  await p.evaluate(()=>{home.clearLink();fixture.delayCopy=false;fixture.releaseCopy();});
  assert.equal(await address.count(),0);
  await copy.press("Enter");await address.waitFor();
  assert.equal(await address.inputValue(),origin+"/#chat=group%3A1");
  assert.ok(await address.evaluate(el=>el.readOnly&&el.selectionStart===0&&el.selectionEnd===el.value.length));
  await p.evaluate(()=>home.clearLink());
  assert.equal(await address.count(),0);
  await copy.press("Enter");await address.waitFor();
  await p.evaluate(()=>{fixture.info.channels[0].revision++;return home.refresh();});
  await address.waitFor({state:"detached"});
  assert.ok(await copy.isVisible());
});
