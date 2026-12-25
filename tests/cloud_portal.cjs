// Offline Chromium. Every request, including the Google script, is answered in memory.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const {headers}=require("../vercel.json");

const origin="https://studio.example.invalid";
const now=1800000000;
// The offline fixture may load on a shared, CPU-constrained test machine.
// Only initial navigation and its readiness wait get this setup budget.
// Normal action timeouts and the virtual-clock behavior checks stay unchanged.
const portalSetupTimeout=Number(process.env.STUDIO_PORTAL_SETUP_TIMEOUT_MS??20000);
assert.ok(Number.isSafeInteger(portalSetupTimeout)&&portalSetupTimeout>=4000&&portalSetupTimeout<=120000,
  "STUDIO_PORTAL_SETUP_TIMEOUT_MS must be an integer between 4000 and 120000");

async function pauseBeforeOpen(p,seconds){
  assert.equal(p.url(),"about:blank","Set an exact fixture epoch before loading the app");
  const at=new Date((now+seconds)*1000);
  // No app timers exist yet. Freeze Date while setting the pause itself so
  // slow setup cannot pass a fixture's short absolute expiry deadline.
  await p.clock.setFixedTime(at);
  await p.clock.pauseAt(at);
  await p.clock.setSystemTime(at); // subsequent fastForward advances Date normally
}
async function pauseAfterSetup(p){
  // The app is already running. Do not rewind it or move the pause ahead of
  // setup: keep the ordinary starting epoch when possible, otherwise pause
  // just after the observed page clock. Retry only a raced clock command.
  for(let attempt=0;;attempt++){
    const observed=await p.evaluate(()=>Date.now());
    try{
      await p.clock.pauseAt(new Date(Math.max((now+3)*1000,observed+500)));
      return;
    }catch(error){
      if(attempt>=2||!error.message.includes("Cannot fast-forward to the past"))throw error;
    }
  }
}
const key="sk-synthetic-data-only-0001";
const gis = `window.google={accounts:{id:{
  initialize(options){this.options=options;},
  renderButton(node){
    const button=document.createElement("button");
    button.textContent="Sign in with test account";
    button.onclick=()=>this.options.callback({credential:"simulated-credential"});
    node.append(button);
  }
}}};`
let browser,server;
before(async()=>{
  server=await chromium.launchServer({executablePath:process.env.CHROME_PATH,
    args:["--use-fake-device-for-media-stream"]});
  browser=await chromium.connect(server.wsEndpoint());
});
// Synthetic pages close individually and check their errors. Shut down
// the isolated browser process even if Chromium's graceful close stalls.
async function within(promise,message){
  let timer;
  try{return await Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(message)),15000);})]);}
  finally{clearTimeout(timer);}
}
after(async()=>{
  if(!server)return;
  const child=server.process();
  const exited=child.exitCode!==null||child.signalCode!==null?Promise.resolve():require("node:events").once(child,"exit");
  const closing=server.kill();closing.catch(()=>{});
  await within(exited,"Isolated browser did not exit");
  // A Chromium descendant can retain an inherited pipe after the isolated
  // browser exits. Close only its own pipes to finish Playwright cleanup.
  for(const stream of child.stdio)stream?.destroy();
  await within(closing,"Isolated browser cleanup did not finish");
});

async function portal(t,{role="owner",width=1150,timezoneId,engine=browser}={}){
  const p=await engine.newPage({viewport:{width,height:760},isMobile:width<500,hasTouch:width<500,
    offline:true,serviceWorkers:"block",timezoneId});
  p.setDefaultTimeout(4000);
  await p.clock.install({time:new Date(now*1000)});
  const errors=[],reads=[],posts=[],scripts=[];
  const user={email:role+"@example.invalid",role,fresh_until:now+300,expires_at:now+3600};
  const config={model:"test-model",enabled:false,authorized:false,active:0,version:7,goal:"",budget:0,workers:2,failures:0,
    worker_online:true,last_seen:now-10,
    key:{configured:true,hint:"…0001",revision:3,updated_at:now-600}};
  const roster=[
    {id:"coordinator",rank:"coordinator",sector:"studio",name:"Aster",role:"Coordinator",working:false},
    {id:"eng",sector:"engineering",name:"Sam",manager_id:"coordinator",role:"Lead",working:true},
    {id:"dev-1",sector:"engineering",name:"Alex Reed",manager_id:"eng",role:"Developer",working:false}
  ];
  const handlers={
    nonce:()=>({nonce:"test-challenge",client_id:"fake-client-id"}),
    login:()=>user, logout:()=>({ok:true}), session:()=>user, settings:()=>config,
    snapshot:()=>({now,enabled:config.enabled,version:config.version,usage:{calls:2,budget:config.budget},
      members:roster,activity:[{member_id:"dev-1",kind:"work",at:now-60}],
      cases:[{lead_id:"eng",title:"Case #5",status:"in_review",updated_at:now-55}],projects:[]}),
    conversations:()=>({channels:[],recent:[],before:null}),
    messages:member=>({member,items:[{member_id:member,body:"Private note for "+member,created_at:now}]}),
    worklog:()=>({now,member:"",items:[],before:0,names:{}}),
    "reveal-key":()=>({value:key})
  };
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",m=>{if(m.text().includes(key)||m.text().includes("Content Security Policy"))errors.push(m.text());});
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",async route=>{
    const req=route.request(),url=new URL(req.url());
    try{
      if(url.href==="https://accounts.google.com/gsi/client"){
        scripts.push(url.href);
        return route.fulfill({contentType:"application/javascript",body:gis});
      }
      assert.equal(url.origin,origin);
      if(url.pathname!=="/api/studio"){
        assert.match(url.pathname,/^\/(index\.html|signin\.html|app\.js|worklog\.js|chat-nav\.js|chat-size\.js|knowledge\.css|knowledge\.js|participants\.js|participants\.css|thread-files\.js|peer-compute\.js|chat\.js|oversight\.js|hosting\.js|public\.js|research\.js|community\.js|inbox\.js|learning\.js|peers\.js|media\.js|groups\.js|ui\.js|access\.js|work\.js|storyboard\.js|voice\.js|turn\.js|portraits\.js|portraits\.css|portrait-image\.js|p01\.png|team\.png|call-media\.js|call-media\.css|stage\.js|stage\.css|presence\.js|resources\.js|engineering\.js|signin\.js|style\.css|syscoin\.svg)?$/);
        const rules=headers.filter(rule=>new RegExp("^"+rule.source+"$").test(url.pathname));
        return route.fulfill({path:path.join(__dirname,"../portal",url.pathname==="/"?"index.html":url.pathname),
          headers:Object.fromEntries(rules.flatMap(rule=>rule.headers.map(h=>[h.key,h.value])))});
      }
      const op=url.searchParams.get("op"),member=url.searchParams.get("member");
      const read=["knowledge","worklog","thread_files","meet-host","inbox","community","session","snapshot","messages","conversation","conversations","briefing","settings","engineering","resources","learning","peers","member-inspection","member-standing"].includes(op)
        ||(["cleanup","assembly"].includes(op)&&req.method()==="GET");
      const expected=["messages","conversation","member-inspection","member-standing"].includes(op)?["op","member"]:["op"];
      if(op==="thread_files")expected.push("member","category");
      if(op==="conversations"){
        if(url.searchParams.has("search"))expected.push("search");
        if(url.searchParams.has("before")){
          expected.push("before");assert.match(url.searchParams.get("before"),/^[\w-]{34}$/);
        }
      }
      if(op==="worklog")for(const key of ["member","item","before","linked_before","outputs_before","thread","events"]){
        if(url.searchParams.has(key))expected.push(key);
      }
      if(op==="knowledge")for(const key of ["search","kind","before","item"]){
        if(url.searchParams.has(key))expected.push(key);
      }
      if(op==="peers"&&["uses","attention"].includes(url.searchParams.get("resource")))expected.push("resource");
      if(["messages","conversation","engineering","peers","thread_files","member-standing"].includes(op)&&url.searchParams.has("before")) {
        expected.push("before");assert.match(url.searchParams.get("before"),/^[1-9][0-9]{0,17}$/);
      }else if(op==="engineering"&&url.searchParams.has("job")){
        expected.push("job");assert.match(url.searchParams.get("job"),/^[1-9][0-9]{0,17}$/);
      }
      if(op==="conversation"&&url.searchParams.has("root")){
        expected.push("root");assert.match(url.searchParams.get("root"),/^[1-9][0-9]{0,17}$/);
      }
      if(op==="cleanup"&&url.searchParams.has("page"))expected.push("page");
      if(op==="briefing"){
        if(url.searchParams.has("item"))expected.push("item");
        if(url.searchParams.has("kind"))expected.push("kind");
        if(url.searchParams.has("page"))expected.push("page");
        if(url.searchParams.has("project_page"))expected.push("project_page");
      }
      assert.deepEqual([...url.searchParams.keys()],expected);
      assert.equal(req.method(),read?"GET":"POST");
      assert.equal(req.headers()["x-studio-request"],"1");
      const body=read?null:req.postDataJSON();
      if(read)reads.push(op);
      else{
        assert.equal(req.headers().origin,origin);
        assert.equal(req.headers()["content-type"],"application/json");
        posts.push({op,body});
      }
      assert.ok(Object.hasOwn(handlers,op),"Unexpected op "+op);
      const reply=await handlers[op](read?member:body,url.searchParams.get("before"),url.searchParams.get("job"),url.searchParams);
      if(reply==="drop")return route.abort();
      return route.fulfill({json:reply.error?{error:reply.error,code:reply.code,field:reply.field}:reply,status:reply.error?reply.status:200});
    }catch(e){errors.push(e.message);return route.abort();}
  });
  async function open(page="/",{host=false}={}){
    const setup=p.url()==="about:blank"?{timeout:portalSetupTimeout}:{};
    await p.goto(origin+page,setup);
    if(page==="/#settings"&&role==="owner"){
      await p.waitForSelector('#settings[data-ready="true"]',setup);
      if(host)await p.click("#hosting > summary");
    }else await p.locator(page.startsWith("/signin")?"#google button":"#workspace").waitFor(setup);
  }
  return {p,open,user,config,handlers,reads,posts,scripts};
}

// History is a single modal reached through the actual authorized Chats
// launcher (or the existing briefing-only route when Chats is unavailable).
async function downloadBytes(file){
  const chunks=[];
  for await(const chunk of await file.createReadStream())chunks.push(chunk);
  return Buffer.concat(chunks);
}
async function enterHistory(p){
  if(await p.isVisible("#chat-history[open]"))return;
  if(await p.isVisible("#show-chats")&&!await p.isVisible("#detail"))await p.click("#show-chats");
  if(await p.isVisible("#detail")&&!await p.isVisible("#rail-history")&&await p.isVisible("#rail-toggle"))await p.click("#rail-toggle");
  if(await p.isVisible("#rail-history"))await p.click("#rail-history");
  else if(await p.isVisible("#work-history"))await p.click("#work-history");
  else await p.click("#team-threads");
  await p.waitForSelector("#chat-history[open]");
}
async function enterNewChannel(p){
  if(await p.isVisible("#show-chats")&&!await p.isVisible("#detail"))await p.click("#show-chats");
  if(await p.isVisible("#rail-new")){await p.click("#rail-new");return;}
  await enterHistory(p);await p.click("#new-group");
}

test("Portal fixture · startup has its own budget without extending action waits",async t=>{
  const {p,open,posts}=await portal(t,{role:"viewer"});
  // Demonstrate the isolation with a small synthetic setup delay rather than
  // making every test run spend another four seconds reproducing contention.
  p.setDefaultTimeout(50);
  await p.route(origin+"/",async route=>{
    await new Promise(resolve=>setTimeout(resolve,150));
    await route.fallback();
  });
  await open();
  assert.ok(await p.isVisible("#workspace"));
  await assert.rejects(p.waitForSelector("#missing-fixture-control"),/Timeout 50ms exceeded/);
  assert.deepEqual(posts,[]);
});

test("Portal fixture · late setup preserves an exact initial epoch and relative timer boundaries",async t=>{
  const {p,open,posts}=await portal(t,{role:"viewer"});
  await p.clock.fastForward(8000);
  assert.ok(await p.evaluate(()=>Date.now())>(now+1)*1000);
  await pauseBeforeOpen(p,1);
  assert.equal(await p.evaluate(()=>Date.now()),(now+1)*1000);
  await open();
  assert.equal(await p.evaluate(()=>Date.now()),(now+1)*1000);
  // Once the app has loaded and its clock has elapsed, never reset its epoch.
  await p.clock.resume();await p.clock.fastForward(8000);
  const elapsed=await p.evaluate(()=>Date.now());
  await pauseAfterSetup(p);
  assert.ok(await p.evaluate(()=>Date.now())>=elapsed);
  await p.evaluate(()=>{window.fixtureTimer=0;setTimeout(()=>window.fixtureTimer++,2000);});
  await p.clock.fastForward(1999);
  assert.equal(await p.evaluate(()=>window.fixtureTimer),0);
  await p.clock.fastForward(2);
  assert.equal(await p.evaluate(()=>window.fixtureTimer),1);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Opt-in contributor can report a stop, ask and withdraw at "+width,async t=>{
  const {p,open,user,handlers,reads,posts}=await portal(t,{role:"viewer",width});
  user.community=true;
  const person={id:9,revision:1,state:"invited",credit:"",posts:[]};
  const project={id:"trial",label:"Primera prueba",brief:"Usa un bloque público.",kind:"es-zksys",
    start:now-5,initial_end:now+604795,end:now+1209595,members:[person]};
  let available=true,lost=true;
  handlers.community=()=>({owner:false,can_invite:false,now,projects:available?[project]:[]});
  handlers.contribute=body=>{
    assert.equal(body.member,9);
    assert.equal(body.revision,person.revision);
    if(body.action==="join"){
      assert.equal(body.consent,true);
      person.state="active";person.credit=body.credit;
    }else if(body.action==="attempt")person.attempted=person.first_action=now;
    else if(body.action==="outcome")person.stopped=body.step;
    else if(body.action==="question"){
      if(lost){lost=false;return "drop";}
      person.posts.push({id:71,ticket:22,state:"pending",kind:"question",body:body.body});
    }else if(body.action==="withdraw")available=false;
    else throw Error("Unexpected contributor action");
    person.revision++;
    return handlers.community();
  };
  await open("/#activity");
  await p.click("#community > summary");
  const area=p.locator("#community-panel");
  assert.equal(posts.length,0);
  assert.equal(await area.locator("[name=email]").count(),0);
  await area.locator("[name=credit]").fill("Luna");
  await area.getByRole("button",{name:"Quiero participar"}).click();
  const body=area.locator("textarea[name=body]");
  await body.fill("¿Dónde está el explorador?");
  await area.getByRole("button",{name:"Ya empecé la prueba"}).click();
  await area.locator("[name=step]").selectOption("explorer");
  await area.getByRole("button",{name:"Registrar resultado"}).click();
  await area.getByText(/Primer obstáculo/).waitFor();
  assert.equal(await body.inputValue(),"¿Dónde está el explorador?");
  await area.getByRole("button",{name:"Enviar al responsable"}).click();
  await area.getByText(/Could not confirm/).waitFor();
  await area.getByRole("button",{name:"Enviar al responsable"}).click();
  await area.getByText(/Pregunta · #22/).waitFor();
  assert.equal(posts.at(-1).body.request_id,posts.at(-2).body.request_id);
  assert.equal(await body.inputValue(),"");
  assert.equal(await area.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  p.once("dialog",d=>d.accept());
  await area.getByRole("button",{name:"Retirarme del proyecto"}).click();
  await p.locator("#community").waitFor({state:"hidden"});
  assert.ok(!reads.includes("briefing")&&!reads.includes("settings"));
  assert.ok(posts.every(q=>q.op==="contribute"));
  assert.doesNotMatch(await p.textContent("#community-panel"),/Luna|explorador/);
});

for(const width of [320,1180])test("Reading the Spanish tutorial is optional and separate from starting at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{role:"viewer",width});
  user.community=true;
  const scope="a".repeat(64);
  const person={id:9,revision:2,state:"active",credit:"",posts:[],tutorial:{scope,revisions:[3]}};
  const project={id:"tutorial",label:"Prueba",brief:"Elige zkSYS Genesis (57057).",kind:"es-zksys",
    start:now-5,initial_end:now+604795,end:now+1209595,members:[person]};
  handlers.community=()=>({owner:false,can_invite:false,now,projects:[project]});
  handlers.contribute=body=>{
    assert.equal(body.action,"confirm_tutorial");
    assert.equal(body.scope,scope);assert.equal(body.confirmed,true);
    assert.equal(body.member,9);assert.equal(body.revision,2);
    person.tutorial={confirmed:true};
    return posts.length===1?"drop":handlers.community();
  };
  await open("/#activity");await p.click("#community > summary");
  const panel=p.locator("#community-panel"),read=panel.getByRole("button",{name:/Leí la guía de arriba · v3/});
  await panel.getByText(project.brief).waitFor();
  assert.ok(await panel.getByText("Ya empecé la prueba").isEnabled());
  await panel.locator("textarea[name=body]").fill("¿Dónde está mi ejemplo?");
  p.once("dialog",d=>d.dismiss());await read.click();
  assert.equal(posts.length,0);
  p.once("dialog",d=>d.accept());await read.click();
  await panel.getByText(/Could not confirm/).waitFor();
  p.once("dialog",d=>d.accept());await read.click();
  await panel.getByText("Lectura confirmada.").waitFor();
  assert.equal(posts.length,2);assert.deepEqual(posts[0].body,posts[1].body);
  assert.ok(await panel.getByText("Ya empecé la prueba").isEnabled());
  assert.equal(await panel.locator("textarea[name=body]").inputValue(),"¿Dónde está mi ejemplo?");
  assert.equal(await panel.evaluate(e=>e.scrollWidth-e.clientWidth),0);
});

for(const width of [320,1180])test("Earlier contributor exchange shares only the recorded draft and can be withdrawn at "+width,async t=>{
  const owner=await portal(t,{width}),guest=await portal(t,{role:"viewer",width});
  owner.user.community=guest.user.community=true;
  const post={id:41,ticket:27,kind:"question",body:"Pregunta personal",state:"pending",
    exchange:{state:"checking",scope:"first",topic:"Red de prueba",opening:"¿Qué etiqueta falta?",
      kind:"challenge",detail:"En horizontal cambia el nombre."}};
  const person={id:9,revision:1,state:"active",posts:[post]};
  const project={id:"trial",label:"Prueba",brief:"Usa la guía.",kind:"es-zksys",evidence:[],
    start:now-5,initial_end:now+604795,end:now+1209595,members:[person]};
  const view=isOwner=>{
    const p=structuredClone(project),row=p.members[0].posts[0];
    if(!isOwner&&row.exchange?.state==="review")delete row.exchange.answer;
    return {owner:isOwner,can_invite:false,now,projects:[p]};
  };
  owner.handlers.community=()=>view(true);guest.handlers.community=()=>view(false);
  let lost=true;
  function exact(body){
    assert.equal(body.member,person.id);assert.equal(body.revision,person.revision);
    assert.equal(body.post,post.id);assert.equal(body.scope,post.exchange.scope);
    assert.ok(!Object.hasOwn(body,"body")&&!Object.hasOwn(body,"ticket")&&!Object.hasOwn(body,"detail"));
  }
  owner.handlers.contribute=body=>{
    exact(body);assert.equal(body.action,"approve_exchange");assert.equal(body.approved,true);
    assert.equal(post.exchange.state,"review");
    if(lost){lost=false;return "drop";}
    post.exchange.state="answered";post.exchange.scope="answered";person.revision++;
    return view(true);
  };
  guest.handlers.contribute=body=>{
    exact(body);
    if(body.action==="confirm_exchange"){
      assert.equal(post.exchange.state,"answered");assert.equal(body.confirmed,true);
      post.state="resolved";post.exchange.state="resolved";post.exchange.scope="resolved";
    }else if(body.action==="withdraw_exchange"){
      assert.equal(post.exchange.state,"resolved");delete post.exchange;post.state="reopened";
    }else assert.fail(body.action);
    person.revision++;return view(false);
  };
  for(const x of [owner,guest]){
    await x.open("/#activity");await x.p.click("#community > summary");
  }
  const op=owner.p.locator("#community-panel"),gp=guest.p.locator("#community-panel");
  await op.locator('[data-project="trial"] > summary').click();
  await op.getByText(/Earlier note\. Ask the owner directly/).waitFor();
  await gp.getByText(/Aporte anterior\. Consulta al responsable/).waitFor();
  for(const panel of [op,gp]){
    assert.equal(await panel.locator('[name=topic], [name=detail]').count(),0);
    assert.doesNotMatch(await panel.innerText(),/Ask the AI Community lead|Consultar a la IA de Comunidad|Teach or challenge|Aportar o cuestionar|Approve note for AI review/);
  }
  assert.equal(await op.getByText("Share reviewed reply").count(),0);
  assert.equal(await gp.getByText("Confirmar solución").count(),0);
  // Only an already recorded review can be published. A refresh does not
  // create this draft or send anything to a model; the fixture is archival.
  post.exchange={...post.exchange,state:"review",scope:"review",answer:"Comprueba la etiqueta completa."};
  const refresh=async(page,panel,label)=>{
    const done=page.waitForResponse(r=>r.url().endsWith("op=community"));
    await panel.getByText(label).click();await done;
    await page.waitForFunction(()=>!document.querySelector("#community-panel").inert);
  };
  await refresh(owner.p,op,"Refresh projects");await refresh(guest.p,gp,"Actualizar proyectos");
  await op.getByText(post.exchange.answer,{exact:true}).waitFor();
  await gp.getByText(/debe revisar la respuesta/).waitFor();
  assert.equal(await gp.getByText(post.exchange.answer,{exact:true}).count(),0);
  assert.equal(await gp.getByText("Share reviewed reply").count(),0);
  assert.equal(await gp.getByText("Confirmar solución").count(),0);
  const approve=op.getByRole("button",{name:"Share reviewed reply",exact:true});
  owner.p.once("dialog",d=>d.dismiss());await approve.click();assert.equal(owner.posts.length,0);
  owner.p.once("dialog",d=>d.accept());await approve.click();await op.getByText(/Could not confirm/).waitFor();
  owner.p.once("dialog",d=>d.accept());await approve.click();
  await op.getByText("Share reviewed reply").waitFor({state:"hidden"});
  assert.equal(owner.posts.length,2);assert.deepEqual(owner.posts[0].body,owner.posts[1].body);
  await refresh(guest.p,gp,"Actualizar proyectos");
  await gp.getByText(post.exchange.answer,{exact:true}).waitFor();
  const confirm=gp.getByRole("button",{name:"Confirmar solución",exact:true});
  guest.p.once("dialog",d=>d.dismiss());await confirm.click();assert.equal(guest.posts.length,0);
  guest.p.once("dialog",d=>d.accept());await confirm.click();await gp.getByText("Confirmaste la solución").waitFor();
  guest.p.once("dialog",d=>d.accept());await gp.getByText("Retirar intercambio").click();
  await gp.getByText("En horizontal cambia el nombre.").waitFor({state:"hidden"});
  await gp.getByText("Pregunta personal").waitFor();await gp.getByText("Sigue pendiente").waitFor();
  assert.deepEqual(guest.posts.map(r=>r.body.action),["confirm_exchange","withdraw_exchange"]);
  for(const panel of [op,gp])assert.equal(await panel.evaluate(e=>e.scrollWidth-e.clientWidth),0);
});

for(const width of [320,390])test("Contributor normal question drafts survive only their own current form at "+width,async t=>{
  const {p,open,user,handlers,posts,reads}=await portal(t,{role:"viewer",width});
  user.community=true;
  const person={id:9,revision:1,state:"active",posts:[]};
  const project={id:"trial",label:"Prueba",brief:"Usa la guía.",kind:"es-zksys",
    start:now-5,initial_end:now+604795,end:now+1209595,members:[person]};
  const projects=[project];
  handlers.community=()=>({owner:false,can_invite:false,now,projects});
  await open("/#activity");await p.click("#community > summary");
  const panel=p.locator("#community-panel"),form=panel.locator('[data-key="post-9"]');
  const kind=form.locator('[name=action]'),note=form.locator('[name=body]');
  await kind.selectOption("question");
  const copy="El selector solo aparece cuando cierro la guía.";await note.fill(copy);
  const refresh=async()=>{
    const done=p.waitForResponse(r=>r.url().endsWith("op=community"));
    await panel.getByText("Actualizar proyectos").click();await done;
    await p.waitForFunction(()=>!document.querySelector("#community-panel").inert);
  };
  await refresh();assert.ok(await note.isVisible());assert.equal(await note.inputValue(),copy);
  await kind.selectOption("proposal");await note.focus();await note.evaluate(e=>e.setSelectionRange(3,11));
  projects.push({...project,id:"other",label:"Otro proyecto",members:[{id:10,revision:1,state:"active",posts:[]}]});
  await p.clock.fastForward(22000);await panel.getByText(/Otro proyecto/).waitFor();
  assert.equal(await note.inputValue(),copy);assert.equal(await kind.inputValue(),"proposal");
  assert.equal(await panel.locator('[data-key="post-10"] [name=body]').inputValue(),"");
  assert.deepEqual(await note.evaluate(e=>[document.activeElement===e,e.selectionStart,e.selectionEnd]),[true,3,11]);
  p.once("dialog",d=>d.dismiss());await p.click('[data-view="team"]');
  await p.waitForURL("**/#activity");assert.equal(await note.inputValue(),copy);
  // The old membership is no longer visible. A new project or actor never
  // receives the unsent draft from the retired member's form.
  projects.shift();await refresh();await note.waitFor({state:"hidden"});
  assert.equal(await panel.locator('[data-key="post-10"] [name=body]').inputValue(),"");
  user.community=false;
  await p.clock.fastForward(5600);await p.locator("#community").waitFor({state:"hidden"});
  assert.equal(await panel.locator('[name=body]').count(),0);
  assert.ok(!reads.includes("learning")&&!reads.includes("briefing"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("New human contributor question and owner answer stay private without hosted offer at "+width,async t=>{
  const owner=await portal(t,{width}),guest=await portal(t,{role:"viewer",width}),other=await portal(t,{role:"viewer",width});
  for(const x of [owner,guest,other])x.user.community=true;
  other.user.email="other@example.invalid";
  const member={id:9,revision:1,state:"active",posts:[]},elsewhere={id:10,revision:1,state:"active",posts:[]};
  const project={id:"trial",kind:"es-zksys",label:"Prueba",brief:"Usa la guía.",evidence:[],
    start:now-1,initial_end:now+604799,end:now+1209599};
  const show=(own,members)=>({owner:own,can_invite:false,now,projects:[{...project,members}]});
  owner.handlers.community=()=>show(true,[member,elsewhere]);guest.handlers.community=()=>show(false,[member]);
  other.handlers.community=()=>show(false,[elsewhere]);
  const question="¿Cuál es mi siguiente paso privado?",answer="Revisa tu etiqueta del explorador.";
  guest.handlers.contribute=body=>{
    assert.equal(body.member,member.id);assert.equal(body.revision,member.revision);
    if(body.action==="question"){
      assert.equal(body.body,question);member.posts.push({id:61,ticket:21,state:"pending",kind:"question",body:question});
    }else{
      assert.equal(body.action,"resolve");assert.equal(body.post,61);member.posts[0].state="resolved";
    }
    member.revision++;return guest.handlers.community();
  };
  owner.handlers.contribute=body=>{
    assert.equal(body.action,"answer");assert.equal(body.member,member.id);assert.equal(body.revision,member.revision);
    assert.equal(body.post,61);assert.equal(body.body,answer);assert.equal(body.approved,true);
    member.posts[0].state="replied";member.posts[0].reply=answer;member.revision++;
    return owner.handlers.community();
  };
  for(const x of [owner,guest,other]){
    await x.open("/#activity");await x.p.click("#community > summary");
  }
  const op=owner.p.locator("#community-panel"),gp=guest.p.locator("#community-panel"),xp=other.p.locator("#community-panel");
  await op.locator('[data-project="trial"] > summary').click();
  await gp.locator('[data-key="post-9"] [name=body]').fill(question);
  await gp.getByRole("button",{name:"Enviar al responsable"}).click();await gp.getByText(question,{exact:true}).waitFor();
  assert.equal(await gp.locator('[name=topic], [name=detail]').count(),0);
  assert.doesNotMatch(await gp.innerText(),/Consultar a la IA de Comunidad|Aportar o cuestionar/);
  await op.getByText("Refresh projects").click();await op.getByText(question,{exact:true}).waitFor();
  const reply=op.locator('[data-key="reply-61-pending"] [name=body]');await reply.fill(answer);
  owner.p.once("dialog",d=>d.accept());await op.getByRole("button",{name:"Share reply",exact:true}).click();
  await op.getByText(answer,{exact:true}).waitFor();
  await gp.getByText("Actualizar proyectos").click();await gp.getByText(answer,{exact:true}).waitFor();
  await xp.getByText("Actualizar proyectos").click();
  await other.p.waitForFunction(()=>!document.querySelector("#community-panel").inert);
  assert.equal(await xp.getByText(question,{exact:true}).count(),0);assert.equal(await xp.getByText(answer,{exact:true}).count(),0);
  assert.equal(await xp.getByRole("button",{name:"Share reply",exact:true}).count(),0);
  await gp.getByText("Se resolvió",{exact:true}).click();await gp.getByText("Confirmaste la solución").waitFor();
  assert.deepEqual(owner.posts.map(r=>r.body.action),["answer"]);
  assert.deepEqual(guest.posts.map(r=>r.body.action),["question","resolve"]);
  assert.deepEqual(other.posts,[]);
  for(const x of [guest,other])assert.ok(!x.reads.includes("settings")&&!x.reads.includes("briefing"));
});

test("Community owner confirms one invitation without exposing Studio management to the viewer",async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width:390});
  user.community=true;
  const projects=[];
  handlers.community=()=>({owner:true,can_invite:true,now,projects});
  handlers.contribute=body=>{
    assert.equal(body.action,"invite");assert.equal(body.approved,true);
    assert.equal(body.email,"viewer@example.invalid");
    projects.push({id:"one",label:body.label,brief:body.brief,kind:body.kind,
      start:now,initial_end:now+604800,end:now+1209600,evidence:[],
      members:[{id:8,state:"invited",revision:1,credit:"",posts:[]}]});
    return handlers.community();
  };
  await open("/#activity");await p.click("#community > summary");
  const area=p.locator("#community-panel");
  await area.getByText("Start an opt-in project").click();
  await area.locator("[name=label]").fill("Prueba");
  await area.locator("[name=brief]").fill("Usa un bloque público.");
  await area.locator("[name=email]").fill("viewer@example.invalid");
  p.once("dialog",d=>d.dismiss());
  await area.getByRole("button",{name:"Invite in Studio"}).click();
  assert.equal(posts.length,0);
  p.once("dialog",d=>d.accept());
  await area.getByRole("button",{name:"Invite in Studio"}).click();
  await area.getByText("Invitation saved in Studio.").waitFor();
  assert.equal(posts.length,1);
  await area.getByText("Prueba · zkSYS en español").click();
  await area.getByText(/Contributor #8 · Invited/).waitFor();
  assert.doesNotMatch(await area.innerText(),/viewer@example.invalid/);
});

for(const width of [320,1180])test("zkSYS developer exercise · consent and signed observation at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{role:"viewer",width});
  user.community=true;
  const member={id:8,state:"invited",revision:1,credit:"",posts:[]};
  const challenge="zk1."+"1".repeat(64);
  const project={id:"pilot",kind:"zksys-build",label:"Genesis",protocol:{sample:"zksys-genesis-1.0.0"},
    observer:"ed25519:"+"a".repeat(64),start:now,enroll_until:now+86400,
    initial_end:now+604800,end:now+1209600,brief:"Try Genesis offline.",members:[member]};
  handlers.community=()=>({owner:false,can_invite:false,now,projects:[project]});
  const receipt={challenge,signature:"synthetic-browser-example"};
  handlers.contribute=body=>{
    assert.equal(body.member,member.id);assert.equal(body.revision,member.revision);
    if(body.action==="join"){
      assert.ok(body.consent&&body.developer_consent);
      member.state="active";member.developer={state:"build",challenge,closes:project.initial_end};
    }else{
      assert.equal(body.action,"developer_result");assert.deepEqual(body.receipt,receipt);
      member.developer={state:"built",opens:now+86400,closes:project.initial_end};
    }
    member.revision++;return handlers.community();
  };
  await open("/#activity");await p.click("#community > summary");
  const area=p.locator("#community-panel"),join=area.getByText("Consent and join the exercise");
  p.once("dialog",d=>d.dismiss());await join.click();assert.equal(posts.length,0);
  p.once("dialog",d=>d.accept());await join.click();
  await area.getByText(challenge,{exact:true}).waitFor();
  assert.equal(await area.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  const input=area.locator("[name=receipt]"),verify=area.getByText("Verify observation");
  await input.fill("incomplete");await verify.click();await area.getByText(/complete JSON/).waitFor();
  assert.equal(posts.length,1);
  await input.fill(JSON.stringify(receipt));await verify.click();
  await area.getByText(/First build verified/).waitFor();
  assert.equal(await input.count(),0);
  assert.ok(!(await area.innerText()).includes(challenge));
  assert.deepEqual(posts.map(row=>row.body.action),["join","developer_result"]);
});

test("zkSYS developer exercise · owner pins observer and prior cohort",async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width:320});
  user.community=true;
  const key="ed25519:"+"a".repeat(64),prior={id:"control",kind:"zksys-build",label:"Earlier Genesis",
    protocol:{sample:"zksys-genesis-1.0.0"},observer:key,start:now-1209600,enroll_until:now-1123200,
    initial_end:now-604800,end:now,brief:"First guide",members:[],evidence:[]};
  handlers.community=()=>({owner:true,can_invite:true,now,projects:[prior]});
  handlers.contribute=body=>{
    assert.equal(body.action,"invite");assert.equal(body.approved,true);
    assert.equal(body.kind,"zksys-build");assert.equal(body.observer,key);
    assert.equal(body.baseline,prior.id);assert.equal(body.brief,"Select Genesis.");
    return handlers.community();
  };
  await open("/#activity");await p.click("#community > summary");
  const area=p.locator("#community-panel");
  await area.getByText("Start an opt-in project").click();
  const observer=area.locator("[name=observer]");
  assert.ok(await observer.isDisabled());
  await area.locator("[name=kind]").selectOption("zksys-build");
  assert.ok(await observer.isVisible());
  await area.locator("[name=label]").fill("Second guide");
  await area.locator("[name=brief]").fill("Select Genesis.");
  await area.locator("[name=email]").fill("viewer@example.invalid");
  await area.locator("[name=baseline]").selectOption(prior.id);
  const submit=area.getByRole("button",{name:"Invite in Studio"});
  await observer.fill("not a public key");await submit.click();
  assert.equal(posts.length,0);
  await observer.fill(key);
  await area.getByText("Refresh projects").click();
  await p.waitForFunction(()=>!document.querySelector("#community-panel").inert);
  assert.equal(await observer.inputValue(),key);
  assert.equal(await area.locator("[name=baseline]").inputValue(),prior.id);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  p.once("dialog",d=>d.accept());await submit.click();
  await area.getByText("Invitation saved in Studio.").waitFor();
  assert.equal(posts.length,1);
  assert.ok(await observer.isDisabled());
});

test("zkSYS developer exercise · owner sees aggregate return task and retired recommendation",async t=>{
  const {p,inspect,posts}=await learningPage(t,320,"activity",board=>{
    Object.assign(board.studies[3],{source:"community",metric:"developer_retention_7d",minimum:5,developer:{
      protocol:{sample:"zksys-genesis-1.0.0",coverage_percent:100,completion_floor_percent:60},
      baseline:{attempts:6,enrolled:6,builds:5,recorded:2},observed:{attempts:6,enrolled:6,builds:6,recorded:5},
      elapsed_seconds:1209600,owner_study_actions:1,retired:true}});
  });
  await inspect("Saved method");
  const text=await p.innerText("#experiments");
  for(const value of ["Verified local exercises","5 built · 2 returned","6 built · 5 returned","336 hours",
      "100% observed","at least 60% built","same build","offline data","retired this recommendation"])assert.ok(text.includes(value),value);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(posts.length,0);
});

async function inboxFixture(t,width){
  const page=await portal(t,{width}),{user,handlers}=page,snapshot=handlers.snapshot;
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  handlers.snapshot=()=>({...snapshot(),inbox:handlers.inbox()});
  return page;
}

async function decisionFixture(t,width){
  const page=await inboxFixture(t,width),{p,handlers}=page;
  const item={category:"Decision",id:13,revision:18,lead_id:"eng",status:"needs_decision",
    title:"Release decision",question:"Can we release the build?",recommendation:"Keep it internal.",
    updated_at:now,work_id:22,work_version:3};
  const items=[item],detail={...item,work:{title:"Build",body:"Reproduction steps"}};
  const receipt={ok:true,version:7,event_id:30,question_id:item.id,member_id:item.lead_id};
  handlers.inbox=()=>items.length?{unread:1,latest:[{thread:"decision:13",id:18,kind:"decision",sender:"eng",
      title:item.title,count:1}]}:{unread:0,latest:[]};
  handlers.briefing=(_member,_before,_job,q)=>q.get("item")==="decision:13"?detail:{items,threads:[],retired:[]};
  return {...page,items,detail,receipt,dialog:p.getByRole("dialog",{name:"Owner decision"})};
}

for(const width of [320,1180])test("Work overview · exact unanswered question and shared activity at "+width,async t=>{
  const {p,open,handlers,posts,items,dialog}=await decisionFixture(t,width);
  const original=handlers.briefing;
  handlers.briefing=(...args)=>({...original(...args),owner_wait:{open:items.length,
    oldest_at:now,answered_30d:0,mean_seconds_30d:null,history:[]}});
  await open();await p.click("#workspace-work");await p.waitForSelector("#work-attention:visible");
  assert.equal(await p.textContent("#work-attention-count"),"1 question needs your answer");
  assert.equal(await p.textContent("#work-tools-heading"),"Tasks & updates");
  await p.waitForSelector("#timeline button");
  assert.match(await p.textContent("#timeline"),/Alex Reed/);
  assert.ok(!await p.isVisible("#shared-projects"));
  await p.click("#work-attention-open");await p.click("#inbox-items button");
  await dialog.locator("textarea").waitFor();
  await dialog.getByRole("button",{name:"Later"}).click();
  items.length=0;await p.clock.fastForward(15000);
  await p.waitForSelector("#work-attention",{state:"hidden"});
  assert.deepEqual(posts,[]);
});

test("Inbox labels each decision once and keeps its status",async t=>{
  const {p,open,handlers}=await inboxFixture(t,390);
  const titles=["Decision needed · Action unconfirmed","Decision needed","Release review"];
  handlers.inbox=()=>({unread:titles.length,latest:titles.map((title,i)=>({
    thread:"decision:"+(13-i),id:18-i,kind:"decision",sender:"eng",title,count:1
  }))});
  await open("/#activity");
  await p.click("#open-inbox");
  assert.deepEqual(await p.locator("#inbox-items .copy small").allTextContents(),
    ["Decision needed · Action unconfirmed","Decision needed","Decision needed · Release review"]);
});

for(const width of [320,1180])test("Owner decision stays in Inbox and Work until answered at "+width,async t=>{
  const {p,open,handlers,posts,items,receipt,dialog}=await decisionFixture(t,width);
  handlers.decision=()=>{if(posts.length===1)return "drop";items.pop();return receipt;};
  await open("/#activity");
  await p.click("#open-inbox");
  await p.locator("#inbox-items button").click();
  await dialog.locator("textarea").waitFor();
  assert.match(await dialog.innerText(),/Sam.*Decision #13/);
  assert.match(await dialog.innerText(),/Can we release the build\?/);
  assert.match(await dialog.innerText(),/Keep it internal/);
  assert.match(await dialog.innerText(),/Work #22 · Revision 3/);
  assert.equal(await dialog.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  await dialog.getByRole("button",{name:"Later"}).click();
  assert.equal(await p.textContent("#inbox-count"),"1");
  assert.deepEqual(posts,[]);
  await p.locator("#initiatives").getByRole("button",{name:"Answer"}).click();
  const send=dialog.getByRole("button",{name:"Send decision"});
  await dialog.locator("textarea").fill("  ");
  assert.ok(await send.isDisabled());
  await dialog.locator("textarea").fill("Hold for the next build.");
  await send.click();
  await dialog.getByText(/No confirmation/).waitFor();
  assert.equal(await dialog.locator("textarea").inputValue(),"Hold for the next build.");
  await send.click();
  await dialog.waitFor({state:"detached"});
  await p.locator("#initiatives article").waitFor({state:"detached"});
  assert.equal(posts.length,2);
  assert.deepEqual(posts[0],posts[1]);
  assert.match(posts[0].body.request_id,/^[a-f0-9-]{36}$/);
  assert.deepEqual(posts[0],{op:"decision",body:{request_id:posts[0].body.request_id,version:7,event_id:13,
    revision:18,member_id:"eng",work_id:22,work_version:3,body:"Hold for the next build."}});
});

for(const width of [320,1180])test("A lost committed decision retries the identical request only on demand at "+width,async t=>{
  const {p,open,handlers,posts,config,items,receipt,dialog}=await decisionFixture(t,width);
  const saved=new Map();
  handlers.decision=body=>{
    if(!saved.has(body.request_id)){
      assert.equal(items.pop().id,body.event_id);
      saved.set(body.request_id,receipt);
      config.version++;
      return "drop";
    }
    if(posts.length===2)return {status:503,error:"Temporary failure"};
    return saved.get(body.request_id);
  };
  await open("/#activity");
  await p.click("#open-inbox");await p.click("#inbox-items button");
  await dialog.locator("textarea").fill("Hold this version.");
  await dialog.getByRole("button",{name:"Send decision"}).click();
  const unknown=dialog.getByText(/Answer unconfirmed.*Check Sam.*private chat/);
  await unknown.waitFor();
  assert.equal(await dialog.locator("textarea").count(),0);
  assert.doesNotMatch(await dialog.innerText(),/Keep it internal|Hold this version/);
  await p.locator("#initiatives article").waitFor({state:"detached"});
  assert.equal(await p.textContent("#inbox-count"),"");
  assert.equal(await p.textContent("#work-count"),"");
  await p.clock.fastForward(32000);
  assert.equal(posts.length,1);
  const retry=dialog.getByRole("button",{name:"Retry same answer"});
  await retry.click();await unknown.waitFor();
  assert.equal(posts.length,2);
  assert.doesNotMatch(await p.textContent("#alert"),/Decision sent/);
  await retry.click();await dialog.waitFor({state:"detached"});
  assert.match(await p.textContent("#alert"),/Decision sent to Sam/);
  assert.deepEqual(posts,[posts[0],posts[0],posts[0]]);
  assert.equal(saved.size,1);
});

for(const width of [320,390])test("Mobile decision receipt stays in view and preserves the next draft at "+width,async t=>{
  const {p,open,handlers,posts,items,receipt,dialog}=await decisionFixture(t,width);
  const sibling={...items[0],id:14,revision:19,lead_id:"dev-1",question:"Publish the comparison?",
    work_id:0,work_version:0};
  items.unshift(sibling);
  const briefing=handlers.briefing;
  handlers.briefing=(...args)=>args[3].get("item")==="decision:14"?sibling:briefing(...args);
  handlers.inbox=()=>({unread:items.length+1,latest:[
    ...items.map(i=>({thread:"decision:"+i.id,id:i.revision,kind:"decision",sender:i.lead_id,title:i.title,count:1})),
    {thread:"dm:eng",id:17,kind:"dm",sender:"eng",count:1}]});
  handlers.decision=()=>{if(posts.length===1){items.pop();return "drop";}return receipt;};
  await open("/#activity");
  await p.locator("#open-inbox").tap();
  await p.locator('#inbox-items [data-thread="decision:13"]').tap();
  const input=dialog.locator("textarea");
  await input.fill("Hold this version.");
  await dialog.getByRole("button",{name:"Send decision"}).tap();
  const retry=dialog.getByRole("button",{name:"Retry same answer"});
  await retry.waitFor();
  if(width===390){
    const current=handlers.briefing;
    handlers.briefing=()=>({status:503,error:"Unavailable"});
    await p.clock.fastForward(6000);
    await p.locator("#alert").getByText(/Connection interrupted/).waitFor();
    handlers.briefing=current;
  }
  await retry.tap();
  await dialog.waitFor({state:"detached"});
  await p.clock.fastForward(6000);
  const status=p.locator("#alert");
  assert.equal(await status.getAttribute("role"),"status");
  assert.match(await status.innerText(),/Decision sent to Sam/);
  const box=await status.boundingBox();
  assert.ok(box.y>=-1&&box.y+box.height<=p.viewportSize().height,JSON.stringify(box));
  assert.equal(await p.textContent("#inbox-count"),"2");
  await p.locator('#initiatives [data-key="Decision-14"]').getByRole("button",{name:"Answer"}).tap();
  await input.fill("Still drafting.");
  await p.clock.fastForward(16000);
  assert.equal(await input.inputValue(),"Still drafting.");
  assert.ok(await input.evaluate(el=>el===document.activeElement));
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

test("A decision withdrawn during submission hides its source and a refused replay stays closed",async t=>{
  const {p,open,handlers,posts,items,dialog}=await decisionFixture(t,390);
  let release;
  const delayed=new Promise(done=>{release=done;});
  handlers.decision=()=>posts.length===1?delayed:{status:409,error:"Decision withdrawn."};
  await open("/#activity");
  await p.locator("#initiatives").getByRole("button",{name:"Answer"}).click();
  await dialog.locator("textarea").fill("Hold.");
  await dialog.getByRole("button",{name:"Send decision"}).click();
  items.pop();
  await p.clock.fastForward(16000);
  await dialog.locator("textarea").waitFor({state:"detached"});
  assert.doesNotMatch(await dialog.innerText(),/Keep it internal/);
  assert.equal(posts.length,1);
  release("drop");
  await dialog.getByRole("button",{name:"Retry same answer"}).click();
  await dialog.getByText(/no longer current/).waitFor();
  assert.ok(await dialog.getByRole("button",{name:"Send decision"}).isDisabled());
  assert.doesNotMatch(await p.textContent("#alert"),/Decision sent/);
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

test("A decision is confirmed only for the exact question, recipient and new answer event",async t=>{
  const {p,open,handlers,posts,items,receipt,dialog}=await decisionFixture(t,390);
  const faults=[{member_id:"dev-1"},{question_id:14},{ok:false},{event_id:0},{event_id:18},
    {event_id:"30"},{event_id:undefined},{version:8},{request_id:"other"}];
  handlers.decision=()=>{
    if(faults.length)return {...receipt,...faults.shift()};
    items.pop();return receipt;
  };
  await open("/#activity");
  await p.locator("#initiatives").getByRole("button",{name:"Answer"}).click();
  await dialog.locator("textarea").fill("Hold.");
  const send=dialog.getByRole("button",{name:"Send decision"});
  const count=faults.length;
  for(let i=0;i<count;i++){
    await send.click();await dialog.getByText(/No confirmation/).waitFor();
    assert.doesNotMatch(await p.textContent("#alert"),/Decision sent/);
    assert.equal(await dialog.locator("textarea").inputValue(),"Hold.");
    assert.equal(posts.length,i+1);
  }
  await send.click();await dialog.waitFor({state:"detached"});
  assert.match(await p.textContent("#alert"),/Decision sent to Sam/);
  assert.deepEqual(posts,Array(count+1).fill(posts[0]));
});

test("Decision details stay bound to the Inbox recipient and Work revision",async t=>{
  const {p,open,posts,items,detail,dialog}=await decisionFixture(t,390);
  await open("/#activity");
  const stale=dialog.getByText(/no longer current/);
  const later=dialog.getByRole("button",{name:"Later"});
  detail.lead_id="dev-1";
  await p.click("#open-inbox");await p.click("#inbox-items button");await stale.waitFor();
  assert.equal(await dialog.locator("textarea").count(),0);
  await later.click();
  detail.lead_id="eng";detail.work_version++;
  const answer=p.locator("#initiatives").getByRole("button",{name:"Answer"});
  await answer.click();await stale.waitFor();
  assert.doesNotMatch(await dialog.innerText(),/Keep it internal/);
  await later.click();
  detail.work_version--;
  await answer.click();await dialog.locator("textarea").fill("Hold.");
  items[0].work_version++;
  await p.clock.fastForward(16000);await stale.waitFor();
  assert.equal(await dialog.locator("textarea").count(),0);
  assert.deepEqual(posts,[]);
});

for(const width of [320,390,1180])test("Owner wait follows the direct question and clears on role change "+width,async t=>{
  const {p,open,handlers,posts,user}=await inboxFixture(t,width);
  const item={category:"Decision",id:5,revision:5,lead_id:"eng",status:"needs_decision",route:"direct",
    title:"Network choice",question:"Should the draft stay private?",recommendation:"",
    updated_at:now-3780,work_id:0,work_version:0};
  const items=[item],owner_wait={open:1,oldest_at:item.updated_at,answered_30d:0,mean_seconds_30d:null,
    superseded_30d:1,unavailable:1,history:[{id:4,status:"superseded"},{id:3,status:"unavailable"}]};
  handlers.inbox=()=>items.length?{unread:1,latest:[{thread:"decision:5",id:5,kind:"decision",sender:"eng",
      title:item.title,count:1}]}:{unread:0,latest:[]};
  handlers.briefing=(_member,_before,_job,q)=>q.get("item")==="decision:5"?
    item:{items,threads:[],retired:[],owner_wait};
  handlers.decision=()=>{
    items.pop();
    owner_wait.history.unshift({id:item.id,status:"answered",route:"direct",title:item.title,lead_id:"eng",
      wait_seconds:3780,requested_at:item.updated_at,answered_at:now});
    Object.assign(owner_wait,{open:0,oldest_at:null,answered_30d:1,mean_seconds_30d:3780});
    return {ok:true,version:7,event_id:6,question_id:5,member_id:"eng"};
  };
  await open("/#activity");
  const panel=p.locator("#owner-wait");
  await panel.getByText(/1 waiting · oldest 1h 3m/).click();
  await panel.getByText("Decision #4 · Superseded").waitFor();
  await panel.getByText("Decision #3 · Unavailable").waitFor();
  assert.doesNotMatch(await panel.innerText(),/average wait/);
  await p.locator("#initiatives").getByText("Waiting 1h 3m").waitFor();
  await p.click("#open-inbox");await p.click("#inbox-items button");
  const dialog=p.getByRole("dialog",{name:"Owner decision"});
  await dialog.locator("textarea").fill("Keep this draft internal.");
  assert.doesNotMatch(await dialog.innerText(),/recommendation/);
  await dialog.getByRole("button",{name:"Send decision"}).click();
  await dialog.waitFor({state:"detached"});
  await panel.getByText(/None waiting/).waitFor();
  await panel.getByText(/Answered in 1h 3m/).waitFor();
  assert.match(await panel.innerText(),/1 answered · 1h 3m average wait/);
  assert.equal(await panel.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.revision,5);
  handlers.session=()=>({...user,role:"viewer",briefing:false});
  await p.clock.fastForward(16000);
  await panel.waitFor({state:"hidden"});
  assert.equal(await panel.textContent(),"");
});

test("A withdrawn decision closes its source and cannot be submitted",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,390);
  const item={category:"Decision",id:5,revision:6,lead_id:"eng",status:"needs_decision",title:"Review",question:"Release?",
              recommendation:"Private recommendation",updated_at:now,work_id:0,work_version:0};
  let visible=true;
  handlers.inbox=()=>visible?{unread:1,latest:[{thread:"decision:5",id:6,kind:"decision",sender:"eng",
      title:item.title,count:1}]}:{unread:0,latest:[]};
  handlers.briefing=(_member,_before,_job,q)=>q.get("item")==="decision:5"?
    item:{items:visible?[item]:[],threads:[],retired:[]};
  await open("/#activity");
  await p.click("#open-inbox");await p.click("#inbox-items button");
  const dialog=p.getByRole("dialog",{name:"Owner decision"});
  await dialog.locator("textarea").fill("Hold.");
  visible=false;await p.clock.fastForward(16000);
  await dialog.getByText(/no longer current/).waitFor();
  assert.doesNotMatch(await dialog.innerText(),/Private recommendation/);
  assert.ok(await dialog.getByRole("button",{name:"Send decision"}).isDisabled());
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Identify same-subject messages and restore batches at "+width,async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,width);
  handlers.inbox=()=>({unread:0,latest:[]});
  const recipients=["eng","dev-1"];
  handlers.cleanup=data=>data?{}:({digest:"reviewed",items:recipients.map((peer,n)=>({
    thread:"pair:coordinator:"+peer,title:"Account choices",key:"message:"+(21+n),
    posts:[{actor:"coordinator",id:21+n,body:"Please ask your reports."}]
  })),deleted:recipients.map((peer,n)=>({sender:"coordinator",recipient:peer,first_message:11+n,
    rooms:0,posts:1,id:"batch-"+n}))});
  await open("/#activity");await p.click("#open-inbox");await p.click("#organize>summary");
  const section=p.locator("#cleanup-results");
  const choose=section.getByRole("checkbox",{name:/Aster → Alex Reed.*#22/});
  await choose.check();
  await section.getByRole("button",{name:"Move 1 to Trash"}).click();
  await p.waitForFunction(()=>document.querySelector("#cleanup-results input:not(:disabled)")!==null);
  assert.equal(await section.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  await section.getByRole("button",{name:/Restore 1 message.*Aster → Sam.*#11/}).click();
  await p.waitForFunction(()=>document.querySelector("#cleanup-results input:not(:disabled)")!==null);
  assert.deepEqual(posts,[{op:"cleanup",body:{digest:"reviewed",selected:["message:22"]}},
                          {op:"cleanup",body:{restore:"batch-0"}}]);
});

test("Inbox opens a buried mention before reading it and preserves counts beyond 64 threads",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,320);
  const latest=Array.from({length:64},(_,i)=>({thread:"group:"+(i+1),id:100-i,title:"Group "+(i+1),
    sender:"eng",count:1,kind:"mention"}));
  handlers.inbox=()=>({unread:67,latest});
  handlers.conversation=(thread,before)=>({thread,group:{id:1,title:"Group 1",revision:1,members:["eng","dev-1"]},
    before:before?null:106,items:[{id:before?100:145,member_id:"eng",body:before?"@owner verify":"Other post",created_at:now}]});
  handlers.seen=body=>body;
  // Observe the receipt before another refresh can repair a short count.
  await pauseBeforeOpen(p,10);
  await open("/#activity");await p.tap("#open-inbox");
  assert.equal(await p.locator("#inbox-items button").count(),64);
  assert.equal(await p.locator("#chat-inbox").evaluate(e=>e.scrollWidth-e.clientWidth),0);
  await p.locator("#inbox-items button").first().press("Enter");
  await p.waitForSelector('#open-inbox[aria-label="Inbox, 66 unread"]',{state:"attached"});
  assert.match(await p.innerText("#messages article:focus"),/@owner verify/);
  assert.deepEqual(posts,[{op:"seen",body:{thread:"group:1",through:100}}]);
});

for(const lost of [false,true])test("Inbox alerts require opt-in and keep a newer DM after a "+(lost?"lost":"late")+" read receipt",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,1180);
  await p.addInitScript(()=>{
    window.notices=[];window.requests=0;
    window.Notification=class{
      static permission="default";
      static async requestPermission(){window.requests++;return this.permission="granted";}
      constructor(title,options){this.title=title;this.options=options;notices.push(this);}
      close(){this.closed=true;this.onclose?.();}
    };
    let hidden=false;
    Object.defineProperty(document,"hidden",{get:()=>hidden});
    document.hasFocus=()=>!hidden;
    window.hideTab=value=>{hidden=value;document.dispatchEvent(new Event("visibilitychange"));};
  });
  let id=0,release;
  const pending=new Promise(resolve=>{release=resolve;});
  const thread="dm:coordinator";
  handlers.inbox=()=>id?{unread:1,latest:[{id,thread,kind:"dm",sender:"coordinator",count:1}]}:{unread:0,latest:[]};
  handlers.messages=member=>({member,items:[{id,member_id:member,body:"Private content "+id,created_at:now}]});
  handlers.seen=body=>body.through===1?pending:body;
  await open("/#activity");await p.click("#open-inbox");
  assert.equal(await p.evaluate(()=>requests),0);
  await p.click("#inbox-notify");await p.click("#inbox-close");
  assert.equal(await p.evaluate(()=>requests),1);
  await p.evaluate(()=>hideTab(true));id=1;
  await p.clock.fastForward(16000);await p.waitForFunction(()=>notices.length===1);
  assert.doesNotMatch(await p.evaluate(()=>JSON.stringify(notices)),/Private content/);
  await p.evaluate(()=>{hideTab(false);notices[0].onclick();});
  await p.waitForSelector('#messages [data-message="1"]');
  await p.evaluate(()=>hideTab(true));id=2;
  await p.clock.fastForward(16000);await p.waitForFunction(()=>notices.length===2);
  const prior=p.waitForEvent(lost?"requestfailed":"requestfinished",r=>r.url().includes("op=seen"));
  release(lost?"drop":{through:1});await prior;
  const poll=p.waitForResponse(r=>r.url().includes("op=inbox"));
  await p.clock.fastForward(16000);await poll;
  assert.equal(await p.evaluate(()=>notices.length===2&&!notices[1].closed),true);
  assert.equal(await p.getAttribute("#open-inbox","aria-label"),"Inbox, 1 unread");
  await p.evaluate(()=>hideTab(false));
  await p.waitForSelector('#open-inbox[aria-label="Inbox"]',{state:"attached"});
  assert.equal(await p.evaluate(()=>notices[1].closed),true);
  assert.deepEqual(posts,[1,2].map(through=>({op:"seen",body:{thread,through}})));
});

test("Sign-in waits for the account choice, sends the nonce to GIS, handles denial and allows retry",async t=>{
  const {p,open,posts,scripts,handlers,user}=await portal(t,{width:390});
  handlers.login=()=>({status:403,error:"Denied"});
  await open("/signin.html");
  assert.deepEqual(posts,[{op:"nonce",body:{}}]);
  assert.deepEqual(await p.evaluate(()=>{
    const {nonce,client_id,auto_select}=google.accounts.id.options;return {nonce,client_id,auto_select};
  }),{nonce:"test-challenge",client_id:"fake-client-id",auto_select:false});
  await p.click("#google button");
  await p.waitForSelector("#retry");
  assert.match(await p.textContent("#feedback"),/not authorized/i);
  handlers.login=()=>user;
  await p.click("#retry");
  await p.click("#google button");
  await p.waitForSelector("#workspace");
  assert.equal(await p.textContent("#account"),user.email+" · owner");
  assert.deepEqual(posts.map(m=>m.op),["nonce","login","nonce","login"]);
  assert.deepEqual(posts[3].body,{credential:"simulated-credential"});
  assert.equal(scripts.length,2);
  await p.click("#logout");
  await p.waitForSelector("#google button");
  assert.deepEqual(posts.slice(4),[{op:"logout",body:{}},{op:"nonce",body:{}}]);
});

test("Independent activity counts actual reports and observed work, not assignments",async t=>{
  const {p,open,handlers}=await portal(t,{width:390}),original=handlers.snapshot;
  let stamp=now;
  let independent=[
    {id:"coordinator",rank:"coordinator",independent:true,working:false,assignment:{active:true,title:"Pending work",at:now}},
    {id:"eng",independent:true,working:false,activity_status:{source:"reported",state:"working",at:now,expires:now+30}},
    {id:"dev-1",independent:true,working:true,live:[{label:"Running a job"}]}
  ];
  handlers.snapshot=()=>{
    const saved=original();
    return {...saved,now:stamp,members:saved.members.map((person,i)=>({...person,...independent[i]}))};
  };
  await open();
  await p.click("#team-people");
  const card=id=>p.locator('#people [data-member="'+id+'"] .time');
  assert.equal(await p.textContent("#working-label"),"Working now");
  assert.equal(await p.textContent("#working"),"2");
  assert.match(await p.getAttribute("#working","title"),/1 observed · 1 reported working/);
  assert.equal(await card("coordinator").textContent(),"Activity unknown");
  assert.equal(await card("eng").textContent(),"Working (reported)");
  assert.equal(await card("dev-1").textContent(),"Running a job");
  stamp=now+31;
  independent[2]={...independent[2],working:false,live:[],activity_status:{source:"reported",state:"idle",at:stamp,expires:stamp+120}};
  await p.clock.fastForward(12500);
  await p.waitForFunction(()=>document.querySelector("#working").textContent==="0");
  assert.equal(await card("eng").textContent(),"Activity unknown");
  assert.equal(await card("dev-1").textContent(),"Idle (reported)");
});

test("Viewer can browse and search at phone width, with no private fetch, Google script or write",async t=>{
  const {p,open,reads,posts,scripts}=await portal(t,{role:"viewer",width:390});
  await open("/#settings");
  assert.equal(await p.isVisible("#prefs"),false);
  assert.equal(await p.isVisible("#settings"),false);
  assert.equal(await p.isVisible("#heartbeat"),false);
  assert.equal(await p.textContent("#members"),"3");
  assert.equal(await p.textContent("#working"),"1");
  await p.click('[data-group="engineering"]');
  await p.fill("#find","developer");
  assert.equal(await p.locator("#people button").count(),1);
  await p.click("#people button");
  assert.equal(await p.textContent("#person"),"Alex Reed");
  assert.equal(await p.isVisible("#chat"),false);
  await p.click("#close");
  await p.click('[data-view="activity"]');
  await p.click("#jobs button");
  assert.equal(await p.textContent("#person"),"Sam");
  await p.click("#reports button");
  assert.equal(await p.textContent("#person"),"Alex Reed");
  assert.equal(await p.isVisible("#chat"),false);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);
  assert.deepEqual([...posts,...scripts],[]);
});

for(const width of [320,1180])test("Viewer profile fits its public content and scrolls long reports at "+width,async t=>{
  const {p,open,handlers,reads,posts}=await portal(t,{role:"viewer",width});
  const roster=handlers.snapshot().members;
  for(let i=0;i<30;i++)roster.push({id:"report-"+i,manager_id:"coordinator",sector:"engineering",
    name:"Senior specialist of the engineering group "+String(i).padStart(2,"0"),role:"Developer",independent:true});
  await open();
  await p.click("#team-people");
  const leaf=p.locator('#people [data-member="dev-1"]');
  await leaf.click();await p.waitForSelector("#detail[open].view-only");
  const card=await p.locator("#detail").boundingBox();
  assert.ok(card.height<240&&card.y>0&&card.y+card.height<=760,JSON.stringify(card));
  await p.keyboard.press("Escape");assert.ok(await leaf.evaluate(el=>el===document.activeElement));
  await p.click('#people [data-member="coordinator"]');
  await p.waitForSelector("#reports button:last-child");
  const panel=p.locator("#person-more"),end=p.locator("#reports button:last-child");
  assert.ok(await panel.evaluate(e=>e.scrollHeight>e.clientHeight));
  await end.scrollIntoViewIfNeeded();
  const bottom=await end.boundingBox(),bounds=await panel.boundingBox(),dialog=await p.locator("#detail").boundingBox();
  assert.ok(bottom.y>=bounds.y-1&&bottom.y+bottom.height<=Math.min(bounds.y+bounds.height,dialog.y+dialog.height)+1,
    JSON.stringify({bottom,bounds,dialog}));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.click("#close");
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Shared work · stable keyboard selection and safe focus return at "+width,async t=>{
  const {p,open,handlers,posts}=await portal(t,{role:"viewer",width});
  const snapshot=handlers.snapshot();
  snapshot.activity=[{id:1,member_id:"dev-1",kind:"work",at:now-60}];
  snapshot.cases=[{id:5,lead_id:"eng",title:"Case #5",status:"in_review",updated_at:now-55}];
  snapshot.projects=[{id:5,lead_id:"dev-1",title:"Project #5",status:"active",updated_at:now-60}];
  handlers.snapshot=()=>snapshot;
  await open("/#activity");
  const event=p.locator("#timeline button").filter({hasText:"Alex Reed"}),first=await event.elementHandle();
  const pulse=async()=>{
    const previous=await p.textContent("#sync");
    await p.clock.fastForward(5200);
    await p.waitForFunction(n=>document.getElementById("sync").textContent.startsWith("Updated")&&document.getElementById("sync").textContent!==n,previous);
  };
  await event.focus();await pulse();
  assert.ok(await first.evaluate(el=>el.isConnected&&document.activeElement===el));
  snapshot.activity.unshift({id:2,member_id:"eng",kind:"progress",at:now-5});
  await pulse();
  assert.equal(await p.locator("#timeline button").count(),2);
  assert.ok(await event.evaluate(el=>document.activeElement===el));
  const work=p.locator("#jobs button").filter({hasText:"Case #5"});
  assert.match(await work.ariaSnapshot(),/button "Case #5 · in review Sam/);
  await work.focus();await p.keyboard.press("Enter");
  await p.waitForSelector("#detail[open]");
  assert.equal(await p.textContent("#person"),"Sam");
  snapshot.cases[0].status="checked";snapshot.projects[0].updated_at=now-1;
  await pulse();await p.keyboard.press("Escape");
  assert.ok(await work.evaluate(el=>document.activeElement===el));
  snapshot.cases[0].lead_id="coordinator";await pulse();
  assert.ok(await p.locator("#shared-activity h2").filter({hasText:"Projects & cases"}).evaluate(el=>document.activeElement===el));
  assert.equal(await p.locator("#jobs button:focus").count(),0);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Team roster · search above long reporting structure, switch and reset at "+width,async t=>{
  const {p,open,handlers,reads,posts}=await portal(t,{role:"viewer",width});
  const roster=handlers.snapshot().members;
  for(let i=0;i<24;i++)roster.push({id:"lead-"+i,manager_id:"coordinator",sector:"engineering",name:"Lead "+i,role:"Lead"});
  await open();
  const field=p.getByRole("searchbox",{name:"Search by name, role or department"});
  assert.ok(await field.evaluate(el=>el.getBoundingClientRect().top>=0&&el.getBoundingClientRect().bottom<=innerHeight));
  assert.ok(await p.isVisible("#team-map")&&await p.isHidden("#people"));
  assert.equal(await p.locator("#people button").count(),0);
  await field.focus();
  assert.equal(await p.textContent("#directory-count"),"27 members");
  assert.equal(await p.getAttribute("#directory-count","role"),"status");
  await p.locator('#filters [data-group="engineering"]').click();
  assert.equal(await p.textContent("#directory-count"),"26 of 27 members");
  await field.fill("unmatched");
  assert.equal(await p.textContent("#directory-count"),"0 of 27 members");
  assert.match(await p.textContent("#people"),/No matching members/);
  await p.getByRole("button",{name:"Clear search and filters"}).press("Enter");
  assert.ok(await field.evaluate(el=>document.activeElement===el));
  assert.equal(await field.inputValue(),"");
  assert.equal(await p.locator('#filters [aria-pressed="true"]').getAttribute("data-group"),"");
  assert.equal(await p.textContent("#directory-count"),"27 members");
  assert.ok(await p.isVisible("#team-map")&&await p.isHidden("#people"));
  await field.fill("Lead 8");
  assert.ok(await p.isHidden("#team-map")&&await p.isVisible("#people"));
  assert.equal(await p.textContent("#people strong"),"Lead 8");
  await field.fill("lead-8");assert.equal(await p.textContent("#people strong"),"Lead 8");
  await field.fill("");
  assert.ok(await p.isVisible("#team-map"));
  await p.click("#team-people");await field.fill("Lead 8");await field.fill("");
  assert.ok(await p.isVisible("#people")&&await p.isHidden("#team-map"));
  assert.equal(await p.locator("#branches button").count(),0);
  await p.click("#team-hierarchy");
  assert.ok(await p.isVisible("#team-map"));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(await p.title(),"Team · Syscoin Studio");
  await p.click("#workspace-work");await p.waitForSelector("#activity:visible");
  assert.equal(await p.title(),"Work · Syscoin Studio");
  await p.click('#nav [data-view="team"]');await p.waitForSelector("#team:visible");
  assert.equal(await p.title(),"Team · Syscoin Studio");
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Departments · filters and profiles use the roster’s names at "+width,async t=>{
  const {p,open,handlers,reads,posts}=await portal(t,{role:"viewer",width});
  const roster=handlers.snapshot().members;
  const department="Études de marché et partenariats internationaux · 東京";
  const long="InternationalStandardsAndInteroperabilityWorkingGroup".padEnd(60,"研");
  const sectors=["marketing","community","developers",department,long,"constructor","toString","__proto__","Everyone","Coordination"];
  sectors.forEach((sector,i)=>roster.push({id:"test-"+i,sector,name:"Steward "+i,
    role:"Research partner",manager_id:i<5?"coordinator":"eng"}));
  const snapshot=handlers.snapshot();
  handlers.snapshot=()=>({...snapshot,departments:[{name:"Planning",purpose:"Owner plan"}]});
  await open();
  assert.ok(!(await p.innerText("#directory")).includes("Owner plan"));
  assert.deepEqual(await p.locator("#filters button").allTextContents(),
    ["Everyone","Coordination","Engineering","Marketing","Community","Developers",department,long,
      "constructor","toString","__proto__","Department · Everyone","Department · Coordination"]);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&
    [...document.querySelectorAll("#filters button,.person")].every(el=>el.scrollWidth<=el.clientWidth+1)));
  await p.fill("#find","E\u0301TUDES");
  assert.deepEqual(await p.locator("#people strong").allTextContents(),["Steward 3"]);
  await p.fill("#find","etudes steward 3");
  assert.deepEqual(await p.locator("#people strong").allTextContents(),["Steward 3"]);
  await p.fill("#find","partner");
  await p.locator('#filters [data-group="__proto__"]').click();
  assert.deepEqual(await p.locator("#people strong").allTextContents(),["Steward 7"]);
  await p.getByRole("button",{name:long,exact:true}).click();
  assert.deepEqual(await p.locator("#people small").allTextContents(),["Research partner · "+long]);
  await p.click("#people button");
  assert.match(await p.innerText("#description"),new RegExp(long+" · Reports to Aster"));
  assert.ok(await p.locator("#person-more").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Team hierarchy · wide and deep reporting without losing activity or focus at "+width,async t=>{
  const {p,open,handlers,posts,reads}=await portal(t,{width});
  const roster=handlers.snapshot().members;
  for(const person of roster)person.independent=true;
  roster[1].working=false;roster[1].activity_status={source:"reported",state:"working",at:now,expires:now+120};
  roster[1].assignment={key:"peer:review",title:"Review native verifier rollout",active:true,at:now-120};
  roster[2].activity_status={source:"reported",state:"waiting",at:now,expires:now+120};
  roster[2].assignment={key:"peer:check",title:"Check independent proof benchmarks",active:true,at:now-180};
  for(let i=0;i<5;i++)roster.push({id:"lead-"+i,manager_id:"coordinator",sector:"engineering",name:"Lead "+i,role:"Lead",independent:true});
  Object.assign(roster.find(p=>p.id==="lead-0"),{independent:false,assignment:{key:"peer:done",title:"Publish the reviewed result",active:false,at:now-3600}});
  Object.assign(roster.find(p=>p.id==="lead-1"),{activity_status:{source:"reported",state:"paused",at:now,expires:now+120}});
  await p.emulateMedia({reducedMotion:"reduce"});
  roster.push({id:"deep",manager_id:"dev-1",sector:"engineering",name:"Deep specialist",role:"Developer",independent:true},
    {id:"deeper",manager_id:"deep",sector:"engineering",name:"Senior individual contributor",role:"Research",independent:true});
  await open();await p.waitForSelector("#branches > .report-branch:last-child");
  assert.equal(await p.locator("#branches > .report-branch").count(),6);
  assert.equal(await p.locator("#branches [data-member=deep]").count(),0);
  await p.click("#team-people");
  assert.match(await p.locator("#people [data-member=eng] .person-structure").textContent(),/Reports to Aster.*1 direct report/);
  assert.equal(await p.locator("#people [data-member=eng] .time").textContent(),"Working (reported)");
  await p.click("#team-hierarchy");
  const member=id=>p.locator('#branches [data-member="'+id+'"]');
  assert.equal(await member("eng").locator(".person-task").innerText(),"Assigned · 2m ago\nReview native verifier rollout");
  assert.equal(await member("lead-0").locator(".person-task").innerText(),"Publish the reviewed result");
  assert.equal(await member("lead-0").locator(".time").innerText(),"Last task · 1h ago");
  assert.equal(await member("lead-1").locator(".time").getAttribute("data-state"),"paused");
  assert.equal(await member("lead-2").locator(".time").getAttribute("data-state"),"unknown");
  assert.ok(await member("eng").locator(".person-task").isVisible());
  assert.ok(await member("eng").locator(".time").evaluate(el=>getComputedStyle(el,"::before").animationName==="none"));
  const connected=()=>p.locator("#branches").evaluate(el=>parseFloat(getComputedStyle(el).borderInlineStartWidth)>0&&
    [...el.children].every(branch=>parseFloat(getComputedStyle(branch,"::before").width)>0&&getComputedStyle(branch,"::before").display!=="none"));
  assert.ok(await connected());
  const disclosure=id=>p.locator('#branches [data-report-branch="'+id+'"]');
  await disclosure("eng").press("Enter");
  await p.waitForSelector('#branches [data-member="dev-1"]');
  await disclosure("dev-1").press("Enter");await p.waitForSelector('#branches [data-member="deep"]');
  await disclosure("deep").press("Enter");await p.waitForSelector('#branches [data-member="deeper"]');
  assert.equal(await p.locator('#branches [data-member="deeper"]').count(),1);
  assert.match(await p.locator('#branches [data-member="deeper"] .person-structure').textContent(),/Reports to Deep specialist/);
  assert.equal(await member("dev-1").locator(".time").getAttribute("data-state"),"waiting");
  assert.equal(await member("dev-1").locator(".person-task").innerText(),"Assigned · 3m ago\nCheck independent proof benchmarks");
  assert.ok(await connected());
  await disclosure("eng").press("Enter");await member("deeper").waitFor({state:"detached"});
  await disclosure("eng").press("Enter");await member("deeper").waitFor();
  await p.click("#team-people");await p.click("#team-hierarchy");await member("deeper").waitFor();
  await disclosure("deep").focus();
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&
    [...document.querySelectorAll("#branches .person,#branches summary")].every(el=>el.scrollWidth<=el.clientWidth+1)));
  // Signed status and member changes redraw the current tree, preserving the disclosure and keyboard focus.
  roster[1].activity_status={source:"reported",state:"idle",at:now+2,expires:now+120};
  await p.clock.fastForward(5100);await p.waitForSelector('#branches [data-member=eng] .time:text-is("Idle (reported)")');
  assert.equal(await p.locator("#branches details[open]").count(),3);
  assert.ok(await disclosure("deep").evaluate(el=>document.activeElement===el));
  assert.equal(await member("eng").locator(".time").getAttribute("data-state"),"idle");
  assert.ok(await connected());
  await p.locator('#branches [data-member="deeper"]').click();await p.waitForSelector('#person:text-is("Senior individual contributor")');
  assert.match(await p.textContent("#description"),/Reports to Deep specialist/);
  await p.click("#close");await p.waitForSelector("#detail",{state:"hidden"});
  assert.ok(await p.locator('#branches [data-member="deeper"]').evaluate(el=>document.activeElement===el));
  roster.find(x=>x.id==="deeper").manager_id="lead-0";
  await p.clock.fastForward(5100);
  await p.waitForSelector('#branches [data-report-branch="deep"]',{state:"detached"});
  await disclosure("lead-0").click();await p.waitForSelector('#branches [data-member="deeper"]');
  assert.equal(await p.locator('#branches [data-member="deeper"]').count(),1);
  await p.click("#team-people");
  assert.match(await p.locator("#people [data-member=deeper] .person-structure").textContent(),/Reports to Lead 0/);
  assert.deepEqual(posts,[]);
});

test("Departments · a planned department can gain and lose members without a placeholder seat",async t=>{
  const {p,open,handlers,posts,reads}=await portal(t,{width:320});
  const snapshot=handlers.snapshot(),name="Water & Habitat";
  snapshot.departments=[{name,purpose:"Measure stream health <upstream> & downstream."},
    {name:"engineering",purpose:"Publish test results."}];
  handlers.snapshot=()=>snapshot;
  await open();
  const filter=p.locator('#filters [data-group="Water & Habitat"]');
  assert.match(await filter.innerText(),/Vacant/);
  assert.equal(await p.locator('#filters [data-group="engineering"]').count(),1);
  assert.equal(await p.innerText("#members"),"3");
  await filter.click();
  assert.equal(await p.innerText("#department-purpose"),snapshot.departments[0].purpose);
  assert.equal(await p.locator("#department-purpose *").count(),0);
  assert.match(await p.innerText("#people"),/No members in this department/);
  snapshot.members[2].sector=name;
  await p.clock.fastForward(5100);await p.waitForSelector("#people button");
  assert.equal(await filter.innerText(),name);
  assert.equal(await p.innerText("#people strong"),"Alex Reed");
  snapshot.members[2].sector="engineering";
  snapshot.departments[0].purpose="Record changes after the rainy season.";
  await p.clock.fastForward(5100);await filter.filter({hasText:"Vacant"}).waitFor();
  assert.equal(await filter.getAttribute("aria-pressed"),"true");
  assert.equal(await p.innerText("#department-purpose"),snapshot.departments[0].purpose);
  snapshot.departments=[];await p.clock.fastForward(5100);await filter.waitFor({state:"detached"});
  assert.ok(await p.isHidden("#department-purpose")&&await p.isVisible("#team-map"));
  await p.click("#team-people");assert.equal(await p.locator("#people button").count(),3);
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);assert.deepEqual(posts,[]);
});

test("Departments · refresh an open profile and retire a missing filter without losing a draft",async t=>{
  const {p,open,handlers,user,config,posts}=await portal(t,{width:320});
  const [,lead,staff]=handlers.snapshot().members;
  user.direct_model=config.model;user.voice=true;
  Object.assign(lead,{sector:"Medical Affairs",independent:true,working:false});
  await open();await p.click("#team-people");await p.click('#filters [data-group="Medical Affairs"]');await p.click("#people button");
  await p.waitForSelector("#messages article");await p.fill("#draft","Keep this question.");await p.click("#profile-toggle");
  Object.assign(lead,{name:"Yara Kim",sector:"Partnerships & Outreach",role:"Partnership lead"});
  staff.name="Morgan Li";
  await p.clock.fastForward(5100);await p.waitForSelector('#person:has-text("Yara Kim")');
  assert.match(await p.innerText("#description"),/Partnership lead · Partnerships & Outreach · Reports to Aster/);
  assert.equal(await p.innerText("#reports button"),"Morgan Li");
  assert.equal(await p.innerText("#chat-avatar"),"YK");
  assert.match(await p.innerText("#sector"),/Independent worker/);
  assert.equal(await p.inputValue("#draft"),"Keep this question.");
  for(const id of ["direct-mode","call","attach"])assert.ok(await p.isHidden("#"+id));
  assert.equal(await p.textContent('#filters [aria-pressed="true"]'),"Everyone");
  assert.equal(await p.locator("#people button").count(),3);
  assert.equal(await p.locator('#filters [data-group="Medical Affairs"]').count(),0);
  staff.manager_id="coordinator";await p.clock.fastForward(4100);
  await p.waitForSelector("#reports button",{state:"detached"});
  assert.deepEqual(posts,[]);
});

test("Departments · group search shows roles and uses the reporting tree for team selection",async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width:320});
  user.briefing=true;handlers.briefing=()=>({threads:[],items:[],retired:[]});
  const [coordinator,lead]=handlers.snapshot().members;
  coordinator.sector=lead.sector="Evaluation & Design";lead.name="Sám";
  await open("/#activity");await enterNewChannel(p);await p.fill("#group-find","design");
  assert.deepEqual(await p.locator("#group-people .copy small").allTextContents(),
    ["Coordinator · Evaluation & Design","Lead · Evaluation & Design"]);
  await p.fill("#group-find","design sam");
  assert.deepEqual(await p.locator("#group-people .copy strong").allTextContents(),["Sám"]);
  await p.check('input[aria-label="Include Sám’s team"]');
  assert.match(await p.textContent("#group-total"),/2 people/);
  await p.fill("#group-find","design");
  assert.ok(!(await p.isChecked('input[aria-label="Aster"]')));
  assert.deepEqual(posts,[]);
});

test("Departments · custom display labels cannot create central provider settings",async t=>{
  const {p,open,handlers,config,posts}=await portal(t,{width:320});
  const [,lead,staff]=handlers.snapshot().members;
  lead.sector="openai";staff.sector="__proto__";
  // An earlier payload cannot create a model slot or turn budget on Studio.
  config.routes={openai:{configured:true,hint:"…0001",revision:3},"__proto__":{configured:true}};
  config.sessions={revision:4,daily:12,team_caps:{constructor:5}};
  config.inference_routes={active:["synthetic"]};
  await open("/#settings");
  assert.match(await p.innerText("#settings"),/Agents manage their own models, credentials and budgets/);
  for(const id of ["slot","model-options","managed-fields","secret","go","stop","concurrency"])
    assert.equal(await p.locator("#"+id).count(),0,id);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Independent Settings never offers central inference controls at "+width,async t=>{
  const {p,open,config,posts}=await portal(t,{width});
  Object.assign(config,{enabled:true,authorized:true,budget:4,active:2,model:"obsolete-test-model",
    routes:{openai:{configured:true,hint:"…0001"}},sessions:{daily:500},
    held:{state:"unknown",model:"obsolete-test-model"},capacity:{limit:1,effective:0}});
  await open("/#settings");
  assert.match(await p.textContent("#heartbeat"),/Studio service online/);
  assert.match(await p.textContent("#settings"),/Agents manage their own models, credentials and budgets/);
  assert.doesNotMatch(await p.innerText("#settings"),/obsolete-test-model|…0001|Start paid|Resume held/);
  assert.equal(await p.locator("#go,#stop,#resume,#managed,#slot,#model-options,#concurrency,#limit,#secret").count(),0);
  await p.clock.fastForward(22000);
  assert.deepEqual(posts,[]);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("Coordination service heartbeat loss and recovery cannot start agent work",async t=>{
  const {p,open,config,posts}=await portal(t);
  await open("/#settings");
  await p.getByText(/Studio service online/).waitFor();
  config.worker_online=false;config.last_seen=null;
  await p.clock.fastForward(5100);await p.getByText(/Studio service offline.*No heartbeat yet/).waitFor();
  assert.match(await p.textContent("#worker-warning"),/Independent agents can continue working locally/);
  config.worker_online=true;config.last_seen=now+1;
  await p.clock.fastForward(5100);await p.getByText(/Studio service online/).waitFor();
  assert.ok(await p.isHidden("#worker-warning"));
  assert.deepEqual(posts,[]);
});

test("A failed Settings refresh removes stale service status until a new read",async t=>{
  const {p,open,config,handlers,posts}=await portal(t);
  await open("/#settings");
  handlers.settings=()=>({status:503,error:"Unavailable"});
  await p.clock.fastForward(5100);await p.waitForSelector("#alert");
  await p.waitForFunction(()=>!document.querySelector("#settings").dataset.ready);
  assert.doesNotMatch(await p.textContent("#heartbeat"),/Studio service online|last heartbeat/i);
  handlers.settings=()=>config;
  await p.clock.fastForward(5100);await p.waitForSelector('#settings[data-ready="true"]');
  assert.match(await p.textContent("#heartbeat"),/Studio service online/);
  assert.deepEqual(posts,[]);
});

test("The same account losing the owner role closes private coordination Settings",async t=>{
  const {p,open,user,posts,reads}=await portal(t);
  await open("/#settings");
  assert.ok(await p.isVisible("#heartbeat"));
  user.role="viewer";
  await p.clock.fastForward(5100);await p.waitForSelector("#account:has-text('· viewer')");
  assert.equal(await p.isVisible("#prefs"),false);
  assert.equal(await p.isVisible("#settings"),false);
  assert.equal(await p.isVisible("#heartbeat"),false);
  const prior=reads.filter(x=>x==="settings").length;
  await p.clock.fastForward(11000);assert.equal(reads.filter(x=>x==="settings").length,prior);
  assert.deepEqual(posts,[]);
});

test("Expired owner confirmation returns to Settings without starting or replaying work",async t=>{
  const {p,user,handlers,posts,open}=await portal(t);
  handlers.login=()=>{user.fresh_until=now+300;return user;};
  await open("/#settings");
  assert.equal(await p.isVisible("#reauth"),false);
  user.fresh_until=now-1;await p.clock.fastForward(5100);
  await p.waitForSelector("#reauth");
  await p.click("#reauth a");await p.click("#google button");
  await p.waitForSelector('#settings[data-ready="true"]');
  assert.equal(await p.isVisible("#reauth"),false);
  assert.deepEqual(posts.map(m=>m.op),["nonce","login"]);
});

test("Agent-local mailbox and calendar status are independent of the coordination daemon",async t=>{
  const {p,config,open,posts}=await portal(t,{width:320});
  config.mail={linked:5,attention:0,recent:4};
  config.calendar={state:"unknown",seen:null};
  await open("/#settings");
  assert.match(await p.textContent("#heartbeat"),/Studio service online/);
  assert.match(await p.textContent("#mail-health"),/Mailboxes are managed privately by each agent/);
  assert.match(await p.textContent("#calendar-health"),/Meet unavailable.*never checked in/);
  config.worker_online=false;await p.clock.fastForward(5100);
  await p.getByText(/Studio service offline/).waitFor();
  assert.match(await p.textContent("#mail-health"),/Mailboxes are managed privately by each agent/);
  assert.match(await p.textContent("#calendar-health"),/Meet unavailable.*never checked in/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

// Historical engineering fixtures below still use a recorded old provider
// envelope to inspect earlier receipts. It is not a current Settings route.
async function routed(t,options={}){
  const client=await portal(t,options);
  const {config,handlers}=client;
  config.workers=8;
  config.capacity={limit:2,effective:2,retry_at:0,reason:""};
  config.routes={openai:config.key};
  for(const team of ["engineering","marketing","developers","community"]){
    config.routes[team]={configured:false,revision:config.key.revision};
  }
  handlers["save-key"]=({slot="openai",value})=>{
    for(const meta of Object.values(config.routes))meta.revision++;
    return Object.assign(config.routes[slot],{configured:!!value,hint:value?"…"+value.slice(-4):"",updated_at:now});
  };
  return client;
}


test("Session expiry clears the workspace and returns to sign-in without choosing an account",async t=>{
  const {p,open,posts,handlers}=await portal(t);
  await open("/");
  handlers.session=()=>({status:401,error:"Sign in again"});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#google button");
  assert.equal(await p.locator("#workspace").count(),0);
  assert.deepEqual(posts,[{op:"nonce",body:{}}]);
});

test("Owner to viewer account change clears a private conversation and unsent text on refresh",async t=>{
  const {p,open,user,posts}=await portal(t);
  await open();
  await p.click("#root button");
  await p.waitForSelector("#messages article");
  await p.fill("#draft","Private draft");
  user.email="viewer@example.invalid";user.role="viewer";
  await p.clock.fastForward(3700);
  await p.waitForSelector("#account:has-text('viewer@example.invalid')");
  assert.equal(await p.isVisible("#prefs"),false);
  assert.equal(await p.inputValue("#draft"),"");
  assert.equal(await p.textContent("#messages"),"");
  assert.equal(await p.isVisible("#detail"),false);
  assert.deepEqual(posts,[]);
});

test("Older private history preserves the draft and resets the cursor for another member",async t=>{
  const {p,open,handlers,posts}=await portal(t,{width:390});
  handlers.messages=(member,before)=>({member,before:before?null:42,
    reports:[{title:"Fresh report for "+member,created_at:now}],
    items:[{member_id:member,body:(before?"Before "+before:"Latest")+" from "+member,created_at:now}]});
  await open();
  await p.locator('[data-member="eng"]').first().click();
  await p.waitForSelector("#messages article");
  await p.fill("#draft","Question");
  await p.click("#older");
  await p.waitForSelector("#messages :text('Before 42 from eng')");
  await p.clock.fastForward(3600);
  await p.click("#profile-toggle");
  await p.waitForSelector("#recent :text('Fresh report for eng')");
  assert.equal(await p.inputValue("#draft"),"Question");
  await p.click("#latest");
  await p.waitForSelector("#messages :text('Latest from eng')");
  await p.fill("#draft","");
  await p.click("#older");
  await p.waitForSelector("#latest");
  await p.click("#reports button");
  await p.waitForSelector("#messages :text('Latest from dev-1')");
  assert.deepEqual(posts,[]);
});

test("A late send receipt preserves newer draft text and sends only to the selected person",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  const receipt=Promise.withResolvers();
  handlers.message=()=>receipt.promise;
  await open();
  await p.click("#branches button");
  await p.waitForSelector("#messages article");
  assert.match(await p.textContent("#messages"),/Private note for eng/);
  await p.fill("#draft","First note");
  await p.click("#post");
  await p.fill("#draft","Next note");
  receipt.resolve({ok:true});
  await p.waitForSelector("#receipt:not(:empty)");
  assert.equal(await p.inputValue("#draft"),"Next note");
  assert.equal(posts.length,1);
  assert.match(posts[0].body.request_id,/^[a-f0-9-]{36}$/);
  assert.deepEqual(posts[0],{op:"message",body:{member_id:"eng",body:"First note",version:7,request_id:posts[0].body.request_id}});
});

test("A delayed failure stays with the original conversation after changing members",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  const receipt=Promise.withResolvers();
  handlers.message=()=>receipt.promise;
  await open();
  await p.click("#branches button");
  await p.waitForSelector("#messages article");
  await p.fill("#draft","Question for Sam");
  await p.click("#post");
  await p.fill("#draft","");
  await p.click("#profile-toggle");
  await p.click("#reports button");
  await p.waitForSelector("#messages :text('Private note for dev-1')");
  await p.fill("#draft","Question for Alex");
  receipt.resolve({status:409,error:"Refresh and try again."});
  await p.waitForSelector("#post:enabled");
  assert.equal(await p.textContent("#receipt"),"");
  assert.equal(await p.inputValue("#draft"),"Question for Alex");
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.member_id,"eng");
  await p.fill("#draft","");
  await p.click("#close");
  assert.match(await p.textContent("#alert"),/message to Sam/);
});

test("Lost message confirmation keeps the draft, never retries automatically and reuses the same receipt when retried",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  handlers.message=()=>"drop";
  await open();
  await p.click("#root button");
  await p.waitForSelector("#messages article");
  await p.fill("#draft","A status update");
  await p.click("#post");
  await p.waitForSelector("#receipt:not(:empty)");
  assert.equal(await p.inputValue("#draft"),"A status update");
  await p.clock.fastForward(4000);
  assert.equal(posts.length,1);
  handlers.message=()=>({ok:true});
  await p.click("#post");
  await p.waitForFunction(()=>document.querySelector("#draft").value==="");
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

async function engineering(t,options={}){
  const client=await routed(t,options);
  const {user,config,handlers}=client;
  user.engineering_enabled=true;
  config.enabled=config.authorized=true;config.budget=20;
  const repo={name:"demo/docs",base:"a".repeat(40),registration:"pin-id"};
  const job={id:12,case_id:4,revision:3,repo:repo.name,base:repo.base,registration:repo.registration,head:"b".repeat(40),
    status:"ready",current:true,title:"Format the amount",engineer:"Sam",detail:"Ready for review.",calls:2,sandbox_starts:5,
    cancellable:false,reviewable:true,reassignable:false};
  const extra={description:"Original issue",summary:"Keep all places",patch:"- before\n+ <b>after</b>\n",review_note:"",
    receipt:{id:23,head:job.head,base:job.base,phase:"tested",current:true,patch_review:"pending",
      reproduction:"passed",build:"passed",repeat:"passed",focused:"passed",full:"passed"}};
  const data={repositories:[repo],version:7,model:"test-model",key_revision:3,enabled:true,online:true,
    remaining:18,max_calls:5,ready:true,reason:"",jobs:[job],before:null};
  const requests=[];
  handlers.engineering=(_,before,id)=>{
    requests.push({before,id});
    if(id)return {...data,jobs:[{...job,...extra}]};
    return data;
  };
  handlers.assignment=()=>({ok:true,case_id:4,job_id:12,revision:3,version:7});
  return {...client,repo,job,extra,data,requests};
}

test("Viewer cannot open the engineering tab or trigger any engineering request",async t=>{
  const {p,open,requests,posts}=await engineering(t,{role:"viewer",width:320});
  await open("/#engineering");
  assert.equal(await p.isVisible("#team"),true);
  assert.equal(await p.isVisible("#engineering-tab"),false);
  assert.equal(await p.isVisible("#engineering"),false);
  assert.deepEqual([...requests,...posts],[]);
});

for(const width of [320,1180])test("Unified work · ordinary navigation and review archive at "+width,async t=>{
  const {p,open,user,handlers,requests,posts}=await engineering(t,{width});
  user.briefing=true; user.conversations=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  await open();
  assert.equal(await p.locator('#nav [data-view="activity"],#nav [data-view="engineering"]').count(),0);
  await p.click("#workspace-work");await p.waitForSelector("#work-tools");
  for(const id of ["#task-directory","#experiments","#peers","#work-archive"])
    assert.ok(await p.isVisible(id),id);
  assert.deepEqual(requests,[]);
  assert.ok(!await p.isVisible("#engineering-tab"));
  await p.click("#work-archive summary");
  await p.click("#engineering-tab");await p.waitForSelector("#job-list button");
  assert.match(new URL(p.url()).hash,/^#engineering$/);
  assert.match(await p.textContent("#job-list button"),/Format the amount/);
  await p.click("#workspace-work");await p.waitForSelector("#work-tools");
  assert.equal(await p.locator("#activity:visible").count(),1);
  await p.goto(new URL("/#engineering",p.url()).href);await p.waitForSelector("#job-list button");
  assert.match(await p.textContent("#job-list button"),/Format the amount/);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Workspace navigation · page title and keyboard focus at "+width,async t=>{
  const {p,open,user,handlers,posts}=await engineering(t,{width});
  user.briefing=true;user.conversations=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  await open();
  assert.equal(await p.title(),"Team · Syscoin Studio");
  await p.focus("#workspace-work");await p.keyboard.press("Enter");
  await p.waitForSelector("#work-tools");
  assert.equal(await p.title(),"Work · Syscoin Studio");
  assert.ok(await p.isVisible("#work-back:focus"));
  await p.click("#work-archive summary");
  await p.focus("#engineering-tab");await p.keyboard.press("Enter");
  await p.waitForSelector("#job-list button");
  assert.equal(await p.title(),"Review · Syscoin Studio");
  assert.ok(await p.isVisible("#heading:focus"));
  await p.focus("#prefs");await p.keyboard.press("Enter");
  await p.waitForSelector('#settings[data-ready="true"]');
  assert.equal(await p.title(),"Settings · Syscoin Studio");
  assert.ok(await p.isVisible("#prefs:focus"));
  await p.goto(new URL("/#engineering",p.url()).href);await p.waitForSelector("#job-list button");
  assert.equal(await p.title(),"Review · Syscoin Studio");
  assert.deepEqual(posts,[]);
});

test("Review opens with existing work first and never offers hosted assignment on mobile",async t=>{
  const {p,open,user,data,posts}=await engineering(t,{width:390});
  await open("/#engineering");
  const job=await p.waitForSelector("#job-list button");
  assert.match(await job.textContent(),/Format the amount.*ready/s);
  assert.match(await p.textContent("#engineering-board"),/own hosts/);
  assert.equal(await p.locator("#assignment,#issue,#assign,#repository,#share").count(),0);
  user.engineering_enabled=false;
  Object.assign(data,{jobs:[],repositories:[],ready:false});
  await p.clock.fastForward(5500);
  await p.waitForSelector("#review-empty:visible");
  assert.match(await p.textContent("#setup"),/attach tested work/);
  assert.deepEqual(posts,[]);
});

test("An earlier queued job remains readable but cannot start, cancel or impersonate an active hosted worker",async t=>{
  const {p,open,user,data,job,extra,posts}=await engineering(t);
  user.engineering_enabled=false;user.fresh_until=now-10;
  Object.assign(data,{ready:false,repositories:[],reason:"No approved repositories."});
  Object.assign(job,{status:"queued",current:false,cancellable:true,reviewable:false,historical:true,
    title:"Repository registration changed",detail:"Earlier worker registration was changed.",
    repo:"",head:"",registration:"",base:"",engineer:"",calls:1,sandbox_starts:1});
  for(const field of Object.keys(extra))delete extra[field];
  await open("/#engineering");
  assert.equal(await p.locator("#assignment").count(),0);
  assert.equal(await p.textContent("#job-list strong"),"#12 · Repository registration changed");
  assert.equal(await p.textContent("#job-list small"),"queued");
  await p.click("#job-list button");
  await p.waitForSelector("#job-content details");
  assert.match(await p.textContent("#job-content"),/Earlier worker registration was changed/);
  assert.match(await p.textContent("#job-content"),/1 API call · 1 sandbox attempt/);
  assert.doesNotMatch(await p.textContent("#job-content"),/Base |Patch|undefined/);
  assert.equal(await p.locator("#cancel-job,#reassign,#accept").count(),0);
  assert.deepEqual(posts,[]);
});

test("Stale hosted setup flags never restore assignment controls after refresh",async t=>{
  const {p,open,data,repo,posts}=await engineering(t,{width:320});
  await open("/#engineering");
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  for(const mutate of [
    ()=>data.key_revision++,()=>{repo.base="c".repeat(40);repo.registration="next-pin";},
    ()=>{data.online=data.ready=false;data.reason="Wait for the worker.";},
    ()=>{data.online=data.ready=true;}
  ]){
    mutate();await p.clock.fastForward(5100);
    assert.equal(await p.locator("#assignment,#issue,#share,#assign,#reset-issue").count(),0);
  }
  assert.deepEqual(posts,[]);
});

for(const enabled of [true,false])test("Previous Studio patch is read-only even with stale engineering="+enabled,async t=>{
  const {p,open,job,extra,posts,user}=await engineering(t,{width:390});
  user.engineering_enabled=enabled;
  Object.assign(job,{current:false,historical:true,dismissible:true,reviewable:false});
  extra.receipt.current=false;
  await open("/#engineering");
  assert.match(await p.textContent("#job-list small"),/ready · previous deployment/);
  await p.click("#job-list button");
  await p.waitForSelector("#download:enabled");
  assert.equal(await p.textContent("#job pre"),extra.patch);
  assert.equal(await p.locator("#accept,#revise,#dismiss-job").count(),0);
  await p.click("#close-job");
  assert.ok(await p.isHidden("#job"));
  assert.deepEqual(posts,[]);
});

test("Patch and checks load only when opened; historical download matches exact source",async t=>{
  const {p,open,job,extra,requests,posts}=await engineering(t,{width:390});
  job.title="Literal <b>record</b>";
  extra.drafts=[{channel:"X",text:"A private draft <b>for review</b>."}];
  extra.pull={state:"draft",ci:"unknown",failed:[],ci_note:"Automatic repair held. Check required results."};
  await open("/#engineering");
  assert.deepEqual(requests,[{before:null,id:null}]);
  assert.equal(await p.locator("#job pre").count(),0);
  assert.match(await p.textContent("#job-list strong"),/Literal <b>record<\/b>/);
  assert.equal(await p.locator("#job-list b").count(),0);
  await p.click("#job-list button");
  await p.waitForSelector("#download:enabled");
  assert.deepEqual(requests.at(-1),{before:null,id:"12"});
  // A retired hosted flag cannot present an archive as actionable work.
  assert.equal(await p.textContent("#job-content > strong"),"demo/docs · ready");
  assert.doesNotMatch(await p.textContent("#job-content"),/5 checks passed/);
  assert.equal(await p.textContent("#job pre"),extra.patch);
  assert.equal(await p.locator("#job pre b").count(),0);
  assert.match(await p.textContent("#job-content"),/Engineering drafts · private/);
  assert.match(await p.textContent("#job-content"),/A private draft <b>for review/);
  assert.equal(await p.locator("#job-content b").count(),0);
  assert.match(await p.textContent("#job-content"),/Sam · 2 API calls · 5 sandbox attempts/);
  assert.match(await p.textContent("#job-content"),/reproduction.*passed.*full.*passed/s);
  assert.match(await p.textContent("#job-content"),/Required checks · unknown.*Automatic repair held/s);
  const download=p.waitForEvent("download");
  await p.click("#download");
  const file=await download;
  assert.equal((await downloadBytes(file)).toString("utf8"),extra.patch);
  assert.equal(await p.locator("#accept,#revise,#review-note").count(),0);
  assert.deepEqual(posts,[]);
});

test("Earlier revision requests remain visible without reassigning a hosted worker",async t=>{
  const {p,open,job,extra,posts}=await engineering(t);
  Object.assign(job,{status:"revision_requested",reviewable:false,reassignable:true,revision:4});
  extra.review_note="Keep the examples.";
  await open("/#engineering");
  await p.click("#job-list button");
  await p.waitForSelector("#download");
  assert.match(await p.textContent("#job-content"),/Keep the examples/);
  assert.equal(await p.locator("#reassign,#reset-issue,#assign,#revise").count(),0);
  assert.deepEqual(posts,[]);
});

test("A new head on refresh disarms an open historical download",async t=>{
  const {p,open,job,posts}=await engineering(t);
  await open("/#engineering");
  await p.click("#job-list button");
  await p.waitForSelector("#download:enabled");
  job.head="9".repeat(40);
  await p.clock.fastForward(5100);
  await p.waitForSelector("#download:disabled");
  assert.match(await p.textContent("#job-alert"),/changed/i);
  await p.click("#close-job");
  assert.equal(await p.locator("#job pre").count(),0);
  await p.click("#job-list button");
  await p.waitForSelector("#download:enabled");
  assert.match(await p.textContent("#job-content"),new RegExp(job.head));
  assert.equal(await p.locator("#accept").count(),0);
  assert.deepEqual(posts,[]);
});

test("A reviewed receipt remains read-only even if the historical card still says ready",async t=>{
  const {p,open,extra,posts}=await engineering(t);
  extra.receipt.patch_review="approved";
  await open("/#engineering");
  await p.click("#job-list button");
  await p.waitForSelector("#download");
  assert.equal(await p.locator("#accept,#revise").count(),0);
  assert.deepEqual(posts,[]);
});

test("A late job detail cannot overwrite a different historical patch",async t=>{
  const {p,open,data,job,extra,handlers,posts}=await engineering(t);
  const slow=Promise.withResolvers();
  const second={...job,id:18,case_id:9,title:"Other job"};
  data.jobs.push(second);
  handlers.engineering=(_,before,id)=>id==="12"?slow.promise:
    id==="18"?{...data,jobs:[{...second,...extra,patch:"second patch",review_note:"Review for the other job"}]}:data;
  await open("/#engineering");
  const response=p.waitForResponse(r=>r.url().includes("&job=12"));
  await p.locator("#job-list button").first().click();
  await p.click("#close-job");
  await p.locator("#job-list button").last().click();
  await p.waitForSelector("#download");
  slow.resolve({...data,jobs:[{...job,...extra}]});
  await (await response).finished();
  await p.clock.fastForward(100);
  assert.match(await p.textContent("#job-title"),/Other job/);
  assert.equal(await p.textContent("#job pre"),"second patch");
  assert.match(await p.textContent("#job-content"),/Review for the other job/);
  assert.deepEqual(posts,[]);
});

test("Paging the historical list never preloads patches",async t=>{
  const {p,open,data,job,handlers,requests,posts}=await engineering(t);
  data.before=12;
  const read=handlers.engineering;
  handlers.engineering=(_,before,id)=>{
    const result=read(_,before,id);
    return before?{...result,jobs:[{...job,id:8}],before:null}:result;
  };
  await open("/#engineering");
  await p.click("#older-jobs");
  await p.waitForSelector("#job-list :has-text('#8')");
  await p.click("#latest-jobs");
  await p.waitForSelector("#job-list :has-text('#12')");
  assert.deepEqual(requests.map(r=>r.before),[null,"12",null]);
  assert.ok(requests.every(r=>!r.id));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180]){
  test("Review keyboard · unrelated poll retains focused record at "+width,async t=>{
    const {p,open,data,job,requests,posts}=await engineering(t,{width});
    const other={...job,id:18,case_id:9,title:"Other job"};
    data.jobs.push(other);
    await open("/#engineering");
    await p.focus("#job-list button:first-child");
    const prior=await p.locator("#job-list button:first-child").elementHandle();
    other.title="Updated other job";
    await p.clock.fastForward(5100);
    await p.waitForSelector("#job-list button:last-child:has-text('Updated other job')");
    assert.equal(await p.evaluate(b=>document.activeElement===b,prior),true,"unchanged record keeps its focused DOM");
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    assert.ok(requests.every(r=>!r.id));
    assert.deepEqual(posts,[]);
  });
  test("Review keyboard · removed record returns to safe heading at "+width,async t=>{
    const {p,open,data,job,requests,posts}=await engineering(t,{width});
    data.jobs.push({...job,id:18,case_id:9,title:"Other job"});
    await open("/#engineering");
    await p.focus("#job-list button:first-child");
    data.jobs.shift();
    await p.clock.fastForward(5100);
    await p.waitForSelector("#job-list button:only-child:has-text('Other job')");
    assert.equal(await p.evaluate(()=>document.activeElement.matches("#engineering-board h2")),true);
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
  test("Review keyboard · close after unrelated poll returns to opener at "+width,async t=>{
    const {p,open,data,job,requests,posts}=await engineering(t,{width});
    const other={...job,id:18,case_id:9,title:"Other job"};
    data.jobs.push(other);
    await open("/#engineering");
    await p.focus("#job-list button:first-child");await p.keyboard.press("Enter");
    await p.waitForSelector("#download:enabled");
    other.title="Updated other job";
    await p.clock.fastForward(5100);
    await p.waitForSelector("#job-list button:last-child:has-text('Updated other job')",{state:"attached"});
    await p.keyboard.press("Escape");await p.waitForSelector("#job",{state:"hidden"});
    assert.equal(await p.evaluate(()=>document.activeElement===document.querySelector("#job-list button:first-child")),true);
    assert.deepEqual(requests.filter(r=>r.id).map(r=>r.id),["12"]);
    assert.deepEqual(posts,[]);
  });
}

for(const width of [320,1180]){
  test("Review keyboard · changed exact record returns to safe heading at "+width,async t=>{
    const {p,open,job,requests,posts}=await engineering(t,{width});
    await open("/#engineering");
    await p.focus("#job-list button");
    job.head="9".repeat(40);job.status="failed";
    await p.clock.fastForward(5100);await p.waitForSelector("#job-list small:has-text('failed')");
    assert.equal(await p.evaluate(()=>document.activeElement.matches("#engineering-board h2")),true);
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
  test("Review keyboard · last record removed returns to empty heading at "+width,async t=>{
    const {p,open,data,requests,posts}=await engineering(t,{width});
    await open("/#engineering");await p.focus("#job-list button");
    data.jobs=[];
    await p.clock.fastForward(5100);await p.waitForSelector("#review-empty:visible");
    assert.equal(await p.evaluate(()=>document.activeElement.id),"review-empty");
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
  test("Review keyboard · delayed poll does not steal deliberate navigation focus at "+width,async t=>{
    const {p,open,data,job,handlers,requests,posts}=await engineering(t,{width});
    await open("/#engineering");await p.focus("#job-list button");
    const slow=Promise.withResolvers(),original=handlers.engineering;
    handlers.engineering=(...args)=>{original(...args);return slow.promise;};
    const sent=p.waitForRequest(r=>r.url().includes("op=engineering"));
    await p.clock.fastForward(5100);await sent;
    await p.focus("#workspace-work");
    job.status="failed";slow.resolve(data);
    await p.waitForSelector("#job-list small:has-text('failed')");
    assert.equal(await p.evaluate(()=>document.activeElement.id),"workspace-work");
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
  test("Review keyboard · close after changed opener returns to safe heading at "+width,async t=>{
    const {p,open,job,requests,posts}=await engineering(t,{width});
    await open("/#engineering");await p.focus("#job-list button");await p.keyboard.press("Enter");
    await p.waitForSelector("#download:enabled");
    job.head="9".repeat(40);
    await p.clock.fastForward(5100);await p.waitForSelector("#download:disabled");
    await p.keyboard.press("Escape");await p.waitForSelector("#job",{state:"hidden"});
    assert.equal(await p.evaluate(()=>document.activeElement.matches("#engineering-board h2")),true);
    assert.deepEqual(requests.filter(r=>r.id).map(r=>r.id),["12"]);
    assert.deepEqual(posts,[]);
  });
}

for(const width of [320,1180])test("Review keyboard · pending read disarms focused historical download at "+width,async t=>{
  const {p,open,job,requests,posts}=await engineering(t,{width});
  await open("/#engineering");await p.focus("#job-list button");await p.keyboard.press("Enter");
  await p.waitForSelector("#download:enabled");await p.focus("#download");
  job.head="9".repeat(40);
  await p.clock.fastForward(5100);await p.waitForSelector("#download:disabled");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"close-job");
  assert.deepEqual(requests.filter(r=>r.id).map(r=>r.id),["12"]);assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Review keyboard · disconnect recovery retains exact loaded result at "+width,async t=>{
  const {p,open,handlers,requests,posts}=await engineering(t,{width});
  const downloads=[];p.on("download",file=>downloads.push(file));
  await open("/#engineering");await p.focus("#job-list button");await p.keyboard.press("Enter");
  await p.waitForSelector("#download:enabled");await p.focus("#download");
  const original=handlers.engineering;
  handlers.engineering=(...args)=>args[2]?original(...args):"drop";
  await p.clock.fastForward(5100);await p.waitForSelector("#download:disabled");
  assert.match(await p.textContent("#job-alert"),/reconnecting/i);
  assert.equal(await p.evaluate(()=>document.activeElement.id),"close-job");
  handlers.engineering=original;
  await p.clock.fastForward(5100);await p.waitForSelector("#download:enabled");
  assert.equal(await p.textContent("#job-alert"),"");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"close-job");
  assert.deepEqual(downloads,[]);
  assert.deepEqual(requests.filter(r=>r.id).map(r=>r.id),["12"]);assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Review keyboard · changed record does not move enabled disclosure focus at "+width,async t=>{
  const {p,open,job,requests,posts}=await engineering(t,{width});
  const downloads=[];p.on("download",file=>downloads.push(file));
  await open("/#engineering");await p.focus("#job-list button");await p.keyboard.press("Enter");
  await p.waitForSelector("#download:enabled");
  await p.focus("#job-content details > summary");
  job.head="9".repeat(40);
  await p.clock.fastForward(5100);await p.waitForSelector("#download:disabled");
  assert.equal(await p.evaluate(()=>document.activeElement.matches("#job-content details > summary")),true);
  assert.deepEqual(downloads,[]);
  assert.deepEqual(requests.filter(r=>r.id).map(r=>r.id),["12"]);assert.deepEqual(posts,[]);
});

for(const width of [320,1180]){
  test("Review keyboard · empty heading follows visible restored archive at "+width,async t=>{
    const {p,open,data,job,requests,posts}=await engineering(t,{width});
    await open("/#engineering");await p.focus("#job-list button");
    data.jobs=[];await p.clock.fastForward(5100);await p.waitForSelector("#review-empty:visible");
    assert.ok(await p.isVisible("#review-empty:focus"));
    data.jobs=[job];await p.clock.fastForward(5100);await p.waitForSelector("#job-list button:visible");
    assert.ok(await p.isVisible("#engineering-board h2:focus"));
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
  test("Review keyboard · archive heading follows visible empty state at "+width,async t=>{
    const {p,open,data,job,requests,posts}=await engineering(t,{width});
    data.jobs.push({...job,id:18,case_id:9,title:"Other job"});
    await open("/#engineering");await p.focus("#job-list button:first-child");
    data.jobs.shift();await p.clock.fastForward(5100);
    await p.waitForSelector("#job-list button:only-child:has-text('Other job')");
    assert.ok(await p.isVisible("#engineering-board h2:focus"));
    data.jobs=[];await p.clock.fastForward(5100);await p.waitForSelector("#review-empty:visible");
    assert.ok(await p.isVisible("#review-empty:focus"));
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
  test("Review keyboard · explicit earlier page keeps safe focus at "+width,async t=>{
    const {p,open,data,job,handlers,requests,posts}=await engineering(t,{width});
    data.before=12;const original=handlers.engineering;
    handlers.engineering=(_,before,id)=>{
      const base=original(_,before,id);return before?{...base,jobs:[{...job,id:8}],before:null}:base;
    };
    await open("/#engineering");await p.focus("#older-jobs");await p.keyboard.press("Enter");
    await p.waitForSelector("#job-list button:has-text('#8')");
    assert.ok(await p.isVisible("#engineering-board h2:focus"));
    assert.equal(await p.isVisible("#older-jobs"),false);
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
}
for(const width of [320,1180]){
  test("Review keyboard · delayed earlier page preserves deliberately moved focus at "+width,async t=>{
    const {p,open,data,job,handlers,requests,posts}=await engineering(t,{width});
    data.before=12;const original=handlers.engineering,pending=Promise.withResolvers(),started=Promise.withResolvers();
    handlers.engineering=(_,before,id)=>{
      const base=original(_,before,id);
      if(before){started.resolve();return pending.promise;}
      return base;
    };
    await open("/#engineering");await p.focus("#older-jobs");await p.keyboard.press("Enter");await started.promise;
    assert.ok(await p.isVisible("#engineering-board h2:focus"));
    await p.focus("#workspace-work");
    pending.resolve({...data,jobs:[{...job,id:8}],before:null});
    await p.waitForSelector("#job-list button:has-text('#8')");
    assert.ok(await p.isVisible("#workspace-work:focus"));
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
  test("Review keyboard · background poll removing pager returns safe heading at "+width,async t=>{
    const {p,open,data,requests,posts}=await engineering(t,{width});
    data.before=12;await open("/#engineering");await p.focus("#older-jobs");
    data.before=null;
    await p.clock.fastForward(5100);await p.waitForSelector("#older-jobs",{state:"hidden"});
    assert.ok(await p.isVisible("#engineering-board h2:focus"));
    assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  });
}

for(const width of [320,1180])for(const mode of ["removed","changed"])for(const position of ["offscreen","clipped"])test("Review keyboard · passive "+mode+" record preserves deliberately "+position+" scroll at "+width,async t=>{
  const {p,open,data,job,requests,posts}=await engineering(t,{width});
  await p.setViewportSize({width,height:420});
  const title="Historical tested engineering work. Review the exact patch, build checks and independent test evidence before deciding.";
  const first={...job,id:100,case_id:100,title};
  data.jobs=[first,...Array.from({length:11},(_,i)=>({...job,id:99-i,case_id:99-i,title}))];
  await open("/#engineering");
  const record=p.locator("#job-list button:first-child");await record.focus();
  const before=await record.evaluate((el,position)=>{
    const r=el.getBoundingClientRect();
    window.scrollBy(0,position==="offscreen"?r.bottom+160:r.bottom-7);
    const b=el.getBoundingClientRect();return {y:scrollY,top:b.top,bottom:b.bottom,focused:el===document.activeElement};
  },position);
  assert.ok(before.focused&&before.y>0&&(position==="offscreen"?before.bottom<0:before.top<0&&before.bottom>0),JSON.stringify(before));
  if(mode==="removed")data.jobs[0]={...first,id:101,case_id:101};
  else Object.assign(first,{head:"9".repeat(40),status:"failed"});
  await p.clock.fastForward(5100);
  if(mode==="removed")await p.waitForSelector("#job-list button:first-child:has-text('#101')");
  else await p.waitForSelector("#job-list button:first-child small:has-text('failed')");
  assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
  assert.ok(await p.isVisible("#engineering-board h2:focus"));
  const after=await p.evaluate(()=>({y:scrollY,tag:document.activeElement.tagName}));
  assert.ok(Math.abs(after.y-before.y)<4,JSON.stringify({before,after}));
});

for(const width of [320,1180])for(const mode of ["removed","changed"])test("Review keyboard · fully visible "+mode+" record reveals whole safe heading at "+width,async t=>{
 const {p,open,data,job,requests,posts}=await engineering(t,{width});
 const title="Historical tested engineering work. Review the exact patch, build checks and independent test evidence before deciding.";
 data.jobs=Array.from({length:12},(_,i)=>({...job,id:100-i,case_id:100-i,title}));
 await open("/#engineering");
 const nth=8,record=p.locator("#job-list button").nth(nth),prior=data.jobs[nth];
 await record.focus();const before=await record.evaluate(el=>{
   el.scrollIntoView({block:"center",behavior:"instant"});const r=el.getBoundingClientRect();
   const heading=document.querySelector("#engineering-board h2").getBoundingClientRect();
   return {focus:el===document.activeElement,top:r.top,bottom:r.bottom,heading:heading.bottom,y:scrollY,height:innerHeight};
 });
 assert.ok(before.focus&&before.top>=0&&before.bottom<=before.height&&before.heading<0,JSON.stringify(before));
 if(mode==="removed")data.jobs.splice(nth,1);
 else Object.assign(prior,{head:"9".repeat(40),status:"failed"});
 await p.clock.fastForward(5100);
 if(mode==="removed")await p.waitForFunction(id=>![...document.querySelectorAll("#job-list strong")].some(el=>el.textContent.startsWith("#"+id+" ·")),prior.id);
 else await p.waitForSelector("#job-list small:has-text('failed')");
 assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
 const after=await p.locator("#engineering-board h2").evaluate(el=>{
   const r=el.getBoundingClientRect();return {focus:el===document.activeElement,top:r.top,bottom:r.bottom,y:scrollY,height:innerHeight};
 });
 assert.ok(after.focus&&after.top>=0&&after.bottom<=after.height,JSON.stringify({before,after}));
});

for(const width of [320,1180])for(const [mode,position] of [["removed","offscreen"],["removed","clipped"],["failed","offscreen"]])test("Review keyboard · passive "+mode+" pager keeps deliberate "+position+" scroll at "+width,async t=>{
  const {p,open,data,job,handlers,requests,posts}=await engineering(t,{width});
  await p.setViewportSize({width,height:420});
  const title="Historical tested engineering work. Review the exact patch, build checks and independent test evidence before deciding.";
  data.jobs=Array.from({length:12},(_,i)=>({...job,id:100-i,case_id:100-i,title}));data.before=89;
  await open("/#engineering");await pauseAfterSetup(p);
  const pager=p.locator("#older-jobs");await pager.focus();
  const before=await pager.evaluate((el,position)=>{
    const r=el.getBoundingClientRect();window.scrollBy(0,r.top-innerHeight-(position==="offscreen"?80:-7));
    const b=el.getBoundingClientRect();
    const visible=[...document.querySelectorAll("#job-list button")].find(row=>{
      const r=row.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight;
    });
    const anchor=visible&&{id:visible.textContent,top:visible.getBoundingClientRect().top};
    return {y:scrollY,top:b.top,bottom:b.bottom,height:innerHeight,focused:el===document.activeElement,anchor};
  },position);
  assert.ok(before.anchor&&before.focused&&before.y>0&&(position==="offscreen"?before.top>=before.height:before.top<before.height&&before.bottom>before.height),JSON.stringify(before));
  await p.evaluate(()=>{
    window.archiveReveals=[];const original=Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView=function(...args){
      if(this.matches("#engineering-board h2,#review-empty,#older-jobs,#latest-jobs"))window.archiveReveals.push(this.id||this.tagName);
      return original.apply(this,args);
    };
  });
  const count=requests.length,read=handlers.engineering;
  if(mode==="removed")data.before=null;
  else handlers.engineering=(...args)=>{read(...args);return {status:503,error:"Synthetic read failure"};};
  await p.clock.fastForward(5100);
  await pager.waitFor({state:mode==="removed"?"hidden":"visible"});
  if(mode==="failed")await p.waitForSelector("#older-jobs:disabled");
  assert.ok(await p.isVisible("#engineering-board h2:focus"));
  const after=await p.evaluate(id=>{
    const row=[...document.querySelectorAll("#job-list button")].find(el=>el.textContent===id);
    return {y:scrollY,capacity:document.documentElement.scrollHeight-innerHeight,anchorTop:row?.getBoundingClientRect().top,reveals:window.archiveReveals};
  },before.anchor.id);
  assert.ok(after.capacity>=before.y&&Math.abs(after.anchorTop-before.anchor.top)<4,JSON.stringify({before,after}));
  // The failed-read banner inserts content above the archive. Native scroll
  // anchoring preserves the visible row, even when the absolute y changes.
  if(mode==="removed")assert.ok(Math.abs(after.y-before.y)<4,JSON.stringify({before,after}));
  assert.deepEqual(after.reveals,[]);assert.equal(requests.length,count+1);assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Review keyboard · failed read reveals fully visible pager's whole heading at "+width,async t=>{
  const {p,open,data,job,handlers,requests,posts}=await engineering(t,{width});
  await p.setViewportSize({width,height:420});
  const title="Historical tested engineering work. Review the exact patch, build checks and independent test evidence before deciding.";
  data.jobs=Array.from({length:12},(_,i)=>({...job,id:100-i,case_id:100-i,title}));data.before=89;
  await open("/#engineering");await pauseAfterSetup(p);
  const pager=p.locator("#older-jobs");await pager.focus();
  const before=await pager.evaluate(el=>{
    el.scrollIntoView({block:"center",behavior:"instant"});const r=el.getBoundingClientRect();
    return {top:r.top,bottom:r.bottom,heading:document.querySelector("#engineering-board h2").getBoundingClientRect().bottom,
      height:innerHeight,focused:el===document.activeElement};
  });
  assert.ok(before.focused&&before.top>=0&&before.bottom<=before.height&&before.heading<0,JSON.stringify(before));
  const count=requests.length,read=handlers.engineering;
  handlers.engineering=(...args)=>{read(...args);return {status:503,error:"Synthetic read failure"};};
  await p.clock.fastForward(5100);await p.waitForSelector("#older-jobs:disabled");
  await p.clock.fastForward(32); // allow the reconnect banner and next rendering frame to settle
  const after=await p.locator("#engineering-board h2").evaluate(el=>{
    const r=el.getBoundingClientRect();return {focus:el===document.activeElement,top:r.top,bottom:r.bottom,height:innerHeight};
  });
  assert.ok(after.focus&&after.top>=0&&after.bottom<=after.height,JSON.stringify({before,after}));
  assert.equal(requests.length,count+1);assert.ok(requests.every(r=>!r.id));assert.deepEqual(posts,[]);
});

async function resourcesPage(t,options={}){
  const scope=await portal(t,options);
  const {handlers,p,open,reads}=scope;
  const info={revision:0,configured:false}, token="sr_"+"w".repeat(43), code="cloudTest-"+"K".repeat(20);
  const inventory={servers:{sequencer:{...info},explorer:{...info},faucet:{...info}},
    providers:{clore:{...info},runpod:{...info},agentmail:{...info},botsinbox:{...info}}};
  handlers.resources=()=>inventory;
  handlers.resource=({slot,revision,action,value})=>{
    const row=inventory.servers[slot]||inventory.providers[slot];
    if(revision!==row.revision)return {status:409,error:"Refresh before trying again."};
    if(action==="check")return {...inventory,check:{status:"ok",count:3,more:false}};
    if(action==="reveal")return {...inventory,value:code};
    if(action==="save")assert.equal(value,code);
    row.configured=action==="save"||action==="pair";
    row.hint=row.configured?"••••KKKK":"";
    row.revision++;
    return action==="pair"?{...inventory,token}:inventory;
  };
  await open("/#settings");
  assert.ok(!reads.includes("resources"));
  await p.click("#resources summary");await p.waitForSelector("#resource-body");
  return {...scope,inventory,token,code};
}

for(const width of [320,1180])for(const id of ["server","provider"])test("Resources · passive report keeps the same selected keyboard control at "+width+" "+id,async t=>{
  const {p,inventory,handlers,reads,posts}=await resourcesPage(t,{width});
  Object.assign(inventory.servers.sequencer,{configured:true,revision:1,online:true,last_seen:now,metrics:{cores:4}});
  await p.click("#resource-refresh");await p.waitForSelector("#resource-refresh:enabled");
  if(id==="provider")await p.selectOption("#provider","clore");
  const control=p.locator("#"+id),value=await control.inputValue(),handle=await control.elementHandle();
  await control.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
  const before=await control.evaluate(el=>({y:scrollY,focus:el===document.activeElement,top:el.getBoundingClientRect().top,bottom:el.getBoundingClientRect().bottom}));
  assert.ok(before.focus&&before.top>=0&&before.bottom<=760,JSON.stringify(before));
  const entered=Promise.withResolvers(),release=Promise.withResolvers();t.after(()=>release.resolve());
  handlers.resources=async()=>{entered.resolve();await release.promise;return inventory;};
  const count=reads.filter(op=>op==="resources").length;
  await p.clock.fastForward(31000);await entered.promise;
  assert.ok(await control.isDisabled());
  release.resolve();await p.waitForSelector("#resource-refresh:enabled");
  const after=await control.evaluate(el=>({y:scrollY,focus:el===document.activeElement,active:document.activeElement.id||document.activeElement.tagName,value:el.value,connected:el.isConnected}));
  assert.equal(reads.filter(op=>op==="resources").length,count+1);assert.deepEqual(posts,[]);
  assert.ok(await handle.evaluate(el=>el.isConnected));assert.equal(after.value,value);
  assert.ok(after.focus,JSON.stringify({before,after}));
});

for(const width of [320,1180])for(const id of ["server","provider"])test("Resources · passive selector read respects newer focus and deliberate scroll at "+width+" "+id,async t=>{
  const {p,inventory,handlers,reads,posts}=await resourcesPage(t,{width});
  Object.assign(inventory.servers.sequencer,{configured:true,revision:1,online:true,last_seen:now});
  await p.click("#resource-refresh");await p.waitForSelector("#resource-refresh:enabled");
  if(id==="provider")await p.selectOption("#provider","clore");
  const control=p.locator("#"+id),value=await control.inputValue();
  for(const choice of ["focus","scroll"]){
    await control.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
    const entered=Promise.withResolvers(),release=Promise.withResolvers();t.after(()=>release.resolve());
    handlers.resources=async()=>{entered.resolve();await release.promise;return inventory;};
    const count=reads.filter(op=>op==="resources").length;
    await p.clock.fastForward(31000);await entered.promise;
    assert.ok(await p.locator(`label[for="${id}"]:focus`).count());
    if(choice==="focus")await p.focus("#prefs");
    else await p.evaluate(()=>scrollTo({top:0,behavior:"instant"}));
    release.resolve();await p.waitForSelector("#resource-refresh:enabled");
    assert.equal(await control.inputValue(),value);
    if(choice==="focus")assert.ok(await p.isVisible("#prefs:focus"));
    else assert.ok(await control.evaluate(el=>el===document.activeElement&&scrollY===0));
    assert.equal(await p.locator(`label[for="${id}"]`).getAttribute("tabindex"),null);
    assert.equal(reads.filter(op=>op==="resources").length,count+1);assert.deepEqual(posts,[]);
  }
  // A manual read is not a passive selector receipt. It cannot reclaim
  // focus which the keyboard has moved elsewhere while the read is open.
  const started=Promise.withResolvers(),done=Promise.withResolvers();t.after(()=>done.resolve());
  handlers.resources=async()=>{started.resolve();await done.promise;return inventory;};
  const count=reads.filter(op=>op==="resources").length;
  await p.locator("#resource-refresh").press("Enter");await started.promise;await p.focus("#prefs");
  done.resolve();await p.waitForSelector("#resource-refresh:enabled");
  assert.ok(await p.isVisible("#prefs:focus"));assert.equal(await control.inputValue(),value);
  assert.equal(reads.filter(op=>op==="resources").length,count+1);assert.deepEqual(posts,[]);
});

for(const width of [320,1180])for(const mode of ["failed","removed","moved"])test("Resources · passive selector "+mode+" report returns only the owned safe control at "+width,async t=>{
  const {p,inventory,handlers,reads,posts}=await resourcesPage(t,{width});
  Object.assign(inventory.servers.sequencer,{configured:true,revision:1,online:true,last_seen:now});
  await p.click("#resource-refresh");await p.waitForSelector("#resource-refresh:enabled");
  const control=p.locator("#server"),value=await control.inputValue();
  await control.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
  const entered=Promise.withResolvers(),release=Promise.withResolvers();t.after(()=>release.resolve());
  handlers.resources=async()=>{entered.resolve();await release.promise;
    if(mode!=="removed")return {status:503,error:"Resources unavailable"};
    const servers={...inventory.servers};delete servers[value];return {...inventory,servers};
  };
  const count=reads.filter(op=>op==="resources").length;
  await p.clock.fastForward(31000);await entered.promise;
  assert.ok(await p.locator('label[for="server"]:focus').count());
  if(mode==="moved")await p.focus("#prefs");
  release.resolve();await p.waitForSelector("#resource-refresh:enabled");
  if(mode==="removed")assert.notEqual(await control.inputValue(),value);
  else assert.ok(await p.isHidden("#resource-body"));
  if(mode==="moved")assert.ok(await p.isVisible("#prefs:focus"));
  else assert.ok(await p.isVisible("#resource-refresh:focus"));
  assert.equal(await p.locator('label[for="server"]').getAttribute("tabindex"),null);
  assert.equal(reads.filter(op=>op==="resources").length,count+1);assert.deepEqual(posts,[]);
  handlers.resources=()=>inventory;await p.click("#resource-refresh");await p.waitForSelector("#resource-body");
  assert.ok(await p.waitForSelector("#resource-refresh:enabled"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Resources · live reports keep the open receipt provenance and keyboard focus at "+width,async t=>{
  const {p,inventory,handlers,posts,reads}=await resourcesPage(t,{width});
  Object.assign(inventory.servers.sequencer,{configured:true,revision:1,online:true,last_seen:now,metrics:{cores:4}});
  const receipt={device:"cpu",state:"completed",finished:now-10,artifact_sha256:"a".repeat(64),
    purpose:"Check reproducibility",inputs:[1,2],output:"Original output",execution_id:1};
  inventory.compute={jobs:[{...receipt,id:1},{...receipt,id:2,purpose:"Another run",execution_id:2}]};
  await p.click("#resource-refresh");await p.waitForSelector('#compute-results [data-job="1"]',{state:"attached"});
  await p.click("#compute-receipts>summary");
  const row=p.locator('#compute-results [data-job="1"]'),provenance=row.locator("details"),summary=provenance.locator("summary");
  await row.locator(":scope > summary").press("Enter");
  await summary.press("Enter");await p.waitForSelector('#compute-results [data-job="1"] details[open]');
  const focused=await summary.elementHandle();
  const refresh=async()=>{
    const count=reads.filter(op=>op==="resources").length;
    const response=p.waitForResponse(r=>new URL(r.url()).searchParams.get("op")==="resources");
    await p.clock.fastForward(31000);await response;
    await p.waitForFunction(()=>document.getElementById("resource-refresh")&&!document.getElementById("resource-refresh").disabled);
    assert.equal(reads.filter(op=>op==="resources").length,count+1);
  };
  await refresh();
  assert.ok(await focused.evaluate(el=>el.isConnected&&document.activeElement===el&&el.parentElement.open));
  inventory.compute.jobs[1].state="failed";
  await refresh();await p.waitForSelector('#compute-results [data-job="2"]>summary:has-text("failed")');
  assert.ok(await focused.evaluate(el=>el.isConnected&&document.activeElement===el&&el.parentElement.open));
  assert.deepEqual(JSON.parse(await provenance.locator("code").textContent()).inputs,[1,2]);
  // A display-only change to this receipt preserves its open, focused
  // provenance while updating the actual contents.
  inventory.compute.jobs[0].output="Updated receipt output";
  await refresh();await row.locator(":scope > code:has-text('Updated receipt output')").waitFor();
  assert.ok(await summary.evaluate(el=>document.activeElement===el&&el.parentElement.open));
  // A different artifact is not the previously inspected provenance.
  inventory.compute.jobs[0].artifact_sha256="b".repeat(64);
  await refresh();assert.ok(await provenance.evaluate(el=>!el.open));
  assert.ok(await p.isVisible("#compute-receipts > summary:focus"));
  await summary.press("Enter");
  inventory.compute.jobs.shift();await refresh();assert.equal(await row.count(),0);
  assert.ok(await p.isVisible("#compute-receipts > summary:focus"));
  // A failed resource read removes stale receipts entirely. Keep an
  // available launcher focused and let an explicit refresh recover.
  const second=p.locator('#compute-results [data-job="2"]');
  await second.locator(":scope > summary").press("Enter");
  await second.locator("details > summary").press("Enter");
  const read=handlers.resources;
  handlers.resources=()=>({status:503,error:"Resources temporarily unavailable"});
  await refresh();
  assert.equal(await p.locator("#compute-results > details").count(),0);
  assert.ok(await p.isVisible("#resources > summary:focus"));
  handlers.resources=read;await p.click("#resource-refresh");await second.waitFor({state:"attached"});
  assert.ok(await second.evaluate(el=>!el.open));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])for(const fail of [false,true])test("Resources · disappearing receipt section returns focused launcher at "+width+" ("+(fail?"failed read":"empty")+")",async t=>{
  const {p,inventory,handlers,posts}=await resourcesPage(t,{width});
  Object.assign(inventory.servers.sequencer,{configured:true,revision:1,online:true,last_seen:now,metrics:{cores:4}});
  const item={id:1,device:"cpu",state:"completed",purpose:"Check reproducibility"};
  inventory.compute={jobs:[item]};
  const original=handlers.resources,removed=()=>fail?{status:503,error:"Resources unavailable"}:{...inventory,compute:{jobs:[]}};
  const launcher=p.locator("#compute-receipts > summary");
  const refresh=async()=>{handlers.resources=original;await p.click("#resource-refresh");await launcher.waitFor();};
  await refresh();await launcher.focus();assert.ok(await p.isVisible("#compute-receipts > summary:focus"));
  handlers.resources=removed;
  await p.clock.fastForward(31000);await launcher.waitFor({state:"hidden"});
  assert.ok(await p.isVisible("#resources > summary:focus"));
  assert.equal(await p.locator("#compute-results > details").count(),0);
  // Recover, then let the reader move focus elsewhere while a second
  // report is outstanding. Hiding an inactive section must not steal it.
  await refresh();await launcher.focus();
  const entered=Promise.withResolvers(),release=Promise.withResolvers();
  t.after(()=>release.resolve());
  handlers.resources=async()=>{entered.resolve();await release.promise;return removed();};
  await p.clock.fastForward(31000);await entered.promise;
  await p.focus("#prefs");assert.ok(await p.isVisible("#prefs:focus"));
  release.resolve();await launcher.waitFor({state:"hidden"});
  assert.ok(await p.isVisible("#prefs:focus"));
  assert.equal(await p.locator("#compute-results > details").count(),0);
  assert.deepEqual(posts,[]);
});

test("Compute receipts preserve complete numeric output and label reuse without another run",async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width:320});
  const output="["+Array(64).fill("1.2345678901234567e-12").join(",")+"]";
  const item={device:"cpu",state:"completed",execution_id:1,finished:now-3600,seed:0,
    purpose:"Compare two batches",output,artifact_sha256:"a".repeat(64)};
  inventory.compute={jobs:[{...item,id:2,reused:true},{...item,id:1}]};
  await p.click("#resource-refresh");
  await p.click("#compute-receipts>summary");
  await p.click('#compute-results [data-job="2"]>summary');
  assert.match(await p.textContent('#compute-results [data-job="2"]>summary'),/reused #1/);
  assert.equal(await p.textContent('#compute-results [data-job="2"]>code'),output);
  assert.match(await p.textContent('#compute-results [data-job="2"]>p'),/Seed 0/);
  await p.click('#compute-results [data-job="2"] details summary');
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
  await p.click('[data-view="team"]');
  await p.waitForSelector("#team");
  assert.equal(await p.textContent("#compute-results"),"");
});

test("Compute details distinguish a near miss and retain large input integers",async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width:320});
  const item={device:"cpu",state:"completed",finished:now-1,artifact_sha256:"b".repeat(64)};
  inventory.compute={jobs:[
    {...item,id:2,purpose:"Compare",benchmark:"lookup-v1",inputs:[2],target:2,value:1.999999,outcome:"negative"},
    {...item,id:1,purpose:"Numbers",inputs:["9007199254740993","-9007199254740993",0.125]}]};
  await p.click("#resource-refresh");
  await p.click("#compute-receipts>summary");
  await p.click('#compute-results [data-job="2"]>summary');
  assert.match(await p.textContent('#compute-results [data-job="2"]'),/negative · 1\.999999× speedup · target 2×/);
  await p.click('#compute-results [data-job="1"]>summary');
  await p.click('#compute-results [data-job="1"] details summary');
  const details=await p.textContent('#compute-results [data-job="1"] details code');
  assert.deepEqual(JSON.parse(details).inputs,inventory.compute.jobs[1].inputs);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

test("Synthetic zkSYS results show fixture matches and the wrong-chain setting",async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width:320});
  const item={id:1,device:"cpu",state:"completed",purpose:"Check offline RPC",benchmark:"zksys-rpc-v1",
    unit:"cases",value:10,target:16,outcome:"negative",inputs:[5700],artifact_sha256:"c".repeat(64),
    fixture:{scope:"synthetic",configured_chain_id:5700,expected_chain_id:57057},
    failed_cases:["ordered","reversed","idle","zero","exact-limit","other-testnet"]};
  inventory.compute={jobs:[item]};
  await p.click("#resource-refresh");
  await p.click("#compute-receipts>summary");
  await p.click("#compute-results details>summary");
  const text=await p.textContent("#compute-results");
  assert.match(text,/negative · 10\/16 synthetic cases matched/);
  assert.doesNotMatch(text,/speedup|×/);
  await p.click("#compute-results details details summary");
  const details=JSON.parse(await p.textContent("#compute-results details details code"));
  assert.deepEqual(details.fixture,item.fixture);
  assert.deepEqual(details.failed_cases,item.failed_cases);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

test("Pairing is scoped, shows once, expires and displays only current capacity",async t=>{
  const {p,inventory,posts,token}=await resourcesPage(t,{width:360});
  await p.selectOption("#server","faucet");
  await p.click("#pair");await p.waitForSelector("#pairing");
  assert.equal(await p.textContent("#enrollment"),token);
  assert.match(await p.textContent("#reporter"),/--slot faucet --origin https:\/\/studio.example.invalid/);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(posts,[{op:"resource",body:{action:"pair",slot:"faucet",revision:0}}]);
  await p.clock.fastForward(61000);
  assert.equal(await p.textContent("#enrollment"),"");
  Object.assign(inventory.servers.faucet,{last_seen:now,online:true,
    metrics:{cores:4,disk_free_mib:49152,ram_available_mib:6970,load100:11}});
  await p.click("#resource-refresh");await p.waitForSelector("#server-state:has-text('48.0 GiB')");
  assert.match(await p.textContent("#server-state"),/4 CPUs/);
  await p.selectOption("#server","explorer");
  assert.equal(await p.isVisible("#revoke"),false);
  await p.selectOption("#server","faucet");
  p.once("dialog",dialog=>dialog.accept());
  await p.click("#revoke");await p.waitForSelector("#server-state:has-text('Unpaired')");
  assert.equal(posts[1].body.revision,1);
});

test("Compute provider changes keep typed keys scoped, mask after saving and clear on navigation",async t=>{
  const {p,posts,code}=await resourcesPage(t);
  await p.selectOption("#provider","clore");
  await p.fill("#compute-key",code);
  assert.ok(await p.isDisabled("#provider"));
  await p.click("#compute-save");await p.waitForSelector("#compute-show");
  assert.equal(await p.inputValue("#compute-key"),"");
  assert.equal(await p.textContent("#compute-secret"),"");
  await p.click("#compute-check");await p.waitForSelector("#resource-status:has-text('3 orders')");
  await p.click("#compute-show");await p.waitForSelector("#compute-secret");
  assert.equal(await p.textContent("#compute-secret"),code);
  await p.clock.fastForward(16000);
  assert.equal(await p.textContent("#compute-secret"),"");
  await p.click("#compute-show");await p.waitForSelector("#compute-secret");
  await p.click('[data-view="team"]');await p.waitForSelector("#team");
  assert.equal(await p.textContent("#compute-secret"),"");
  assert.deepEqual(posts.map(r=>r.body.slot),["clore","clore","clore","clore"]);
  assert.deepEqual(posts.map(r=>r.body.revision),[0,1,1,1]);
});

test("Lost pairing confirmations do not retry. Late reveals never reach a different view",async t=>{
  const {p,posts,handlers,inventory,code}=await resourcesPage(t);
  handlers.resource=()=>"drop";
  await p.click("#pair");await p.waitForSelector("#resource-status:has-text('Refresh')");
  assert.equal(posts.length,1);
  inventory.providers.runpod.configured=true;
  await p.click("#resource-refresh");await p.waitForSelector("#compute-show");
  let release;
  const started=new Promise(resolve=>{handlers.resource=()=>new Promise(r=>{release=r;resolve();});});
  await p.click("#compute-show");await started;
  const ack=p.waitForResponse(r=>r.url().endsWith("op=resource"));
  await p.click('[data-view="activity"]');await p.waitForSelector("#activity");
  release({...inventory,value:code});await ack;
  await p.click('[data-view="settings"]');await p.waitForSelector("#settings");
  assert.equal(posts.length,2);
  assert.equal(await p.textContent("#compute-secret"),"");
  assert.equal(await p.isVisible("#resource-body"),false);
});


test("Work gives an initiative and a private follow-up without sending on click",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:390});
  user.briefing=true;
  handlers.briefing=()=>({items:[{id:17,category:"Project",lead_id:"eng",title:"Shorten wallet setup",status:"active",updated_at:now}],
    threads:[{thread:"pair:dev-1:eng",preview:"First run",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{},items:[{member_id:"dev-1",body:"First run",created_at:now}]});
  await open("/#activity");
  await p.waitForSelector("#initiatives:has-text('Shorten wallet setup')");
  assert.equal(await p.isVisible("#shared-activity"),true);
  assert.equal(await p.locator("#timeline button").count(),1);
  assert.equal(await p.locator("#jobs > *").count(),0);
  const lastSync=await p.textContent("#sync");
  await p.clock.fastForward(6000);
  await p.waitForFunction(last=>document.querySelector("#sync").textContent!==last,lastSync);
  assert.equal(await p.locator("#timeline button").count(),1);
  assert.equal(await p.locator("#jobs > *").count(),0);
  await p.getByText("Ask Aster",{exact:true}).click();
  assert.equal(await p.textContent("#person"),"Aster");
  assert.match(await p.inputValue("#draft"),/project #17/);
  assert.equal(posts.length,0);
  await p.fill("#draft","");await p.click("#close");
  await enterHistory(p);await p.click("#conversations button");
  await p.waitForSelector("#messages:has-text('First run')");
  assert.match(await p.textContent("#messages"),/Alex Reed/);
  assert.equal(await p.isVisible("#send"),false);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

for(const width of [320,1180])test("Historical chat holds identify affected replies without scheduling a new turn at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const snapshot=handlers.snapshot();
  snapshot.shared_work={enabled:false};
  snapshot.members.forEach(m=>m.independent=true);
  handlers.snapshot=()=>snapshot;
  let pauses=["coordinator"];
  handlers.messages=member=>({member,items:[],reply_holds:pauses.filter(id=>id===member)});
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Launch",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","coordinator"],
    status:{waiting:["coordinator","eng"],reason:"",can_archive:false}},
    items:[],reply_holds:pauses});
  handlers["group-message"]=()=>({event_id:5,responders:["eng","coordinator"]});
  await open();await p.click("#ask-aster");
  await p.waitForSelector("#reply-hold:has-text('Aster')");
  assert.match(await p.innerText("#reply-hold"),/paused.*existing reply history separately from current agent activity/);
  assert.doesNotMatch(await p.innerText("#reply-hold"),/Agent host|Settings/);
  await p.fill("#draft","Keep this question");
  pauses=[];await p.clock.fastForward(4000);
  await p.waitForSelector("#reply-hold",{state:"hidden"});
  assert.equal(await p.inputValue("#draft"),"Keep this question");
  assert.equal(posts.length,0);
  await p.fill("#draft","");await p.click("#close");await enterHistory(p);
  await enterHistory(p);await p.click("#conversations button");
  await p.fill("#draft","@Sam @Aster What is ready?");
  pauses=["coordinator"];await p.click("#post");
  await p.waitForSelector("#reply-hold:has-text('Aster')");
  await p.waitForFunction(()=>document.querySelector("#receipt").textContent.includes("Saved.")&&
    document.querySelector("#receipt").textContent.includes("Shared work is paused"));
  assert.equal(await p.textContent("#group-status"),"Waiting for Sam.");
  assert.equal(await p.evaluate(()=>document.querySelector("#chat").scrollWidth<=document.querySelector("#chat").clientWidth),true);
  pauses=["coordinator","eng"];await p.clock.fastForward(4000);
  await p.waitForSelector("#reply-hold:has-text('Sam')");
  assert.doesNotMatch(await p.innerText("#receipt"),/Waiting for|Reply now/);
  assert.equal(await p.textContent("#group-status"),"");
  await p.click("#close");
  if(await p.isVisible("#chat-history[open]"))await p.click("#history-close");
  await p.click('[data-view="team"]');
  await p.click("#team-people");
  await p.click('#people [data-member="dev-1"]');await p.waitForSelector("#detail[open]");
  assert.equal(await p.isVisible("#reply-hold"),false);
  assert.deepEqual(posts.map(r=>r.op),["group-message"]);
  assert.equal(posts[0].body.direct,undefined);
});

test("Changed group members cannot receive an older draft without a new confirmation",async t=>{
  const {p,user,open,handlers,posts}=await portal(t);
  user.briefing=true;
  let revision=2;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Launch",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision,members:revision===2?["eng"]:["eng","dev-1"]},items:[]});
  handlers["group-message"]=()=>({id:6});
  await open("/#activity");await enterHistory(p);await p.click("#conversations button");await p.fill("#draft","Proposal");
  revision=3;
  await p.clock.fastForward(4000);
  await p.waitForSelector("#audience");
  assert.equal(await p.isDisabled("#post"),true);
  await p.press("#draft","Enter");assert.equal(posts.length,0);
  p.once("dialog",dialog=>dialog.accept());await p.click("#audience");await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Saved')");
  assert.deepEqual(posts,[{op:"group-message",body:{group_id:4,revision:3,body:"Proposal",version:7,request_id:posts[0].body.request_id}}]);
});

test("Clore credentials remain explicitly scoped without automatic rental",async t=>{
  const {p,posts,inventory,code}=await resourcesPage(t,{width:390});
  // A historical lease flag cannot restore a retired automatic payer.
  inventory.compute={enabled:true,revision:1,leases:[],issue:""};
  await p.click("#resource-refresh");await p.selectOption("#provider","clore");
  assert.match(await p.textContent("#provider-help"),/does not automatically rent compute/);
  for(const selector of ["#rent-start","#rent-ok","#rent-off","#compute-budget"])
    assert.equal(await p.locator(selector).count(),0);
  await p.fill("#compute-key",code);await p.click("#compute-save");
  await p.waitForSelector("#compute-remove");
  assert.equal(await p.inputValue("#compute-key"),"");
  p.once("dialog",d=>d.accept());await p.click("#compute-remove");
  await p.waitForSelector("#provider-state:has-text('No key saved')");
  assert.deepEqual(posts.map(({op,body})=>[op,body.action,body.slot,body.revision]),
    [["resource","save","clore",0],["resource","remove","clore",1]]);
});

test("Completed task headlines distinguish review outcomes from execution",async t=>{
  const {p,user,handlers,open}=await portal(t,{width:390});
  user.briefing=true;
  handlers.briefing=()=>({threads:[],retired:[],items:["pending","pending","met","uncertain","unscored"].map((status,i)=>({
    id:i+1,title:"Review task "+i,category:"Task",lead_id:"dev-1",status:"completed",updated_at:now,
    quality:{status},assessment:{status:i===1?"needs_revision":"pass"}
  }))});
  await open("/#activity");
  await p.waitForSelector("#initiatives summary");
  assert.deepEqual(await p.locator("#initiatives .initiative > small:first-child").allTextContents(),
    ["Review pending","Check found gaps","Verified","Inconclusive","Unscored"]);
});

test("Member outcomes remain open on refresh, private details never enter a prefilled chat",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:390});
  user.briefing=true;
  let title="Design review";
  handlers.briefing=()=>({items:[{id:1,title,lead_id:"dev-1",category:"Task",answer:"Review data",
    session:"sess_test",turn_count:3,helper_count:2,spent:null,status:"completed",updated_at:now}],threads:[],retired:[]});
  await open("/#activity");
  await p.waitForSelector("#initiatives summary");
  assert.equal(await p.isVisible("#initiatives .answer"),false);
  await p.click("#initiatives summary");
  assert.match(await p.textContent("#initiatives details"),/2 helpers.*Cost unconfirmed/);
  title="Review complete";
  await p.clock.fastForward(5500);
  await p.waitForSelector("#initiatives:has-text('Review complete')");
  assert.equal(await p.isVisible("#initiatives .answer"),true);
  await p.click("#initiatives button:has-text('Ask lead')");
  assert.match(await p.inputValue("#draft"),/task #1/);
  assert.doesNotMatch(await p.inputValue("#draft"),/sess_test|Review data/);
  assert.equal(posts.length,0);
});


for(const width of [320,1180])test("Meet controls keep Leave apart from Join after a privacy request at "+width,async t=>{
  const {p,user,handlers,posts,open}=await portal(t,{width});
  user.voice=true;handlers.snapshot().members.forEach(m=>m.independent=true);
  let meet={reference:"initial",state:"ready",actions:["leave","join"]};
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet});
  handlers.voice=()=>({meet:meet={reference:"held",state:"staying out",actions:["join"]}});
  await open();
  await p.click('[data-member="coordinator"]');
  await p.waitForSelector("#meet-leave");
  const {x,y,width:w,height:h}=await p.locator("#meet-leave").boundingBox();
  await p.mouse.click(x+w/2,y+h/2);
  await p.waitForSelector('#meet-return:text-is("Join")');
  assert.equal(await p.evaluate(([x,y])=>document.elementFromPoint(x,y)?.id,[x+w/2,y+h/2])==="meet-return",false);
  await p.mouse.click(x+w/2,y+h/2);
  assert.deepEqual(posts.map(x=>x.body.intent),["leave"]);
});
for(const width of [320,1180])test("Meet controls are scoped to the member, preserve drafts and never retry at "+width,async t=>{
  const {p,user,handlers,posts,open}=await portal(t,{width});
  user.voice=true;handlers.snapshot().members.forEach(m=>m.independent=true);
  let meet={reference:"original",state:"connected",actions:["leave","rejoin"]};
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet:member==="coordinator"?meet:null});
  handlers.voice=body=>{
    assert.equal(body.action,"meet");assert.equal(body.member,"coordinator");
    assert.equal(body.reference,meet.reference);
    if(body.intent==="leave"){
      meet={reference:"private",state:"staying out",actions:["join"]};
      return "drop";
    }
    if(body.intent==="join")return {meet:meet={reference:"new",state:"connected",actions:["leave","rejoin"]}};
    return {meet:meet={reference:"reconnecting",state:"return",actions:["leave"]}};
  };
  await open();
  await p.click('[data-member="coordinator"]');
  await p.waitForSelector("#meet-leave");
  assert.ok(await p.isDisabled("#call"));
  assert.equal(await p.innerText("#meet-return"),"Rejoin");
  assert.equal(await p.evaluate(()=>document.querySelector("#meet-bar").scrollWidth<=document.querySelector("#meet-bar").clientWidth),true);
  await p.fill("#draft","Keep this draft");
  await p.click("#meet-leave");
  await p.waitForSelector('#meet-return:text-is("Join")');
  assert.ok(await p.isHidden("#meet-leave"));
  assert.ok(await p.isEnabled("#call"));
  assert.equal(posts.length,1);
  await p.click("#meet-return");
  await p.waitForSelector('#meet-return:text-is("Rejoin")');
  await p.click("#meet-return");
  await p.waitForSelector('#meet-status:text("rejoining")');
  assert.ok(await p.isHidden("#meet-return"));
  assert.equal(await p.inputValue("#draft"),"Keep this draft");
  assert.deepEqual(posts.map(x=>x.body.intent),["leave","join","rejoin"]);
  await p.fill("#draft","");
  await p.click("#close");
  await p.click('[data-member="eng"]');
  await p.waitForSelector("#draft");
  assert.ok(await p.isHidden("#meet-bar"));
});


// Only a freshly displayed visit in an owner's DM may receive the new text.
async function meetChat(t,{width=390,direct=false,enabled=false,meet={}}={}){
  const fixture=await portal(t,{width});
  const {p,handlers,user,open,posts}=fixture;
  user.voice=user.briefing=true;
  handlers.snapshot().members.forEach(m=>m.independent=true);
  fixture.config.enabled=enabled;
  if(direct)user.direct_model="test-model";
  const current={reference:"a".repeat(20),state:"connected",ends:now+1800,actions:["leave","rejoin"],...meet};
  const rows=[{id:7,member_id:"coordinator",body:"Original words",created_at:now-3}];
  const page={voice:true,voice_transport:"worker_relay",meet_voice:true,meet:current,items:rows,before:7};
  handlers.messages=(member,before)=>member!=="coordinator"?{member,items:[]}:
    before?{member,voice:true,voice_transport:"worker_relay",meet_voice:true,meet:current,items:[{id:4,member_id:member,body:"Earlier page",created_at:now-80}]}:{member,...page};
  handlers.message=()=>({event_id:8});
  await open();await p.click("#ask-aster");
  await p.waitForSelector('#messages [data-message="7"]');
  async function send(body){
    if(body!==undefined)await p.fill("#draft",body);
    await p.click("#post");
    await p.waitForFunction(()=>!document.querySelector("#draft").value);
    return posts.filter(item=>["message","group-message","steer"].includes(item.op)).at(-1);
  }
  return {...fixture,current,page,rows,send};
}

for(const width of [320,1180])test("Meet DM · one plain cue and server-only receipts at "+width,async t=>{
  const {p,current,rows,handlers,send,posts}=await meetChat(t,{width});
  assert.match(await p.innerText("#meet-guidance"),/New DM text.*privately.*reply aloud/);
  assert.equal(await p.isVisible("#meet-guidance"),true);
  assert.equal(await p.getAttribute("#draft","aria-describedby"),"meet-guidance");
  assert.ok(await p.locator("#meet-bar").evaluate(m=>m.scrollWidth<=m.clientWidth));
  handlers.message=body=>{
    rows.push({id:8,member_id:"owner",body:body.body,created_at:now});
    return {event_id:8};
  };
  await p.locator('#messages [data-message="7"] .reply-action').click();
  const item=await send("The release is Thursday. Please correct the date.");
  assert.deepEqual(item,{op:"message",body:{body:"The release is Thursday. Please correct the date.",member_id:"coordinator",reply_to:7,
    meet_reference:current.reference,request_id:item.body.request_id,version:7}});
  await p.waitForSelector('#messages [data-message="8"]');
  const label=p.locator("#messages .meet-delivery");
  assert.equal(await label.count(),0);
  const receipt=await p.innerText("#receipt");
  await p.fill("#draft","Keep my next thought");
  rows[0].meet_delivery="received";
  rows.push({...rows[1],id:9,held:true,meet_delivery:"received"},{...rows[1],id:10,meet_delivery:"spoken"});
  for(const [value,expected] of [["pending","Waiting for Live"],["received","Received by Live"],
    ["unconfirmed","Live delivery unconfirmed"],["missed","Didn’t reach Live"]]){
    rows[1].meet_delivery=value;
    await p.clock.fastForward(3900);
    await label.filter({hasText:expected}).waitFor();
    assert.equal(await label.innerText(),expected);
    assert.equal(await p.innerText("#receipt"),receipt);
    assert.equal(await p.inputValue("#draft"),"Keep my next thought");
  }
  assert.ok(await p.locator("#messages").evaluate(m=>m.scrollWidth<=m.clientWidth));
  assert.equal(posts.length,1);
});

test("Meet DM · an older failed chat poll cannot override a newer reply and block the next DM",async t=>{
  const {p,current,rows,handlers,send,page}=await meetChat(t,{enabled:true});
  const late=Promise.withResolvers(),started=Promise.withResolvers();
  let first=true;
  handlers.messages=member=>{
    if(first){first=false;started.resolve();return late.promise;}
    return {member,...page};
  };
  await send("Could you explain the timeline?");
  await started.promise;
  rows.push({id:9,member_id:"coordinator",answers:[8],body:"Updated timeline",created_at:now});
  await p.clock.fastForward(900);
  await p.waitForSelector('#messages [data-message="9"]');
  const old=p.waitForResponse(r=>r.url().includes("op=messages")&&r.status()===503);
  late.resolve({error:"Old read failed",status:503});
  await old;
  await p.locator('#messages [data-message="9"] .reply-action').click();
  const next=await send("¿Puedes aclarar la tercera fecha?");
  assert.equal(next.body.reply_to,9);
  assert.equal(next.body.meet_reference,current.reference);
  assert.ok(!JSON.stringify(next.body).includes("Updated timeline"));
});

test("Meet DM · an ordinary quoted draft follows refreshed reads of the same visit",async t=>{
  const {p,rows,current,send,posts}=await meetChat(t);
  await p.locator('#messages [data-message="7"] .reply-action').click();
  const note="El dato correcto es 0,025 SYS.";
  await p.fill("#draft",note);
  for(let i=0;i<4;i++){
    rows.push({id:8+i,member_id:"coordinator",body:"Recent note "+i,created_at:now});
    await p.clock.fastForward(3900);
    await p.waitForSelector('#messages [data-message="'+(8+i)+'"]');
    assert.ok(await p.isVisible("#meet-guidance"));
    assert.equal(await p.inputValue("#draft"),note);
  }
  assert.deepEqual(posts,[]);
  const {body}=await send();
  assert.deepEqual(body,{body:note,reply_to:7,member_id:"coordinator",version:7,
    request_id:body.request_id,meet_reference:current.reference});
});

test("Meet DM · obsolete direct model flag cannot authorize a provider reply",async t=>{
  const {send,posts,p,current}=await meetChat(t,{direct:true});
  const saved=await send("Give me the short version.");
  assert.equal(saved.body.meet_reference,current.reference);
  assert.equal(saved.body.direct,undefined);
  assert.ok(await p.isHidden("#direct-mode"));
  await p.clock.fastForward(5000);
  assert.deepEqual(posts,[saved]);
});

for(const state of ["return","staying out","connecting","leaving","ready","departure unconfirmed"])
test("Meet DM · no cue while "+state,async t=>{
  const {p,send}=await meetChat(t,{meet:{state}});
  assert.ok(await p.isHidden("#meet-guidance"));
  assert.equal("meet_reference" in (await send("Saved only")).body,false);
});

test("Meet DM · the draft stays bound across a visit change, including drafts made before joining",async t=>{
  const {p,send,current}=await meetChat(t,{meet:{state:"connecting"}});
  await p.fill("#draft","Before joining");
  current.state="connected";
  await p.clock.fastForward(3900);
  await p.waitForSelector('#meet-status:has-text("connected")');
  assert.equal("meet_reference" in (await send()).body,false);
  await p.fill("#draft","For visit one");
  current.reference="b".repeat(20);
  current.actions=["leave"];
  await p.clock.fastForward(3900);
  await p.waitForSelector("#meet-return",{state:"hidden"});
  await p.locator("#draft").press("End");await p.locator("#draft").press("!");
  assert.ok(await p.isHidden("#meet-guidance"));
  assert.equal("meet_reference" in (await send()).body,false);
  await p.waitForSelector("#meet-guidance");
  assert.equal((await send("For visit two")).body.meet_reference,current.reference);
});

for(const state of ["ready","connected"])test("Meet DM · lost "+state+" receipt retries the original request only",async t=>{
  const {p,handlers,current,posts,send}=await meetChat(t,{meet:{state}});
  handlers.message=()=>"drop";
  await p.fill("#draft","One request");await p.click("#post");
  await p.waitForSelector('#receipt:has-text("No confirmation")');
  current.reference="b".repeat(20);
  current.state="connected";current.actions=["leave"];
  await p.clock.fastForward(4200);
  await p.waitForSelector('#meet-status:has-text("connected")');
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.meet_reference,state==="connected"?"a".repeat(20):undefined);
  handlers.message=()=>({event_id:8});
  assert.deepEqual(await send(),posts[0]);
  assert.equal(posts.length,2);
  assert.equal((await send("New request")).body.meet_reference,current.reference);
});

for(const intent of ["leave","rejoin"])test("Meet DM · no cue during pending or unconfirmed "+intent,async t=>{
  const {p,send,handlers}=await meetChat(t);
  const change=Promise.withResolvers();
  handlers.voice=()=>change.promise;
  await p.click(intent==="leave"?"#meet-leave":"#meet-return");
  assert.ok(await p.isHidden("#meet-guidance"));
  assert.equal("meet_reference" in (await send("While waiting")).body,false);
  change.resolve("drop");
  await p.waitForSelector('#meet-status:has-text("unconfirmed")');
  assert.equal("meet_reference" in (await send("Before confirmation")).body,false);
});

test("Meet DM · stale, failed, expired and delayed polls do not route text to Live",async t=>{
  const {p,current,handlers,send}=await meetChat(t);
  const messages=handlers.messages;
  handlers.messages=()=>({error:"Busy",status:503});
  await p.clock.fastForward(4000);
  await p.waitForSelector('#meet-status:has-text("unconfirmed")');
  assert.equal("meet_reference" in (await send("During outage")).body,false);
  handlers.messages=messages;
  await p.clock.fastForward(4100);
  await p.waitForSelector('#meet-status:has-text("connected")');
  const stalled=Promise.withResolvers();
  handlers.messages=()=>stalled.promise;
  await p.clock.fastForward(18000);
  assert.ok(await p.isHidden("#meet-guidance"));
  assert.equal("meet_reference" in (await send("During a stalled refresh")).body,false);
  handlers.messages=messages;
  current.ends=now+10;
  stalled.resolve(messages("coordinator"));
  await p.clock.fastForward(4300);
  await p.waitForSelector('#meet-status:has-text("unconfirmed")');
  assert.equal("meet_reference" in (await send("After expiry")).body,false);
});

for(const meet of [{reference:"untracked"},{ends:null}])
test("Meet DM · ignores an invalid "+Object.keys(meet)[0]+" without blocking the DM",async t=>{
  const {send}=await meetChat(t,{meet});
  assert.equal("meet_reference" in (await send("What changed?")).body,false);
});

test("Meet DM · an incomplete dashboard refresh cannot authorize a fresh cue",async t=>{
  const {p,handlers,send}=await meetChat(t);
  const good=handlers.snapshot;
  handlers.snapshot=()=>({error:"Unavailable",status:503});
  await p.clock.fastForward(4200);
  await p.waitForSelector('#alert:has-text("Connection interrupted")');
  await p.locator("#meet-guidance").waitFor({state:"hidden"});
  assert.equal("meet_reference" in (await send("What changed?")).body,false);
  handlers.snapshot=good;
});

test("Meet DM · a lost save stays unbound after an unrelated member joins",async t=>{
  const {p,handlers,posts}=await meetChat(t);
  const receipt=Promise.withResolvers();
  handlers.message=()=>receipt.promise;
  await p.fill("#draft","Have a look at the graph.");await p.click("#post");
  p.once("dialog",d=>d.accept());await p.click("#close");
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet:{reference:"b".repeat(20),state:"connected",ends:now+60,actions:["leave"]}});
  await p.click("#branches button");await p.waitForSelector('#meet-status:has-text("connected")');
  await p.fill("#draft","New draft");
  receipt.resolve("drop");
  await p.waitForSelector('#alert:has-text("previous") , #alert:has-text("Aster")');
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.meet_reference,"a".repeat(20));
  assert.equal(await p.inputValue("#draft"),"New draft");
  assert.equal(await p.locator("#messages .meet-delivery").count(),0);
});

test("Meet DM · paging, another member and group stay separate",async t=>{
  const {p,send,handlers,page}=await meetChat(t);
  await p.click("#older");await p.waitForSelector('#messages:has-text("Earlier page")');
  assert.ok(await p.isHidden("#meet-guidance"));
  assert.equal("meet_reference" in (await send("From the archive")).body,false);
  await p.waitForSelector('#messages [data-message="7"]');
  page.task={id:27,title:"Review examples"};
  await p.clock.fastForward(4100);
  assert.ok(await p.isHidden("#steer"));
  const taskNote=await send("Focus on setup");
  assert.equal(taskNote.op,"message");
  assert.equal(taskNote.body.meet_reference,page.meet.reference);
  assert.equal("task_id" in taskNote.body,false);
  await p.click("#close");await p.click("#branches button");
  await p.waitForSelector("#messages .empty");
  const other=await send("For Sam");
  assert.equal(other.body.member_id,"eng");assert.equal("meet_reference" in other.body,false);
  handlers.briefing=()=>({items:[],retired:[],threads:[{thread:"group:4",title:"Launch",created_at:now}]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","coordinator"]},
    items:[{id:2,member_id:"owner",body:"Shared",created_at:now,meet_delivery:"pending"}]});
  handlers["group-message"]=()=>({event_id:4,responders:[]});
  await p.click("#close");await enterHistory(p);await p.click("#conversations button");
  await p.waitForSelector("#messages article");
  assert.equal(await p.locator(".meet-delivery").count(),0);
  const group=await send("Both of you");
  assert.equal(group.op,"group-message");assert.equal("meet_reference" in group.body,false);
});

test("Meet DM · a caption on an actor-approved photo stays in chat",async t=>{
  const {p,page,user,handlers,posts}=await previewDM(t);
  user.voice=page.voice=page.meet_voice=true;
  page.meet={state:"connected",reference:"e".repeat(20),ends:now+300,actions:["leave","rejoin"]};
  await p.clock.fastForward(4100);await p.waitForSelector("#meet-guidance");
  handlers.upload=()=>({ok:true});handlers.message=()=>({event_id:17});
  await pasteMedia(p,false);await p.waitForSelector(".thumb img[src]");
  assert.ok(await p.isHidden("#meet-guidance"));
  await p.fill("#draft","Photo caption");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  const image=posts.find(x=>x.op==="message").body;
  assert.equal(image.media.length,1);assert.equal(image.meet_reference,undefined);
  assert.equal(image.analyze,undefined);
});

const mockRelay={ip:"8.8.8.8",first:50000,last:50015,urls:["turn:8.8.8.8:3478?transport=udp","turn:8.8.8.8:3478?transport=tcp"]};
const mockPrepare=()=>({relay:mockRelay,ice:{urls:mockRelay.urls,username:"synthetic",credential:"synthetic"},proof:"a".repeat(64),expires:now+60,voice_transport:"worker_relay"});
const mockAudioSDP=["v=0","o=- 123 1 IN IP4 0.0.0.0","s=-","t=0 0","a=group:BUNDLE 0 1",
  "m=audio 9 UDP/TLS/RTP/SAVPF 111","c=IN IP4 0.0.0.0","a=candidate:1 1 udp 100 8.8.8.8 50000 typ relay",
  "a=mid:0","a=end-of-candidates","m=application 9 UDP/DTLS/SCTP webrtc-datachannel",
  "c=IN IP4 0.0.0.0","a=mid:1","a=end-of-candidates",""].join("\r\n");

async function liveCall(t,width=390,pending=false,independent=false,configuration={},fixture){
  fixture??=await portal(t,{width});
  const {p,handlers,user,open}=fixture;
  user.voice=true;
  handlers.snapshot().members.forEach(m=>m.independent=true);
  const {keyboardCall,...callConfig}=configuration;
  Object.assign(fixture.config,callConfig);
  if(independent){
    handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",private_transcript:configuration.privateTranscript===true,items:[{id:7,member_id:"owner",created_at:now,
      subject:"Voice follow-up",body:"Send me a summary of the last test."}]});
  }else{
    const prior=handlers.messages;
    handlers.messages=async (...args)=>({...await prior(...args),voice:true,voice_transport:"worker_relay",private_transcript:true});
  }
  const dialogs=[];
  p.on("dialog",d=>{dialogs.push(d.message());return d.dismiss();});
  t.after(()=>assert.deepEqual(dialogs,[]));
  await p.addInitScript(({paused,sdp})=>{
    window.audioTrace={stops:0,sent:[],peers:0,requests:0};
    const track=audioTrace.track={enabled:true,stop(){audioTrace.stops++;}};
    const mic={getTracks:()=>[track],getAudioTracks:()=>[track]};
    Object.defineProperty(navigator,"mediaDevices",{value:{
      getUserMedia:()=>{audioTrace.requests++;return paused?new Promise((resolve,reject)=>{
        window.allowMic=()=>resolve(mic);window.denyMic=()=>reject(new DOMException("Denied","NotAllowedError"));
      }):Promise.resolve(mic);}
    }});
    const channel={readyState:"open",send(data){audioTrace.sent.push(JSON.parse(data));}};
    window.emitLive=data=>channel.onmessage({data:JSON.stringify(data)});
    window.RTCPeerConnection=class {
      constructor(){audioTrace.peer=this;audioTrace.peers++;this.iceGatheringState="complete";this.connectionState=this.iceConnectionState="new";}
      addTrack(){}
      createDataChannel(label){audioTrace.channel=label;return channel;}
      async createOffer(){return {type:"offer",sdp};}
      async setLocalDescription(d){this.localDescription=d;}
      async setRemoteDescription(d){audioTrace.answer=d;emitLive({type:"session.started"});
        this.connectionState=this.iceConnectionState="connected";
        this.oniceconnectionstatechange();this.onconnectionstatechange();}
      async getStats(){
        if(audioTrace.holdStats)await new Promise(resolve=>{audioTrace.releaseStats=resolve;});
        return new Map([
        ["t",{type:"transport",selectedCandidatePairId:"p"}],["p",{state:"succeeded",localCandidateId:"l",remoteCandidateId:"r"}],
        ["l",{candidateType:"relay",address:"8.8.8.8",port:50000}],["r",{candidateType:"relay",address:"8.8.8.8",port:50001}]
      ]);}
      close(){audioTrace.closed=true;}
    };
  },{paused:pending,sdp:mockAudioSDP});
  handlers.voice=async body=>{
    if(body.action==="prepare")return {...mockPrepare(),expires:Math.floor(await p.evaluate(()=>Date.now())/1000)+60};
    if(body.action==="start")return {sdp:mockAudioSDP.replace("50000","50001"),expires:now+1800,voice_transport:"worker_relay"};
    if(body.action==="end")return {ended:true};
    assert.deepEqual(JSON.parse(body.payload).tools,[]);
    return {events:[]};
  };
  await open();
  await p.click('[data-member="coordinator"]');
  await p.waitForFunction(()=>/OpenAI Live.*transcript/.test(document.getElementById("call").title));
  const tooltip=await p.getAttribute("#call","title");
  assert.match(tooltip,/OpenAI Live.*transcript/);
  assert.doesNotMatch(tooltip,/paid|price|cost|[$¢]/i);
  assert.equal(await p.evaluate(()=>audioTrace.peers),0);
  if(keyboardCall){await p.focus("#call");await p.keyboard.press("Enter");}else await p.click("#call");
  return fixture;
}


for(const width of [320,1180]){
  test("Live call keyboard · launcher hands off to cancellation "+width,async t=>{
    const {p,posts}=await liveCall(t,width,true,false,{keyboardCall:true});
    await p.waitForSelector("#hangup");
    const focus=await p.evaluate(()=>({tag:document.activeElement.tagName,id:document.activeElement.id}));
    assert.deepEqual(focus,{tag:"BUTTON",id:"hangup"});
    await p.keyboard.press("Enter");await p.waitForSelector("#call:enabled");
    assert.ok(await p.isVisible("#call:focus"));
    await p.evaluate(()=>allowMic());await p.waitForFunction(()=>audioTrace.stops===1);
    assert.deepEqual(posts,[]);assert.equal(await p.evaluate(()=>audioTrace.requests),1);
  });
  test("Live call keyboard · confirmed end returns to launcher after final update "+width,async t=>{
    const {p,posts,handlers}=await liveCall(t,width);
    await p.waitForSelector("#mute");
    const old=handlers.voice,done=Promise.withResolvers(),started=Promise.withResolvers();
    handlers.voice=body=>{if(body.action==="end"){started.resolve();return done.promise;}return old(body);};
    await p.focus("#hangup");await p.keyboard.press("Enter");
    assert.ok(await p.isDisabled("#call"));
    const parked=await p.evaluate(()=>({tag:document.activeElement.tagName,id:document.activeElement.id}));
    await p.evaluate(()=>emitLive({type:"session.closed",reason:"close_requested",usage:{seconds:2}}));
    await started.promise;done.resolve({ended:true});await p.waitForSelector("#call:enabled");
    const after=await p.evaluate(()=>({tag:document.activeElement.tagName,id:document.activeElement.id}));
    assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["prepare","start","end"]);
    assert.deepEqual({parked,after},{parked:{tag:"SMALL",id:"call-status"},after:{tag:"BUTTON",id:"call"}});
    assert.equal(await p.evaluate(()=>audioTrace.requests),1);
  });
  test("Live call connection · relay interruption has an honest status and recovers "+width,async t=>{
    const {p,posts}=await liveCall(t,width);
    await p.waitForSelector("#mute");
    await p.fill("#draft","Question while connected");
    await p.evaluate(()=>{const peer=audioTrace.peer;peer.connectionState=peer.iceConnectionState="disconnected";peer.onconnectionstatechange();});
    const during=await p.evaluate(()=>({label:document.getElementById("call-status").textContent,enabled:audioTrace.track.enabled,focus:document.activeElement.id}));
    assert.equal(during.enabled,false);assert.equal(during.focus,"draft");
    assert.ok(await p.isVisible("#hangup"));
    assert.match(during.label,/reconnect|interrupt|checking/i);
    const bar=p.locator("#call-bar");assert.ok(await bar.evaluate(e=>e.classList.contains("reconnecting")));
    await p.evaluate(()=>{audioTrace.holdStats=true;const peer=audioTrace.peer;peer.connectionState=peer.iceConnectionState="connected";peer.onconnectionstatechange();});
    await p.waitForFunction(()=>!!audioTrace.releaseStats);
    assert.match(await p.textContent("#call-status"),/Reconnecting/);assert.equal(await p.evaluate(()=>audioTrace.track.enabled),false);
    await p.evaluate(()=>{audioTrace.holdStats=false;audioTrace.releaseStats();});
    await p.waitForFunction(()=>audioTrace.track.enabled);
    assert.ok(await bar.evaluate(e=>!e.classList.contains("reconnecting")));
    assert.match(await p.textContent("#call-status"),/On the call/);
    assert.equal(await p.inputValue("#draft"),"Question while connected");
    assert.ok(await p.isVisible("#draft:focus"));
    assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["prepare","start"]);
    assert.equal(await p.evaluate(()=>audioTrace.requests),1);
  });
}

for(const width of [320,1180]){
  test("Live call keyboard · short viewport permission failure leaves a usable focused retry "+width,async t=>{
    const f=await portal(t,{width});await f.p.setViewportSize({width,height:340});
    const {p,posts}=await liveCall(t,width,true,false,{keyboardCall:true},f);
    const hit=id=>p.locator(id).evaluate(el=>{const r=el.getBoundingClientRect();return el===document.activeElement&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));});
    assert.ok(await hit("#hangup"));
    await p.evaluate(()=>denyMic());await p.waitForSelector("#call:enabled");
    assert.match(await p.textContent("#call-status"),/Microphone unavailable/);
    assert.ok(await hit("#call"));assert.ok(await p.isVisible("#draft"));
    assert.deepEqual(posts,[]);assert.equal(await p.evaluate(()=>audioTrace.requests),1);
  });
  test("Live call keyboard · final settlement cannot take newer draft focus "+width,async t=>{
    const {p,posts,handlers}=await liveCall(t,width);
    await p.waitForSelector("#mute");
    const old=handlers.voice,done=Promise.withResolvers(),started=Promise.withResolvers();
    handlers.voice=body=>{if(body.action==="end"){started.resolve();return done.promise;}return old(body);};
    await p.focus("#hangup");await p.keyboard.press("Enter");await p.waitForSelector("#call-status:focus");
    await p.fill("#draft","Keep writing after the call");
    await p.evaluate(()=>emitLive({type:"session.closed",reason:"close_requested",usage:{seconds:2}}));
    await started.promise;done.resolve({ended:true});await p.waitForSelector("#call:enabled");
    assert.ok(await p.isVisible("#draft:focus"));assert.equal(await p.inputValue("#draft"),"Keep writing after the call");
    assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["prepare","start","end"]);
  });
  test("Live call keyboard · late final settlement cannot follow into another chat "+width,async t=>{
    const {p,posts,handlers}=await liveCall(t,width);
    await p.waitForSelector("#mute");
    const old=handlers.voice,done=Promise.withResolvers(),started=Promise.withResolvers();
    handlers.voice=body=>{if(body.action==="end"){started.resolve();return done.promise;}return old(body);};
    await p.focus("#hangup");await p.keyboard.press("Enter");await p.waitForSelector("#call-status:focus");
    await p.evaluate(()=>emitLive({type:"session.closed",reason:"close_requested",usage:{seconds:2}}));await started.promise;
    await p.click("#close");await p.locator('[data-member="eng"]').first().click();
    await p.waitForSelector('#call[aria-label="Call Sam"]:enabled');await p.fill("#draft","Different conversation");
    const ended=p.waitForResponse(r=>r.url().includes("op=voice")&&r.request().postDataJSON()?.action==="end");
    done.resolve({ended:true});await ended;
    await p.evaluate(()=>new Promise(requestAnimationFrame));
    assert.ok(await p.isVisible("#draft:focus"));assert.equal(await p.inputValue("#draft"),"Different conversation");
    assert.equal(await p.textContent("#call-status"),"");
    assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["prepare","start","end"]);
  });
  test("Live call keyboard · withdrawal of a focused call leaves only safe navigation "+width,async t=>{
    const {p,posts,handlers}=await liveCall(t,width,false,true);
    await p.waitForSelector("#mute");await p.focus("#hangup");
    handlers.messages=member=>({member,voice:false,items:[]});await p.clock.fastForward(4100);
    await p.waitForSelector("#call-bar",{state:"hidden"});
    assert.ok(await p.isVisible("#close:focus"));assert.ok(await p.isHidden("#call"));
    const ended=p.waitForResponse(r=>r.url().includes("op=voice")&&r.request().postDataJSON()?.action==="end");
    await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:2}}));await ended;
    await p.waitForFunction(()=>audioTrace.closed);
    assert.equal(await p.evaluate(()=>audioTrace.requests),1);
    assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["prepare","start","end"]);
  });
  test("Live call connection · a deliberate mute survives relay recovery "+width,async t=>{
    const {p,posts}=await liveCall(t,width);
    await p.waitForSelector("#mute");await p.focus("#mute");await p.keyboard.press("Enter");
    assert.equal(await p.getAttribute("#mute","aria-label"),"Unmute");assert.equal(await p.evaluate(()=>audioTrace.track.enabled),false);
    await p.evaluate(()=>{const peer=audioTrace.peer;peer.connectionState=peer.iceConnectionState="disconnected";peer.onconnectionstatechange();});
    assert.match(await p.textContent("#call-status"),/Reconnecting/);assert.ok(await p.isVisible("#mute:focus"));
    await p.evaluate(()=>{const peer=audioTrace.peer;peer.connectionState=peer.iceConnectionState="connected";peer.onconnectionstatechange();});
    await p.waitForFunction(()=>document.getElementById("call-status").textContent.startsWith("On the call"));
    assert.equal(await p.evaluate(()=>audioTrace.track.enabled),false);assert.equal(await p.getAttribute("#mute","aria-label"),"Unmute");
    await p.keyboard.press("Enter");assert.equal(await p.evaluate(()=>audioTrace.track.enabled),true);
    assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["prepare","start"]);
    assert.equal(await p.evaluate(()=>audioTrace.requests),1);
  });
}

// A rendered call is admitted exactly once. Selected stats can settle after
// the datachannel opens; no mic, video or buffered session events until proof.
for(const mode of ["settle","bad pair","stale generation","hangup"])test("Rendered call · relay qualification "+mode,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:390});
  user.voice=true;
  handlers.snapshot().members[0].independent=true;
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",voice_provider:"anam",private_transcript:true,items:[]});
  const relay={ip:"8.8.8.8",first:50000,last:50015,urls:["turn:8.8.8.8:3478?transport=udp","turn:8.8.8.8:3478?transport=tcp"]};
  const sdp=["v=0","o=- 123 1 IN IP4 0.0.0.0","s=-","t=0 0","a=group:BUNDLE 0 1 2",
    "m=audio 9 UDP/TLS/RTP/SAVPF 111","c=IN IP4 0.0.0.0","a=candidate:1 1 udp 100 8.8.8.8 50000 typ relay",
    "a=mid:0","a=end-of-candidates","m=video 9 UDP/TLS/RTP/SAVPF 96","c=IN IP4 0.0.0.0","a=mid:1",
    mode==="settle"?"a=sendrecv":"a=recvonly","a=rtpmap:96 H264/90000","a=end-of-candidates","m=application 9 UDP/DTLS/SCTP webrtc-datachannel",
    "c=IN IP4 0.0.0.0","a=mid:2","a=end-of-candidates", ""].join("\r\n");
  await p.addInitScript(({mode,sdp,relay})=>{
    const probe=window.relayProbe={reads:0,state:"in-progress",stops:0,peers:0,sent:[],plays:0,playMode:mode==="settle"?"reject":"ok"};
    const play=HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play=function(){
      if(this.tagName!=="AUDIO")return play.call(this);
      probe.plays++;
      if(probe.playMode==="hold")return new Promise((resolve,reject)=>probe.rejectPlay=()=>reject(new Error("Stale autoplay")));
      if(probe.playMode==="reject")return Promise.reject(new Error("Autoplay blocked"));
      return Promise.resolve();
    };
    const track=probe.track={enabled:true,stop(){probe.stops++;}};
    const mic={getTracks:()=>[track],getAudioTracks:()=>[track]};
    const devices={getUserMedia:async()=>mic};
    if(mode==="settle")devices.getDisplayMedia=async()=>{
      const canvas=document.createElement("canvas");const stream=canvas.captureStream(1);
      probe.share=stream.getVideoTracks()[0];return stream;
    };
    Object.defineProperty(navigator,"mediaDevices",{value:devices});
    if(mode==="settle")Object.defineProperty(window,"RTCRtpSender",{value:{getCapabilities:()=>({codecs:[{mimeType:"video/H264"}]})}});
    const stats=(state)=>new Map([
      ["t",{type:"transport",selectedCandidatePairId:"p"}],
      ["p",{state,localCandidateId:"l",remoteCandidateId:"r"}],
      ["l",{candidateType:"relay",address:relay.ip,port:50000}],
      ["r",{candidateType:"relay",address:mode==="bad pair"?"1.1.1.1":relay.ip,port:50001}]
    ]);
    const channel={readyState:"open",send(raw){probe.sent.push(JSON.parse(raw));}};
    probe.emit=event=>channel.onmessage({data:JSON.stringify(event)});
    window.RTCPeerConnection=class {
      constructor(config){probe.peer=this;probe.peers++;probe.config=config;
        this.connectionState="new";this.iceConnectionState="new";this.iceGatheringState="complete";}
      addTrack(){}
      addTransceiver(){
        const sender=probe.sender={track:null,async replaceTrack(track){this.track=track;}};
        return {sender,setCodecPreferences(){}};
      }
      createDataChannel(){return channel;}
      async createOffer(){return {type:"offer",sdp};}
      async setLocalDescription(value){this.localDescription=value;}
      async setRemoteDescription(){
        const canvas=document.createElement("canvas");probe.frame=canvas.captureStream(1).getVideoTracks()[0];
        this.ontrack({track:probe.frame});
        const audioContext=new AudioContext(),incoming=audioContext.createMediaStreamDestination();
        probe.incoming=incoming.stream.getAudioTracks()[0];
        this.ontrack({track:probe.incoming,streams:[incoming.stream]});
        channel.onmessage({data:JSON.stringify({type:"session.started"})});
        this.connectionState=this.iceConnectionState="connected";
        this.oniceconnectionstatechange();this.onconnectionstatechange();
        probe.ready=true;
      }
      getStats(){
        const n=++probe.reads;
        if(n===1&&["stale generation","hangup"].includes(mode))return new Promise(resolve=>probe.resolveOld=()=>resolve(stats("succeeded")));
        return Promise.resolve(stats(probe.state));
      }
      close(){this.connectionState=this.iceConnectionState="closed";probe.closed=true;probe.frame?.stop();probe.incoming?.stop();}
    };
  },{mode,sdp,relay});
  handlers.voice=body=>{
    if(body.action==="prepare")return {relay,ice:{urls:relay.urls,username:"synthetic",credential:"synthetic"},proof:"a".repeat(64),expires:now+60,voice_transport:"worker_relay"};
    if(body.action==="start")return {sdp:sdp.replaceAll("50000","50001").replace("a=recvonly","a=sendonly"),expires:now+1800,voice_transport:"worker_relay"};
    if(body.action==="end")return {ended:true};
    return {events:[]};
  };
  await open();await p.click('[data-member="coordinator"]');
  await p.waitForFunction(()=>/Anam.*transcript/.test(document.getElementById("call").title));
  await p.click("#call");
  await p.waitForFunction(()=>relayProbe.ready&&relayProbe.reads>0);
  assert.equal(await p.evaluate(()=>relayProbe.config.iceTransportPolicy),"relay");
  if(mode==="bad pair"){
    await p.waitForFunction(()=>relayProbe.stops===1);
    assert.equal(await p.evaluate(()=>relayProbe.reads),1);
    assert.ok(await p.isHidden("#hangup"));
  }else{
    assert.deepEqual(await p.evaluate(()=>[relayProbe.track.enabled,relayProbe.frame.enabled,relayProbe.incoming.enabled,relayProbe.plays]),[false,false,false,0]);
    assert.ok(await p.isHidden("#mute"));
    // Stats also power the separate audio meter. Measure duplicate event
    // coalescing synchronously, not a global read count over wall-clock time.
    assert.ok(await p.evaluate(()=>{
      const {peer,reads}=relayProbe;
      peer.onconnectionstatechange();peer.oniceconnectionstatechange();
      return relayProbe.reads===reads;
    }));
    if(mode==="hangup"){
      await p.click("#hangup");
      await p.evaluate(async()=>{relayProbe.resolveOld();await Promise.resolve();});
      await p.clock.runFor(110);
      assert.ok(await p.isHidden("#hangup"));
      assert.deepEqual(await p.evaluate(()=>[relayProbe.track.enabled,relayProbe.stops,relayProbe.peers]),[false,1,1]);
    }else{
      if(mode==="stale generation"){
        await p.evaluate(async()=>{
          const {peer,reads}=relayProbe;
          peer.iceConnectionState="checking";peer.oniceconnectionstatechange();
          peer.iceConnectionState="connected";peer.oniceconnectionstatechange();peer.onconnectionstatechange();
          relayProbe.newGenerationCoalesced=relayProbe.reads===reads+1;
          relayProbe.resolveOld();await Promise.resolve();await Promise.resolve();
        });
        assert.deepEqual(await p.evaluate(()=>[relayProbe.track.enabled,relayProbe.frame.enabled,relayProbe.incoming.enabled,relayProbe.newGenerationCoalesced]),[false,false,false,true]);
        assert.ok(await p.isHidden("#mute"));
      }
      await p.evaluate(()=>{relayProbe.state="succeeded";});
      await p.clock.runFor(110);
      await p.waitForSelector("#mute");
      assert.deepEqual(await p.evaluate(()=>[relayProbe.track.enabled,relayProbe.frame.enabled,relayProbe.incoming.enabled]),[true,true,true]);
      await p.evaluate(()=>relayProbe.emit({type:"session.usage.updated",usage:{seconds:5}}));
      await p.waitForSelector("#hangup");
      assert.ok(await p.evaluate(()=>relayProbe.frame.enabled&&relayProbe.frame.readyState==="live"&&!relayProbe.closed));
      if(mode==="settle"){
        // The first qualified audio attempt may be blocked by the browser.
        await p.waitForSelector("#hear");
        await p.click("#share-screen");
        await p.waitForFunction(()=>relayProbe.sender.track===relayProbe.share);
        await p.clock.runFor(12000);
        assert.ok(await p.evaluate(()=>relayProbe.sender.track===relayProbe.share&&relayProbe.share.readyState==="live"));
        // A healthy periodic check must not disconnect the active share.
        await p.waitForSelector("#hear");
        await p.evaluate(()=>{relayProbe.playMode="hold";});
        await p.click("#hear");
        await p.waitForFunction(()=>!!relayProbe.rejectPlay);
        await p.evaluate(()=>{
          const {peer}=relayProbe;
          peer.iceConnectionState="checking";peer.oniceconnectionstatechange();
          relayProbe.state="in-progress";
          peer.iceConnectionState="connected";peer.oniceconnectionstatechange();peer.onconnectionstatechange();
          relayProbe.playsAtPause=relayProbe.plays;
          relayProbe.rejectPlay();document.getElementById("hear").click();
        });
        await p.waitForFunction(()=>relayProbe.sender.track===null&&relayProbe.share.readyState==="ended");
        assert.ok(await p.isHidden("#hear"));
        assert.deepEqual(await p.evaluate(()=>[relayProbe.track.enabled,relayProbe.frame.enabled,relayProbe.incoming.enabled,relayProbe.plays===relayProbe.playsAtPause]),[false,false,false,true]);
        await p.evaluate(()=>{relayProbe.playMode="ok";relayProbe.state="succeeded";});
        await p.clock.runFor(110);
        await p.waitForFunction(()=>relayProbe.track.enabled&&relayProbe.frame.enabled&&relayProbe.incoming.enabled);
        assert.ok(await p.isHidden("#hear"));
      }
      await p.click("#hangup");
      await p.evaluate(()=>relayProbe.emit({type:"session.closed",reason:"close_requested",usage:{seconds:15}}));
    }
  }
  await p.clock.runFor(1600);
  await p.waitForFunction(()=>relayProbe.closed);
  if(["settle","stale generation"].includes(mode)){
    for(let i=0;i<100&&!posts.some(x=>x.body.action==="end");i++)await new Promise(r=>setTimeout(r,10));
    assert.ok(posts.some(x=>x.body.action==="end"&&x.body.confirmed===true));
    const updates=posts.filter(x=>x.body.action==="update").map(x=>JSON.parse(x.body.payload));
    assert.ok(updates.every(x=>!("seconds" in x)&&!("through" in x)&&!x.tools.length&&!x.responses.length));
    assert.ok(updates.every(x=>!("lines" in x)&&!JSON.stringify(x).includes("private-rendered-")));
  }
  assert.equal(posts.filter(x=>x.op==="voice"&&x.body.action==="start").length,1);
  assert.equal(posts.filter(x=>x.op==="voice"&&x.body.action==="prepare").length,1);
});

for(const width of [320,1180])test("One click starts a call and a chat receipt refreshes the thread without losing a draft at "+width,async t=>{
  const {p,handlers,posts}=await liveCall(t,width);
  await p.waitForSelector("#mute");
  assert.equal(posts.filter(x=>x.op==="voice"&&x.body.action==="start").length,1);
  await p.fill("#draft","Still writing");
  // The actor signs its own message; the normal thread refresh observes it.
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",items:[{id:19,member_id:member,body:"From this call",created_at:now}]});
  await p.clock.fastForward(4100);
  await p.waitForSelector("#messages :text('From this call')");
  assert.deepEqual(await p.evaluate(()=>audioTrace.sent),[]);
  assert.equal(await p.inputValue("#draft"),"Still writing");
  assert.equal(await p.locator("#hangup").isVisible(),true);
});

for(const width of [390,1240])test("Private calls can cross the five-minute settings check and redial at "+width,async t=>{
  const {p,posts}=await liveCall(t,width);
  await p.waitForSelector("#mute");
  await p.clock.fastForward(305000);
  await p.click("#hangup");
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:305}}));
  await p.waitForSelector("#call");
  await p.click("#call");
  await p.waitForSelector("#mute");
  const starts=posts.filter(x=>x.op==="voice"&&x.body.action==="start");
  assert.equal(starts.length,2);
  assert.notEqual(starts[0].body.ticket,starts[1].body.ticket);
  assert.ok(starts.every(x=>x.body.confirm===true));
  assert.equal(posts.some(x=>["login","logout"].includes(x.op)),false);
  await p.click("#hangup");
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:1}}));
});

for(const width of [320,390,1180])test("Actor display leaves the composer usable and redial waits for closure at "+width,async t=>{
  const {p,handlers,posts}=await liveCall(t,width);
  await p.waitForSelector("#mute");
  const voice=handlers.voice;
  let release;
  handlers.voice=data=>data.action==="end"?new Promise(resolve=>{release=()=>resolve({ended:true});}):voice(data);
  await p.fill("#draft","Question for after the call");
  await p.evaluate(()=>emitLive({type:"studio.display",presentation_id:"display",presentation:{
    title:"Call source",steps:[{title:"Guide",text:"An actor-chosen display."}]}}));
  await p.waitForSelector("#call-presentation:visible");
  const hit=()=>p.locator("#post").evaluate(button=>{
    const r=button.getBoundingClientRect();
    return button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  });
  assert.ok(await hit());
  await p.click("#hangup");
  assert.ok(await hit());
  assert.ok(await p.isDisabled("#call"));
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:4}}));
  await p.waitForTimeout(80);
  assert.ok(await p.isDisabled("#call"));
  release();
  await p.waitForSelector("#call:enabled");
  assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["prepare","start","end"]);
  assert.equal(await p.inputValue("#draft"),"Question for after the call");
});

for(const width of [320,390,1180])test("Renewing a call guards drafts and returns to that chat without dialing at "+width,async t=>{
  const {p,open,user,posts,handlers}=await portal(t,{width});
  user.voice=true;user.expires_at=now+60;
  handlers.snapshot().members.forEach(m=>m.independent=true);
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",items:[]});
  await open();await p.locator('[data-member="eng"]').first().click();
  await p.fill("#draft","Pending review.");
  await p.click("#call");
  p.once("dialog",d=>d.dismiss());
  await p.click("#call-renew");
  assert.equal(await p.inputValue("#draft"),"Pending review.");
  assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());
  await p.click("#call-renew");
  await p.waitForSelector("#google button");
  assert.equal(new URL(p.url()).hash,"#member=eng");
  user.expires_at=now+28800;
  await p.click("#google button");
  await p.waitForSelector('#detail[open] #call[aria-label="Call Sam"]');
  assert.equal(await p.inputValue("#draft"),"");
  assert.equal(new URL(p.url()).hash,"#team");
  assert.deepEqual(posts.map(m=>m.op),["nonce","login"]);
});

test("Private voice offers renewal before the owner session runs out",async t=>{
  const {p,open,user,posts,handlers}=await portal(t);
  user.voice=true;user.expires_at=now+60;
  handlers.snapshot().members.forEach(m=>m.independent=true);
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",items:[]});
  await open();await p.click("#ask-aster");
  await p.click("#call");
  assert.ok(await p.isVisible("#call-renew"));
  assert.match(await p.textContent("#call-status"),/session is ending/);
  assert.deepEqual(posts,[]);
});

// Provider transcript, tool-call and private cursor handling now belongs to
// actor-local integration tests; browser acceptance rejects raw provider events.
for(const width of [320,1180])test("Independent voice · a live call survives a failed read and closes on withdrawal at "+width,async t=>{
  const {p,handlers,posts}=await liveCall(t,width,false,true);
  await p.waitForSelector("#mute");
  await p.fill("#draft","Keep this private");
  await p.click("#profile-toggle");
  assert.match(await p.innerText("#member-voice-note"),/Studio does not save call transcripts/);
  assert.match(await p.innerText("#sector"),/Studio voice/);
  assert.match(await p.innerText("#messages"),/Voice follow-up/);
  assert.ok(await p.locator("#sector").evaluate(el=>el.scrollWidth<=el.clientWidth));
  for(const id of ["#attach","#member-calendar","#member-meet","#member-preferences","#direct-mode"])
    assert.ok(await p.isHidden(id),id);
  assert.ok(await p.locator(".chat-head").evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.ok(await p.locator("#person-more").evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.equal(posts.filter(x=>x.body.action==="start").length,1);
  assert.equal(posts.find(x=>x.body.action==="start").body.member,"coordinator");
  handlers.messages=()=>"drop";
  await p.clock.fastForward(4100);await p.waitForSelector("#alert:has-text('interrupted')");
  assert.ok(await p.isVisible("#hangup"));assert.equal(await p.evaluate(()=>audioTrace.stops),0);
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",items:[]});
  await p.clock.fastForward(4100);await p.waitForSelector("#sector:has-text('Studio voice')");
  assert.equal(await p.evaluate(()=>audioTrace.peers),1);
  handlers.messages=member=>({member,voice:false,items:[]});
  await p.clock.fastForward(4100);await p.waitForSelector("#sector:has-text('Text only')");
  assert.ok(await p.isHidden("#call")&&await p.isHidden("#hangup"));
  assert.equal(await p.evaluate(()=>audioTrace.stops),1);
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:10}}));
  await p.waitForFunction(()=>audioTrace.closed);
  await p.clock.fastForward(4100);await p.waitForSelector("#member-voice-note:has-text('unavailable')");
  assert.equal(await p.inputValue("#draft"),"Keep this private");
  assert.deepEqual(posts.filter(r=>r.body.action!=="update").map(r=>r.body.action),["prepare","start","end"]);
});

test("Independent voice · operator funding works without a hosted model or key",async t=>{
  const {p,handlers,posts}=await liveCall(t,320,false,true,{...independentConfig,model:"",founder_pending:false});
  await p.waitForSelector("#mute");
  await p.click("#profile-toggle");
  assert.match(await p.innerText("#member-voice-note"),/agent’s own voice connection.*Studio does not save call transcripts/);
  for(const id of ["#member-preferences","#direct-mode","#attach"])assert.ok(await p.isHidden(id),id);
  // Independent members retain the generic owner inspection control.
  assert.ok(await p.isVisible("#member-inspection"));
  await p.click("#hangup");await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:5}}));
  await p.waitForSelector("#call:enabled");await p.click("#close");
  await p.click("#prefs");await p.waitForSelector('#settings[data-ready="true"]');
  assert.ok(await p.isHidden("#agent-host"));
  handlers.voice=body=>body.action==="prepare"?mockPrepare():body.action==="start"?{error:"Voice unavailable",status:503}:{ended:true};
  await p.click("#remote-chat");await p.click("#call");
  const status=p.locator("#call-status");
  await status.filter({hasText:/call service/}).waitFor();
  assert.doesNotMatch(await status.innerText(),/key|hosted|model/i);
  assert.deepEqual(posts.filter(r=>r.body.action==="start").map(r=>r.body.member),["coordinator","coordinator"]);
  assert.ok(posts.every(r=>r.op==="voice"));
});

test("Private call status · an invalid media setup leaves text available",async t=>{
  const {p,posts,handlers}=await liveCall(t,320,true,true);
  await p.waitForFunction(()=>window.allowMic!==undefined);
  await p.fill("#draft","Keep the text");
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",voice_provider:"unavailable",items:[]});
  await p.clock.fastForward(4100);
  await p.waitForSelector("#sector:has-text('Text only')");
  await p.evaluate(()=>window.allowMic());await p.waitForFunction(()=>audioTrace.stops===1);
  assert.ok(await p.isHidden("#call"));assert.deepEqual(posts,[]);
  assert.equal(await p.inputValue("#draft"),"Keep the text");
  await p.click("#profile-toggle");
  assert.match(await p.innerText("#member-voice-note"),/Private calls unavailable.*voice connection and Studio’s relay setup/);
});

test("Independent voice · late microphone permission cannot outlive a grant",async t=>{
  const {p,posts,handlers}=await liveCall(t,390,true,true);
  await p.waitForFunction(()=>window.allowMic!==undefined);
  handlers.messages=member=>({member,items:[]});
  await p.clock.fastForward(4100);await p.waitForSelector("#sector:has-text('Text only')");
  await p.evaluate(()=>window.allowMic());await p.waitForFunction(()=>audioTrace.stops===1);
  assert.equal(await p.evaluate(()=>audioTrace.peers),0);
  assert.ok(await p.isHidden("#call"));assert.deepEqual(posts,[]);
});

test("Closing the member before microphone consent cannot make a paid call",async t=>{
  const {p,posts}=await liveCall(t,390,true);
  await p.waitForFunction(()=>window.allowMic!==undefined);
  await p.click("#close");
  await p.waitForSelector("#detail",{state:"hidden"});
  await p.evaluate(()=>window.allowMic());
  await p.waitForFunction(()=>audioTrace.stops===1);
  assert.equal(posts.length,0);
});



// Native offers, answers and senders in an offline page. Synthetic media and a
// local Live channel let the test time permissions, sessions and disconnects.
let cameraBrowser;
after(()=>cameraBrowser?.close());
async function screenCall(t,{width=390,mode="",motion,duration=1800}={}){
  if(mode.startsWith("camera"))cameraBrowser??=await chromium.launch({executablePath:process.env.CHROME_PATH,
    args:["--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream"]});
  const fixture=await portal(t,{width,engine:mode.startsWith("camera")?cameraBrowser:browser});
  const {p,handlers,open,user,posts}=fixture;
  if(mode==="loopback"){
    // As in the audio-only peer test below, allow local RTP packets only.
    // All HTTP stays intercepted and neither peer has any ICE servers.
    await p.context().grantPermissions(["microphone"],{origin});
    await p.context().setOffline(false);
  }
  if(mode.startsWith("camera")){
    // Chromium is launched with fake devices. No camera is opened until the
    // second, explicitly video-only request in these fixtures.
    handlers.snapshot().members[0].portrait="p01";
    await p.context().grantPermissions(["camera"],{origin});
  }
  user.voice=true;handlers.snapshot().members.forEach(m=>m.independent=true);
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",items:[]});
  await p.addInitScript(mode=>{
    const Peer=window.RTCPeerConnection;
    const probe=window.probe={requests:[],picks:[],tracks:[],sent:[],replaced:[],offers:[],mode};
    const devices={async getUserMedia(request){
      probe.requests.push(request);
      const wave=new AudioContext(),mic=wave.createMediaStreamDestination();
      if(mode==="loopback"){
        const tone=wave.createOscillator();
        tone.connect(mic);tone.start();await wave.resume();
      }
      return probe.mic=mic.stream;
    }};
    if(mode.startsWith("camera")){
      const media=navigator.mediaDevices,audio=devices.getUserMedia;
      probe.cameras=[];
      devices.getSupportedConstraints=()=>media.getSupportedConstraints();
      devices.getUserMedia=async request=>{
        if(!request.video)return audio(request);
        probe.requests.push(request);
        if(probe.mode==="deny camera")throw new DOMException("Declined","NotAllowedError");
        if(probe.mode==="wait camera")await new Promise(done=>probe.allowCamera=done);
        const stream=await media.getUserMedia(request);
        probe.cameras.push(stream.getVideoTracks()[0]);
        return stream;
      };
    }
    if(!["no picker","camera only"].includes(mode))devices.getDisplayMedia=async request=>{
      probe.picks.push({request,active:navigator.userActivation.isActive});
      if(probe.mode==="deny")throw new DOMException("Declined","NotAllowedError");
      if(probe.mode==="wait")await new Promise(resolve=>{probe.allow=resolve;});
      const canvas=document.createElement("canvas");
      const ctx=canvas.getContext("2d"),stream=canvas.captureStream(10);
      const track=stream.getVideoTracks()[0];
      probe.tracks.push(track);
      if(mode==="camera"){
        ctx.fillStyle="#ff00ff";ctx.fillRect(0,0,300,150);
      }
      if(mode==="loopback"){
        let n=0;
        const paint=setInterval(()=>{
          if(track.readyState==="ended")return clearInterval(paint);
          ctx.fillStyle=++n%2?"skyblue":"orange";ctx.fillRect(0,0,300,150);
        },100);
      }
      return stream;
    };
    Object.defineProperty(navigator,"mediaDevices",{value:devices});
    const nativeCaps=RTCRtpSender.getCapabilities.bind(RTCRtpSender);
    const realH264=nativeCaps("video").codecs.some(c=>/^video\/H264$/i.test(c.mimeType));
    // UX only: ARM Chromium builds without native H264 still exercise the
    // browser controls and native media senders with synthetic relay/codec SDP.
    // The separate decoder loopback test below never substitutes a codec.
    probe.syntheticCodec=!realH264&&mode!=="loopback"&&mode!=="no H264";
    if(probe.syntheticCodec){
      RTCRtpSender.getCapabilities=kind=>{
        const caps=nativeCaps(kind);
        if(kind==="video")caps.codecs.push({...caps.codecs.find(c=>c.mimeType==="video/VP8"),mimeType:"video/H264"});
        return caps;
      };
      const preferences=RTCRtpTransceiver.prototype.setCodecPreferences;
      RTCRtpTransceiver.prototype.setCodecPreferences=function(codecs){
        return preferences.call(this,codecs.map(c=>/^video\/H264$/i.test(c.mimeType)?nativeCaps("video").codecs.find(v=>v.mimeType==="video/VP8"):c));
      };
    }
    if(mode==="no H264"){
      const caps=RTCRtpSender.getCapabilities.bind(RTCRtpSender);
      RTCRtpSender.getCapabilities=kind=>{
        const result=caps(kind);
        result.codecs=result.codecs.filter(c=>!/^video\/H264$/i.test(c.mimeType));
        return result;
      };
    }
    const replace=RTCRtpSender.prototype.replaceTrack;
    RTCRtpSender.prototype.replaceTrack=function(track){
      probe.replaced.push(track?.id??null);
      if(track&&probe.mode==="lost sender")return Promise.reject(new Error("Sender unavailable"));
      return replace.call(this,track);
    };
    const video=peer=>peer.getTransceivers().find(t=>t.receiver.track.kind==="video");
    const vp8=()=>RTCRtpSender.getCapabilities("video").codecs.filter(c=>c.mimeType==="video/VP8");
    const relay={ip:"8.8.8.8",first:50000,last:50015};
    const relaySDP=(sdp,port)=>sdp.replace(/^a=candidate:.*(?:\r?\n)/gm,"")
      .replace(/(a=mid:[^\r\n]+\r?\n)/,`$1a=candidate:1 1 udp 100 ${relay.ip} ${port} typ relay\r\n`);
    window.RTCPeerConnection=class extends Peer {
      constructor(){super({iceServers:[]});probe.peer=this;}
      get iceGatheringState(){return mode==="loopback"?super.iceGatheringState:"complete";}
      get localDescription(){
        const d=super.localDescription;
        if(!d)return d;
        probe.nativeOffer=d.sdp;
        return {type:d.type,sdp:relaySDP(probe.syntheticCodec&&mode!=="VP8 offer"?d.sdp.replace(/VP8\/90000/g,"H264/90000"):d.sdp,50000)};
      }
      async getStats(){
        return new Map([["t",{type:"transport",selectedCandidatePairId:"p"}],
          ["p",{state:"succeeded",localCandidateId:"l",remoteCandidateId:"r"}],
          ["l",{candidateType:"relay",address:relay.ip,port:50000}],
          ["r",{candidateType:"relay",address:relay.ip,port:50001}]]);
      }
      createDataChannel(name){
        const channel=super.createDataChannel(name);
        if(mode==="loopback")return channel;
        return probe.channel={readyState:"open",send(data){probe.sent.push(data);}};
      }
      async createOffer(){
        probe.offers.push(this.getTransceivers().map(t=>[t.receiver.track.kind,t.direction,t.sender.track?.kind??null]));
        // A reported capability can be absent from the actual negotiation.
        if(mode==="VP8 offer")video(this)?.setCodecPreferences(vp8());
        if(mode==="VP8 answer")video(this).setCodecPreferences([]);
        return super.createOffer();
      }
      async setRemoteDescription(answer){
        // UI fixture uses synthetic relay evidence. The separate native codec
        // loopback case uses real local SDP for packet/decoder qualification.
        await super.setRemoteDescription({type:"answer",sdp:probe.nativeAnswer});
        if(mode!=="loopback")probe.connection("connected");
        probe.ready=true;
      }
    };
    probe.answer=async sdp=>{
      const peer=new Peer({iceServers:[]});
      if(mode==="loopback"){
        probe.remote=peer;
        peer.ondatachannel=e=>{probe.live=e.channel;};
      }
      await peer.setRemoteDescription({type:"offer",sdp:probe.nativeOffer});
      if(mode==="VP8 answer")video(peer).setCodecPreferences(vp8());
      const answer=await peer.createAnswer();
      if(mode==="loopback"){
        await peer.setLocalDescription(answer);
        if(peer.iceGatheringState!=="complete")await new Promise(resolve=>{
          peer.onicegatheringstatechange=()=>{if(peer.iceGatheringState==="complete")resolve();};
        });
        probe.nativeAnswer=peer.localDescription.sdp;
      }
      if(mode!=="loopback")probe.nativeAnswer=answer.sdp;
      const raw=probe.syntheticCodec&&mode!=="VP8 answer"?probe.nativeAnswer.replace(/VP8\/90000/g,"H264/90000"):probe.nativeAnswer;
      if(mode!=="loopback")peer.close();
      if(mode==="malformed")return "not an SDP answer";
      const {sanitize}=await import("/turn.js");
      let clean=sanitize(relaySDP(raw,50001),relay,true,raw.includes("m=video "));
      if(mode==="inactive")return clean.replace(/(m=video [\s\S]*?)a=recvonly/,"$1a=inactive");
      if(mode==="rejected")return clean.replace("m=video 9 ","m=video 0 ");
      return clean;
    };
    probe.emit=type=>probe.channel.onmessage({data:JSON.stringify({type})});
    probe.connection=state=>{
      Object.defineProperty(probe.peer,"connectionState",{value:state,configurable:true});
      Object.defineProperty(probe.peer,"iceConnectionState",{value:state,configurable:true});
      probe.peer.dispatchEvent(new Event("connectionstatechange"));
    };
    probe.video=()=>video(probe.peer)?.sender.track;
    probe.audio=()=>probe.mic.getAudioTracks()[0];
  },mode);
  handlers.voice=async body=>body.action==="prepare"?{
    relay:{ip:"8.8.8.8",first:50000,last:50015,urls:["turn:8.8.8.8:3478?transport=udp","turn:8.8.8.8:3478?transport=tcp"]},
    ice:{urls:["turn:8.8.8.8:3478?transport=udp","turn:8.8.8.8:3478?transport=tcp"],username:"synthetic",credential:"synthetic"},
    proof:"a".repeat(64),expires:now+60,voice_transport:"worker_relay"}:
    body.action==="start"?mode==="lost answer"?"drop":{sdp:await p.evaluate(sdp=>probe.answer(sdp),body.sdp),expires:now+duration,motion,private_transcript:true,voice_transport:"worker_relay"}:
    body.action==="end"?{ended:true}:{events:[]};
  await open();
  await p.click('[data-member="coordinator"]');
  const share=p.locator("#share-screen");
  assert.ok(await share.isHidden());
  await p.click("#call");
  const failed=["malformed","lost answer","rejected"].includes(mode);
  if(failed)await p.waitForFunction(()=>probe.mic&&probe.audio().readyState==="ended");
  else await p.waitForFunction(()=>probe.ready);
  assert.ok(await share.isHidden());
  assert.deepEqual(await p.evaluate(()=>[probe.requests.length,!!probe.requests[0].video,probe.picks.length]),[1,false,0]);
  const starts=posts.filter(m=>m.op==="voice"&&m.body.action==="start");
  assert.equal(starts.length,1);
  const start=starts[0].body;
  if(mode==="no picker"||mode==="no H264"||mode==="VP8 offer"){
    assert.doesNotMatch(start.sdp,/m=video /);
    assert.equal(start.screen,undefined);
  }else{
    assert.equal(start.screen,true);
    const section=start.sdp.split(/\r?\n(?=m=)/).filter(s=>s.startsWith("m=video "));
    assert.equal(section.length,1);
    assert.match(section[0],/a=sendonly/);
    assert.match(section[0],/a=rtpmap:\d+ H264\/90000/i);
    assert.deepEqual(await p.evaluate(()=>probe.offers.map(o=>o.filter(t=>t[0]==="video"))),[[["video","sendonly",null]]]);
  }
  if(mode==="loopback"){
    await p.waitForFunction(()=>probe.live?.readyState==="open",null,{timeout:8000});
    await p.evaluate(()=>probe.live.send(JSON.stringify({type:"session.started"})));
    await p.waitForSelector("#mute");
  }else if(!failed){
    await p.evaluate(()=>probe.emit("session.started"));
    await p.waitForSelector("#mute");
  }
  return {...fixture,share,failed};
}

for(const width of [320,1180])test("Private call · keeps the same caller past half an hour at "+width,async t=>{
  const {p,posts}=await screenCall(t,{width,duration:3540});
  const calls=action=>posts.filter(r=>r.op==="voice"&&r.body.action===action);
  const until=async seconds=>{
    const ms=(now+seconds)*1000-await p.evaluate(()=>Date.now());
    assert.ok(ms>0);
    await p.clock.fastForward(ms);
  };
  await until(1799);
  await p.evaluate(()=>probe.connection("disconnected"));
  await p.clock.fastForward(6700);
  await p.evaluate(()=>probe.connection("connected"));
  await until(3000);
  assert.equal(await p.evaluate(()=>probe.audio().readyState),"live");
  assert.equal(await p.isVisible("#hangup"),true);
  assert.deepEqual([calls("start").length,calls("end").length],[1,0]);
  const ended=p.waitForResponse(r=>r.url().includes("op=voice")&&r.request().postDataJSON().action==="end");
  await p.click("#hangup");
  assert.equal(await p.evaluate(()=>probe.audio().readyState),"ended");
  await p.clock.fastForward(2000);
  await ended;
  await p.clock.fastForward(8000);
  assert.equal(calls("end").length,1);
  assert.equal(calls("end")[0].body.ticket,calls("start")[0].body.ticket);
  assert.equal(calls("start").length,1);
});

test("Private call · a short authorized expiry still ends a longer conversation",async t=>{
  const {p,posts}=await screenCall(t,{duration:90});
  await p.clock.fastForward(92000);
  await p.waitForSelector("#call-status:has-text('session ended')");
  assert.equal(await p.evaluate(()=>probe.audio().readyState),"ended");
  assert.equal(posts.filter(r=>r.op==="voice"&&r.body.action==="start").length,1);
});

test("Private screen · absent in Meet and in a group conversation",async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width:320});
  user.voice=user.briefing=true;handlers.snapshot().members[0].independent=true;
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet:{reference:"existing",state:"connected",actions:["leave","rejoin"]}});
  handlers.briefing=()=>({items:[],retired:[],threads:[{thread:"group:4",title:"Launch",created_at:now}]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","coordinator"]},items:[]});
  await open();
  await p.click("#ask-aster");
  await p.waitForSelector("#meet-leave");
  assert.ok(await p.isDisabled("#call")&&await p.isHidden("#share-screen"));
  await p.click("#close");await enterHistory(p);await p.click("#conversations button");
  await p.waitForSelector("#manage-group");
  assert.ok(await p.isHidden("#share-screen"));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Private screen · explicit sharing, mute, stop and re-share at "+width,async t=>{
  const {p,share,posts}=await screenCall(t,{width});
  await share.waitFor();
  assert.equal(await p.textContent("#screen-status"),"");
  await p.fill("#draft","Question for later");
  await p.clock.fastForward(4200);
  assert.equal(await p.evaluate(()=>probe.picks.length),0);
  await share.click();
  await share.filter({hasText:/Stop sharing/i}).waitFor();
  assert.match(await p.innerText("#screen-status"),/Sharing with Aster.*Mute only stops audio/i);
  assert.deepEqual(await p.evaluate(()=>[probe.picks.length,probe.picks[0].active,!!probe.picks[0].request.video,
    probe.picks[0].request.audio,probe.video()===probe.tracks[0]]),[1,true,true,false,true]);
  for(const id of ["share-screen","mute","hangup","post"])assert.ok(await p.locator("#"+id).evaluate(button=>{
    const r=button.getBoundingClientRect();
    return button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }),id);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.click("#mute");
  assert.deepEqual(await p.evaluate(()=>[probe.audio().enabled,probe.video().readyState,probe.video().enabled]),[false,"live",true]);
  await p.click("#mute");
  await share.click();
  await p.waitForFunction(()=>probe.video()===null&&probe.tracks[0].readyState==="ended");
  assert.deepEqual(await p.evaluate(()=>[probe.audio().enabled,probe.audio().readyState,probe.replaced.at(-1)]),[true,"live",null]);
  await share.click();
  await p.waitForFunction(()=>probe.video()===probe.tracks[1]);
  await p.evaluate(()=>{const track=probe.video();track.stop();track.dispatchEvent(new Event("ended"));});
  await p.waitForFunction(()=>probe.video()===null);
  await p.clock.fastForward(13000);
  assert.deepEqual(await p.evaluate(()=>[probe.audio().readyState,probe.picks.length]),["live",2]);
  const notices=await p.evaluate(()=>probe.sent.map(raw=>JSON.parse(raw)));
  assert.equal(notices.length,4);
  for(const [i,event] of notices.entries()){
    assert.deepEqual(event,{type:"session.input_video",active:i%2===0});
  }
  assert.equal(posts.filter(m=>m.op==="voice"&&m.body.action==="start").length,1);
  for(const item of posts.filter(r=>r.body.action==="update")){
    assert.equal(item.op,"voice");
    assert.equal(item.body.action,"update");
    const payload=JSON.parse(item.body.payload);
    assert.ok(!("lines" in payload));assert.deepEqual(payload.tools,[]);
    assert.doesNotMatch(item.body.payload,/screenshot|video|screen|image|base64/i);
  }
  await share.click();
  await p.waitForFunction(()=>probe.video()===probe.tracks[2]);
  await p.click("#hangup");
  assert.deepEqual(await p.evaluate(()=>[probe.audio(),...probe.tracks].map(t=>t.readyState)),Array(4).fill("ended"));
  assert.ok(await share.isHidden());
});

test("Private screen · a paused view and a resumed session reflect the current track",async t=>{
  const {p,share}=await screenCall(t);
  await share.click();
  await p.waitForFunction(()=>probe.video()===probe.tracks[0]);
  const pause=muted=>p.evaluate(muted=>{
    const track=probe.video();
    Object.defineProperty(track,"muted",{value:muted,configurable:true});
    track.dispatchEvent(new Event(muted?"mute":"unmute"));
    probe.emit("session.resumed");
    return JSON.parse(probe.sent.at(-1)).active;
  },muted);
  assert.equal(await pause(true),false);
  assert.match(await p.innerText("#screen-status"),/paused/);
  assert.equal(await pause(false),true);
  await share.click();
  await p.evaluate(()=>probe.emit("session.resumed"));
  assert.equal(await p.evaluate(()=>JSON.parse(probe.sent.at(-1)).active),false);
  await p.waitForFunction(()=>probe.video()===null&&probe.tracks[0].readyState==="ended");
  assert.deepEqual(await p.evaluate(()=>[probe.picks.length,probe.video(),probe.audio().readyState]),[1,null,"live"]);
});

for(const mode of ["no picker","no H264","VP8 offer","VP8 answer","inactive","rejected","malformed","lost answer"])
test("Private screen · stays off with "+mode,async t=>{
  const {p,share,posts,failed}=await screenCall(t,{mode});
  await p.clock.fastForward(5000);
  assert.ok(await share.isHidden()&&await p.isHidden("#share-camera"));
  assert.deepEqual(await p.evaluate(()=>[probe.offers.length,probe.requests.length,probe.picks.length,probe.audio().readyState]),
    [mode==="VP8 offer"?2:1,1,0,failed?"ended":"live"]);
  if(!failed)assert.deepEqual(await checkCallBar(p),["Mute","End call"]);
  if(["VP8 answer","inactive"].includes(mode))
    assert.match(await p.innerText("#screen-status"),/unavailable.*audio only/);
  assert.equal(posts.filter(item=>item.body.action==="start").length,1);
});

for(const mode of ["deny","lost sender"])test("Private screen · manual retry after "+mode,async t=>{
  const {p,share,posts}=await screenCall(t,{mode});
  await share.click();
  await p.clock.fastForward(4100);
  assert.match(await p.innerText("#screen-status"),/unavailable|stopped|cancel|denied|failed|couldn|didn|not shar|try again/i);
  assert.deepEqual(await p.evaluate(()=>[probe.picks.length,probe.audio().readyState,probe.tracks.every(t=>t.readyState==="ended")]),[1,"live",true]);
  await p.evaluate(()=>{probe.mode="";});
  await share.click();
  await share.filter({hasText:/Stop sharing/i}).waitFor();
  assert.equal(await p.evaluate(()=>probe.picks.length),2);
  assert.equal(posts.filter(r=>r.body.action==="start").length,1);
  await p.click("#close");
  await p.click('[data-member="eng"]');
  await p.waitForSelector('#call[aria-label="Call Sam"]');
  assert.ok(await share.isHidden());
  assert.ok(await p.evaluate(()=>probe.tracks.every(t=>t.readyState==="ended")));
});

test("Private screen · late picker cannot enter a replacement call",async t=>{
  const {p,share}=await screenCall(t,{mode:"wait"});
  await share.click();
  await p.waitForFunction(()=>!!probe.allow);
  await p.evaluate(()=>document.querySelector("#share-screen").click());
  assert.equal(await p.evaluate(()=>probe.picks.length),1);
  await p.click("#hangup");
  await p.evaluate(()=>{probe.emit("session.closed");probe.ready=false;});
  await p.click("#call:enabled");
  await p.waitForFunction(()=>probe.ready);
  await p.evaluate(()=>{probe.emit("session.started");probe.allow();});
  await p.waitForFunction(()=>probe.tracks[0]?.readyState==="ended");
  assert.deepEqual(await p.evaluate(()=>[probe.picks.length,probe.video(),probe.audio().readyState,probe.replaced.filter(Boolean)]),[1,null,"live",[]]);
  assert.ok(await share.isEnabled());
});

for(const state of ["failed","disconnected"])test("Private screen · releases capture when peer is "+state,async t=>{
  const {p,share}=await screenCall(t);
  await share.click();
  await p.waitForFunction(()=>!!probe.video());
  await p.evaluate(value=>probe.connection(value),state);
  await p.clock.fastForward(3600);
  await p.waitForFunction(()=>probe.tracks[0].readyState==="ended");
  assert.ok(await share.isHidden());
  assert.equal(await p.evaluate(()=>probe.picks.length),1);
});

test("Private screen · reconnecting leaves sharing off until the next click",async t=>{
  const {p,share}=await screenCall(t);
  await share.click();
  await share.filter({hasText:/Stop sharing/i}).waitFor();
  await p.evaluate(()=>probe.connection("disconnected"));
  assert.ok(await share.isHidden());
  assert.equal(await p.evaluate(()=>probe.tracks[0].readyState),"ended");
  await p.evaluate(()=>probe.connection("connected"));
  await p.clock.fastForward(4000);
  assert.deepEqual(await p.evaluate(()=>[probe.video(),probe.audio().readyState,probe.picks.length]),[null,"live",1]);
  await share.click();
  await share.filter({hasText:/Stop sharing/i}).waitFor();
  assert.equal(await p.evaluate(()=>probe.picks.length),2);
});

test("Native local codec transport only · H264 decodes after sharing and audio survives stop (not TURN)",async t=>{
  const capability=await browser.newPage();
  const available=await capability.evaluate(()=>RTCRtpSender.getCapabilities("video").codecs.some(c=>/^video\/H264$/i.test(c.mimeType)));
  await capability.close();
  if(!available){t.skip("This Chromium build has no native H264 decoder; actor RTC qualification is separate.");return;}
  const {p,share}=await screenCall(t,{mode:"loopback"});
  await p.waitForFunction(async()=>[...await probe.remote.getStats()].some(([,m])=>
    m.type==="inbound-rtp"&&m.kind==="audio"&&m.packetsReceived>3));
  assert.equal(await p.evaluate(async()=>[...await probe.remote.getStats()].some(([,m])=>
    m.type==="inbound-rtp"&&m.kind==="video"&&m.bytesReceived>0)),false);
  await share.click();
  await p.waitForFunction(async()=>{
    const stats=await probe.remote.getStats();
    return [...stats.values()].some(m=>m.type==="inbound-rtp"&&m.kind==="video"&&m.bytesReceived>0&&
      m.framesDecoded>=2&&stats.get(m.codecId)?.mimeType.toLowerCase()==="video/h264");
  },null,{timeout:8000});
  await share.click();
  await p.waitForFunction(()=>probe.video()===null&&probe.tracks[0].readyState==="ended");
  const after=await p.evaluate(async()=>[...(await probe.remote.getStats()).values()].find(m=>
    m.type==="inbound-rtp"&&m.kind==="audio").packetsReceived);
  await p.waitForFunction(async n=>[...(await probe.remote.getStats()).values()].some(m=>
    m.type==="inbound-rtp"&&m.kind==="audio"&&m.packetsReceived>n+3),after);
  await p.click("#hangup");
  await p.evaluate(()=>probe.remote.close());
});

// Real actor audio/TURN negotiation is exercised by the worker media integration.
test("A legacy task direction cannot turn ordinary DMs into central steering",async t=>{
  const {p,handlers,config,posts,open}=await portal(t,{width:390});
  config.enabled=true;
  let task={id:27,title:"Compare the release instructions"};
  handlers.snapshot().members[0].independent=true;
  handlers.messages=member=>({member,task,items:[{id:44,member_id:"owner",created_at:now,
    body:"Focus on Linux"}],directions:{"44":{task:27,status:"accepted"}}});
  handlers.message=()=>({event_id:45});
  await open();await p.click("#ask-aster");await p.waitForSelector("#messages article");
  assert.ok(await p.isHidden("#steer"));
  assert.match(await p.textContent("#messages"),/Focus on Linux/);
  await p.fill("#draft","Old task notes");
  task={id:28,title:"Another check"};
  await p.clock.fastForward(4100);
  assert.equal(await p.inputValue("#draft"),"Old task notes");
  await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(r=>r.op),["message"]);
  assert.equal(posts[0].body.task_id,undefined);
  assert.equal(posts[0].body.member_id,"coordinator");
});

test("The private phone button mutes immediately and waits for the worker close",async t=>{
  const {p,posts}=await liveCall(t,390);
  await p.waitForSelector("#mute");
  await p.evaluate(()=>emitLive({type:"session.usage.updated",usage:{seconds:8}}));
  await p.click("#hangup");
  assert.equal(await p.evaluate(()=>audioTrace.stops),1);
  assert.equal(!!await p.evaluate(()=>audioTrace.closed),false);
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:13}}));
  await p.waitForSelector("#call:enabled");
  const commands=posts.filter(r=>r.op==="voice").map(r=>r.body);
  assert.deepEqual(commands.map(r=>r.action),["prepare","start","end"]);
  assert.equal(commands.at(-1).confirmed,true);
});

for(const [failure,expected] of [
  ["duration","Call ended. Final usage unconfirmed."],
  ["end","Call ended. Studio could not confirm the final update."],
  ["none","Call ended."]
])test("Private call status survives a message refresh during hang-up · "+failure,async t=>{
  const {p,handlers,posts}=await liveCall(t);
  await p.waitForSelector("#mute");
  const request=Promise.withResolvers(),release=Promise.withResolvers();
  handlers.messages=async member=>{
    request.resolve();await release.promise;
    return {member,voice:true,voice_transport:"worker_relay",items:[{id:30,member_id:member,body:"Refresh received",created_at:now}]};
  };
  await p.clock.fastForward(4100);
  await request.promise;
  await p.click("#hangup");release.resolve();
  await p.waitForSelector('#messages :text("Refresh received")');
  const reply=handlers.voice;
  handlers.voice=body=>body.action===failure?{status:409,error:"Could not save"}:reply(body);
  if(failure==="duration")await p.clock.fastForward(1600);
  else await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:8}}));
  await p.waitForSelector("#call:enabled");
  assert.equal(await p.textContent("#call-status"),expected);
  const calls=posts.filter(r=>r.op==="voice").map(r=>r.body);
  assert.equal(calls.filter(c=>c.action==="end").length,1);
  assert.equal(calls.at(-1).ticket,calls.find(c=>c.action==="start").ticket);
  assert.equal(calls.at(-1).confirmed,failure!=="duration");
});
test("The previous call's receipt cannot overwrite another conversation",async t=>{
  const {p,posts}=await liveCall(t);
  await p.waitForSelector("#mute");
  await p.click("#hangup");
  await p.click("#close");
  await p.click('[data-member="eng"]');
  await p.waitForSelector("#call:enabled");
  await p.clock.fastForward(1750);
  await p.waitForFunction(()=>audioTrace.closed);
  assert.equal(await p.textContent("#call-status"),"");
  assert.equal(posts.filter(r=>r.op==="voice"&&r.body.action==="start").length,1);
});

test("A generic actor interruption closes the call without fabricating usage",async t=>{
  const {p,posts}=await liveCall(t);
  await p.waitForSelector("#mute");
  await p.evaluate(()=>emitLive({type:"error",status:"interrupted"}));
  await p.clock.fastForward(2000);
  await p.waitForSelector("#call:enabled");
  const commands=posts.filter(r=>r.op==="voice").map(r=>r.body);
  assert.equal(commands.at(-1).confirmed,false);
  assert.ok(commands.every(r=>!r.payload||!("seconds" in JSON.parse(r.payload))));
});

test("Remote work reuses the existing conversation with Aster without starting work",async t=>{
  const {p,open,posts}=await portal(t,{width:390});
  await open("/#settings");
  await p.click("#remote-chat");
  assert.ok(await p.isVisible("#detail"));
  assert.match(await p.innerText("#detail"),/Aster/);
  await p.fill("#draft","What did the team learn?");
  assert.equal(await p.inputValue("#draft"),"What did the team learn?");
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(posts,[]);
});

test("Historical continuous fixes configuration cannot create a central work grant",async t=>{
  const {p,open,posts,config}=await portal(t,{width:390});
  config.maintenance={ready:true,base:"7".repeat(40),registration:"f".repeat(32),
    requested:false,enabled:false,revision:0};
  await open("/#settings");
  for(const selector of ["#maintenance-enable","#maintenance-disable"])
    assert.equal(await p.locator(selector).count(),0);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(posts,[]);
});

test("Historical unverified private build cannot restore automatic execution",async t=>{
  const {p,open,config,posts}=await portal(t);
  config.maintenance={ready:false,base:"",registration:"",requested:true,enabled:true,revision:4};
  await open("/#settings");
  for(const selector of ["#maintenance-enable","#maintenance-disable"])
    assert.equal(await p.locator(selector).count(),0);
  assert.deepEqual(posts,[]);
});

test("Provider token files use the selected key-save scope without reconnect or reveal",async t=>{
  const {p,posts,handlers,inventory,code}=await resourcesPage(t,{width:320});
  const original=handlers.resource;
  handlers.resource=data=>{
    inventory.providers[data.slot]??={revision:0,configured:false};
    return original(data);
  };
  for(const provider of ["runpod","clore"]){
    const count=posts.length;
    await p.selectOption("#provider",provider);
    assert.ok(await p.isVisible("#inbox-token"));
    await p.setInputFiles("#inbox-token",{name:"synthetic.token",mimeType:"text/plain",buffer:Buffer.from(code+"\n")});
    assert.equal(posts.length,count);
    for(const id of ["provider","compute-key","compute-show","compute-check","resource-refresh"])
      assert.ok(await p.isDisabled("#"+id),id);
    assert.equal(await p.inputValue("#compute-key"),"");
    assert.equal((await p.textContent("body")).includes(code),false);
    await p.click("#compute-save");
    await p.waitForSelector("#resource-status:has-text('Key saved.')");
    assert.equal(posts.length,count+1);
    assert.deepEqual(posts[count],{op:"resource",body:{action:"save",slot:provider,revision:0,value:code}});
    for(const id of ["inbox-token","compute-key"])assert.equal(await p.inputValue("#"+id),"");
    assert.equal(await p.textContent("#compute-secret"),"");
    assert.equal((await p.textContent("body")).includes(code),false);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
});
test("An unreadable provider token or lost key receipt cannot be retried implicitly",async t=>{
  const {p,posts,handlers,code}=await resourcesPage(t,{width:320});
  const original=handlers.resource;
  handlers.resource=data=>{original(data);return "drop";};
  await p.selectOption("#provider","runpod");
  await p.setInputFiles("#inbox-token",{name:"unsafe.token",mimeType:"text/plain",buffer:Buffer.from("a private note")});
  await p.click("#compute-save");
  await p.waitForSelector("#resource-status:has-text('.token file')");
  assert.equal(posts.length,0);
  await p.setInputFiles("#inbox-token",{name:"demo.token",mimeType:"text/plain",buffer:Buffer.from(code)});
  await p.click("#compute-save");
  await p.waitForSelector("#resource-status:has-text('No confirmation')");
  assert.equal(posts.length,1);
  await p.click("#resource-refresh");
  await p.waitForSelector("#provider-state:has-text('Saved')");
  assert.equal(posts.length,1);
  assert.equal(await p.inputValue("#inbox-token"),"");
  assert.ok(await p.isDisabled("#compute-save"));
});
test("A member's invite address appears in their private chat only",async t=>{
  const {p,handlers,open,posts}=await portal(t,{width:390});
  handlers.messages=member=>({member,email:member+"@example.invalid",items:[]});
  await open();
  await p.click("#root button");
  await p.click("#profile-toggle");
  await p.waitForSelector("#recent .member-email");
  assert.equal(await p.textContent("#recent .member-email"),"coordinator@example.invalid");
  assert.equal(await p.inputValue("#draft"),"");
  await p.keyboard.press("Escape");
  await p.waitForSelector("#recent .member-email",{state:"hidden"});
  assert.ok(await p.isVisible("#draft"));
  await p.keyboard.press("Escape");
  await p.waitForSelector("#recent .member-email",{state:"detached"});
  assert.equal(posts.length,0);
});

test("Team assembly · an independent colleague gets queued text on their own worker",async t=>{
  const {p,open,user,handlers,config,posts}=await portal(t,{width:390});
  user.direct_model=config.model;user.voice=true;
  const snapshot=handlers.snapshot();
  snapshot.members.find(m=>m.id==="eng").independent=true;
  handlers.snapshot=()=>snapshot;
  handlers.message=()=>({event_id:16,version:7});
  await open();await p.click("#branches button");
  await p.waitForSelector("#draft");
  assert.match(await p.textContent("#sector"),/Independent worker/);
  for(const id of ["#direct-mode","#call","#attach"])assert.ok(await p.isHidden(id),id);
  await p.fill("#draft","Can you check this build?");
  await p.click("#post");
  await p.waitForFunction(()=>document.getElementById("draft").value==="");
  assert.deepEqual(posts.map(x=>x.op),["message"]);
  assert.equal(posts[0].body.member_id,"eng");
  assert.equal(posts[0].body.direct,undefined);
  assert.equal(await p.textContent("#receipt"),"Message saved.");
});

test("Shared work · paused independent group saves the message without promising a reply",async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width:320});
  user.briefing=true;
  const snapshot=handlers.snapshot();
  snapshot.members.find(m=>m.id==="eng").independent=true;
  snapshot.shared_work={enabled:false,explicit:true,goal:"Coordinate builds",revision:3};
  handlers.snapshot=()=>snapshot;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Launch",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","coordinator"]},items:[]});
  handlers["group-message"]=()=>({event_id:5,responders:["eng"]});
  await open("/#activity");
  await enterHistory(p);await p.click("#conversations button");await p.waitForSelector("#draft");
  await p.fill("#draft","@Sam Can you check this build?");
  await p.click("#post");
  await p.waitForFunction(()=>document.getElementById("draft").value==="");
  const receipt=await p.textContent("#receipt");
  assert.match(receipt,/^Saved\./);
  assert.match(receipt,/Shared work is paused/i);
  assert.ok(!receipt.includes("Waiting for Sam"));
  assert.deepEqual(posts.map(x=>x.op),["group-message"]);
});

for(const width of [320,1170])test("Ordinary DMs save once and independent replies preserve the next draft at "+width,async t=>{
  const {p,open,user,handlers,config,posts}=await portal(t,{width});
  user.direct_model=config.model;config.worker_online=false;user.fresh_until=now-1;
  const items=[];
  handlers.messages=member=>({member,items});
  handlers.message=body=>{
    items.push({id:12,member_id:"owner",body:body.body,created_at:now});
    return {event_id:12,version:7};
  };
  await open();await p.click("#branches button");
  await p.waitForSelector("#draft");
  assert.equal(await p.locator("#direct-mode,#direct-now,#direct-ask").count(),0);
  await p.fill("#draft","Which day?");
  await p.press("#draft","Enter");
  await p.waitForSelector("#messages article:has-text('Which day?')");
  await p.fill("#draft","Next question");
  items.push({id:13,member_id:"eng",body:"Tuesday works.",created_at:now});
  await p.clock.fastForward(4200);
  await p.waitForSelector("#messages article:has-text('Tuesday works.')");
  assert.equal(await p.inputValue("#draft"),"Next question");
  assert.ok(await p.isEnabled("#post"));
  assert.ok(await p.evaluate(()=>document.querySelector("#detail").scrollWidth<=innerWidth));
  assert.equal(posts.length,1);
  assert.deepEqual(posts[0].body,{member_id:"eng",body:"Which day?",version:7,request_id:posts[0].body.request_id});
});

test("A prior saved or unconfirmed hosted receipt never offers another dispatch",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  user.direct_model=config.model;user.fresh_until=now-1;
  const direct={id:3,state:"saved"},items=[{id:3,member_id:"owner",body:"Any updates?",created_at:now}];
  handlers.messages=member=>({member,items,direct});
  await open();await p.click("#ask-aster");
  await p.waitForSelector("#messages article:has-text('Any updates?')");
  await p.fill("#draft","Next thought");
  direct.state="unconfirmed";await p.clock.fastForward(6500);
  assert.equal(await p.inputValue("#draft"),"Next thought");
  assert.equal(await p.locator("#direct-ask,#direct-mode").count(),0);
  assert.deepEqual(posts,[]);
});

test("Lost ordinary DM save preserves draft and explicit retry ID without another model call",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  user.direct_model=config.model;
  const items=[];
  handlers.messages=member=>({member,items});
  handlers.message=body=>{
    if(items.length)return {event_id:3};
    items.push({id:3,member_id:"owner",body:body.body,created_at:now});
    return "drop";
  };
  await open();await p.click("#ask-aster");await p.waitForSelector("#draft");
  await p.fill("#draft","Any updates?");await p.click("#post");
  await p.waitForSelector("#receipt:has-text('confirmation')");
  await p.clock.fastForward(6500);
  assert.equal(await p.inputValue("#draft"),"Any updates?");
  assert.equal(posts.length,1);
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts,[posts[0],posts[0]]);
  assert.equal(await p.locator("#messages article").count(),1);
});

test("Legacy hosted status changes never convert ordinary DMs into hosted requests",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  user.direct_model=config.model;
  handlers.message=()=>({event_id:4});
  await open();await p.click("#ask-aster");await p.waitForSelector("#draft");
  await p.fill("#draft","Save this");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  config.enabled=true;config.version++;
  await p.clock.fastForward(4200);
  await p.fill("#draft","Normal work");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  await p.fill("#draft","Keep this queued");
  config.enabled=false;config.version++;
  await p.clock.fastForward(4200);
  assert.equal(await p.locator("#direct-mode,#direct-now").count(),0);
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(r=>[r.op,r.body.direct]),Array(3).fill(["message",undefined]));
});

test("An ordinary delayed save cannot overwrite another chat or send its next draft",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  let release;
  handlers.message=()=>new Promise(resolve=>{release=()=>resolve({event_id:5});});
  await open();await p.click("#ask-aster");await p.fill("#draft","What happened?");
  const sent=p.waitForRequest(r=>r.url().includes("op=message"));
  await p.click("#post");await sent;
  // While the exact save is pending the active composer stays bound to its chat.
  await p.click("#close");assert.ok(await p.isVisible("#detail"));
  assert.equal(posts.length,1);
  release();await p.waitForFunction(()=>!document.querySelector("#draft").value);
  await p.click("#close");await p.click("#branches button");
  await p.fill("#draft","Question for Sam");
  await p.clock.fastForward(4200);await p.waitForSelector("#messages article:has-text('note for eng')");
  assert.equal(await p.inputValue("#draft"),"Question for Sam");
  assert.equal(await p.textContent("#receipt"),"");
  assert.deepEqual(posts.map(i=>i.op),["message"]);
  assert.equal(posts[0].body.member_id,"coordinator");
});

for(const width of [320,1170])test("Chat suggestions are cached, editable, and never send themselves at "+width,async t=>{
  const {p,open,handlers,posts}=await portal(t,{width});
  const items=[{id:4,member_id:"eng",body:"One release check remains.",created_at:now}];
  const offer="Who will run that check, and what still needs to pass before the release?";
  let requests=0;
  handlers.messages=member=>{
    requests++;
    return {member,items,follow_up:items.length===1?offer:""};
  };
  handlers.message=body=>{
    items.push({id:5,member_id:"owner",body:body.body,created_at:now});
    return {event_id:5};
  };
  await open();await p.click("#branches button");await p.waitForSelector("#follow-up");
  const draft=p.locator("#draft"),button=p.locator("#follow-up");
  assert.equal(await button.textContent(),offer);
  assert.equal(await button.evaluate(b=>b.scrollHeight<=b.clientHeight),true);
  const initial=requests;
  await draft.click();
  assert.equal(await draft.inputValue(),"");
  await draft.fill("My question");
  assert.equal(await button.isVisible(),false);
  await draft.fill("");
  assert.equal(await button.isVisible(),true);
  await draft.press("Tab");
  assert.equal(await draft.inputValue(),offer);
  await draft.fill("");
  assert.equal(await button.isVisible(),true);
  assert.equal(requests,initial);
  await button.click();
  assert.equal(await draft.inputValue(),offer);
  assert.equal(await draft.evaluate(el=>document.activeElement===el),true);
  await draft.fill("What still needs to pass?");
  await p.clock.fastForward(3600);
  assert.equal(await draft.inputValue(),"What still needs to pass?");
  assert.equal(posts.length,0);
  await draft.press("Enter");await p.waitForSelector('#messages [data-message="5"]');
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.body,"What still needs to pass?");
  assert.equal(await button.isVisible(),false);
});

for(const [width,kind] of [[320,"owner_update"],[1170,"owner_update"],[320,"progress"],[1170,"owner"]])
test("Private updates open only the attached work revision on "+kind+" at "+width,async t=>{
  const {p,open,handlers,posts}=await portal(t,{width});
  const work={id:4,version:2,title:"Spanish caption"},item={id:15,member_id:"eng",kind,
    body:"Correction attached.",created_at:now,work};
  let reads=0,release;
  const pending=new Promise(resolve=>{release=resolve;});
  handlers.messages=member=>({member,items:[{...item,id:12,work:null,work_unavailable:true},item]});
  handlers.briefing=async(_member,_before,_job,query)=>{
    assert.equal(query.get("item"),"update:15");
    reads++;
    if(reads===3)await pending;
    return {message_id:15,work:{...work,version:reads===2?3:2,body:"Use 0.0025 SYS. <test>"}};
  };
  await open();await p.click("#branches button");
  const link=p.locator("#messages summary"),body=p.locator("#messages details .answer");
  await link.waitFor();
  assert.equal(await link.textContent(),"Work #4 · Revision 2 · Spanish caption");
  assert.equal(await p.locator("#messages").getByText("Attachment no longer available.").count(),1);
  assert.equal(reads,0);
  await p.fill("#draft","Keep this draft");
  await link.click();await body.waitFor();
  assert.equal(await body.textContent(),"Use 0.0025 SYS. <test>");
  assert.equal(await p.locator("#messages test").count(),0);
  await link.click();await body.waitFor({state:"detached"});
  await link.click();await p.waitForSelector("#messages small:has-text('attachment changed')");
  assert.equal(await body.count(),0);
  await link.click();
  const delayed=p.waitForResponse(reply=>reply.url().includes("item=update:15"));
  await link.click();
  await p.waitForSelector("#messages details small:has-text('Loading')");
  item.held=true;delete item.work;item.body="This message is awaiting source review.";
  await p.clock.fastForward(3600);await link.waitFor({state:"detached"});
  release();await delayed;
  await p.clock.fastForward(3600);
  assert.equal(await p.locator("#messages").getByText("Use 0.0025 SYS.",{exact:false}).count(),0);
  assert.equal(await p.inputValue("#draft"),"Keep this draft");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1170])test("Compact chat, scoped activity, links, emoji and exact replies at "+width,async t=>{
  const {p,open,handlers,posts}=await portal(t,{width});
  const messages=[{id:3,member_id:"eng",body:"See https://syscoin.org/docs/quick-start. <test>",created_at:now-20}];
  const snapshot=handlers.snapshot;
  let phase={label:"Coding"};
  handlers.snapshot=()=>{
    const s=snapshot();s.members.find(m=>m.id==="eng").live=[phase];return s;
  };
  handlers.messages=member=>({member,items:messages});
  handlers.message=body=>{
    messages.push({id:4,member_id:"owner",body:body.body,reply:messages[0],created_at:now});
    return {event_id:4};
  };
  await open();await p.click("#branches button");
  await p.waitForSelector("#messages article");
  assert.equal(await p.textContent("#sector"),"Coding");
  assert.equal(await p.isVisible("#typing"),false);
  assert.equal(await p.getAttribute("#messages .link-card","href"),"https://syscoin.org/docs/quick-start");
  assert.equal(await p.locator("#messages test").count(),0);
  assert.ok((await p.locator("#draft").boundingBox()).height<=44);
  phase={label:"Reading messages",threads:["dm:eng"]};
  await p.clock.fastForward(3600);await p.waitForSelector("#typing");
  assert.match(await p.textContent("#typing"),/Sam is reading messages/);
  await p.click("#messages .reply-action");
  await p.fill("#draft","OK !");
  await p.locator("#draft").evaluate(el=>el.setSelectionRange(3,3));
  await p.click("#emoji");await p.click("#emoji-tray :text('👍')");
  assert.equal(await p.inputValue("#draft"),"OK 👍!");
  await p.locator("#draft").evaluate(el=>el.setSelectionRange(el.value.length,el.value.length));
  await p.locator("#draft").press("Shift+Enter");
  assert.ok((await p.locator("#draft").boundingBox()).height>=55);
  await p.keyboard.type("Thanks");
  assert.equal(posts.length,0);
  await p.locator("#draft").press("Enter");
  await p.waitForSelector("#messages .mine .quote");
  assert.equal(await p.inputValue("#draft"),"");
  assert.deepEqual(posts,[{op:"message",body:{request_id:posts[0].body.request_id,member_id:"eng",version:7,reply_to:3,body:"OK 👍!\nThanks"}}]);
  assert.equal(await p.isVisible("#quote"),false);
  assert.equal(await p.locator("#detail").evaluate(el=>el.scrollWidth<=el.clientWidth),true);
});

test("Create with reports, edit membership, read an exchange and message either participant",async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width:390});
  user.briefing=true;
  const next={id:4,title:"Wallet project",revision:1,members:["eng","dev-1"]};
  const discussion={thread:"group:4",title:next.title,preview:"Ready",created_at:now};
  handlers.briefing=()=>({threads:[{thread:"pair:dev-1:eng",preview:"Ready",created_at:now},discussion],items:[],retired:[]});
  handlers.conversation=thread=>thread==="group:4"?{thread,group:next,items:[]}:
    {thread,group:{},items:[{id:11,member_id:"dev-1",body:"Is this ready?",created_at:now-3},
        {id:12,member_id:"eng",body:"Yes",created_at:now,reply:{member_id:"dev-1",id:11,body:"Is this ready?"}}]};
  handlers.group=b=>{
    if(b.action==="remove_group"){next.revision++;next.members=["eng"];}
    if(b.action==="add_group"){next.revision++;next.members=["eng","coordinator"];}
    return {group_id:4};
  };
  await open("/#activity");await enterNewChannel(p);await p.fill("#group-name",next.title);
  await p.check('input[aria-label="Include Sam’s team"]');
  assert.match(await p.textContent("#group-total"),/2 people/);
  await p.click("#group-save");await p.waitForSelector("#manage-group");
  assert.deepEqual(posts[0].body.teams,["eng"]);
  assert.equal(await p.textContent("#person"),next.title);
  await p.click("#manage-group");await p.click("#group-remove");await p.check('input[aria-label="Alex Reed"]');
  await p.click("#group-save");await p.waitForSelector("#sector:has-text('2 members')");
  await p.click("#manage-group");await p.fill("#group-find","Aster");
  await p.check('input[aria-label="Aster"]');await p.click("#group-save");
  await p.waitForSelector("#sector:has-text('3 members')");await p.click("#close");
  assert.deepEqual(posts.map(r=>r.body.action),["create_group","remove_group","add_group"]);
  assert.deepEqual(posts.slice(1).map(r=>r.body.revision),[1,2]);
  await enterHistory(p);await p.click('[data-kind="pair"]');await enterHistory(p);await p.click("#conversations button");
  await p.waitForSelector("#messages .quote");
  assert.equal(await p.isVisible("#send"),false);
  assert.equal(await p.locator("#messages .reply-action").count(),0);
  await p.click("#reports :text('Message Alex')");
  await p.waitForSelector("#person:has-text('Alex Reed')");
  assert.equal(await p.isVisible("#send"),true);
  assert.equal(posts.length,3);
});

async function pasteMedia(p,video=false){
  await p.evaluate(async video=>{
    const canvas=document.createElement("canvas");canvas.width=160;canvas.height=90;
    const ctx=canvas.getContext("2d");ctx.fillStyle="#043";ctx.fillRect(0,0,160,90);
    let file;
    if(video){
      const stream=canvas.captureStream(20),rec=new MediaRecorder(stream,{mimeType:"video/webm"});
      const clips=[];rec.ondataavailable=e=>clips.push(e.data);
      const ended=new Promise(resolve=>rec.onstop=resolve);
      rec.start();
      for(let i=0;i<12;i++){
        ctx.fillStyle=i%2?"#fd7":"#3af";ctx.fillRect(i*10,0,10,90);
        await new Promise(resolve=>setTimeout(resolve,45));
      }
      rec.stop();await ended;stream.getTracks().forEach(t=>t.stop());
      file=new File(clips,"sample.webm",{type:"video/webm"});
    }else file=new File([await new Promise(r=>canvas.toBlob(r))],"paste.png",{type:"image/png"});
    const dt=new DataTransfer();dt.items.add(file);
    const draft=document.getElementById("draft");
    draft.dispatchEvent(video?new DragEvent("drop",{dataTransfer:dt,bubbles:true,cancelable:true}):
        new ClipboardEvent("paste",{clipboardData:dt,bubbles:true,cancelable:true}));
  },video);
}

async function previewDM(t,width=390,permission=true){
  const fixture=await portal(t,{width});
  const {p,open,user,handlers}=fixture;
  user.direct_model="gpt-6.3-astra";
  handlers.snapshot().members[1].independent=true;
  const page={media_previews:permission,items:[]};
  handlers.messages=member=>member==="eng"?{member,...page}:{member,items:[]};
  await open();await p.click("#branches button");
  await p.waitForSelector(permission===true?"#attach":"#sector:has-text('Text only')");
  return {...fixture,page};
}

for(const [width,video] of [[320,false],[1180,true]])test("Independent previews · owner playback, limited delivery and lost save at "+width,async t=>{
  const {p,page,user,handlers,posts}=await previewDM(t,width);
  assert.match(await p.innerText("#sector"),/Previews/);
  assert.doesNotMatch(await p.getAttribute("#files","accept"),/audio/);
  assert.match(await p.getAttribute("#attach","aria-label"),/preview/);
  user.voice=page.voice=page.meet_voice=true;
  page.meet={state:"connected",reference:"e".repeat(20),ends:now+300,actions:["leave","rejoin"]};
  await p.clock.fastForward(4100);await p.waitForSelector("#meet-guidance");
  let file;
  handlers.upload=body=>{file=body;return {ok:true};};
  handlers.media=body=>({data:body.part===-1?file.preview:file.data});
  handlers.message=body=>{
    if(page.items.length)return {event_id:5};
    const {id,mime,size}=file;
    page.items.push({id:5,member_id:"owner",body:body.body,created_at:now,media:[{id,mime,size}]});
    return "drop";
  };
  await pasteMedia(p,video);await p.waitForSelector(".thumb img[src]");
  await p.fill("#draft","What changed?");
  assert.ok(await p.isHidden("#meet-guidance")&&await p.isHidden("#direct-mode"));
  assert.match(await p.innerText("#attachments"),/image previews and silent video stills only.*Originals stay in Studio/);
  assert.equal(await p.locator(".analyze").count(),0);
  assert.ok(await p.locator("#send").evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.deepEqual(posts,[]);
  await p.click("#post");await p.waitForSelector("#receipt:has-text('confirmation')");
  assert.equal(await p.inputValue("#draft"),"What changed?");
  assert.equal(file.mime,video?"video/webm":"image/png");
  const preview=Buffer.from(file.preview,"base64");
  assert.equal(preview.readUInt16BE(0),0xffd8);
  assert.ok(preview.length<=48*1024&&file.data!==file.preview);
  await p.click("#post");await p.waitForSelector("#attachments",{state:"hidden"});
  const sends=posts.filter(row=>row.op==="message");
  assert.equal(sends.length,2);assert.deepEqual(sends[0],sends[1]);
  assert.deepEqual(sends[0].body,{member_id:"eng",body:"What changed?",media:[file.id],
    version:7,request_id:sends[0].body.request_id});
  assert.equal(posts.filter(row=>row.op==="upload").length,1);
  assert.ok(!posts.some(row=>row.op==="media"&&row.body.part===0));
  await p.click("#close");await p.click("#branches button");await p.click(".preview");
  await p.waitForSelector(video?".frames video":"#photo-view[open]");
  assert.equal(posts.filter(row=>row.op==="media"&&row.body.part===0).length,1);
});

test("Independent previews · audio stays out and a non-granted agent cannot attach",async t=>{
  const {p,posts}=await previewDM(t);
  await p.setInputFiles("#files",silence());
  await p.waitForSelector("#receipt:has-text('visual previews only')");
  await p.evaluate(()=>{
    const dt=new DataTransfer();
    dt.items.add(new File(["sample"],"sample.png",{type:"image/png"}));
    dt.items.add(new File(["audio"],"sound.ogg",{type:"audio/ogg"}));
    document.querySelector("#draft").dispatchEvent(new DragEvent("drop",{dataTransfer:dt,bubbles:true,cancelable:true}));
  });
  assert.ok(await p.isHidden("#attachments"));
  await p.click("#close");await p.click("#ask-aster");await p.waitForSelector("#messages");
  assert.ok(await p.isHidden("#attach")&&await p.isHidden("#direct-mode"));
  assert.equal(await p.locator(".analyze input").count(),0);
  await pasteMedia(p);assert.ok(await p.isHidden("#attachments"));assert.deepEqual(posts,[]);
});

test("Independent previews · a fresh opt-in is required and losing it preserves the draft",async t=>{
  const {p,page,posts,handlers}=await previewDM(t,320,"true");
  assert.ok(await p.isHidden("#attach"));
  await pasteMedia(p);assert.ok(await p.isHidden("#attachments"));
  page.media_previews=true;await p.clock.fastForward(4100);await p.waitForSelector("#attach");
  await p.fill("#draft","Keep my text");await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  page.media_previews=false;await p.clock.fastForward(4100);await p.waitForSelector("#attachments:has-text('unavailable')");
  assert.ok(await p.isDisabled("#post"));
  await p.locator("#send").evaluate(form=>form.requestSubmit(document.querySelector("#post")));
  await p.waitForSelector("#receipt:has-text('Preview access changed')");
  assert.equal(await p.inputValue("#draft"),"Keep my text");
  assert.ok(await p.isVisible(".thumb")&&await p.isHidden("#attach"));assert.deepEqual(posts,[]);
  handlers.message=()=>({event_id:11});
  await p.click(".thumb .remove");await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(r=>r.op),["message"]);
  assert.equal(posts[0].body.body,"Keep my text");assert.equal("media" in posts[0].body,false);
});

test("Independent previews · permission lost during upload holds the post for manual retry",async t=>{
  const {p,page,posts,handlers}=await previewDM(t);
  const sent=Promise.withResolvers(),upload=Promise.withResolvers();
  handlers.upload=body=>{sent.resolve(body);return upload.promise;};
  handlers.message=()=>({event_id:9});
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");await p.click("#post");
  const file=await sent.promise;
  page.media_previews=false;await p.clock.fastForward(4100);await p.waitForSelector("#attachments:has-text('unavailable')");
  upload.resolve({ok:true});await p.waitForSelector("#receipt:has-text('Review your draft')");
  assert.ok(await p.isDisabled("#post"));
  page.media_previews=true;await p.clock.fastForward(4100);await p.waitForSelector("#attach");
  assert.deepEqual(posts.map(r=>r.op),["upload"]);
  await p.click("#post");await p.waitForSelector("#attachments",{state:"hidden"});
  assert.deepEqual(posts.map(r=>r.op),["upload","message"]);
  assert.deepEqual(posts[1].body.media,[file.id]);
});

test("Independent previews · size and count limits survive a stale read on a phone",async t=>{
  const {p,handlers,posts}=await previewDM(t,320);
  const read=handlers.messages;
  handlers.upload=()=>({ok:true});handlers.message=()=>({event_id:12});
  await p.evaluate(()=>{
    const data=new DataTransfer(),mb=new Blob([new Uint8Array(1024*1024)]);
    data.items.add(new File(Array(25).fill(mb),"large.jpg",{type:"image/jpeg"}));
    document.querySelector("#draft").dispatchEvent(new DragEvent("drop",{dataTransfer:data,bubbles:true,cancelable:true}));
  });
  await p.waitForSelector("#receipt:has-text('24 MiB')");assert.ok(await p.isHidden("#attachments"));
  for(let n=0;n<5;n++)await pasteMedia(p);
  await p.waitForSelector("#receipt:has-text('four attachments')");
  await p.waitForFunction(()=>document.querySelectorAll(".thumb img[src]").length===4);
  assert.ok(await p.locator("#send").evaluate(el=>el.scrollWidth<=el.clientWidth));
  handlers.messages=()=>"drop";await p.clock.fastForward(4100);
  await p.waitForSelector("#attachments:has-text('unavailable')");assert.ok(await p.isDisabled("#post"));
  assert.deepEqual(posts,[]);
  handlers.messages=read;await p.clock.fastForward(4100);await p.waitForSelector("#attach");
  await p.click("#post");await p.waitForSelector("#attachments",{state:"hidden"});
  assert.deepEqual(posts.map(r=>r.op),["upload","upload","upload","upload","message"]);
  assert.equal(posts[4].body.body,"4 attachments");
  assert.deepEqual(posts[4].body.media,posts.slice(0,4).map(r=>r.body.id));
});

for(const video of [false,true])test("Media in chat · "+(video?"drop video":"paste photo")+" · lost reply, reopen and playback",async t=>{
  const {p,open,handlers,posts}=await portal(t,{width:390});
  const uploads=new Map(),rows=[];
  handlers.snapshot().members[1].independent=true;
  handlers.messages=member=>({member,items:rows,media_previews:member==="eng"});
  handlers.upload=req=>{uploads.set(req.id,req);return {ok:true};};
  handlers.media=req=>({data:uploads.get(req.id)[req.part===-1?"preview":"data"]});
  handlers.message=req=>{
    if(!rows.length){
      const {id,mime,size}=uploads.get(req.media[0]);
      rows.push({id:15,member_id:"owner",body:req.body,created_at:now,media:[{id,mime,size}]});
      return "drop";
    }
    return {event_id:15};
  };
  await open();await p.click("#branches button");
  await pasteMedia(p,video);await p.waitForSelector(".thumb img[src]");
  assert.equal(posts.length,0);
  await p.click("#post");await p.waitForSelector("#receipt:has-text('confirmation')");
  assert.equal(await p.locator("#attachments .thumb").count(),1);
  await p.click("#post");await p.waitForSelector("#receipt:has-text('Saved')");
  const sends=posts.filter(r=>r.op==="message");
  assert.equal(sends.length,2);
  assert.deepEqual(sends[0],sends[1]);
  assert.equal(posts.filter(r=>r.op==="upload").length,1);
  assert.equal(await p.isVisible("#attachments"),false);
  await p.click("#close");await p.click("#branches button");
  await p.waitForSelector(".preview img[src]");
  await p.click(".preview");
  if(video){
    await p.waitForSelector(".frames video");
    await p.waitForFunction(()=>document.querySelector(".frames video").readyState>=2);
    await p.evaluate(()=>{window.playback=document.querySelector(".frames video");});
    rows.push({id:16,member_id:"eng",body:"I see the clip.",created_at:now+1});
    await p.clock.fastForward(4000);await p.waitForSelector("#messages :text('I see the clip.')");
    assert.equal(await p.evaluate(()=>document.querySelector(".frames video")===window.playback),true);
  }else{
    await p.waitForSelector("#photo-view[open]");
    await p.waitForFunction(()=>document.querySelector("#photo-full").naturalWidth===160);
    await p.click("#photo-close");
  }
  await p.click("#close");
  assert.equal(await p.locator("#messages img,#messages video,#attachments img,#photo-full[src]").count(),0);
});

test("A changed whole-team selection has to be opened and checked again",async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width:390});
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  handlers.group=()=>({error:"Changed",status:409});
  await open("/#activity");await enterNewChannel(p);await p.fill("#group-name","Design");
  await p.check('input[aria-label="Include Sam’s team"]');
  await p.click("#group-save");
  await p.waitForSelector("#group-notice:has-text('reopen')");
  assert.equal(await p.isDisabled("#group-save"),true);
  await p.locator("#group-form").evaluate(f=>f.requestSubmit(document.querySelector("#group-save")));
  assert.equal(posts.length,1);
  await p.click("#group-close");await enterNewChannel(p);
  assert.equal(await p.isEnabled("#group-name"),true);
  assert.equal(await p.locator("#group-people input:checked").count(),0);
});

for(const width of [320,1180])for(const failure of [503,409])test("Channel picker · keyboard recovery after "+failure+" at "+width,async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width});
  user.briefing=true;handlers.briefing=()=>({items:[],threads:[],retired:[]});
  const ready=Promise.withResolvers(),pending=Promise.withResolvers();
  const group={id:4,title:"Design review",revision:1,members:["eng","dev-1"]};
  handlers.conversation=thread=>({thread,group,items:[]});
  handlers.group=()=>{ready.resolve();return pending.promise;};
  await open("/#activity");await enterNewChannel(p);await p.fill("#group-name",group.title);
  await p.check('input[aria-label="Include Sam’s team"]');
  const save=p.locator("#group-save"),status=p.locator("#group-notice");
  await save.focus();await p.keyboard.press("Enter");await ready.promise;
  await p.waitForSelector('#group-notice:has-text("Saving")');
  assert.ok(await status.evaluate(el=>document.activeElement===el));
  const visible=el=>{
    const r=el.getBoundingClientRect(),d=el.closest("dialog").getBoundingClientRect();
    return r.top>=Math.max(0,d.top)-1&&r.bottom<=Math.min(innerHeight,d.bottom)+1;
  };
  assert.ok(await status.evaluate(visible));
  await p.keyboard.press("Enter");assert.equal(posts.length,1);
  pending.resolve({status:failure,error:failure===409?"Changed":"Temporarily unavailable"});
  await p.waitForSelector(failure===409?'#group-notice:has-text("reopen")':'#group-notice:has-text("Temporarily unavailable")');
  assert.equal(await p.inputValue("#group-name"),group.title);
  assert.ok(await p.isChecked('input[aria-label="Include Sam’s team"]'));
  const action=failure===409?p.locator("#group-close"):save;
  assert.ok(await action.evaluate(el=>document.activeElement===el));
  assert.ok(await action.evaluate(visible));
  await p.clock.fastForward(6000);assert.equal(posts.length,1);
  if(failure===409){
    assert.ok(await save.isDisabled());
    await p.keyboard.press("Enter");await p.waitForSelector("#group-picker",{state:"hidden"});
    assert.equal(posts.length,1);
  }else{
    handlers.group=()=>({group_id:group.id});
    await p.keyboard.press("Enter");await p.waitForSelector("#person:has-text('Design review')");
    assert.equal(posts.length,2);assert.deepEqual(posts[0],posts[1]);
  }
});

for(const [width,height] of [[320,340],[568,320],[1180,340]])for(const failure of [409,503])
test("Channel picker · recovery action and reason fit at "+width+"x"+height+" after "+failure,async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width});
  await p.setViewportSize({width,height});
  user.briefing=true;handlers.briefing=()=>({items:[],threads:[],retired:[]});
  const ready=Promise.withResolvers(),pending=Promise.withResolvers();
  const group={id:4,title:"Short viewport review",revision:1,members:["eng"]};
  handlers.conversation=thread=>({thread,group,items:[]});
  handlers.group=()=>{ready.resolve();return pending.promise;};
  await open("/#activity");await enterNewChannel(p);await p.fill("#group-name",group.title);
  await p.check('input[aria-label="Sam"]');
  const save=p.locator("#group-save"),status=p.locator("#group-notice"),close=p.locator("#group-close");
  await save.focus();await p.keyboard.press("Enter");await ready.promise;
  await p.waitForSelector("#group-notice:focus");
  await p.keyboard.press("Enter");assert.equal(posts.length,1);
  pending.resolve({status:failure,error:failure===409?"Changed":"Temporarily unavailable"});
  await p.waitForSelector(failure===409?'#group-notice:has-text("reopen")':'#group-notice:has-text("Temporarily unavailable")');
  const action=failure===409?close:save;
  assert.ok(await action.evaluate(el=>document.activeElement===el));
  const visible=el=>{
    const r=el.getBoundingClientRect(),d=el.closest("dialog").getBoundingClientRect();
    return r.width>0&&r.height>0&&r.top>=Math.max(0,d.top)-1&&r.bottom<=Math.min(innerHeight,d.bottom)+1;
  };
  assert.ok(await action.evaluate(visible),"Focused recovery action must be visible.");
  assert.ok(await status.evaluate(visible),"The recovery reason must be visible with its action.");
  assert.equal(await p.inputValue("#group-name"),group.title);
  assert.ok(await p.isChecked('input[aria-label="Sam"]'));
  await p.clock.fastForward(6100);assert.equal(posts.length,1);
  if(failure===409){
    assert.ok(await save.isDisabled());
    assert.equal(await close.getAttribute("aria-describedby"),"group-notice");
    await p.keyboard.press("Enter");await p.waitForSelector("#group-picker",{state:"hidden"});
    assert.equal(posts.length,1);
    await enterNewChannel(p);
    assert.equal(await p.locator("#group-people input:checked").count(),0);
    assert.equal(await status.textContent(),"");
    assert.equal(await close.getAttribute("aria-describedby"),null);
    assert.ok(await status.evaluate(el=>el===el.parentElement.lastElementChild));
  }else{
    handlers.group=()=>({group_id:group.id});
    await p.keyboard.press("Enter");await p.waitForSelector("#person:has-text('Short viewport review')");
    assert.equal(posts.length,2);assert.deepEqual(posts[0],posts[1]);
  }
});

for(const width of [320,1180])test("Channel picker · delayed stale conflict respects deliberately moved focus at "+width,async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width});
  await p.setViewportSize({width,height:340});
  user.briefing=true;handlers.briefing=()=>({items:[],threads:[],retired:[]});
  const ready=Promise.withResolvers(),pending=Promise.withResolvers();
  handlers.group=()=>{ready.resolve();return pending.promise;};
  await open("/#activity");await enterNewChannel(p);await p.fill("#group-name","Design review");
  await p.check('input[aria-label="Sam"]');
  await p.focus("#group-save");await p.keyboard.press("Enter");await ready.promise;
  await p.waitForSelector("#group-notice:focus");
  await p.keyboard.press("Tab");
  const moved=await p.evaluate(()=>{window.groupMovedFocus=document.activeElement;return document.activeElement.id;});
  assert.notEqual(moved,"group-notice");
  pending.resolve({status:409,error:"Changed"});
  await p.waitForSelector('#group-notice:has-text("reopen")');
  assert.ok(await p.evaluate(()=>document.activeElement===window.groupMovedFocus));
  assert.ok(await p.isDisabled("#group-save"));
  assert.equal(posts.length,1);
});

for(const width of [320,1180])test("Channel picker · delayed failure leaves newer focus alone at "+width,async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width});
  user.briefing=true;handlers.briefing=()=>({items:[],threads:[],retired:[]});
  const ready=Promise.withResolvers(),pending=Promise.withResolvers();
  handlers.group=()=>{ready.resolve();return pending.promise;};
  await open("/#activity");await enterNewChannel(p);await p.fill("#group-name","Design review");
  await p.check('input[aria-label="Include Sam’s team"]');
  await p.focus("#group-save");await p.keyboard.press("Enter");await ready.promise;
  await p.waitForSelector("#group-notice:focus");
  // Tab deliberately leaves the status while the submission is pending.
  await p.keyboard.press("Tab");
  const focused=await p.evaluate(()=>{window.groupMovedFocus=document.activeElement;return document.activeElement.id;});
  assert.notEqual(focused,"group-notice");
  pending.resolve({status:503,error:"Temporarily unavailable"});
  await p.waitForSelector('#group-notice:has-text("Temporarily unavailable")');
  assert.ok(await p.evaluate(()=>document.activeElement===window.groupMovedFocus));
  assert.equal(posts.length,1);
});

for(const width of [320,1180])test("Older projects and older chats page independently at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const project=id=>({id,category:"Project",title:"Exercise "+id,lead_id:"eng",
    status:"active",updated_at:now,revision:id});
  let withdrawn=false;
  handlers.briefing=(_,before,job,q)=>{
    if(q.has("item")){
      assert.equal(q.get("item"),"project:1");
      return {...project(1),body:"Original release instructions.",manager_id:"eng"};
    }
    const chat=+(q.get("page")||1),page=+(q.get("project_page")||chat);
    return {retired:[],more_threads:chat===1,more_projects:page===1&&!withdrawn,
      threads:[{thread:"dm:eng",preview:"Conversation "+chat,created_at:now}],
      items:page===1?Array.from({length:60},(_,i)=>project(61-i)):withdrawn?[]:[project(1)]};
  };
  await open("/#activity");
  await enterHistory(p);await p.click("#chat-more");
  await p.waitForSelector("#conversations :text-is('Conversation 2')");
  await p.click("#history-close");
  await p.waitForSelector("#initiatives :text-is('Exercise 61')");
  for(let i=0;i<6;i++)await p.click("#show-more:has-text('Show more')");
  assert.equal(await p.locator("#initiatives article").count(),60);
  await p.click("#show-more:has-text('More projects')");
  await p.click("#initiatives details summary");
  await p.waitForSelector("#initiatives :text-is('Original release instructions.')");
  assert.equal(await p.locator("#initiatives article").count(),1);
  await enterHistory(p);
  await p.waitForSelector("#conversations :text-is('Conversation 2')");
  await p.click("#chat-back");
  await p.waitForSelector("#conversations :text-is('Conversation 1')");
  await p.click("#history-close");
  assert.ok((await p.textContent("#initiatives")).includes("Original release instructions."));
  await p.click("#project-back");
  await p.waitForSelector("#initiatives :text-is('Exercise 61')");
  for(let i=0;i<7;i++)await p.click("#show-more");
  await p.waitForSelector("#initiatives :text-is('Exercise 1')");
  withdrawn=true;
  await p.clock.fastForward(20000);
  await p.waitForSelector("#initiatives :text-is('Exercise 61')");
  assert.equal(await p.isVisible("#project-back"),false);
  assert.deepEqual(posts,[]);
});

test("All chats discovers older pages, pairs, empty groups and restored replies",async t=>{
  const {p,open,handlers,user}=await portal(t,{width:320});
  user.briefing=true;
  const group={id:7,title:"Discussion",revision:2,members:[]};
  const groupRow={thread:"group:7",title:group.title,preview:"See the link",created_at:now};
  handlers.briefing=(_,before,job,params)=>({
    items:[],retired:[],more_threads:!params.has("kind")&&!params.has("page"),
    threads:params.get("page")==="2"?[groupRow]:params.get("kind")==="pair"?
      [{thread:"pair:dev-1:eng",preview:"Prepare the example",created_at:now}]:
      [{thread:"dm:eng",preview:"Launch",created_at:now}]
  });
  handlers.conversation=thread=>({thread,group,items:[{id:50,member_id:"owner",created_at:now,
    body:"Read “https://example.org/wiki/Concept_(name)” and (https://example.org/extra)."}]});
  await open();await enterHistory(p);await p.click("#chat-more");
  await p.click("#conversations button:has-text('Discussion')");
  await p.waitForSelector("#messages .citation");
  assert.deepEqual(await p.locator("#messages .citation").evaluateAll(links=>links.map(a=>a.href)),
     ["https://example.org/wiki/Concept_(name)","https://example.org/extra"]);
  assert.equal(await p.locator("#messages .reply-action").count(),0);
  group.members=["eng"];group.revision++;
  await p.clock.fastForward(4000);await p.waitForSelector("#messages .reply-action");
  assert.equal(await p.textContent("#sector"),"2 members");
  await p.click("#close");await enterHistory(p);await p.click('[data-kind="pair"]');
  await p.waitForSelector("#conversations :text('Prepare the example')");
});

test("An expired upload restarts once, deletion keeps the original message",async t=>{
  const {p,open,handlers,posts}=await portal(t,{width:390});
  const rows=[];let file,first=true;
  handlers.snapshot().members[1].independent=true;
  handlers.messages=member=>({member,items:rows,media_previews:member==="eng"});
  handlers.upload=req=>{file=req;return {ok:true};};
  handlers.media=()=>({data:file.preview});
  handlers.message=req=>{
    if(first){first=false;return {error:"Upload expired",code:"expired",status:400};}
    rows.push({id:8,member_id:"owner",body:req.body,created_at:now,media:[{id:file.id,mime:file.mime,size:file.size}]});
    return {event_id:8};
  };
  handlers["remove-media"]=()=>{delete rows[0].media;return {ok:true};};
  await open();await p.click("#branches button");await p.fill("#draft","Keep this caption.");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.click("#post");await p.waitForSelector(".delete-file");
  const sent=posts.filter(p=>p.op==="message");
  assert.equal(sent.length,2);assert.deepEqual(sent[0].body,sent[1].body);
  assert.equal(posts.filter(p=>p.op==="upload").length,2);
  await p.hover(".chat-file");
  p.once("dialog",d=>d.dismiss());await p.click(".delete-file");
  assert.equal(posts.filter(p=>p.op==="remove-media").length,0);
  p.once("dialog",d=>d.accept());await p.click(".delete-file");
  await p.waitForSelector(".chat-file",{state:"detached"});
  assert.deepEqual(posts.filter(p=>p.op==="remove-media").map(p=>p.body),[{id:file.id,event_id:8,confirm:true}]);
  assert.equal(await p.textContent("#messages .answer"),"Keep this caption.");
});

for(const width of [320,1180])test("SSH enrollment verifies before sharing a key and clears it at "+width,async t=>{
  const {p,posts,handlers,inventory}=await resourcesPage(t,{width});
  const slot="server-abcabcabcabcabca";
  const upload=()=>p.setInputFiles("#ssh-key",{name:"fixture.prv",mimeType:"text/plain",buffer:Buffer.from("dummy-file-content")});
  handlers.resource=body=>{
    if(body.action==="identify")return {fingerprint:"SHA256:mock",host_key:"public-fixture"};
    if(body.action==="revoke")delete inventory.servers[slot];
    else inventory.servers[slot]={...inventory.servers[slot],configured:true,online:true,mode:"ssh",
       host:"192.0.2.9",username:"studio",label:body.label,revision:body.revision+1,
       jobs:body.jobs,unit:body.unit,available:body.jobs,last_seen:now};
    return {...inventory,selected:slot};
  };
  await p.selectOption("#server","new");await p.fill("#ssh-label","Testnet RPC");
  await p.fill("#ssh-host","192.0.2.9");await p.fill("#ssh-user","studio");
  await p.fill("#ssh-unit","rpc.service");await upload();
  await p.fill("#ssh-phrase","dummy-passphrase");
  assert.ok(await p.isDisabled("#provider"));
  p.once("dialog",d=>d.dismiss());
  await p.click("#ssh-save");
  await p.waitForSelector("#resource-status:has-text('No login saved')");
  assert.equal(posts.length,1);
  assert.deepEqual(Object.keys(posts[0].body).sort(),["action","host","revision","slot"]);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  p.once("dialog",d=>{assert.match(d.message(),/SHA256:mock/);d.accept();});
  await p.click("#ssh-save");await p.waitForSelector("#server-state:has-text('CPU available')");
  assert.equal(posts[2].body.key,"dummy-file-content");
  assert.equal(await p.inputValue("#server"),slot);
  assert.equal(await p.inputValue("#ssh-key"),"");
  assert.equal(await p.inputValue("#ssh-phrase"),"");
  await p.click("#ssh-open");await p.uncheck("#ssh-jobs");await p.click("#ssh-save");
  await p.waitForSelector("#server-state:has-text('Monitor only')");
  assert.deepEqual(posts[3].body,{slot,revision:1,action:"update",label:"Testnet RPC",unit:"rpc.service",jobs:false});
  p.once("dialog",d=>d.accept());await p.click("#ssh-remove");
  await p.waitForSelector("#resource-status:has-text('disconnected')");
  assert.equal(await p.locator('#server option[value="'+slot+'"]').count(),0);
  await p.selectOption("#server","new");await upload();await p.fill("#ssh-phrase","dummy");
  await p.click("#resources summary");
  assert.equal(await p.inputValue("#ssh-key"),"");
  assert.equal(await p.inputValue("#ssh-phrase"),"");
});

test("Runpod credentials stay separate from Clore without automatic rental",async t=>{
  const {p,posts,inventory,code}=await resourcesPage(t,{width:390});
  inventory.compute={enabled:true,runpod:true,revision:3,leases:[],issue:""};
  inventory.providers.runpod={configured:true,revision:2,hint:"…test"};
  await p.click("#resource-refresh");await p.selectOption("#provider","runpod");
  assert.match(await p.textContent("#provider-help"),/Check access lists pods.*does not automatically rent/);
  for(const selector of ["#currency","#rent-start","#rent-ok","#rent-off","#compute-budget"])
    assert.equal(await p.locator(selector).count(),0);
  await p.click("#compute-check");await p.waitForSelector("#resource-status:has-text('3 pods')");
  await p.selectOption("#provider","clore");
  assert.equal(await p.inputValue("#compute-key"),"");
  assert.match(await p.textContent("#provider-help"),/Check access lists orders/);
  await p.fill("#compute-key",code);await p.click("#compute-save");
  await p.waitForSelector("#compute-show");
  assert.deepEqual(posts.map(({op,body})=>[op,body.action,body.slot,body.revision]),
    [["resource","check","runpod",2],["resource","save","clore",0]]);
});

for(const width of [320,1180])test("Retired hosted browser requests remain inert on historical tasks at "+width,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width});
  user.briefing=true;
  const browser={origin:"https://docs.example.invalid",ticket:"a".repeat(64),kind:"browser_authentication",
    stage:"pending",fields:{code:{kind:"code",label:"Confirm code",required:true}},
    options:{auth:{label:"Verification",fields:["code"]}}};
  handlers.briefing=()=>({items:[{id:4,title:"Check release",lead_id:"dev-1",category:"Task",
    browser,status:"running",updated_at:now}],threads:[],retired:[]});
  await open("/#activity");await p.getByText("Check release",{exact:true}).waitFor();
  assert.equal(await p.getByRole("button",{name:/Review website|Review sign-in|Allow site/}).count(),0);
  assert.equal(await p.locator(".site-request").count(),0);
  assert.deepEqual(posts,[]);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

for(const width of [320,1180])test("Unconfirmed credit requests stay editable and unsent at "+width,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width});
  user.briefing=true;
  const card={id:7,category:"Project",lead_id:"dev-1",title:"Checkout",status:"done",updated_at:now,revision:3};
  const item={manager_id:"eng",work:{id:11,version:2,title:"Receipt",body:"Matched twice."},unconfirmed_work:true,
    reconfirmation:{stage:"submit",actor:"dev-1",notice:"Credit needs an explicit submission.",
      draft:"Check Work #11 (v2) and explicitly attach it to Project #7 if appropriate."}};
  handlers.briefing=(_a,_b,_c,q)=>q.has("item")?{...card,...item}:{items:[card],threads:[],retired:[]};
  for(const action of ["Draft resubmission request","Draft review request"]){
    await open("/#activity");
    await p.locator("#initiatives summary").click();
    if(item.unconfirmed_work)await p.getByText(/Earlier link · unconfirmed/).waitFor();
    await p.getByRole("button",{name:action}).click();
    await p.getByText("Private note for "+item.reconfirmation.actor).waitFor();
    assert.equal(await p.inputValue("#draft"),item.reconfirmation.draft);
    await p.fill("#draft","Let me check first.");
    assert.deepEqual(posts,[]);
    await p.fill("#draft","");
    card.status="active";card.revision++;
    item.unconfirmed_work=false;
    item.reconfirmation={stage:"review",actor:"eng",notice:"The new submission needs a manager review.",
      draft:"Independently review Work #11 (v2) as submitted for Project #7."};
    await p.reload();
  }
});

for(const width of [320,390,1180])test("Briefs load on demand and keep questions editable at "+width,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width});
  user.briefing=true;
  const project={id:7,category:"Project",lead_id:"eng",title:"Test checkout",status:"active",updated_at:now};
  const item={...project,category:"Case",status:"unanswered"};
  let asked=[],pass=0;
  handlers.briefing=(_a,_b,_c,params)=>{
    const ref=params.get("item");
    if(!ref)return {items:[project,item],threads:[],retired:[],tick:++pass};
    asked.push(ref);
    if(ref==="project:7")return {...project,body:"Brief only",latest:"A newer note",blocker:"Pending example",
      manager_id:"coordinator",work:{id:11,title:"Receipt",body:"Matched twice."}};
    return {...item,criteria:"Two independent checks",next_action:"Check the number."};
  };
  await open("/#activity");
  await p.waitForSelector("#initiatives .initiative");
  assert.deepEqual(asked,[]);
  const a=p.locator("#initiatives .initiative").first(),b=p.locator("#initiatives .initiative").last();
  await a.getByText("Details · Project #7").click();
  await a.getByText("A newer note").waitFor();
  await a.getByText("Matched twice.").waitFor();
  await b.getByText("Details · Case #7").click();
  await b.getByText("Two independent checks").waitFor();
  await p.clock.runFor(11000);
  assert.equal(await a.getByText("Pending example").isVisible(),true);
  assert.deepEqual(asked,["project:7","case:7"]);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await b.getByText("Ask lead").click();
  const draft=await p.inputValue("#draft");
  assert.match(draft,/case #7/);assert.doesNotMatch(draft,/Two independent/);
  await p.fill("#draft","What evidence do we still need?");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Open project drops withdrawn fields without a new revision at "+width,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width});
  user.briefing=true;
  const card={id:7,category:"Project",lead_id:"eng",title:"Documentation",status:"active",updated_at:now,revision:9};
  let loads=0;
  handlers.briefing=(_,before,job,query)=>{
    if(!query.has("item"))return {items:[card],threads:[],retired:[]};
    loads++;
    return {...card,manager_id:"coordinator",body:card.held_fields?"":"Obsolete observation",
      latest:card.held_fields?.includes("latest")?"":"Independent milestone",blocker:"Still waiting on layout."};
  };
  await open("/#activity");
  const project=p.locator("#initiatives .initiative").first();
  await project.getByText("Details · Project #7").click();
  await project.getByText("Obsolete observation").waitFor();
  card.held_fields=["body"];
  await p.clock.runFor(11000);
  await project.getByText("Independent milestone").waitFor();
  await project.getByText(/evidence changed/).waitFor();
  assert.equal(await project.getByText("Obsolete observation").count(),0);
  card.held_fields=["body","latest"];
  await p.clock.runFor(11000);
  // The blocker is identical before and after the refresh. Wait for the
  // withdrawn update to leave before checking the replacement details.
  await project.getByText("Independent milestone").waitFor({state:"detached"});
  await project.getByText("Still waiting on layout.").waitFor();
  assert.equal(await project.getByText("Independent milestone").count(),0);
  assert.equal(await project.locator("details[open]").count(),1);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.equal(loads,3);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Stale and archived filters preserve the chat and the draft at "+width,async t=>{
  const {p,open,handlers,posts,config}=await inboxFixture(t,width);
  let archived=true;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=(_a,_b,_c,params)=>({items:[],retired:[],archived_groups:+archived,stale_groups:1,
    threads:(!archived||params.has("kind"))?[{thread:"group:8",title:"Team checks",preview:"Updates?",stale:true,archived}]:[]});
  handlers.conversation=thread=>({thread,group:{id:8,revision:1,members:["dev-1","eng"],
    changes:[{created_at:now,after_event:4,actor:"eng",action:"checked",members:["dev-1"]}],
    status:{archived,stale:true,waiting:["dev-1"],reason:"No reply yet.",checkpoint:"shown"}},
    items:[{id:4,member_id:"eng",created_at:now-5000,body:"Updates?"}]});
  handlers.group=body=>{archived=false;return {version:config.version,archived:false};};
  await open("/#activity");
  await enterHistory(p);await p.click("#archived-filter");
  await p.waitForSelector("#conversations .stale");
  assert.equal(await p.locator("#conversations .stale").evaluate(b=>b.clientWidth<b.parentElement.clientWidth),true);
  await p.click("#stale-filter");
  await enterHistory(p);await p.locator("#conversations button").click();
  await p.getByText("Sam asked Alex Reed for an update").waitFor();
  assert.match(await p.textContent("#sector"),/Stale.*Archived/);
  assert.equal(await p.locator("#sector").evaluate(b=>b.scrollWidth<=b.clientWidth),true);
  if(!await p.isVisible("#group-status"))await p.click("#profile-toggle");
  await p.getByText(/Waiting for Alex Reed/).waitFor();
  await p.fill("#draft","What is blocked?");
  await p.getByText("Restore channel",{exact:true}).click();
  await p.getByText("Archive channel",{exact:true}).waitFor();
  assert.equal(await p.inputValue("#draft"),"What is blocked?");
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.checkpoint,"shown");
  assert.equal(posts[0].body.action,"restore_group");
  assert.equal(await p.evaluate(()=>document.querySelector("#detail").scrollWidth<=innerWidth),true);
});

test("Archived native channel retains a draft without submitting until restored",async t=>{
  const {p,open,handlers,posts,config}=await inboxFixture(t,320);
  let archived=true;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=()=>({items:[],retired:[],archived_groups:+archived,
    threads:[{thread:"group:8",title:"Native chat",archived}]});
  handlers.conversation=thread=>({thread,group:{id:8,revision:1,members:["dev-1","eng"],
    status:{archived,restore_required:archived,checkpoint:"shown",
      reason:archived?"Restore the channel before sending a new message.":""}},items:[]});
  handlers.group=()=>{archived=false;return {version:config.version,archived:false};};
  await open("/#activity");
  await enterHistory(p);await p.locator("#conversations button").click();
  await p.waitForSelector("#manage-group");
  if(!await p.isVisible("#group-status"))await p.click("#profile-toggle");
  await p.getByText("Restore the channel before sending a new message.").waitFor();
  await p.fill("#draft","Unsaved note");
  assert.equal(await p.locator("#post").isDisabled(),true);
  await p.locator("#draft").press("Enter");
  assert.equal(posts.length,0);
  assert.equal(await p.inputValue("#draft"),"Unsaved note");
  await p.getByText("Restore channel",{exact:true}).click();
  await p.getByText("Archive channel",{exact:true}).waitFor();
  assert.equal(await p.inputValue("#draft"),"Unsaved note");
  assert.equal(await p.locator("#post").isEnabled(),true);
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.action,"restore_group");
});

test("A new reply clears obsolete group confirmations",async t=>{
  const {p,open,handlers,config}=await inboxFixture(t,320);
  let archived=false;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=()=>({items:[],retired:[],threads:[{thread:"group:6",title:"Team"}]});
  handlers.conversation=thread=>({thread,group:{id:6,revision:1,members:["dev-1","eng"],
    status:{archived,checkpoint:"shown"}},items:[]});
  handlers.group=()=>{archived=true;return {version:config.version,archived:true};};
  await open("/#activity");
  await enterHistory(p);await p.locator("#conversations button").click();
  await p.waitForSelector("#manage-group");
  if(!await p.isVisible("#group-status"))await p.click("#profile-toggle");
  await p.getByText("Archive channel",{exact:true}).click();
  await p.getByText("Restore channel",{exact:true}).waitFor();
  assert.match(await p.textContent("#receipt"),/Archived/);
  archived=false;await p.clock.fastForward(4000);
  await p.getByText("Archive channel",{exact:true}).waitFor();
  assert.equal(await p.textContent("#receipt"),"");
});

test("Restoring the last group on an older page returns to the groups that remain",async t=>{
  const {p,open,handlers,config}=await inboxFixture(t,320);
  let archived=true;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=(_a,_b,_c,q)=>({items:[],retired:[],archived_groups:archived?129:128,
    more_threads:archived&&!q.has("page"),threads:q.has("page")?
      (archived?[{thread:"group:8",title:"Older room",archived}]:[]):
      [{thread:"group:9",title:"Recent room",archived:true}]});
  handlers.conversation=thread=>({thread,group:{id:8,revision:1,members:["dev-1","eng"],
    status:{archived,checkpoint:"shown"}},items:[]});
  handlers.group=()=>{archived=false;return {version:config.version,archived:false};};
  await open("/#activity");
  await enterHistory(p);await p.click("#archived-filter");
  await enterHistory(p);await p.click("#chat-more");
  await p.locator("#conversations button:has-text('Older room')").click();
  await p.waitForSelector("#manage-group");
  if(!await p.isVisible("#group-status"))await p.click("#profile-toggle");
  await p.getByText("Restore channel",{exact:true}).click();
  await p.getByText("Archive channel",{exact:true}).waitFor();
  await p.click("#close");await enterHistory(p);
  await p.locator("#conversations button:has-text('Recent room')").waitFor();
  assert.equal(await p.isVisible("#chat-back"),false);
});

function emptyArchivePage(total,stopped=true,digest="a".repeat(64)){
  return {total,stopped,digest,rows:Array.from({length:Math.min(total,128)},(_,i)=>({
    key:(i+1).toString(16).padStart(32,"0"),group_id:i+1,title:"Same title",
    sender:i?"dev-1":"eng",preview:i?"Same post":"One post "+"a".repeat(200)}))};
}

async function openEmptyArchives(p,open){
  await open("/#activity");
  await p.click("#open-inbox");await p.click("#organize>summary");
  await p.click("#empty-archives>summary");
  return p.locator("#empty-archives");
}

for(const width of [320,1180]){
  test("Empty archives delete only the confirmed selection and restore its batch at "+width,async t=>{
    const {p,open,handlers,posts}=await inboxFixture(t,width);
    const original=emptyArchivePage(3),remaining=emptyArchivePage(1,true,"b".repeat(64));
    let deleted=false;
    handlers.inbox=()=>({unread:0,latest:[]});
    handlers.cleanup=data=>{
      if(data?.restore){deleted=false;return {restored:true};}
      if(data){deleted=true;return {deleted:"batch-7",count:2};}
      return {digest:"separate",items:[{key:"msg",title:"Other check",thread:"pair:coordinator:eng",
        posts:[{actor:"coordinator",id:22,body:"Unrelated question"}]}],reminders:["Still due"],
        quiet:[{title:"Active group",group_id:55,sender:"eng",preview:"Still active",key:"quiet"}],
        deleted:deleted?[{rooms:2,posts:2,id:"batch-7",first_message:5}]:[],
        empty_archives:deleted?remaining:original};
    };
    const panel=await openEmptyArchives(p,open),area=p.locator("#cleanup-results");
    await area.getByRole("checkbox",{name:/Other check/}).check();
    await area.getByText("Quiet channels (1)").click();
    await area.getByText("Select all quiet channels").click();
    const button=panel.getByRole("button",{name:/Delete selected/});
    assert.ok(await button.isDisabled());
    await panel.getByRole("checkbox",{name:/Channel #2 · Alex Reed/}).check();
    await panel.getByRole("checkbox",{name:/Channel #3 · Alex Reed/}).check();
    assert.equal(await button.innerText(),"Delete selected (2)");
    assert.equal(await area.evaluate(e=>e.scrollWidth-e.clientWidth),0);
    let prompt;
    p.once("dialog",d=>{prompt=d.message();return d.dismiss();});await button.click();
    assert.match(prompt,/2 selected empty archives to Trash/);
    assert.equal(posts.length,0);
    p.once("dialog",d=>d.accept());await button.click();
    await area.getByText("Moved 2 empty archives to Trash.").waitFor();
    await area.getByText("Empty archives (1)",{exact:true}).waitFor();
    assert.deepEqual(posts,[{op:"cleanup",body:{archives:original.digest,selected:original.rows.slice(1).map(x=>x.key)}}]);
    await area.getByRole("button",{name:/Restore 2 channels.*#5/}).click();
    await area.getByText("Empty archives (3)",{exact:true}).waitFor();
    assert.deepEqual(posts[1],{op:"cleanup",body:{restore:"batch-7"}});
    assert.equal(posts.length,2);
    await area.getByText("1 matching reminder").waitFor();
  });

  test("Empty archives delete all uses the full count across pages at "+width,async t=>{
    const {p,open,handlers,posts}=await inboxFixture(t,width);
    const page=emptyArchivePage(217);
    handlers.inbox=()=>({unread:0,latest:[]});
    handlers.cleanup=data=>data?{deleted:"all",count:217}:posts.length?
      {items:[],deleted:[{id:"all",rooms:217,posts:217,first_message:1}]}:
      {items:[],deleted:[],empty_archives:page};
    const panel=await openEmptyArchives(p,open);
    assert.equal(await panel.getByRole("checkbox").count(),128);
    assert.match(await panel.innerText(),/Showing the first 128 of 217/);
    await panel.getByRole("checkbox").first().check();
    const all=panel.getByRole("button",{name:"Delete all empty archives (217)"});
    let message;
    p.once("dialog",d=>{message=d.message();return d.dismiss();});await all.click();
    assert.match(message,/all 217 empty archives across every page to Trash/);
    assert.match(message,/reminders/);assert.match(message,/restore/);
    assert.equal(posts.length,0);
    assert.equal(await p.locator("#chat-inbox").evaluate(e=>e.scrollWidth-e.clientWidth),0);
    p.once("dialog",d=>d.accept());await all.click();
    await p.getByText("Moved 217 empty archives to Trash.").waitFor();
    await p.getByRole("button",{name:/Restore 217 channels/}).waitFor();
    assert.equal(await panel.count(),0);
    assert.deepEqual(posts,[{op:"cleanup",body:{archives:page.digest,all:true}}]);
  });
}

test("Empty archives changed while open are rechecked and locked while work runs",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,320);
  handlers.inbox=()=>({unread:0,latest:[]});
  const page=emptyArchivePage(3);
  handlers.cleanup=data=>data?{error:"The archive list changed.",status:409}:
    {items:[],deleted:[],empty_archives:posts.length?emptyArchivePage(2,false,"d".repeat(64)):page};
  const panel=await openEmptyArchives(p,open);
  await panel.getByRole("checkbox").first().check();
  p.once("dialog",d=>d.accept());await panel.getByRole("button",{name:/Delete selected/}).click();
  await p.getByText("The archive list changed.").waitFor();
  await p.getByText("Empty archives (2)",{exact:true}).click();
  await panel.getByText(/Stop the team/).waitFor();
  assert.equal(await panel.locator("input:enabled,button:enabled,input:checked").count(),0);
  assert.deepEqual(posts,[{op:"cleanup",body:{archives:page.digest,selected:[page.rows[0].key]}}]);
});

for(const failure of ["drop","bad count"])test("Empty archives recheck an unconfirmed receipt without resubmitting "+failure,async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,390);
  const page=emptyArchivePage(4);
  let retry=false;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.cleanup=data=>{
    if(data)return failure==="drop"?"drop":{deleted:"batch",count:3};
    if(!posts.length)return {items:[],deleted:[],empty_archives:page};
    if(!retry){retry=true;return {error:"Temporary outage",status:503};}
    return {items:[],deleted:[{id:"batch",rooms:4,posts:4,first_message:8}]};
  };
  const panel=await openEmptyArchives(p,open);
  p.once("dialog",d=>d.accept());await panel.getByRole("button",{name:/Delete all/}).click();
  await p.getByText(/Deletion unconfirmed/).waitFor();
  await p.getByText("Temporary outage").waitFor();
  await p.getByRole("button",{name:"Refresh list"}).click();
  await p.getByRole("button",{name:/Restore 4 channels/}).waitFor();
  assert.equal(await p.getByText(/Moved .* to Trash/).count(),0);
  assert.deepEqual(posts,[{op:"cleanup",body:{archives:page.digest,all:true}}]);
});

for(const width of [320,1180])test("Quiet group selection is independent of Trash at "+width,async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,width);
  let archived=0;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.cleanup=()=>({items:[],deleted:[],quiet:archived?[]:Array.from({length:40},(_,i)=>({
    title:"Same title",group_id:i+1,sender:i?"dev-1":"eng",preview:"Same opening",key:"k"+i}))});
  handlers.group=body=>({archived:archived=body.selected.length});
  await open("/#activity");
  await p.click("#open-inbox");await p.click("#organize>summary");
  await p.getByText("Quiet channels (40)").click();
  assert.equal(await p.getByRole("checkbox",{name:/Channel #1 · Sam/}).count(),1);
  assert.equal(await p.getByRole("checkbox",{name:/Channel #2 · Alex Reed/}).count(),1);
  await p.getByText("Select all quiet channels").click();
  await p.getByRole("button",{name:"Archive 40 channels"}).click();
  await p.getByText("Archived 40 channels.").waitFor();
  assert.equal(posts.length,1);
  assert.equal(posts[0].op,"group");
  assert.equal(posts[0].body.action,"archive_quiet");
  assert.equal(posts[0].body.selected.length,40);
  assert.equal(await p.evaluate(()=>document.querySelector("#chat-inbox").scrollWidth<=innerWidth),true);
});

for(const width of [320,1180]){
  test("Meet outage locks admission and expires Leave until a current observation "+width,async t=>{
    const {p,user,handlers,posts,open}=await portal(t,{width});
    user.voice=true;handlers.snapshot().members.forEach(m=>m.independent=true);
    await pauseBeforeOpen(p,1);
    let meet={reference:"old",state:"connected",actions:["leave","rejoin"],ends:now+18};
    const read=handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet});
    await open();await p.click('[data-member="coordinator"]');
    await p.waitForSelector('#meet-status:has-text("connected")');
    await p.fill("#draft","Keep this private.");
    handlers.messages=()=>({status:503,error:"Unavailable"});
    await p.clock.fastForward(6000);
    await p.waitForSelector('#detail #meet-status:has-text("unconfirmed")');
    assert.equal(await p.isEnabled("#meet-leave"),true);
    assert.equal(await p.isDisabled("#meet-return"),true);
    await p.clock.fastForward(76000);
    await p.waitForSelector("#meet-leave:disabled");
    assert.equal(await p.isDisabled("#call"),true);
    assert.doesNotMatch(await p.innerText("#meet-status"),/connected|left|staying out/i);
    await p.waitForSelector('#alert:has-text("interrupted")');
    meet={...meet,reference:"new",ends:now+360};handlers.messages=read;
    await p.clock.fastForward(5000);
    await p.waitForSelector('#meet-return:enabled');
    assert.equal(await p.innerText("#meet-status"),"Meet · connected");
    meet=null;
    await p.clock.fastForward(5000);
    await p.waitForSelector("#call:enabled");
    assert.ok(await p.isHidden("#meet-bar"));
    assert.equal(await p.inputValue("#draft"),"Keep this private.");
    assert.deepEqual(posts,[]);
  });
  test("Meet keeps a missing Leave receipt visible without carrying the command forward "+width,async t=>{
    const {p,user,handlers,posts,open}=await portal(t,{width});
    user.voice=true;handlers.snapshot().members.forEach(m=>m.independent=true);
    let meet={reference:"first",state:"connected",actions:["leave","rejoin"],ends:now+300};
    handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet});
    handlers.voice=()=>{meet=null;return "drop";};
    await open();await p.click('[data-member="coordinator"]');await p.click("#meet-leave");
    await p.waitForSelector('#detail #meet-warning:has-text("Leave unconfirmed")');
    assert.ok(await p.isHidden("#meet-bar"));
    meet={reference:"different",state:"staying out",actions:["join"],ends:now+600};
    await p.clock.fastForward(5000);
    await p.waitForSelector('#meet-return:text-is("Join")');
    assert.ok(await p.isVisible("#meet-warning"));
    assert.ok(await p.locator("#meet-dismiss").evaluate(button=>{
      const text=document.createRange();
      text.selectNodeContents(button);
      return text.getClientRects().length===1 && button.scrollWidth<=button.clientWidth+1;
    }));
    await p.click("#meet-dismiss");
    assert.ok(await p.isHidden("#meet-warning"));
    assert.deepEqual(posts.map(r=>r.body),[{action:"meet",intent:"leave",member:"coordinator",reference:"first"}]);
  });
  test("A retired member loses Meet and composer actions without losing a private draft "+width,async t=>{
    const {p,user,handlers,config,posts,open}=await portal(t,{width});
    user.voice=true;handlers.snapshot().members.forEach(m=>m.independent=true);user.direct_model=config.model;
    handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet:{reference:"current",state:"staying out",actions:["join"],ends:now+120}});
    await open();await p.click("#team-people");
    await p.click('#people [data-member="dev-1"]');await p.waitForSelector("#meet-return:enabled");
    await p.fill("#draft","For Alex alone.");
    const snapshot=handlers.snapshot();
    handlers.snapshot=()=>({...snapshot,members:snapshot.members.map(m=>m.id==="dev-1"?{...m,id:"replacement"}:m)});
    await p.clock.fastForward(5100);
    await p.waitForSelector("#former-note");
    await p.clock.fastForward(5100);
    assert.ok(await p.isHidden("#meet-return")&&await p.isHidden("#call")&&await p.isHidden("#direct-mode"));
    assert.ok(await p.isDisabled("#post")&&await p.isVisible("#draft")&&!await p.isEditable("#draft"));
    await p.press("#draft","Enter");
    assert.equal(await p.inputValue("#draft"),"For Alex alone.");
    assert.deepEqual(posts,[]);
    p.once("dialog",d=>d.accept());await p.click("#close");await p.click('[data-member="replacement"]');
    await p.waitForSelector("#meet-return:enabled");
    assert.ok(await p.isEditable("#draft"));assert.equal(await p.inputValue("#draft"),"");
  });
}

async function storyboardPage(t,width,existing){
  const page=existing||await portal(t,{width}),{user,handlers}=page;
  user.briefing=true;
  const media={project_id:3,work_id:19,author:"eng",pin:"d".repeat(64),review_id:0,
    languages:["en"],issues:[],review:"pending"};
  const card={id:3,category:"Project",lead_id:"eng",title:"Drawing the route",status:"active",updated_at:now};
  handlers.briefing=(_a,_b,_c,params)=>params.get("item")
    ?{...card,manager_id:"coordinator",work:{id:19,version:1,title:"Map",body:"Two steps",kind:"storyboard",
      media,story:{language:"en",rights:"original",frames:[{scene:"studio",caption:"Start"}]},
      sources:[{title:"Source",url:"https://syscoin.org"}]}}
    :{items:[{...card,media_revision:[media.pin,media.review_id]}],threads:[],retired:[]};
  return {...page,media};
}

for(const source of ["experiments","community"])test("Work renewal warns before discarding edits in "+source,async t=>{
  const page=await learningPage(t,390,"activity");
  const {p,handlers,user,posts}=await storyboardPage(t,390,page);
  user.community=true;
  const expired=()=>({status:428,error:"Confirm your account."});
  handlers.community=()=>({owner:true,can_invite:true,now,projects:[]});
  handlers.contribute=handlers.storyboard=expired;
  handlers.login=()=>{user.fresh_until=now+300;return user;};
  await p.clock.fastForward(5100);
  const study=source==="experiments";
  const draft=p.locator(study?"#experiments [name=source_ref]":"#community-panel [name=label]");
  if(study){
    await page.inspect("Faster first transfer");await page.inspect("Add observation");
  }else{
    await p.click("#community > summary");await p.getByText("Start an opt-in project").click();
    await p.fill("#community-panel [name=brief]","Synthetic exercise");
    await p.fill("#community-panel [name=email]","viewer@example.invalid");
  }
  await draft.fill("Unsent project draft");
  user.fresh_until=now-1;
  await p.clock.fastForward(5100);
  if(!study){
    p.once("dialog",d=>d.accept());await p.getByRole("button",{name:"Invite in Studio"}).click();
    await p.locator("#community-panel a").waitFor();
  }
  await p.click("#initiatives summary");
  p.once("dialog",d=>d.accept());await p.getByText("Review rights and claims").click();
  const local=p.locator("#"+source).getByRole("link",{name:"Confirm with Google"});
  for(const link of [p.locator(".storyboard .story-renew"),local]){
    let warning;
    p.once("dialog",d=>{warning=d.message();return d.dismiss();});
    await link.click();
    assert.match(warning,/unsaved edits/);
    assert.equal(await draft.inputValue(),"Unsent project draft");
    assert.equal(p.url(),origin+"/#activity");
  }
  p.once("dialog",d=>d.accept());await local.click();
  await p.waitForSelector("#google button");assert.equal(p.url(),origin+"/signin.html?confirm=1#activity");
  await p.click("#google button");await p.waitForSelector("#initiatives summary");
  assert.equal(p.url(),origin+"/#activity");
  assert.deepEqual(posts.map(r=>r.op),[...(study?[]:["contribute"]),"storyboard","nonce","login"]);
});

for(const width of [320,1170]){
  test("Storyboard renewal guards drafts and returns to Work without approving at "+width,async t=>{
    const {p,open,user,handlers,posts,media}=await storyboardPage(t,width);
    hostingFixture(handlers);
    handlers.assembly=()=>({...activeAssembly,access:{...accessView}});
    handlers.storyboard=body=>{
      assert.equal(body.action,"approve");
      if(user.fresh_until<now)return {status:428,error:"Sign in again."};
      return {...media,review_id:1,review:"owner"};
    };
    handlers.login=()=>{user.fresh_until=now+300;return user;};
    const project=p.locator('#activity #initiatives article[data-key="Project-'+media.project_id+'"] > details > summary');
    await open("/#settings");await p.click("#hosting > summary");
    await p.fill("#shared-goal","Unsent project direction");
    let dialog=p.waitForEvent("dialog"), click=p.click("[data-view=activity]");
    let warning=await dialog;assert.match(warning.message(),/unsaved edits/i);await warning.dismiss();await click;
    await p.waitForURL("**/#settings");
    assert.equal(await p.inputValue("#shared-goal"),"Unsent project direction");
    dialog=p.waitForEvent("dialog");click=p.click("[data-view=activity]");
    await (await dialog).accept();await click;await p.waitForURL("**/#activity");
    user.fresh_until=now-1;await project.click();
    p.once("dialog",d=>d.accept());await p.getByText("Review rights and claims").click();
    const renew=p.locator(".storyboard").getByRole("link",{name:"Confirm with Google"});
    await renew.waitFor();
    assert.equal(await p.locator('a[href*="confirm=1"]:visible').count(),1);
    assert.equal(posts.length,1);
    await renew.click();
    await p.waitForSelector("#google button");assert.equal(p.url(),origin+"/signin.html?confirm=1#activity");
    await p.click("#google button");await project.waitFor();
    assert.equal(p.url(),origin+"/#activity");
    await project.click();await p.getByText(/Awaiting review/).waitFor();
    assert.deepEqual(posts.map(r=>r.op),["storyboard","nonce","login"]);
    p.once("dialog",d=>d.accept());await p.getByText("Review rights and claims").click();
    await p.getByText(/Owner reviewed/).waitFor();assert.equal(posts.length,4);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  });

  test("Storyboard export expires on navigation even if Work is reopened at "+width,async t=>{
    const {p,open,posts,handlers,media}=await storyboardPage(t,width);
    const files=[];
    p.on("download",file=>files.push(file.suggestedFilename()));
    let started;
    const packet={language:"en",pin:media.pin,vtt:"WEBVTT\n"};
    handlers.storyboard=body=>{
      assert.equal(body.action,"export");
      return posts.length>2?packet:new Promise(resolve=>started(()=>resolve(packet)));
    };
    await open("/#activity");await p.click(".initiative summary");
    await p.getByLabel("Download format").selectOption("vtt");
    const save=p.locator(".storyboard").getByRole("button",{name:"Download"});
    for(const back of [false,true]){
      const request=new Promise(resolve=>{started=resolve;});
      await save.click();const release=await request;
      await p.click("[data-view=team]");await p.waitForSelector("#team");
      if(back){await p.click("[data-view=activity]");await save.waitFor();}
      release();
      await p.waitForFunction(()=>!document.querySelector(".storyboard .primary").disabled);
      if(!back){await p.click("[data-view=activity]");await save.waitFor();}
      assert.equal(await p.locator(".storyboard [role=status]").textContent(),"");
      assert.deepEqual(files,[]);
    }
    const ready=p.waitForEvent("download");await save.click();await ready;
    assert.deepEqual(files,["lesson-19-v1-dddddddddd-en.vtt"]);assert.equal(posts.length,3);
  });
}

test("Storyboard keeps a completed review after the owner navigates away",async t=>{
  const {p,open,posts,handlers,media}=await storyboardPage(t,390);
  let started;
  const request=new Promise(resolve=>{started=resolve;});
  handlers.storyboard=body=>new Promise(resolve=>{
    assert.equal(body.action,"hold");started(()=>resolve({...media,review_id:1,review:"held"}));
  });
  await open("/#activity");await p.click(".initiative summary");
  p.once("dialog",d=>d.accept());await p.getByText("Hold for correction").click();
  const finish=await request;
  await p.click("[data-view=team]");await p.waitForSelector("#team");
  finish();await p.getByText("Clear hold").waitFor({state:"attached"});
  await p.click("[data-view=activity]");await p.getByText(/On hold · original/).waitFor();
  assert.equal(posts.length,1);
});

for(const width of [320,1180])test("Storyboard captions, review, revising and stale approvals at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const m={project_id:7,work_id:11,author:"eng",pin:"b".repeat(64),review_id:0,
    languages:["en","es"],issues:[],review:"pending"};
  const card={id:7,category:"Project",lead_id:"eng",title:"Field notes",status:"active",updated_at:now};
  let held=false;
  handlers.briefing=(_a,_b,_c,params)=>params.get("item")
    ?{...card,manager_id:"coordinator",work:{id:11,version:2,title:"Lesson",body:"Two steps",kind:"storyboard",
      media:{...m,supersedes:9},story:{language:"en",rights:"original",subtitles:{es:["Primero <i>","Después"]},
      frames:[{scene:"studio",caption:"First"},{scene:"outdoors",caption:"Second"}]},
      sources:[{title:"Evidence",url:"https://syscoin.org"}]}}
    :{items:[{...card,media_revision:[m.pin,m.review_id]}],threads:[],retired:[]};
  handlers.storyboard=body=>{
    assert.equal(body.pin,m.pin);assert.equal(body.work_id,11);assert.equal(body.project_id,7);
    assert.equal(body.review_id,m.review_id);
    if(held)return {status:409,error:"Held"};
    if(body.action==="approve"){
      assert.equal(body.rights,true);assert.equal(body.claims,true);
      m.review_id++;m.review="owner";return m;
    }
    assert.equal(body.action,"export");assert.equal(body.language,"es");
    return {svg:'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360"/></svg>',
      language:"es",pin:m.pin,duration_ms:8000};
  };
  await open("/#activity");
  await p.click(".initiative summary");
  await p.getByText("First",{exact:true}).waitFor();
  assert.deepEqual(posts,[]);
  await p.getByLabel("Caption language").selectOption("es");
  await p.getByText("Primero <i>").waitFor();
  assert.equal(await p.locator(".storyboard i").count(),0);
  assert.equal(await p.locator(".storyboard .citation").getAttribute("href"),"https://syscoin.org/");
  await p.getByRole("button",{name:"Preview",exact:true}).click();
  await p.locator(".storyboard img").waitFor();
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await p.getByText("Stop preview",{exact:true}).click();
  p.once("dialog",d=>d.dismiss());
  await p.getByText("Review rights and claims").click();
  assert.equal(posts.length,1);
  p.once("dialog",d=>d.accept());
  await p.getByText("Review rights and claims").click();
  await p.getByText(/Owner reviewed/).waitFor();
  await p.clock.runFor(11000);
  await p.getByText("Ask for revision").click();
  assert.match(await p.inputValue("#draft"),/Work #11.*Project #7/);
  assert.equal(posts.length,2);
  await p.fill("#draft","");
  await p.reload();
  await p.click(".initiative summary");
  held=true;
  await p.getByRole("button",{name:"Download",exact:true}).click();
  await p.getByText(/preview expired/).waitFor();
  assert.equal(await p.locator(".storyboard .citation").count(),0);
});

function silence(){
  // 0.2 s at 8 kHz. No audio device, sample assets or real speech.
  const raw=Buffer.alloc(44+3200);
  raw.write("RIFF");raw.writeUInt32LE(raw.length-8,4);raw.write("WAVEfmt ",8);
  raw.writeUInt32LE(16,16);raw.writeUInt16LE(1,20);raw.writeUInt16LE(1,22);
  raw.writeUInt32LE(8000,24);raw.writeUInt32LE(16000,28);raw.writeUInt16LE(2,32);
  raw.writeUInt16LE(16,34);raw.write("data",36);raw.writeUInt32LE(3200,40);
  return {name:"quiet.wav",mimeType:"audio/wav",buffer:raw};
}

// Prior recorded analysis stays readable, but there is no new central native-audio
// or model upload authority. The fixture represents a sealed historical receipt.
for(const [width,video] of [[320,false],[390,true],[1180,false]])test("Historical recording receipt, timeline and local playback at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width});
  user.direct_model="gpt-6.3-astra";
  handlers.snapshot().members[1].independent=true;
  const info=video?{state:"sampled",duration:0.5,has_audio:true,samples:[{frames:[.05,.3],count:2,audio_start:null}],
    gaps:1,cleanup:"expiry_requested"}:{state:"audio_sent"};
  const wav=silence().buffer,id="a".repeat(32);
  handlers.messages=member=>({member,media_previews:member==="eng",items:[{id:8,body:"Earlier recorded lesson",member_id:"owner",created_at:now,
    media:[{id,mime:video?"video/webm":"audio/wav",size:wav.length,analysis:[{...info,actor:"eng"}]}]}]});
  handlers.media=body=>({data:body.part===-1?"":wav.toString("base64")});
  await open();await p.click("#branches button");
  await p.locator(".analysis summary").click();
  if(video){
    assert.match(await p.textContent(".analysis summary"),/check deletion/);
    await p.getByText(/0.5s · audio track/).waitFor();
    await p.getByText(/Frames at 0.05s, 0.3s/).waitFor();
    await p.getByText(/No audio confirmed/).waitFor();
    await p.getByText(/Deletion unconfirmed/).waitFor();
  }else{
    await p.getByText(/Audio sent inline/).waitFor();
    await p.click(".preview.audio-file");
    await p.waitForSelector(".chat-file audio");
    await p.waitForFunction(()=>document.querySelector(".chat-file audio")?.readyState>0);
    assert.equal(posts.filter(x=>x.op==="media"&&x.body.part===0).length,1);
  }
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.setInputFiles("#files",silence());await p.waitForSelector("#receipt:has-text('visual previews only')");
  assert.equal(await p.locator(".analyze input").count(),0);
  assert.ok(posts.every(x=>x.op==="media"));
});

test("Native recording shows a refused recipient beside a completed group analysis",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:320});
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Lesson",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","dev-1"]},
    items:[{id:9,body:"Listen to the two steps.",member_id:"owner",created_at:now,
      media:[{id:"clip",mime:"audio/wav",size:100,analysis:[
        {actor:"eng",state:"unavailable",reason:"test-alternate cannot use this permission for gpt-6.3-astra."},
        {actor:"dev-1",state:"audio_sent"}]}]}]});
  await open("/#activity");await enterHistory(p);await p.click("#conversations button");
  await p.locator(".analysis[open] p").first().waitFor();
  assert.match(await p.textContent(".analysis summary"),/2 recipients · original unavailable/);
  assert.match(await p.textContent(".analysis"),/Sam.*Original unavailable\s+test-alternate/);
  assert.match(await p.textContent(".analysis"),/Alex Reed.*Audio sent inline/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(posts.filter(r=>["media","group-message"].includes(r.op)).length,0);
});

test("A current visual preview never grants central original analysis",async t=>{
  const {p,handlers,posts}=await previewDM(t);
  handlers.message=()=>({event_id:6});handlers.upload=()=>({ok:true});
  await pasteMedia(p,true);await p.waitForSelector(".thumb img[src]");
  await pasteMedia(p);await p.locator(".thumb img[src]").nth(1).waitFor();
  assert.equal(await p.locator(".analyze").count(),0);
  await p.locator(".thumb .remove").last().click();
  await p.click("#post");await p.waitForSelector("#attachments",{state:"hidden"});
  const message=posts.find(x=>x.op==="message").body;
  assert.equal(message.media.length,1);assert.equal(message.analyze,undefined);
});

test("Current visual preview consent expires when the group audience changes",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:390});
  user.briefing=user.channel_previews=true;
  user.direct_model="gpt-6.3-astra";
  let revision=2;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Launch",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision,members:revision===2?["eng"]:["eng","dev-1"]},items:[]});
  handlers.upload=()=>({ok:true});handlers["group-message"]=()=>({id:6});
  await open("/#activity");await enterHistory(p);await p.click("#conversations button");await p.fill("#draft","Review this.");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  assert.equal(await p.locator(".analyze input").count(),0);
  revision=3;await p.clock.fastForward(4000);await p.waitForSelector("#audience");
  assert.equal(await p.isDisabled("#post"),true);assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());await p.click("#audience");
  await p.click("#post");await p.waitForSelector("#receipt:has-text('Saved')");
  const request=posts.find(x=>x.op==="group-message");
  assert.equal(request.body.revision,3);assert.equal(request.body.analyze,undefined);
  assert.equal(request.body.share_previews,true);
});

for(const width of [320,1180])test("Storyboard hold clearance and reassigned correction at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const m={project_id:5,work_id:9,author:"eng",pin:"e".repeat(64),review_id:3,
    languages:["en"],issues:[],review:"owner"};
  const card={id:5,category:"Project",lead_id:"dev-1",title:"Installation",status:"active",updated_at:now};
  handlers.briefing=(_a,_b,_c,params)=>params.get("item")
    ?{...card,manager_id:"coordinator",work:{id:9,version:1,title:"Lesson",body:"First steps",kind:"storyboard",
      media:{...m},story:{language:"en",rights:"original",frames:[{scene:"studio",caption:"Setup"},
        {scene:"outdoors",caption:"Check"}]},sources:[{title:"Guide",url:"https://syscoin.org"}]}}
    :{items:[{...card,media_revision:[m.pin,m.review_id]}],threads:[],retired:[]};
  handlers.storyboard=body=>{
    assert.deepEqual(body,{project_id:5,work_id:9,pin:m.pin,review_id:m.review_id,
      action:m.review==="owner"?"hold":"release"});
    m.review_id++;m.review=body.action==="hold"?"held":"pending";
    return m;
  };
  await open("/#activity");
  await p.click(".initiative summary");
  let question;
  p.once("dialog",d=>{question=d.message();return d.accept();});
  await p.getByText("Hold for correction").click();
  await p.getByText(/On hold · original/).waitFor();
  assert.match(question,/Work #9 in every project/);
  assert.equal(await p.getByText("Review rights and claims").count(),0);
  p.once("dialog",d=>d.dismiss());
  await p.getByText("Clear hold").click();
  assert.equal(posts.length,1);
  p.once("dialog",d=>{question=d.message();return d.accept();});
  await p.getByText("Clear hold").click();
  await p.getByText(/Awaiting review · original/).waitFor();
  assert.match(question,/Each project will need a new review/);
  await p.getByText("Review rights and claims").waitFor();
  await p.getByText("Ask for revision").click();
  assert.equal(await p.textContent("#person"),"Alex Reed");
  assert.match(await p.inputValue("#draft"),/your own.*Work #9.*Project #5.*citations/);
  assert.deepEqual(posts.map(row=>row.body.action),["hold","release"]);
});

for(const width of [320,1180])test("Prior public account and local-only case evidence stay visible without setup "+width,async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width});
  inventory.public={accounts:[],posts:[],questions:[]};
  await p.click("#resource-refresh");
  assert.ok(await p.isHidden("#project-accounts"));
  inventory.public={accounts:[projectAccount({provider:"reddit",revision:1,state:"pending",account_id:"acct123",
     subreddit:"Syscoin",writable:0})],posts:[],questions:[{case_id:7,provider:"reddit",account_id:"acct123",
     revision:1,status:"unanswered",draft:"",url:"https://www.reddit.com/r/syscoin/comments/tip/_/abc/"}]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  assert.match(await p.innerText("#project-current"),/pending.*reddit:acct123/);
  for(const id of ["#project-enable","#project-access","#project-budget","#project-community","#project-save"])
    assert.equal(await p.locator(id).count(),0);
  await p.click("#project-receipts summary");
  assert.ok(await p.isVisible("#project-receipts button:has-text('Save local answer')"));
  await p.selectOption("#project-service","x");
  assert.match(await p.innerText("#project-current"),/No project account connected/);
  await p.selectOption("#project-service","reddit");
  assert.match(await p.innerText("#project-current"),/reddit:acct123/);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(posts,[]);
});

function peerPage(){
  const row={actor:"eng",name:"Sam",audience:"studio",created:now-60,state:"active",target:0,
    body:"A shared summary.",artifact:{code:"hidden method implementation"},receipt:"private digest",grant:"opaque grant"};
  return {goal:"goal:abc",enabled:false,now,before:4,counts:{open:1,active:1,checked:1,uses:1,attention:1},
    records:[
      {...row,id:8,kind:"record",title:"Try a smaller sample",body:"Start with one platform.",target:4},
      {...row,id:7,kind:"evidence",title:"Skipped this approach",result:"rejected",independent:false,target:5,
        cost_micros:null,body:"The setup costs more than a manual check."},
      {...row,id:6,kind:"evidence",title:"Used on a fresh build",result:"used",independent:true,target:5,cost_micros:2501},
      {...row,id:5,kind:"contribution",name:"Alex Reed",title:"Compare release notes",format:"tool",target:4,
        checks:2,uses:1,recommended:true,source:"Shared build summary",reason:"Validated against two releases."},
      {...row,id:4,kind:"opportunity",state:"claimed",claimant_name:"Alex Reed",until:now+600,
        title:"Check the release",expected:"Compare both builds.",budget_micros:100000,audience:"team"}]};
}

for(const width of [320,1180])test("Peer work · owner can inspect and page through shared work at "+width,async t=>{
  const {p,open,reads,posts,handlers}=await portal(t,{width,timezoneId:width<500?"America/Edmonton":"Asia/Kolkata"});
  const query=[],data=peerPage();
  handlers.peers=(_member,before)=>{
    query.push(before);
    return before?{...data,counts:{...data.counts,uses:0},before:0,records:[
      {...data.records[3],id:3,target:1,title:"Old recipe",format:"recipe",state:"withdrawn",recommended:false},
      {...data.records[2],id:2,target:3,title:"The check failed",result:"fail",cost_micros:0}]}:data;
  };
  const click=selector=>p.locator(selector)[width<500?"tap":"click"]();
  await open("/#activity");
  assert.ok(!reads.includes("peers"));
  await click("#peers > summary");
  await p.getByText("Check the release",{exact:true}).waitFor();
  const stamp=await p.evaluate(seconds=>new Date(seconds*1000).toLocaleString(),data.now);
  assert.equal(await p.textContent("#peer-status"),"Stopped · As of "+stamp);
  assert.match(await p.textContent("#peer-counts"),/1 use(?:\s|$)/);
  for(const name of data.records.map(row=>row.title))await p.locator("#peer-records summary").filter({hasText:name}).click();
  const panel=p.locator("#peers"),copy=await panel.innerText();
  for(const phrase of ["Stopped","Sam","Update","Rejected","Not independent","Used","Independent",
                       "Tool","Recommended","2 validators","1 user","On #4","Claimed by Alex Reed",
                       "Team only","Compare both builds.","Proposed budget","$0.10","Reported cost",
                       "$0.002501","Unknown","more than a manual check"])assert.ok(copy.includes(phrase),phrase);
  assert.doesNotMatch(copy,/hidden method implementation|private digest|opaque grant/);
  assert.equal(await panel.evaluate(box=>box.scrollWidth-box.clientWidth),0);
  await p.clock.fastForward(16000);
  assert.deepEqual(query,[null]);
  await click("#peer-older");
  await p.getByText("Old recipe").waitFor();
  assert.match(await p.textContent("#peer-counts"),/0 uses(?:\s|$)/);
  await p.locator("#peer-records summary").filter({hasText:"The check failed"}).click();
  assert.match(await panel.innerText(),/Withdrawn/);
  assert.match(await panel.innerText(),/\$0\.00/);
  assert.doesNotMatch(await panel.innerText(),/Recommended|Check the release/);
  assert.ok(await p.isHidden("#peer-older"));
  await click("#peer-newer");await p.getByText("Compare release notes",{exact:true}).waitFor();
  assert.deepEqual(query,[null,"4",null]);
  await click("#peers > summary");
  await p.waitForFunction(()=>!document.getElementById("peer-records").childElementCount);
  assert.deepEqual(posts,[]);
});

test("Peer work · viewer never requests the owner board",async t=>{
  const {p,open,reads,posts}=await portal(t,{role:"viewer",width:320});
  await open("/#activity");
  assert.ok(await p.isHidden("#peers"));
  await p.evaluate(()=>document.getElementById("peers").open=true);
  await p.clock.fastForward(6000);
  assert.ok(!reads.includes("peers"));assert.deepEqual(posts,[]);
});

test("Peer work · old navigation response cannot replace a reopened board",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  const late=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.peers=()=>{started.resolve();return late.promise;};
  await open("/#activity");
  await p.click("#peers > summary");await started.promise;
  await p.click('[data-view="team"]');await p.locator("#team").waitFor();
  handlers.peers=peerPage;
  await p.click('[data-view="activity"]');await p.click("#peers > summary");
  await p.getByText("Try a smaller sample").waitFor();
  const old=p.waitForResponse(r=>r.url().endsWith("op=peers"));
  late.resolve({available:false,records:[]});
  await (await old).finished();await p.clock.fastForward(100);
  assert.match(await p.innerText("#peers"),/Try a smaller sample/);
  assert.deepEqual(posts,[]);
});

test("Peer work · changed owner during read clears the response",async t=>{
  const {p,open,user,handlers,posts}=await portal(t);
  const late=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.peers=()=>{started.resolve();return late.promise;};
  await open("/#activity");await p.click("#peers > summary");await started.promise;
  handlers.session=()=>({...user,email:"replacement@example.invalid"});
  late.resolve(peerPage());
  await p.locator("#peers").waitFor({state:"hidden"});
  assert.equal(await p.textContent("#peer-records"),"");assert.deepEqual(posts,[]);
});

test("Peer work · role changes remove visible records",async t=>{
  const {p,open,user,handlers,posts}=await portal(t);
  handlers.peers=peerPage;
  await open("/#activity");await p.click("#peers > summary");
  await p.getByText("Try a smaller sample").waitFor();
  handlers.session=()=>({...user,role:"viewer"});
  await p.clock.fastForward(6000);await p.locator("#peers").waitFor({state:"hidden"});
  assert.equal(await p.textContent("#peer-records"),"");assert.deepEqual(posts,[]);
});

test("Peer work · changing goals, unavailable data and retry never mix snapshots",async t=>{
  const {p,open,handlers,posts}=await portal(t,{width:320});
  const page=peerPage();
  handlers.peers=()=>page;
  await open("/#activity");await p.click("#peers > summary");await p.getByText("Check the release",{exact:true}).waitFor();
  page.goal="goal:new";
  await p.click("#peer-older");await p.getByText(/The goal changed/).waitFor();
  assert.equal(await p.textContent("#peer-records"),"");
  handlers.peers=()=>({status:503,error:"private backend detail"});
  await p.click("#peer-refresh");await p.getByText(/Couldn’t load peer work/).waitFor();
  assert.doesNotMatch(await p.innerText("#peers"),/private backend/);
  handlers.peers=()=>({available:false,records:[]});
  await p.click("#peer-refresh");await p.getByText(/once the team is formed/).waitFor();
  handlers.peers=()=>({...page,before:0,records:[]});
  await p.click("#peer-refresh");await p.getByText(/No one has shared/).waitFor();
  page.records[0].body='<img src="x" alt="malicious"> '+"a".repeat(750);
  handlers.peers=()=>page;
  await p.click("#peer-refresh");await p.getByText("Try a smaller sample").click();
  assert.match(await p.innerText("#peers"),/<img src=/);
  assert.equal(await p.locator("#peers img").count(),0);
  assert.equal(await p.locator("#peers").evaluate(box=>box.scrollWidth-box.clientWidth),0);
  assert.deepEqual(posts,[]);
});

async function learningPage(t,width,view,configure=()=>{}){
  const page=await portal(t,{width}),{p,user,posts,handlers,open,reads,config}=page;
  await pauseBeforeOpen(p,2);
  const shared_work={enabled:true,explicit:true};
  Object.assign(config,{independent:true,founder_pending:false,shared_work});
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  const item={id:7,revision:2,title:"Faster first transfer",lead_id:"eng",hypothesis:"Show the fee first",
    metric:"First transfer",unit:"attempts",subject:"Spanish onboarding",source:"owner",status:"running",
    start:now-86400,end:now+86400,minimum:25,baseline:{numerator:2,denominator:8},
    observed:{numerator:6,denominator:10,missing:2},spend_micros:null,threshold:5,direction:"up",verified:false,stop_rule:"Stop on errors",
    cost_per_success_micros:null,reviewers:[],conflicts:[8],simulated:false};
  const roster=handlers.snapshot().members.map(p=>({...p,simulated:false,independent:true,
    rank:p.id==="coordinator"?"coordinator":p.id==="eng"?"manager":"staff"}));
  const data={now,roster,scope:"v1:"+"a".repeat(64),
    actions:["service_read","service_compute"],service_members:["eng","dev-1"],
    studies:[item,{...item,id:8,title:"Control",status:"inconclusive",reason:"Too few attempts"},
    {...item,id:9,title:"Sample exercise",simulated:true},{...item,id:10,status:"kept",title:"Saved method",
     lesson:"Make the fee visible",reviewers:[{name:"Sam",decision:"keep",reason:"Fewer retries"}]}],
    grants:[],targets:[{action:"service_read",target:"weather:service_read:"+"a".repeat(64),label:"Weather · read",minimum_micros:0}],
    outcomes:[{title:"First cohort",source:"receipt",status:"verified",detail:"Eight completions"}]};
  configure(data);
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>({...snapshot(),members:data.roster,shared_work});
  handlers.learning=()=>data;
  const response=body=>{
    const result={id:body.id||3,revision:(body.revision||0)+1};
    const studies=data.studies.map(s=>s.id===body.id&&["observe","stop_study"].includes(body.action)?
      {...s,revision:result.revision,status:body.action==="stop_study"?"stopped":s.status}:s);
    return {...data,studies,request_id:body.request_id,result};
  };
  handlers.learning_action=response;
  const id=view==="activity"?"experiments":"permissions";
  const click=target=>p.locator(target).first()[width<500?"tap":"click"]();
  await open("/#"+view);await p.waitForSelector("#"+id);
  assert.equal(reads.includes("learning"),false);
  await click("#"+id+">summary");
  await p.waitForSelector("#"+id+" .learn-item, #"+id+" p:has-text('No shared services are available')");
  assert.deepEqual(posts,[]);
  const inspect=title=>p.locator("#"+id+" summary").filter({hasText:title}).first().click();
  return {...page,item,data,click,inspect,response};
}

for(const width of [320,1180]){
  test("Learning · version and measured comparison remain distinct "+width,async t=>{
    const {p,inspect,posts}=await learningPage(t,width,"activity",board=>{
      Object.assign(board.studies[0],{method:"Compare both groups after 14 days.",evidence_verified:true,
        deliverable:{kind:"Checked calculation",title:"Count completions",version:2}});
      Object.assign(board.studies[3],{change_pp:35,meets_threshold:true,verified:true,evidence_verified:true,
        deployment:{repo:"example/guide",pull:5,tag:"v0.7.1",release:"d".repeat(40),id:54,
          environment:"staging",observed_at:now-90000}});
    });
    await inspect("Faster first transfer");await inspect("Saved method");
    const body=await p.innerText("#experiments");
    for(const value of ["Checked calculation · Count completions · v2","Compare both groups after 14 days.",
        "+35 percentage points · target met","example/guide · v0.7.1 · staging","d".repeat(40),
        "#54 · PR #5","cannot establish what caused a change"])assert.ok(body.includes(value),value);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(posts,[]);
  });
  test("Learning · saving one receipt keeps a second file with its exact attempt "+width,async t=>{
    const {p,data,handlers,inspect,posts}=await learningPage(t,width,"settings",board=>{
      board.service_reviews=[1,2,3].map(id=>({id,actor:"eng",connection:"docs",operation:"read",
        grant_id:7,state:"unknown",action:"service_read",created:now,updated:now,
        max_micros:120,spent_micros:null,binding:"attempt-"+id}));
    });
    await inspect("Unconfirmed service requests");
    const form=id=>p.locator("#permissions details").filter({has:p.locator(":scope > summary",{hasText:"Request #"+id+" ·"})}).locator("form");
    for(const id of [1,2,3]){
      await inspect("Request #"+id+" ·");
      const card=p.locator("#permissions summary").filter({hasText:"Request #"+id+" ·"}).first().locator("..");
      await card.getByText("Record a local observation").click();
      await card.locator("select").selectOption(id===2?"declined":"recorded");
      await card.locator("input[type=file]").setInputFiles({name:"attempt-"+id+".txt",
        mimeType:"text/plain",buffer:Buffer.from("record for service request "+id)});
      await card.getByText(/SHA-256 · [0-9a-f]{64}/).waitFor();
      await card.locator("input[type=checkbox]").check();
    }
    handlers.learning_action=b=>({...data,request_id:b.request_id,
      result:{...b,status:"reviewed"},service_reviews:data.service_reviews.map(r=>
        r.id===3?{...r,binding:"changed"}:r.id===b.id?{...r,binding:null}:r)});
    p.once("dialog",d=>d.accept());
    await form(1).locator("button").click();
    await p.getByText(/Local observation saved for request #1/).waitFor();
    assert.equal(await form(2).locator("select").inputValue(),"declined");
    assert.equal(await form(2).locator("input[type=file]").evaluate(f=>f.files[0].name),"attempt-2.txt");
    assert.ok(await form(2).locator("button").isEnabled());
    assert.equal(await form(3).locator("input[type=file]").evaluate(f=>f.files.length),0);
    assert.ok(await form(3).locator("button").isDisabled());
    assert.equal(posts.length,1);
  });
  test("Objective costs · shared invoice allocation stays exact "+width,async t=>{
    const {p,inspect,click,posts}=await learningPage(t,width,"activity");
    await inspect("Faster first transfer");await inspect("Add observation");await inspect("Shared invoice");
    await p.fill("[name=numerator]","5");await p.fill("[name=denominator]","6");
    await p.fill("[name=source_ref]","aggregate-1");await p.fill("[name=cost]","1.25");
    await p.fill("[name=allocation]","1.250001");
    const submit='#experiments button:text-is("Record observation")';
    assert.ok(await p.isDisabled(submit));
    await p.fill("[name=expense_ref]","invoice-17");
    assert.ok(await p.isDisabled(submit));
    await p.fill("[name=allocation]","0.500001");
    let prompt;
    p.once("dialog",d=>{prompt=d.message();return d.accept();});
    await click(submit);
    await p.getByText(/Observation recorded/).waitFor();
    assert.match(prompt,/invoice-17.*\$0\.500001/);
    assert.equal(posts.length,1);
    assert.deepEqual(posts[0].body,{action:"observe",id:7,revision:2,numerator:5,denominator:6,
      source_ref:"aggregate-1",cost_micros:1250000,expense_ref:"invoice-17",allocation_micros:500001,
      request_id:posts[0].body.request_id});
  });
  test("Objective costs · shared portable bill has no guessed member amounts "+width,async t=>{
    const {p,inspect,posts}=await learningPage(t,width,"activity",board=>{
      const objective="goal:"+"a".repeat(32);
      board.objectives=[{objective,current:true,attempts:2,charges:1,inputs:0,outputs:0,unknown:0,
        reported_micros:1250000,outcomes:0,per_outcome_micros:null,kinds:{tools:2}}];
      board.confirmed_usage=[{objective,member:null,usage_ref:"wasm:batch",cost_micros:1250000,started:now}];
      board.costs={tool_runs:{attempts:2,reported_micros:1250000,unallocated_micros:1250000,
        shared_invoices:1,unknown:0,members:["eng","dev-1"].map(member=>({member,attempts:1,
          unknown:1,reported_micros:null,unallocated_attempts:1}))}};
    });
    await inspect("Cost by objective");await inspect("Recent confirmed charges");
    await inspect("Cost per outcome");await inspect("Tool executions");
    await inspect("Member · Sam");await inspect("Member · Alex");
    const text=await p.innerText("#experiments");
    assert.match(text,/Member\s+Multiple members/);
    assert.match(text,/Unallocated\s+\$1\.25/);
    assert.equal(text.match(/Shared cost split unknown/g)?.length,2);
    assert.equal(text.match(/Attempts with unknown shares\s+1/g)?.length,2);
    assert.doesNotMatch(text,/\$0\.00/);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(posts,[]);
  });
  test("Objective costs · reuse a confirmed price without adding an invoice "+width,async t=>{
    const {p,inspect,click,posts}=await learningPage(t,width,"activity",board=>{
      const objective="goal:"+"a".repeat(32);
      board.objectives=[{objective,current:true,attempts:1,charges:1,inputs:6,outputs:1,unknown:0,
        reported_micros:701,outcomes:0,per_outcome_micros:null,kinds:{ordinary:1}}];
      board.confirmed_usage=[{objective,member:"eng",usage_ref:"turn:12",cost_micros:701,started:1800000000}];
    });
    await inspect("Cost by objective");await inspect("Recent confirmed charges");
    const text=await p.innerText("#experiments");
    assert.ok(text.includes("usage:turn:12")&&text.includes("$0.000701"));
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await inspect("Faster first transfer");await inspect("Add observation");await inspect("Shared invoice");
    await p.fill("[name=numerator]","3");await p.fill("[name=denominator]","4");
    await p.fill("[name=source_ref]","cross-reference");
    await p.fill("[name=cost]","0.000701");await p.fill("[name=expense_ref]","usage:turn:12");
    p.once("dialog",d=>d.accept());
    await click('#experiments button:text-is("Record observation")');
    await p.getByText(/Observation recorded/).waitFor();
    assert.equal(posts.length,1);
    assert.equal(posts[0].body.expense_ref,"usage:turn:12");
    assert.equal(posts[0].body.cost_micros,701);
  });
  test("Objective costs · late invoice confirms a formerly blank observation "+width,async t=>{
    const {p,inspect,click,posts,data,handlers}=await learningPage(t,width,"activity",board=>{
      board.objectives=[{objective:"goal:"+"a".repeat(32),current:true,attempts:1,charges:1,
        unknown:1,inputs:0,outputs:0,outcomes:1,reported_micros:null,per_outcome_micros:null,kinds:{studies:1}}];
      board.unpriced_studies=[7];
    });
    await inspect("Cost by objective");await inspect("Record a late study invoice");
    const button='#experiments button:text-is("Confirm invoice")';
    await p.selectOption("[name=price_study]","7");
    await p.fill("[name=price_ref]","summer-cohort-1");
    assert.ok(await p.isDisabled(button));
    await p.fill("[name=price_total]","1.25");p.once("dialog",d=>d.accept());
    handlers.learning_action=b=>{
      data.unpriced_studies=[];
      Object.assign(data.objectives[0],{reported_micros:1250000,unknown:0,per_outcome_micros:1250000});
      return {...data,request_id:b.request_id,result:{id:7,cost_micros:1250000}};
    };
    await click(button);await p.getByText(/Invoice recorded for study #7/).waitFor();
    assert.deepEqual(posts[0].body,{action:"study_price",id:7,source_ref:"summer-cohort-1",
      cost_micros:1250000,request_id:posts[0].body.request_id});
    await inspect("Cost by objective");
    assert.match(await p.innerText("#experiments"),/\$1\.25 per verified result/);
    assert.equal(await p.locator("[name=price_study]").count(),0);
  });
  test("Objective costs · exact older receipt when recent selection is full "+width,async t=>{
    const {p,inspect,click,posts,data,handlers}=await learningPage(t,width,"activity",board=>{
      const objective="goal:"+"a".repeat(32);
      board.objectives=[{objective,current:true,attempts:51,charges:51,unknown:51,inputs:51,outputs:51,
        reported_micros:null,outcomes:0,per_outcome_micros:null,kinds:{ordinary:51}}];
      board.unpriced=Array.from({length:50},(_,i)=>({objective,member:"eng",usage_ref:"turn:"+(i+2),kind:"ordinary"}));
    });
    await inspect("Cost by objective");await inspect("Record a missing price");
    await p.fill("[name=earlier_usage]","turn:1");await p.fill("[name=receipt_cost]","0");
    p.once("dialog",d=>d.accept());
    handlers.learning_action=b=>({...data,request_id:b.request_id,result:{usage_ref:"turn:1",cost_micros:0}});
    await click('#experiments button:text-is("Confirm price")');await p.getByText(/Recorded .*turn:1/).waitFor();
    assert.equal(posts[0].body.usage_ref,"turn:1");
    assert.equal(posts[0].body.cost_micros,0);
  });
  test("Objective costs · unknown usage, late receipt and lost acknowledgment "+width,async t=>{
    const {p,inspect,click,posts,data,handlers}=await learningPage(t,width,"activity",board=>{
      const objective="goal:"+"f".repeat(32);
      board.objectives=[{objective,current:true,attempts:4,failed:1,pending:0,charges:4,
        reported_micros:1250000,unknown:1,inputs:258,outputs:71,outcomes:2,
        per_outcome_micros:null,kinds:{ordinary:2,helper:1,studies:1}}];
      board.unpriced=[{objective,member:"eng",usage_ref:"turn:12",kind:"helper"}];
    });
    await inspect("Cost by objective");await inspect("Current objective");await inspect("Record a missing price");
    const text=await p.innerText("#experiments");
    assert.ok(text.includes("Unknown per verified result")&&text.includes("258 in · 71 out"));
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await p.selectOption("[name=usage_ref]","turn:12");await p.fill("[name=receipt_cost]","0.000001");
    p.on("dialog",d=>d.accept());
    handlers.learning_action=b=>{
      Object.assign(data.objectives[0],{reported_micros:1250001,unknown:0,per_outcome_micros:625001});
      data.unpriced=[];
      return posts.length===1?"drop":{...data,request_id:b.request_id,
        result:{usage_ref:"turn:12",cost_micros:1}};
    };
    await click('#experiments button:text-is("Confirm price")');await p.getByText(/No confirmation/).waitFor();
    await click('#experiments button:text-is("Retry same request")');
    await p.getByText(/Recorded .*turn:12/).waitFor();
    await inspect("Cost by objective");
    assert.match(await p.innerText("#experiments"),/\$0\.625001 per verified result/);
    assert.equal(await p.locator("[name=usage_ref]").count(),0);
    assert.deepEqual(posts,[posts[0],posts[0]]);
    assert.deepEqual(posts[0].body,{action:"cost_receipt",usage_ref:"turn:12",cost_micros:1,
      request_id:posts[0].body.request_id});
  });
  test("Learning · cost per outcome keeps unconfirmed spend distinct and shows member attribution "+width,async t=>{
    const {p,inspect,posts}=await learningPage(t,width,"activity",board=>{
      board.studies[0].baseline_cost_per_success_micros=7001;
      board.progress={studies:{running:2},owner_wait:{open:1,oldest_seconds:90,
        answered_30d:4,mean_seconds_30d:0,superseded_30d:0,unavailable:0}};
      const row={attempts:3,outcomes:2,negative:1,failed:1,unknown:0,reported_micros:1500001,
        per_outcome_micros:750001,adopted:1,per_adoption_micros:1500001};
      board.costs={
        studies:{...row,members:[{...row,member:"eng"}]},
        tasks:{attempts:2,outcomes:1,pending:1,unknown:1,reported_micros:270000,
          held_micros:230000,per_outcome_micros:null,members:[]},
        tools:{attempts:1,outcomes:1,unknown:1,reported_micros:0,per_outcome_micros:null,members:[]},
        service_write:{attempts:3,outcomes:3,unknown:0,reported_micros:1,per_outcome_micros:0,members:[]},
        service_read:{attempts:2,outcomes:2,unknown:0,reported_micros:"9007199254740993",
          per_outcome_micros:4503599627370497,members:[]}
      };
    });
    await inspect("Faster first transfer");
    assert.match(await p.innerText("#experiments"),/Baseline per success\s+\$0\.007001/);
    await inspect("Studies and decisions");
    const progress=await p.innerText("#experiments");
    for(const word of ["2 running","1 waiting on you","1m 30s","Average wait","0s","Of those, negative"])
      assert.ok(progress.includes(word),word);
    await inspect("Cost per outcome");await inspect("Study findings");await inspect("Lead · Sam (eng)");
    await inspect("Managed tasks with criteria");await inspect("Read from a service");
    await inspect("Write to a service");await inspect("Shared tools");
    const text=await p.innerText("#experiments");
    assert.ok(text.includes("Less than $0.000001")&&text.includes("internal adoptions"));
    assert.doesNotMatch(text,/\$0\.00 per outcome/);
    for(const phrase of ["Negative findings","$0.750001","Per adoption","$1.500001","Cost unconfirmed",
        "Additional hold","$0.23","$0.27","$9,007,199,254.740993"])assert.ok(text.includes(phrase),phrase);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(posts,[]);
  });
  test("Learning · measured results, separate simulations and editable overlap chat "+width,async t=>{
    const {p,inspect,posts,reads}=await learningPage(t,width,"activity");
    await inspect("Control");await inspect("Saved method");await inspect("First cohort");
    for(const text of ["Too few attempts","Make the fee visible","Fewer retries","Eight completions"])
      assert.ok((await p.innerText("#experiments")).includes(text));
    await inspect("Sample exercise");
    const sample=p.locator("#experiments .learn-item").filter({hasText:"Sample exercise"}).first();
    assert.doesNotMatch(await sample.innerText(),/60%|Add observation/);
    await inspect("Faster first transfer");
    assert.match(await p.innerText("#experiments"),/6 of 10 \(60%\)/);
    await p.clock.fastForward(15100);assert.equal(reads.filter(x=>x==="learning").length,1);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await p.locator("#experiments button:has-text('Ask Aster')").first().click();
    assert.match(await p.inputValue("#draft"),/overlap.*#8.*experiment #7/);
    await p.fill("#draft","Please review this overlap.");assert.deepEqual(posts,[]);
  });

  test("Learning · one cohort, exact amounts, lost receipt and intentional retry "+width,async t=>{
    const {p,handlers,posts,inspect,click,response}=await learningPage(t,width,"activity");
    await inspect("Faster first transfer");await inspect("Add observation");
    await p.fill('[name=numerator]',"13");await p.fill('[name=denominator]',"10");
    await p.fill('[name=source_ref]',"cohort-es-04");await p.fill('[name=cost]',"0.001021");
    const submit='#experiments button:text-is("Record observation")';
    assert.ok(await p.isDisabled(submit));
    await p.fill('[name=numerator]',"9");await p.press('[name=numerator]',"Enter");assert.deepEqual(posts,[]);
    handlers.learning_action=()=>"drop";p.once("dialog",d=>d.accept());await click(submit);
    await p.waitForSelector('#experiments button:text-is("Retry same request")');
    await p.clock.fastForward(10100);assert.equal(posts.length,1);
    const body=posts[0].body;assert.ok(body.request_id);
    assert.deepEqual(body,{action:"observe",id:7,revision:2,numerator:9,denominator:10,source_ref:"cohort-es-04",
      cost_micros:1021,request_id:body.request_id});
    handlers.learning_action=response;p.once("dialog",d=>d.accept());
    await click('#experiments button:text-is("Retry same request")');
    await p.waitForSelector('#experiments .learn-message:has-text("Observation recorded")');
    assert.deepEqual(posts,[posts[0],posts[0]]);
  });

  test("Learning · coordinator pause receipt and owner recovery "+width,async t=>{
    const {p,inspect,posts}=await learningPage(t,width,"settings",data=>{
      data.grants=[grantReceipt({operation:"draft_pr",actor:"eng",team:false,target:data.targets[0].target,
        evidence:"Review the candidate.",remedy:"Inspect checks.",day_limit:1,expires_at:now+8600,
        limit_micros:0,max_micros:0},["eng"],{revision:2,status:"paused",
          pause:{actor:"coordinator",at:now-120,cause:"a failed verification"}})];
    });
    await inspect("#3");
    assert.match(await p.innerText("#permissions"),/Aster .*paused this permission on .* for a failed verification\./);
    assert.match(await p.innerText("#permissions"),/revoke this permission and create a new one/);
    assert.equal(await p.locator('#permissions button:text-is("Revoke")').count(),1);
    assert.equal(await p.locator('#permissions button:text-is("Pause")').count(),0);
    assert.equal(await p.locator('#permissions button:text-is("Resume")').count(),0);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(posts,[]);
  });

  test("Learning · explicit scoped permission, expiry, paused and revoked receipts "+width,async t=>{
    const {p,handlers,posts,inspect,click,response,data}=await learningPage(t,width,"settings");
    await inspect("New permission");
    const form="#permissions form ",review=form+"button";
    assert.ok(await p.isDisabled(review));assert.equal(await p.inputValue(form+"[name=actor]"),"");
    await p.selectOption(form+"[name=actor]","eng");
    await p.selectOption(form+"[name=actor]","dev-1");
    assert.equal(await p.locator(form+"[name=team]").count(),0);
    await p.selectOption(form+"[name=actor]","eng");
    await p.selectOption(form+"[name=target]","0");await p.fill(form+"[name=limit]","2.00");
    await p.fill(form+"[name=max]","2.000001");await p.fill(form+"[name=evidence]","Two passing checks");
    await p.fill(form+"[name=remedy]","Revoke read access");assert.ok(await p.isDisabled(review));
    await p.fill(form+"[name=max]","0.500001");
    const accepts=[false,true,true,true],prompts=[];
    p.on("dialog",d=>{prompts.push(d.message());return accepts.shift()?d.accept():d.dismiss()});
    await click(review);assert.equal(posts.length,0);assert.match(prompts[0],/Sam[\s\S]*weather:service_read:/);
    handlers.learning_action=b=>{
      if(b.action==="grant")data.grants=[{...b,action:b.operation,id:3,status:"active",revision:1,spent_micros:0,
        held_micros:2500,members:["eng"],available:true}];
      else Object.assign(data.grants[0],{revision:b.revision+1,status:b.action==="pause"?"paused":"revoked"});
      return response(b);
    };
    await click(review);await p.waitForSelector('#permissions .learn-message:has-text("Permission granted")');
    const first=posts[0].body;
    assert.deepEqual(first,{action:"grant",scope:data.scope,operation:"service_read",actor:"eng",team:false,target:data.targets[0].target,
      day_limit:1,expires_at:now+86400,limit_micros:2000000,max_micros:500001,evidence:"Two passing checks",
      remedy:"Revoke read access",confirm:true,request_id:first.request_id});
    await inspect("#3");assert.match(await p.innerText("#permissions"),/Two passing checks/);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await click('#permissions button:text-is("Pause")');
    await p.waitForSelector('#permissions .learn-message:has-text("Permission paused")');
    await inspect("#3");assert.equal(await p.locator('#permissions button:text-is("Pause")').count(),0);
    await click('#permissions button:text-is("Revoke")');
    await p.waitForSelector('#permissions .learn-message:has-text("Permission revoked")');
    assert.deepEqual(posts.slice(1).map(x=>[x.body.action,x.body.id,x.body.revision]),[["pause",3,1],["revoke",3,2]]);
    assert.equal(new Set(posts.map(x=>x.body.request_id)).size,3);
  });
}

test("Learning · viewer never fetches owner data or sees the controls",async t=>{
  const {p,open,reads,posts}=await portal(t,{width:320,role:"viewer"});
  await open("/#activity");await p.clock.fastForward(5100);
  assert.ok(await p.isHidden("#experiments")&&await p.isHidden("#permissions"));
  assert.equal(reads.includes("learning"),false);assert.deepEqual(posts,[]);
});

test("Learning · roster change holds a selected grant until the owner refreshes",async t=>{
  const {p,inspect,handlers,posts,data,click}=await learningPage(t,320,"settings");
  await inspect("New permission");
  await p.selectOption("#permissions [name=actor]","eng");
  const previous=handlers.snapshot();
  handlers.snapshot=()=>({...previous,members:previous.members.slice(0,1)});
  await p.clock.fastForward(5100);
  await p.waitForSelector('#permissions .learn-message:has-text("team changed")');
  assert.equal(await p.inputValue("#permissions [name=actor]"),"eng");
  assert.ok(await p.isDisabled("#permissions [name=actor]"));
  const refresh='#permissions button:text-is("Refresh")';
  p.once("dialog",d=>d.dismiss());await click(refresh);
  assert.equal(await p.inputValue("#permissions [name=actor]"),"eng");
  data.targets=[];data.service_members=[];p.once("dialog",d=>d.accept());await click(refresh);
  await p.waitForSelector('#permissions p:has-text("No shared services")');
  assert.equal(await p.locator("#permissions form").count(),0);assert.deepEqual(posts,[]);
});

test("Learning · unknown grant cannot be retried after the exact target leaves",async t=>{
  const {p,inspect,handlers,posts,data,click}=await learningPage(t,1180,"settings");
  await inspect("New permission");
  const form="#permissions form ";
  await p.selectOption(form+"[name=actor]","eng");await p.selectOption(form+"[name=target]","0");
  await p.fill(form+"[name=evidence]","Passing checks");await p.fill(form+"[name=remedy]","Revoke read access");
  handlers.learning_action=()=>"drop";p.on("dialog",d=>d.accept());
  await click(form+"button");const retry='#permissions button:text-is("Retry same request")';
  await p.waitForSelector(retry);
  data.targets=[];await click('#permissions button:text-is("Refresh")');
  await p.waitForSelector('#permissions .learn-message:has-text("target changed")');
  assert.ok(await p.isDisabled(retry));await click('#permissions button:text-is("Clear retry")');
  await p.waitForSelector(retry,{state:"hidden"});assert.equal(posts.length,1);
});

test("Learning · stop requires the exact receipt and expires while editing",async t=>{
  const {p,inspect,handlers,posts,click,response}=await learningPage(t,320,"activity");
  await inspect("Faster first transfer");await inspect("Stop experiment");
  await p.fill('#experiments [name=reason]',"Cohorts overlap");
  p.on("dialog",d=>d.accept());
  handlers.learning_action=b=>({...response(b),result:{id:8,revision:3}});
  await click('#experiments button:text-is("Stop experiment")');
  const retry='#experiments button:text-is("Retry same request")';
  await p.waitForSelector(retry);assert.match(await p.innerText("#experiments"),/No confirmation/);
  handlers.learning_action=b=>({...response(b),request_id:"other"});
  await click(retry);await p.waitForSelector(retry);
  handlers.learning_action=response;await click(retry);
  await p.waitForSelector('#experiments .learn-message:has-text("Experiment stopped")');
  const first=posts[0];assert.deepEqual(posts,[first,first,first]);
  assert.deepEqual(first.body,{action:"stop_study",id:7,revision:2,reason:"Cohorts overlap",request_id:first.body.request_id});
  await inspect("Faster first transfer");
  assert.equal(await p.getByText("Add observation",{exact:true}).count(),0);
  await p.clock.fastForward(302000);await p.waitForSelector('#experiments a:has-text("Confirm with Google")');
  assert.equal(posts.length,3);
});

for(const width of [320,1180])test("Learning · withdraw a completed result with one reason and receipt "+width,async t=>{
  const {p,inspect,handlers,posts,data,click}=await learningPage(t,width,"activity",board=>{
    Object.assign(board.studies[3],{decision:"adopt",verified:true});
  });
  const card=p.locator("#experiments .learn-item").filter({hasText:"#10 · Saved method"});
  const reason="The source counted one person twice.";
  await inspect("Saved method");
  await card.locator("summary").filter({hasText:"Withdraw result"}).click();
  const field=card.getByLabel("Reason for withdrawal"),submit=card.getByRole("button",{name:"Withdraw result"});
  assert.match(await card.innerText(),/Related experiments/);
  await field.fill("  ");assert.ok(await submit.isDisabled());
  await field.fill("  "+reason+"  ");await field.press("Enter");assert.deepEqual(posts,[]);
  const send=()=>width===320?submit.tap():submit.click();
  let question;
  p.once("dialog",d=>{question=d.message();return d.dismiss();});
  await send();
  assert.match(question,/Withdraw result for #10 · Saved method/);
  assert.ok(question.includes("Spanish onboarding")&&question.includes(reason)&&question.includes("Related experiments"));
  assert.deepEqual(posts,[]);
  handlers.learning_action=b=>{
    const row=data.studies[3];
    if(posts.length===1){
      Object.assign(row,{status:"withdrawn",decision:"withdrawn",reason:b.reason,revision:b.revision+1,
        lesson:"",reviewers:[],verified:false,baseline:null,observed:null});
      data.outcomes=[];
      return "drop";
    }
    return {...data,request_id:b.request_id,result:{id:row.id,revision:row.revision}};
  };
  p.on("dialog",d=>d.accept());await send();
  await p.getByText(/No confirmation/).waitFor();
  await p.clock.fastForward(15100);assert.equal(posts.length,1);
  await click('#experiments button:text-is("Retry same request")');
  await p.getByText(/Result withdrawn · #10 · revision 3/).waitFor();
  assert.deepEqual(posts,[posts[0],posts[0]]);
  assert.ok(posts[0].body.request_id);
  assert.deepEqual(posts[0].body,{action:"stop_study",id:10,revision:2,reason,request_id:posts[0].body.request_id});
  await inspect("Saved method");
  assert.match(await card.innerText(),/withdrawn/);
  assert.ok((await card.innerText()).includes(reason));
  assert.doesNotMatch(await card.innerText(),/Withdraw result|Stop experiment|Make the fee visible|Fewer retries/);
  assert.equal(await p.getByText("First cohort",{exact:true}).count(),0);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("Learning · rejected findings differ from early stops, withdrawals and open studies",async t=>{
  const {p,inspect,handlers,posts,response}=await learningPage(t,390,"activity",board=>{
    board.studies=[["kept","adopt"],["revised","revise"],["stopped","reject"],["inconclusive",""],
      ["stopped","stop"],["withdrawn","withdrawn"],["running",""],["review",""]].map(([status,decision],i)=>
        ({...board.studies[0],id:i+1,status,decision,title:"Study "+(i+1)}));
  });
  for(let id=1;id<=8;id++){
    const card=p.locator("#experiments .learn-item").filter({hasText:"#"+id+" · Study "+id});
    assert.equal(await card.locator('summary:has-text("Withdraw result")').count(),Number(id<=4));
    assert.equal(await card.locator('summary:has-text("Stop experiment")').count(),Number(id>=7));
  }
  await inspect("Study 3");
  const card=p.locator("#experiments .learn-item").filter({hasText:"#3 · Study 3"});
  await card.locator('summary:has-text("Withdraw result")').click();
  await card.getByLabel("Reason for withdrawal").fill("Incorrect measurements.");
  p.on("dialog",d=>d.accept());
  // A receipt for an early stop must not confirm withdrawal of a rejected result.
  handlers.learning_action=response;
  await card.getByRole("button",{name:"Withdraw result"}).click();
  await p.getByText(/No confirmation/).waitFor();
  assert.doesNotMatch(await p.innerText("#experiments .learn-message"),/Result withdrawn|Experiment stopped/);
  assert.equal(posts.length,1);
});

test("Learning · stale observation waits for a new review",async t=>{
  const {p,inspect,handlers,posts,click}=await learningPage(t,1180,"activity");
  await inspect("Faster first transfer");await inspect("Add observation");
  await p.fill("#experiments [name=numerator]","0");await p.fill("#experiments [name=denominator]","10");
  await p.fill("#experiments [name=source_ref]","trial-04");
  handlers.learning_action=()=>({error:"record changed",status:409});
  p.once("dialog",d=>d.accept());await click('#experiments button:text-is("Record observation")');
  await p.waitForSelector('#experiments .learn-message:has-text("Refresh and review")');
  assert.ok(await p.isDisabled("#experiments [name=numerator]"));
  assert.ok(await p.isHidden('#experiments button:text-is("Retry same request")'));
  assert.equal(posts.length,1);assert.equal(posts[0].body.cost_micros,null);
});
function grantReceipt(body,members,extra={}){
  return {id:3,revision:1,action:body.operation,actor:body.actor,team:body.team,target:body.target,
    ...(body.managed?{managed:true}:{}),
    evidence:body.evidence,remedy:body.remedy,day_limit:body.day_limit,expires_at:body.expires_at,
    limit_micros:body.limit_micros,max_micros:body.max_micros,status:"active",
    available:true,members,spent_micros:0,held_micros:0,...extra};
}
const grantForm="#permissions form ";
async function chooseGrant(page,actor="dev-1",target="0"){
  await page.inspect("New permission");
  await page.p.selectOption(grantForm+"[name=target]",target);
  await page.p.selectOption(grantForm+"[name=actor]",actor);
  await page.p.fill(grantForm+"[name=evidence]","Verify the sample.");
  await page.p.fill(grantForm+"[name=remedy]","Revert the change.");
}

for(const width of [320,390])test("Retired patch proposal is inert and unsaved service permission stays editable at "+width,async t=>{
  const page=await learningPage(t,width,"settings",data=>{
    data.actions.push("draft_pr");
    data.targets.push({action:"draft_pr",target:"private-patch:synthetic",label:"Old hosted patch",
      minimum_micros:0,initiative:{repo:"examples/app",base:"a".repeat(40)}});
  });
  const {p,posts}=page;
  await chooseGrant(page,"eng","0");
  const item=name=>p.locator(grantForm+"[name="+name+"]"),save=p.locator(grantForm+"button");
  assert.equal(await item("target").locator("option").count(),2);
  assert.equal(await item("private_patch").count(),0);
  assert.ok(await item("team").isHidden());
  const evidence="Preserve the original service receipt.";
  await item("evidence").fill(evidence);
  for(const target of ["#permissions > summary",'[data-view="activity"]']){
    const dialog=p.waitForEvent("dialog").then(async d=>{const message=d.message();await d.dismiss();return message;});
    await p.click(target);
    assert.match(await dialog,/Discard unsaved/);await p.waitForURL("**/#settings");
    assert.ok(await save.isEnabled());assert.equal(await item("evidence").inputValue(),evidence);
  }
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  p.once("dialog",d=>d.accept());await p.click('[data-view="activity"]');
  await p.locator("#activity").waitFor();assert.equal(await item("evidence").count(),0);
  assert.deepEqual(posts,[]);
});

test("Workspace navigation · cancel preserves title, focus and draft, then retry at 390",async t=>{
  const page=await learningPage(t,390,"settings");
  const {p,posts}=page;
  await chooseGrant(page);
  const evidence="Preserve the original service receipt.";
  const input=p.locator(grantForm+"[name=evidence]");
  await input.fill(evidence);
  await p.focus("#workspace-work");
  p.once("dialog",d=>d.dismiss());
  await p.keyboard.press("Enter");await p.waitForURL("**/#settings");
  await p.waitForSelector("#workspace-work:focus");
  assert.equal(await p.title(),"Settings · Syscoin Studio");
  assert.equal(await input.inputValue(),evidence);
  p.once("dialog",d=>d.accept());await p.keyboard.press("Enter");
  await p.waitForSelector("#activity:visible");
  assert.equal(await p.title(),"Work · Syscoin Studio");
  assert.ok(await p.isVisible("#work-back:focus"));
  assert.equal(await input.count(),0);
  assert.deepEqual(posts,[]);
});

test("A role change immediately clears an unsaved permission without a discard prompt",async t=>{
  const page=await learningPage(t,390,"settings");
  const {p,handlers,user,posts}=page;
  await chooseGrant(page);
  const warnings=[];p.on("dialog",d=>{warnings.push(d.message());d.dismiss();});
  handlers.session=()=>({...user,role:"viewer",briefing:false});
  await p.clock.fastForward(5200);
  await p.locator("#account").filter({hasText:"viewer"}).waitFor();
  assert.ok(await p.isHidden("#prefs")&&await p.isHidden("#permissions"));
  assert.equal(await p.locator(grantForm+"[name=evidence]").count(),0);
  assert.deepEqual(warnings,[]);assert.deepEqual(posts,[]);
});

for(const width of [320,1180]){
  test("Learning · historic patch approval stays readable and cannot create new work "+width,async t=>{
    const spec={repo:"examples/app",base:"a".repeat(40),category:"Correctness",goal:"Preserve displayed precision.",
      terms:"Isolated Python tests",used:1,proposals:2,attempts:2,latest:"Case #4 · ready"};
    const page=await learningPage(t,width,"settings",data=>{
      data.actions.push("draft_pr");
      data.targets.push({action:"draft_pr",target:"private-patch:synthetic",label:"Old hosted patch",
        minimum_micros:0,initiative:spec});
      data.grants=[grantReceipt({operation:"draft_pr",actor:"dev-1",team:false,target:"private-patch:synthetic",
        evidence:"Verify",remedy:"Withdraw",day_limit:1,expires_at:now+86400,
        limit_micros:0,max_micros:0},["dev-1"],{available:false,initiative:spec})];
    });
    const {p,data,handlers,posts,response,click,inspect}=page;
    await inspect("#3");
    const history=await p.innerText("#permissions");
    assert.match(history,/1 of 2[\s\S]+Case #4 · ready/);
    assert.match(history,/Preserve displayed precision/);
    assert.match(history,/Target unavailable/);
    await chooseGrant(page);
    assert.equal(await p.locator(grantForm+"[name=target] option").count(),2);
    assert.equal(await p.locator(grantForm+"[name=private_patch]").count(),0);
    handlers.learning_action=b=>{Object.assign(data.grants[0],{status:"revoked",revision:2});return response(b);};
    p.once("dialog",d=>d.accept());await click('#permissions button:text-is("Revoke")');
    await p.getByText(/Permission revoked/).waitFor();
    assert.deepEqual(posts.map(x=>[x.body.action,x.body.id,x.body.revision]),[["revoke",3,1]]);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  });

  test("Learning · exact eligible actor, minimum cost and expiry "+width,async t=>{
    const page=await learningPage(t,width,"settings",data=>{
      data.roster.push({name:"Juno",id:"writer",role:"Writer",rank:"staff",manager_id:"dev-1",simulated:false},
        {name:"Reader",id:"sim",role:"Reader",rank:"staff",manager_id:"coordinator",simulated:true});
      data.service_members=["eng","dev-1","sim"];
      data.targets[0].minimum_micros=400000;
      data.scope="opaque/string + owner=47";
    });
    const {p,handlers,data,posts,click,response}=page;
    await chooseGrant(page,"eng");
    const options=await p.locator(grantForm+"[name=actor] option").evaluateAll(rows=>rows.map(r=>r.value));
    assert.deepEqual(options.sort(),["","dev-1","eng"]);
    const submit=grantForm+"button";
    await p.fill(grantForm+"[name=limit]","1");
    assert.equal(await p.locator(grantForm+"[name=team]").count(),0);
    assert.match(await p.innerText(grantForm),/1 person · eng/);
    await p.fill(grantForm+"[name=max]","0.399999");
    assert.match(await p.innerText(grantForm),/Minimum per action \$0\.40/);
    assert.ok(await p.isDisabled(submit));
    await p.fill(grantForm+"[name=max]","0.4");
    await p.fill(grantForm+"[name=hours]","1");
    assert.ok(await p.isDisabled(submit));
    await p.fill(grantForm+"[name=hours]","2");
    handlers.learning_action=body=>{
      data.grants=[grantReceipt(body,["eng"])];
      data.scope="new token";
      return response(body);
    };
    let prompt;
    p.once("dialog",d=>{prompt=d.message();return d.accept();});await click(submit);
    await p.getByText(/Permission granted/).waitFor();
    assert.equal(posts.length,1);
    assert.equal(posts[0].body.scope,"opaque/string + owner=47");
    assert.equal(posts[0].body.expires_at,now+7200);
    assert.match(prompt,/1 person · eng/);
    assert.ok(prompt.includes(data.targets[0].target));
    assert.equal(posts[0].body.max_micros,400000);
    await page.inspect("#3");
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  });

  test("Learning · delayed receipt retains a later revocation at "+width,async t=>{
    const page=await learningPage(t,width,"settings");
    const {p,handlers,data,posts,click,response}=page;
    await chooseGrant(page);
    let finish,started;
    const active=new Promise(done=>started=done);
    handlers.learning_action=async body=>{
      data.grants=[grantReceipt(body,["dev-1"])];
      data.scope="scope after grant";
      await new Promise(done=>{finish=done;started();});
      return "drop";
    };
    p.on("dialog",d=>d.accept());await click(grantForm+"button");await active;
    assert.ok(await p.isDisabled(grantForm+"button"));
    await p.clock.fastForward(5100);
    assert.equal(posts.length,1);
    finish();
    const retry='#permissions button:text-is("Retry same request")';
    await p.waitForSelector(retry);
    await click('#permissions button:text-is("Refresh")');
    await p.getByText(/Still awaiting confirmation/).waitFor();
    assert.ok(await p.isEnabled(retry));
    handlers.learning_action=b=>{
      data.scope="scope after revoke";
      data.grants[0].status="revoked";data.grants[0].revision=3;
      return response(b);
    };
    await click(retry);
    await p.getByText(/Current state · revoked · revision 3/).waitFor();
    assert.doesNotMatch(await p.innerText("#permissions"),/Permission granted/);
    assert.deepEqual(posts,[posts[0],posts[0]]);
    assert.ok(await p.isHidden(retry));
    await p.clock.fastForward(5100);assert.equal(posts.length,2);
  });
}

for(const action of ["service_read","service_compute","service_write","publish","correct","rpc_rollout"]){
  test("Learning · exact advertised target for "+action,async t=>{
    const service=action.startsWith("service_"),kind=action.slice(8),rpc=action==="rpc_rollout";
    const target=service?"weather:"+action+":"+"a".repeat(64):rpc?"testnet:plan-14":"x:42";
    const label=service?"weather · "+kind+" · 2 operations":rpc?"Testnet RPC primary with standby · revision 14":"x:42 · dev-1";
    const page=await learningPage(t,action==="service_write"?1180:320,"settings",data=>{
      data.actions=[action];
      data.targets=[{action,target,label,minimum_micros:0,operator:service||rpc?undefined:"dev-1"},
        {action:"draft_pr",target:"unavailable",label:"Not offered",minimum_micros:0}];
    });
    const {p,handlers,data,posts,response,click}=page;
    if(!["service_read","service_compute"].includes(action)){
      assert.equal(await p.locator(grantForm).count(),0);
      assert.match(await p.innerText("#permissions"),/No shared services are available/);
      assert.deepEqual(posts,[]);return;
    }
    await chooseGrant(page);
    assert.equal(await p.locator(grantForm+" [name=target] option").count(),2);
    assert.equal((await p.innerText(grantForm)).includes("this category on this connection only"),service);
    const managed=false;
    assert.equal((await p.innerText(grantForm)).includes("managed tasks under the same limits"),managed);
    assert.equal(await p.locator(grantForm+" input[type=checkbox]:visible").count(),0);
    handlers.learning_action=body=>{
      data.grants=[grantReceipt(body,["dev-1"])];
      return response(body);
    };
    let confirmed;
    p.once("dialog",d=>{confirmed=d.message();return d.accept();});
    await click(grantForm+"button");await p.getByText(/Permission granted/).waitFor();
    assert.ok(confirmed.includes(label));
    assert.ok(confirmed.includes(target));
    assert.equal(confirmed.includes("managed tasks under the same limits"),managed);
    assert.equal(posts[0].body.managed,managed?true:undefined);
    assert.equal(posts[0].body.operation,action);
    assert.equal(posts[0].body.target,target);
    assert.equal(posts[0].body.scope,data.scope);
    assert.equal(posts.length,1);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  });
}

test("Learning · opaque target renewal blocks an unresolved retry even with identical labels",async t=>{
  const page=await learningPage(t,390,"settings");
  const {p,handlers,data,posts,click}=page;
  await chooseGrant(page);
  handlers.learning_action=()=>"drop";p.on("dialog",d=>d.accept());
  await click(grantForm+"button");
  const retry='#permissions button:text-is("Retry same request")';
  await p.waitForSelector(retry);
  data.scope="changed but same public label";
  await click('#permissions button:text-is("Refresh")');
  await p.getByText(/team or target changed/).waitFor();
  assert.ok(await p.isDisabled(retry));
  assert.ok(await p.isDisabled(grantForm+"[name=actor]"));
  await click('#permissions button:text-is("Clear retry")');
  await page.inspect("New permission");
  assert.equal(await p.inputValue(grantForm+"[name=actor]"),"");
  assert.equal(posts.length,1);
});

test("Learning · active grant lists original IDs after hiring and remains revocable without target",async t=>{
  const page=await learningPage(t,320,"settings",board=>{
    board.roster.push({id:"new-hire",role:"Writer",name:"River",rank:"staff",manager_id:"eng",simulated:false});
    board.targets=[];
    board.grants=[grantReceipt({operation:"publish",target:"x:42",actor:"eng",team:true,expires_at:now+86400,
      day_limit:5,limit_micros:800000,max_micros:400000,evidence:"Inspection",remedy:"Remove"},
      ["eng","dev-1"],{available:false})];
  });
  const {p,inspect,handlers,data,click,posts,response}=page;
  await inspect("#3");
  assert.match(await p.innerText("#permissions"),/Target unavailable/);
  assert.match(await p.innerText("#permissions"),/2 people · eng, dev-1/);
  assert.doesNotMatch(await p.innerText("#permissions"),/new-hire/);
  handlers.learning_action=b=>{Object.assign(data.grants[0],{status:"revoked",revision:2});return response(b);};
  p.once("dialog",d=>d.accept());
  await click('#permissions button:text-is("Revoke")');
  await p.getByText(/Permission revoked/).waitFor();
  assert.deepEqual(posts[0].body,{action:"revoke",id:3,revision:1,request_id:posts[0].body.request_id});
});

test("Learning · fresh approval after a lost observation keeps one pending request",async t=>{
  const {p,user,inspect,handlers,posts,click,response}=await learningPage(t,390,"activity");
  await inspect("Faster first transfer");await inspect("Add observation");
  await p.fill("#experiments [name=numerator]","2");await p.fill("#experiments [name=denominator]","10");
  await p.fill("#experiments [name=source_ref]","trial-09");
  p.on("dialog",d=>d.accept());
  handlers.learning_action=()=>"drop";
  await click('#experiments button:text-is("Record observation")');
  const retry='#experiments button:text-is("Retry same request")';
  await p.waitForSelector(retry);
  await p.clock.fastForward(302000);
  await p.getByText("Confirm with Google",{exact:true}).first().waitFor();
  assert.ok(await p.isDisabled(retry)&&await p.isDisabled("#experiments [name=numerator]"));
  assert.equal(posts.length,1);
  user.fresh_until=now+900;
  handlers.learning_action=response;
  await p.clock.fastForward(5100);
  await p.waitForFunction(()=>[...document.querySelectorAll("#experiments button")].some(
    b=>b.textContent==="Retry same request"&&!b.disabled));
  assert.equal(posts.length,1);
  await click(retry);await p.getByText(/Observation recorded/).waitFor();
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

test("Learning · approval is cleared on re-review after a hire and does not silently expand",async t=>{
  const page=await learningPage(t,320,"settings");
  const {p,data,click,posts,inspect}=page;
  await chooseGrant(page,"eng");assert.equal(await p.locator(grantForm+"[name=team]").count(),0);
  assert.match(await p.innerText(grantForm),/1 person · eng/);
  data.roster.push({id:"new-hire",name:"River",role:"Tester",rank:"staff",manager_id:"eng",simulated:false});
  data.scope="roster updated";
  await p.clock.fastForward(5100);
  await p.getByText(/team changed/).waitFor();
  assert.ok(await p.isDisabled(grantForm+"button"));
  p.once("dialog",d=>d.accept());await click('#permissions button:text-is("Refresh")');
  await p.getByText(/team changed/).waitFor({state:"hidden"});
  await inspect("New permission");
  assert.equal(await p.inputValue(grantForm+"[name=actor]"),"");
  await p.selectOption(grantForm+"[name=actor]","eng");
  assert.equal(await p.locator(grantForm+"[name=team]").count(),0);
  assert.match(await p.innerText(grantForm),/1 person · eng/);
  assert.equal(await p.locator(grantForm+"[name=actor] option[value=new-hire]").count(),0);
  assert.equal(posts.length,0);
});

test("Learning · observation window and reference checked before confirmation",async t=>{
  const {p,inspect,posts,click}=await learningPage(t,390,"activity",board=>{
    board.studies[0].end=now+8;board.studies[0].direction="down";
  });
  await inspect("Faster first transfer");await inspect("Add observation");
  assert.match(await p.innerText("#experiments"),/Decrease by 5 percentage points/);
  await p.fill("#experiments [name=numerator]","2");await p.fill("#experiments [name=denominator]","10");
  const send='#experiments button:text-is("Record observation")';
  await p.fill("#experiments [name=source_ref]","https://example.invalid");
  assert.ok(await p.isDisabled(send));
  await p.fill("#experiments [name=source_ref]","cohort-5");
  await p.clock.fastForward(10000);
  await click(send);await p.getByText(/Outside the observation window/).waitFor();
  assert.equal(posts.length,0);
});

function projectAccount(extra={}){
  const outcomes={accepted:0,corrections:0,uncertain:0,questions:0,repeated_text:0,
    answered:0,requester_confirmed:0,operations:0,fee_ceiling:0};
  return {provider:"x",revision:1,state:"pending",member_id:"eng",custodian:"Sample Custodian",account_id:"42",
    handle:"StudioMember",subreddit:"",purpose:"education",fee:385000,writable:1,issue:"",outcomes,...extra};
}
for(const width of [320,1180]){
  test("Owner surface · prior social permission can be reviewed and revoked without new publishing "+width,async t=>{
    const {p,open,config,handlers,posts,reads}=await portal(t,{width});
    Object.assign(config,independentConfig,{founder_pending:false});
    const roster=handlers.snapshot().members.map(m=>({...m,simulated:false,independent:true}));
    const data={now,roster,scope:"v1:"+"a".repeat(64),studies:[],actions:[],targets:[],grants:[
      grantReceipt({operation:"social_read",actor:"eng",team:false,target:"x:42",
        evidence:"Provider receipt",remedy:"Disconnect",day_limit:1,expires_at:now+86400,
        limit_micros:385000,max_micros:385000},["eng"],{available:false})]};
    handlers.learning=()=>data;
    const project={accounts:[projectAccount({state:"ready"})],posts:[],questions:[]};
    handlers.resources=()=>({servers:{sequencer:{},explorer:{},faucet:{}},
      providers:{clore:{},runpod:{},agentmail:{},botsinbox:{}},public:project});
    await open("/#settings");await p.click("#resources > summary");
    await p.click("#project-accounts > summary");
    assert.equal(reads.filter(op=>op==="resources").length,1);
    assert.match(await p.innerText("#project-current"),/ready.*x:42/);
    assert.equal(await p.locator("#project-enable").count(),0);
    assert.equal(await p.locator("#project-access").count(),0);
    await p.click("#project-permissions");
    await p.locator("#permissions summary").filter({hasText:"#3"}).click();
    assert.match(await p.innerText("#permissions"),/Provider receipt/);
    assert.equal(await p.locator(grantForm).count(),0);
    handlers.learning_action=b=>{
      assert.equal(b.action,"revoke");assert.equal(b.id,3);assert.equal(b.revision,1);
      Object.assign(data.grants[0],{status:"revoked",revision:2});
      return {...data,result:{id:3,revision:2},request_id:b.request_id};
    };
    p.once("dialog",d=>d.accept());await p.click('#permissions button:text-is("Revoke")');
    await p.getByText(/Permission revoked/).waitFor();
    assert.equal(posts.length,1);assert.equal(posts[0].op,"learning_action");
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  });

  test("Owner surface · uncertain account disconnect requires fresh inventory "+width,async t=>{
    const {p,inventory,handlers,posts}=await resourcesPage(t,{width});
    const account=projectAccount({state:"ready"});
    inventory.public={accounts:[account],posts:[],questions:[]};
    await p.click("#resource-refresh");await p.click("#project-accounts > summary");
    handlers.public=b=>{
      assert.deepEqual(b,{action:"remove",provider:"x",revision:1});
      Object.assign(account,{state:"disconnected",revision:2});return width===320?"drop":
        {...inventory.public,accounts:[projectAccount({state:"ready",account_id:"43"})]};
    };
    p.once("dialog",d=>d.accept());await p.click("#project-remove");
    await p.getByText(/No confirmation. Refresh Resources to check/).waitFor();
    await p.selectOption("#project-service","reddit");await p.selectOption("#project-service","x");
    assert.ok(await p.isDisabled("#project-remove"));
    await p.click("#resource-refresh");
    await p.waitForSelector("#project-current:has-text('disconnected')");
    assert.match(await p.innerText("#project-current"),/x:42/);
    assert.ok(await p.isHidden("#project-remove"));assert.equal(posts.length,1);
    assert.ok(await p.isHidden("#project-result"));
  });

  test("Owner surface · community final cost is one aggregate receipt "+width,async t=>{
    const {p,handlers,posts,data,inspect}=await learningPage(t,width,"activity",board=>{
      const study=board.studies[0];
      Object.assign(study,{status:"review",source:"community",end:now-1,budget_micros:1230000});
      for(const skip of [{budget_micros:null},{simulated:true},{spend_micros:0},{end:now+600},{status:"running"}])
        board.studies.push({...study,id:board.studies.length+11,title:"No final cost",...skip});
    });
    await inspect("Faster first transfer");await inspect("Record final cost");
    const form="#experiments form:has([name=cost]) ";
    assert.equal(await p.locator(form+"input[name=cost]").count(),1);
    assert.equal(await p.inputValue(form+"[name=cost]"),"");
    await p.fill(form+"[name=source_ref]","cohort-07");
    assert.ok(await p.isDisabled(form+"button"));
    const over=width===320,amount=over?1230001:0;
    await p.fill(form+"[name=cost]",over?"1.230001":"0");
    p.once("dialog",d=>d.dismiss());await p.click(form+"button");assert.equal(posts.length,0);
    let prompt;
    p.on("dialog",d=>{prompt=d.message();return d.accept();});
    handlers.learning_action=b=>{
      if(posts.length===1){
        Object.assign(data.studies[0],{revision:over?4:3,status:over?"stopped":"review",spend_micros:amount});
        return "drop";
      }
      return {...data,request_id:b.request_id,result:{id:7,revision:data.studies[0].revision}};
    };
    await p.click(form+"button");await p.getByText(/No confirmation/).waitFor();
    assert.match(prompt,/resets reviews/);assert.equal(prompt.includes("exceeds the budget"),over);
    await p.click('#experiments button:text-is("Retry same request")');
    await p.getByText(/Final cost recorded/).waitFor();
    assert.deepEqual(posts,[posts[0],posts[0]]);
    assert.deepEqual(posts[0].body,{action:"observe",id:7,revision:2,source_ref:"cohort-07",
      cost_micros:amount,request_id:posts[0].body.request_id});
    assert.equal(await p.locator(form+"input[name=cost]").count(),0);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  });
}

for(const width of [320,1180])test("Owner surface · separate project channel receipts "+width,async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width});
  const base={provider:"mastodon",destination:"bot.example",handle:"SyscoinGuide",account_state:"ready",account_id:"42",revision:1,
    operator:"marketing",reviewer:"coordinator",mode:"reply",author:"community"};
  inventory.public={accounts:[],posts:[],questions:[],channels:[
    {...base,id:4,state:"unknown"},
    {...base,id:3,state:"verified",counters:{replies_count:2,reblogs_count:0}},
    {...base,id:2,state:"accepted"},
    {...base,id:1,state:"verified",provider:"folder",destination:"Local folder 1234",mode:"media",
      remote:"770559625447353811218567920499489431645",media:"804",counters:{}}
  ]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  const receipts=p.locator("#project-receipts");
  for(const summary of await receipts.locator("summary").all())await summary.click();
  const lines=await receipts.innerText();
  assert.match(lines,/reply #4 · unknown/);
  assert.match(lines,/bot.example · Account 42 · v1/);
  assert.match(lines,/Check the original account with the custodian/);
  assert.match(lines,/reply #3 · status verified/);
  assert.match(lines,/replies count 2 · reblogs count 0/);
  assert.match(lines,/Awaiting an independent read/);
  assert.match(lines,/media #1 · local file verified/);
  assert.match(lines,/No audience counters available/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(posts.length,0);
});

for(const width of [320,1180])test("Owner surface · unconfirmed Reddit post keeps its reviewed destination "+width,async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width});
  const account=projectAccount({provider:"reddit",account_id:"acct1",state:"ready",subreddit:"syscoinhelp"});
  const post={id:10,provider:"reddit",account_id:"acct1",subreddit:"syscoin",state:"unknown",digest:"pending",
    text:"Check the guide.",stage:"guide",candidate:"",author:"eng",reviewer:"coordinator",samples:[]};
  inventory.public={accounts:[account],posts:[post],questions:[]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  await p.selectOption("#project-service","reddit");
  await p.click("#project-receipts summary:has-text('Post #10')");
  const receipts=p.locator("#project-receipts");
  await receipts.getByText(/Check the original post with the custodian. Do not repost./).waitFor();
  assert.equal(await receipts.getByText("Check native post ID").count(),0);
  await receipts.getByText(/Destination r\/syscoin · By/).waitFor();
  account.subreddit="DifferentTopic";account.revision++;
  await p.click("#resource-refresh");
  await p.waitForSelector("#project-current:has-text('r/DifferentTopic')");
  await receipts.getByText(/Check the original post with the custodian. Do not repost./).waitFor();
  assert.equal(await receipts.getByText("Check native post ID").count(),0);
  await receipts.getByText(/Destination r\/syscoin · By/).waitFor();
  assert.doesNotMatch(await receipts.innerText(),/DifferentTopic/);
  assert.equal(posts.length,0);
});

for(const width of [320,1180])test("Owner surface · X historical observations never schedule another read "+width,async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width});
  const note="No central retry is scheduled. The agent manages its own observations.";
  const post={id:10,provider:"x",account_id:"42",state:"sent",text:"Check the guide.",stage:"guide",
    digest:"sent",author:"eng",reviewer:"coordinator",samples:[],url:"https://x.com/StudioMember/status/111",
    issue:"Public counters temporarily unavailable.",measurement:{state:"missing",next_at:null,recorded:0,missing:2,
      note:"Earlier observation remains unconfirmed. "+note}};
  inventory.public={accounts:[projectAccount({state:"ready"})],posts:[post],questions:[]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  const list=p.locator("#project-receipts");
  await list.getByText("Post #10 · provider accepted").click();
  await list.getByText(/0\/2 observations.*unconfirmed.*No central retry/).waitFor();
  assert.equal(await list.locator("button").count(),0);
  post.measurement.note="Observation missing. "+note;
  await p.click("#resource-refresh");
  await list.getByText(/Observation missing.*No central retry/).waitFor();
  assert.doesNotMatch(await list.innerText(),/Next read from|impression count 0/);
  post.measurement={...post.measurement,recorded:1,missing:1};
  post.issue="";
  post.samples=[{at:now,counters:{impression_count:82,reply_count:0}}];
  await p.click("#resource-refresh");
  await list.getByText(/1\/2 observations.*No central retry/).waitFor();
  await list.getByText(/impression count 82.*reply count 0/).waitFor();
  post.measurement={state:"complete",recorded:2,missing:0,next_at:null,note:"Both observations recorded."};
  post.samples.push({at:now-86400,counters:{impression_count:10}});
  await p.click("#resource-refresh");await list.getByText(/2\/2 observations.*Both observations recorded/).waitFor();
  assert.equal(posts.length,0);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("Owner surface · old account receipts and unconfirmed IDs stay distinct",async t=>{
  const {p,inventory,user,handlers,posts}=await resourcesPage(t,{width:390});
  const post={id:71,provider:"x",account_id:"42",state:"unknown",text:"Source checked.",stage:"guide",digest:"old",
    candidate:"",author:"eng",reviewer:"coordinator",samples:[]};
  const project=inventory.public={operators:["eng"],accounts:[projectAccount({state:"ready"})],
    posts:[post,{...post,id:70,account_id:"41",digest:"earlier"}],
    questions:[{case_id:7,provider:"x",account_id:"41",revision:1,status:"unanswered",url:"https://x.com/i/web/status/7"}]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  await p.click("#project-receipts summary:has-text('Post #70')");
  assert.match(await p.innerText("#project-receipts"),/Question #7 · unanswered · Previous account 41/);
  assert.ok(await p.isHidden("#project-receipts button:has-text('Check native post ID')"));
  await p.click("#project-receipts summary:has-text('Post #71')");
  await p.locator("#project-receipts details[data-ref='Post #71']").getByText(/Check the original post with the custodian/).waitFor();
  assert.ok(await p.isHidden("#project-receipts button:has-text('Check native post ID')"));
  assert.equal(posts.length,0);
  user.fresh_until=now-1;
  await p.clock.fastForward(5100);await p.waitForSelector("#project-remove:disabled");
  await p.selectOption("#project-service","reddit");await p.selectOption("#project-service","x");
  assert.ok(await p.isDisabled("#project-remove"));
  assert.equal(posts.length,0);
});

test("A background server poll cannot clear an unconfirmed reply warning",async t=>{
  const {p,inventory,posts,reads,handlers}=await resourcesPage(t,{width:390});
  inventory.servers.sequencer.configured=true;
  const q={case_id:16,provider:"x",revision:2,account_id:"42",status:"drafted",draft:"A local answer.",
    citation:"https://syscoin.org/learn",url:"https://x.com/i/web/status/550"};
  inventory.public={accounts:[projectAccount({state:"ready"})],posts:[],questions:[q]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  await p.click("#project-receipts summary");
  const responses=["https://x.com/i/web/status/551",q.draft];
  p.on("dialog",d=>d.accept(responses.shift()));
  handlers.public=()=>"drop";
  const receipts=p.locator("#project-receipts"),warning=p.getByText(/No confirmation. Refresh Resources to check/);
  await receipts.getByText("Check my published answer").click();await warning.waitFor();
  const count=()=>reads.filter(op=>op==="resources").length,before=count();
  await p.clock.fastForward(31000);
  await p.waitForSelector("#resource-refresh:enabled");
  assert.equal(count(),before+1);
  assert.ok(await warning.isVisible());
  assert.ok(await receipts.getByText("Save local answer").isDisabled());
  Object.assign(q,{status:"answered",reply_url:"https://x.com/i/web/status/551",revision:3});
  await p.click("#resource-refresh");
  await receipts.getByText(/Question #16 · reply checked/).waitFor();
  assert.ok(await warning.isHidden());
  assert.equal(posts.length,1);
});

test("A held public question warns the custodian even while collapsed",async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width:320});
  const q={case_id:12,provider:"x",revision:2,account_id:"42",status:"drafted",held:true,
    url:"https://x.com/i/web/status/10"};
  inventory.public={accounts:[projectAccount({state:"ready"})],posts:[],questions:[q]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  const heading=p.locator("#project-receipts summary");
  assert.match(await heading.innerText(),/Question #12 · on hold · do not reply/);
  await heading.click();
  assert.equal(await p.locator("#project-receipts button").count(),0);
  assert.deepEqual(posts,[]);
});

test("Owner surface · public reply comparison needs independent requester confirmation",async t=>{
  const {p,inventory,posts,handlers}=await resourcesPage(t,{width:320});
  const q={case_id:12,provider:"x",revision:2,account_id:"42",status:"drafted",draft:"See the guide.",citation:"https://syscoin.org/learn",
    url:"https://x.com/i/web/status/10"};
  const project=inventory.public={accounts:[projectAccount({state:"ready"})],posts:[],questions:[q]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  await p.click("#project-receipts summary");
  const answers=["https://x.com/i/web/status/103","Other reply.","https://x.com/i/web/status/103",q.draft,
    "https://x.com/i/web/status/104"];
  p.on("dialog",d=>d.accept(answers.shift()));
  handlers.public=b=>{
    assert.ok(b.approved);
    assert.equal(b.case_id,q.case_id);assert.equal(b.revision,q.revision);
    if(b.action==="verify_answer"){
      q.status=b.observed===q.draft?"answered":"uncertain";
      if(q.status==="answered")q.reply_url=b.reply_url;
      q.revision++;
    }else{
      assert.equal(b.action,"confirm");q.confirmed=now;q.evidence=b.evidence;
    }
    return project;
  };
  const compare='#project-receipts button:has-text("Check my published answer")';
  await p.click(compare);await p.getByText(/Answer differs/).waitFor();
  assert.ok(await p.isHidden("#project-receipts button:has-text('Record requester confirmation')"));
  await p.click(compare);await p.getByText(/Requester confirmation is separate/).waitFor();
  await p.click("#project-receipts button:has-text('Record requester confirmation')");
  await p.getByText(/Requester confirmation recorded/).waitFor();
  assert.match(await p.innerText("#project-receipts"),/Question #12 · requester confirmed/);
  assert.deepEqual(posts.map(p=>p.body.action),["verify_answer","verify_answer","confirm"]);
});

for(const width of [320,390,1180])for(const delayed of [false,true])
test("Owner surface · Resources cannot replace a checked reply with a draft "+width+(delayed?" after timeout":""),async t=>{
  const {p,inventory,posts,reads,handlers}=await resourcesPage(t,{width});
  inventory.servers.sequencer.configured=true;
  const q={case_id:12,provider:"x",account_id:"42",revision:2,status:"drafted",draft:"See the guide.",
    citation:"https://syscoin.org/learn",url:"https://x.com/i/web/status/10",drafter:"eng"};
  const project=inventory.public={accounts:[projectAccount({state:"ready"})],posts:[],questions:[q]};
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  await p.click("#project-receipts summary");
  const started=Promise.withResolvers(),receipt=Promise.withResolvers();
  const link="https://x.com/i/web/status/103",answers=[link,q.draft];
  p.on("dialog",d=>d.accept(answers.shift()));
  handlers.public=async b=>{
    assert.equal(b.revision,q.revision);
    if(b.action==="verify_answer"){
      started.resolve();await receipt.promise;
      Object.assign(q,{status:"answered",reply_url:link,original_reply:link,revision:q.revision+1});
    }else{
      assert.equal(b.action,"draft_answer");
      assert.equal(!!b.correcting,q.status==="answered");
      Object.assign(q,{status:"drafted",draft:b.draft,reply_url:null,revision:q.revision+(b.correcting?2:1),drafter:null});
    }
    return project;
  };
  const refresh=p.locator("#resource-refresh"),receipts=p.locator("#project-receipts");
  const count=()=>reads.filter(op=>op==="resources").length,before=count();
  // Cross the 30s server poll with a live verification inside its 18s request deadline.
  if(!delayed)await p.clock.fastForward(21000);
  await receipts.getByText("Check my published answer").click();await started.promise;
  assert.ok(await refresh.isDisabled());
  await refresh.evaluate(b=>b.click());await p.clock.fastForward(delayed?19500:10500);
  assert.equal(count(),before);assert.equal(posts.length,1);
  if(delayed){
    // Fast-forwarding the page clock does not advance native AbortSignal.timeout in every browser.
    await p.getByText(/No confirmation. Refresh Resources/).waitFor({timeout:24000});
    assert.ok(await receipts.getByText("Save local answer").isDisabled());
    receipt.resolve();
    await p.waitForSelector("#resource-refresh:enabled");
    assert.equal(q.status,"answered");
    assert.ok(await receipts.getByText("Check my published answer").isDisabled());
  }else{
    assert.ok(await refresh.isDisabled());
    receipt.resolve();await p.getByText(/Reply checked against/).waitFor();
  }
  await refresh.click();await p.waitForSelector("#resource-refresh:enabled");
  assert.equal(count(),before+1);assert.match(await receipts.innerText(),/Question #12 · reply checked/);
  for(const label of ["Draft a correction","Save local answer"]){
    answers.push(q.draft+" Updated.",q.citation);
    await receipts.getByText(label,{exact:true}).click();
    await p.locator("#project-result").filter({hasText:/Draft saved locally. Edit the original reply only/}).waitFor();
    assert.match(await receipts.innerText(),/Edit the original reply only. Do not post another/);
  }
  assert.deepEqual(posts.map(p=>p.body.action),["verify_answer","draft_answer","draft_answer"]);
});

for(const width of [320,1180])test("Paired cohort review distinguishes missing denominators and unknown cost "+width,async t=>{
  const count=n=>({numerator:n,denominator:6,missing:0});
  const {p,inspect,posts}=await learningPage(t,width,"activity",board=>{
    Object.assign(board.studies[3],{source:"community",metric:"return_7d",minimum:5,baseline:count(1),
      observed:count(3),spend_micros:0,comparison:{baseline_study:4,differences:["tutorial text","tools"],
        baseline:{attempts:6,onboarding_completion:count(2),repeat_questions:null,return_7d:count(1),cost_micros:null},
        observed:{attempts:6,onboarding_completion:{numerator:5,denominator:5,missing:1},
          repeat_questions:count(0),return_7d:count(3),cost_micros:0}}});
  });
  await inspect("Saved method");
  const text=await p.innerText("#experiments");
  for(const value of ["Baseline study #4","6 → 6","2 of 6 (33.33%) → 5 of 5 · 1 missing · inconclusive",
      "Reopened questions","Inconclusive → 0 of 6 (0%)",
      "1 of 6 (16.67%) → 3 of 6 (50%)","Unknown → $0.00","tutorial text, tools","cannot isolate their effects"])
    assert.ok(text.includes(value),value);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(posts.length,0);
});

test("Owner sees only paired optional reading results, separate from overall participation",async t=>{
  const {p,inspect,posts}=await learningPage(t,320,"activity",board=>{
    Object.assign(board.studies[3],{source:"community",method_version:2,metric:"return_7d",exposure:{
      status:"observed",revision:3,metric:"return_7d",kind:"es-zksys",confirmed:6,denominator:5,numerator:2,
      prior:{study:12,method_version:2,denominator:7,numerator:5},rpc:{head:1841,checked_at:now-60}}});
  });
  await inspect("Saved method");
  const text=await p.innerText("#experiments");
  assert.match(text,/Tutorial v3/);assert.match(text,/2 of 5 readers who started returned in week two/);
  assert.match(text,/Earlier experiment #12 · method v2 · 5 of 7/);
  assert.match(text,/zkSYS testnet block 1841/);assert.match(text,/cannot establish cause/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(posts.length,0);
});

test("Owner surface · saved methods and provider outcomes stay separate from simulations",async t=>{
  const {p,inspect,posts}=await learningPage(t,320,"activity",board=>{
    Object.assign(board.studies[0],{baseline_source:"previous_study",evidence_verified:true,method_version:4,
      method_use:"observed",reused_from:22,spend_micros:1,cost_per_success_micros:0});
    Object.assign(board.studies[2],{evidence_verified:true,method_version:4,method_use:"observed",reused_from:22});
  });
  await inspect("Faster first transfer");await inspect("First cohort");
  const report=await p.innerText("#experiments");
  assert.match(report,/previous study/);assert.match(report,/Experiment #22/);
  assert.match(report,/Less than \$0.000001/);
  assert.ok(report.indexOf("Outcomes")<report.indexOf("Past experiments"));
  await inspect("Sample exercise");
  const sample=await p.locator("#experiments .learn-item").filter({hasText:"Sample exercise"}).first().innerText();
  assert.doesNotMatch(sample,/Artifact|Method|Experiment #22/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(posts.length,0);
});

async function mailPage(t,width,setup=()=>{}){
  return learningPage(t,width,"settings",board=>{
    board.mail={contacts:[],items:[],inquiries:[]};
    board.targets=[];
    setup(board);
  });
}
function mailResult(board,b,id,status){
  return {...board,request_id:b.request_id,result:{id,status}};
}

test("Correspondence · only queued or checking work can be cancelled, even on replay",async t=>{
  const states=["queued","checking","sending","accepted","unknown","failed","cancelled"];
  const {p,data,inspect,posts,handlers,click}=await mailPage(t,320,board=>{
    board.targets=[];
    board.mail.items=states.map((status,i)=>({id:i+1,actor:"dev-1",action:i===1?"meeting":"email_reply",
      created:now-60,finished:i>2?now-1:null,receipt:i===3?"sample-receipt":"",max_micros:1000,issue:"",status}));
  });
  await inspect("Historical email contacts");
  for(let i=1;i<=states.length;i++)await inspect("Email #"+i);
  const cancel='#correspondence button:text-is("Cancel unsent email")';
  assert.equal(await p.locator(cancel).count(),2);
  assert.match(await p.innerText("#correspondence"),/Calendar reply/);
  assert.match(await p.innerText("#correspondence"),/delivery unconfirmed/);
  handlers.learning_action=b=>{
    data.mail.items[0].status="cancelled";
    return mailResult(data,b,posts.length===1?2:1,"cancelled");
  };
  p.on("dialog",d=>d.accept());await click(cancel);await p.getByText(/No confirmation/).waitFor();
  assert.ok(await p.locator(cancel).last().isDisabled());
  await click('#permissions button:text-is("Retry same request")');
  await p.getByText(/Email #1 cancelled before sending/).waitFor();
  assert.deepEqual(posts,[posts[0],posts[0]]);
  assert.deepEqual(posts[0].body,{action:"mail_cancel",id:1,request_id:posts[0].body.request_id});
});

test("Correspondence · historical consent withdrawal recovers only the exact original receipt",async t=>{
  const {p,data,inspect,posts,handlers,click}=await mailPage(t,320,board=>{
    board.mail.contacts=[{id:9,actor:"eng",name:"Former contact",address:"former@example.invalid",
      purpose:"Prior consent",source:4,confirmed_at:now-60,expires_at:now+60,withdrawn:null,status:"unavailable"}];
  });
  await inspect("Historical email contacts");await inspect("Former contact");
  const withdraw='#correspondence button:text-is("Withdraw consent")';
  assert.equal(await p.locator(withdraw).count(),1);
  assert.equal(await p.locator("#correspondence form").count(),0);
  handlers.learning_action=b=>{
    data.mail.contacts[0].status="withdrawn";data.mail.contacts[0].withdrawn=now;
    return mailResult(data,b,posts.length===1?99:9,"withdrawn");
  };
  p.on("dialog",d=>d.accept());await click(withdraw);await p.getByText(/No confirmation/).waitFor();
  assert.ok(await p.locator(withdraw).isDisabled());
  await click('#permissions button:text-is("Retry same request")');
  await p.getByText(/Consent withdrawn for contact #9/).waitFor();
  assert.deepEqual(posts,[posts[0],posts[0]]);
  assert.deepEqual(posts[0].body,{action:"mail_withdraw",id:9,request_id:posts[0].body.request_id});
  assert.equal(await p.locator(withdraw).count(),0);
});

async function custodianPage(t,width){
  const {p,inventory,posts,handlers}=await resourcesPage(t,{width});
  const hash=bytes=>require("node:crypto").createHash("sha256").update(bytes).digest("hex");
  const svg='<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><text x="20" y="70">Paso uno</text></svg>';
  const packet={language:"es",pin:"b".repeat(64),svg,vtt:"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nPaso uno\n",
    duration_ms:1000,frames:[{svg,start_ms:0,end_ms:1000}]};
  const m={work_id:11,version:3,review_id:8,review:"manager",language:"es",rights:"original",
    pin:packet.pin,svg_sha256:hash(svg),vtt_sha256:hash(packet.vtt),panels_sha256:hash(JSON.stringify(packet.frames)),
    current:true,available:true};
  const row={id:45,account_id:"42",provider:"x",digest:"e".repeat(64),text:"Guide · Syscoin automated project update",
    author:"eng",reviewer:"coordinator",samples:[],media:m,state:"handoff"};
  const project=inventory.public={operators:["eng"],accounts:[projectAccount({state:"ready"})],posts:[row],questions:[]};
  handlers.public=b=>{
    assert.equal(b.post_id,45);assert.equal(b.digest,row.digest);assert.ok(b.approved);
    if(b.action==="media_export")return packet;
    if(b.action==="media_file"){assert.equal(b.previous,m.file_sha256||"");m.file_sha256=b.sha256;m.format=b.format;}
    else if(b.action==="media_confirm"){
      assert.equal(b.sha256,m.file_sha256);assert.equal(b.format,m.format);
      row.state="attested";row.remote=b.remote;m.attested=now;m.available=false;
    }else{
      assert.equal(b.action,"media_withdraw");m.withdrawn=now;m.current=false;m.available=false;
    }
    return project;
  };
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  await p.click("#project-receipts summary:has-text('Post #45')");
  return {p,m,packet,handlers,posts,hash};
}
for(const width of [320,1180])test("Custodian handoff · exact captions, animation and reported ID "+width,async t=>{
  const {p,m,packet,posts,hash}=await custodianPage(t,width);
  const get=async name=>{
    const ready=p.waitForEvent("download");
    await p.getByRole("button",{name}).click();
    const file=await ready;
    return downloadBytes(file);
  };
  assert.equal((await get("Download Subtitles (VTT)")).toString(),packet.vtt);
  assert.equal(await p.getByText("Record custodian report").count(),0);
  assert.equal((await get("Download Animated SVG")).toString(),packet.svg);
  assert.equal(m.file_sha256,m.svg_sha256);
  if(await p.evaluate(async()=>window.VideoEncoder&&
      (await VideoEncoder.isConfigSupported({codec:"vp8",width:1280,height:720,framerate:10,bitrate:1600000})).supported)){
    const video=await get("Download WebM");
    assert.equal(video.subarray(0,4).toString("hex"),"1a45dfa3");
    assert.equal(m.file_sha256,hash(video));
    await p.getByText(/Browser-reported WebM/).waitFor();
    t.diagnostic("Local VP8 WebM and exact file hash checked");
  }
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  p.once("dialog",d=>d.accept("987"));
  await p.getByText("Record custodian report").click();
  await p.getByText(/custodian report · unverified/).waitFor();
  assert.equal(await p.getByText("Download Animated SVG").count(),0);
  p.once("dialog",d=>d.accept());
  await p.getByText("Withdraw handoff").click();
  await p.getByText(/Do not use this revision/).waitFor();
  assert.equal(posts.filter(r=>r.body.action==="media_confirm").length,1);
  assert.ok(posts.every(r=>r.op==="public"&&r.body.action.startsWith("media_")));
});
test("Custodian handoff · changed permission after rendering blocks file release",async t=>{
  const {p,handlers,posts}=await custodianPage(t,390);
  const first=handlers.public,files=[];
  p.on("download",f=>files.push(f));
  handlers.public=b=>b.action==="media_file"?{status:409,error:"Grant changed."}:first(b);
  await p.getByText("Download Animated SVG").click();
  await p.getByText(/File unconfirmed/).waitFor();
  assert.deepEqual(posts.map(r=>r.body.action),["media_export","media_file"]);
  assert.ok(await p.getByText("Download Animated SVG").isDisabled());
  assert.deepEqual(files,[]);
});

for(const width of [320,1180])test("Older public questions retain the original reply for correction at "+width,async t=>{
  const {p,inventory,posts,handlers}=await resourcesPage(t,{width});
  const recent={case_id:17,provider:"x",account_id:"42",status:"unanswered",url:"https://x.com/i/web/status/17"};
  const old={...recent,case_id:1,status:"answered",revision:3,url:"https://x.com/i/web/status/1",draft:"The first answer.",
    citation:"https://syscoin.org/learn",reply_url:"https://x.com/i/web/status/21",confirmed:now,evidence:"https://x.com/i/web/status/22"};
  const project=inventory.public={accounts:[projectAccount({state:"ready"})],posts:[],questions:[recent],question_pages:{x:2}};
  handlers.public=data=>{
    if(data.action==="questions"){
      assert.deepEqual(data,{action:"questions",provider:"x",page:data.page});
      return {questions:[data.page===2?old:recent],question_pages:{x:2}};
    }
    assert.deepEqual(data,{action:"draft_answer",case_id:1,revision:3,correcting:true,draft:"Revised answer.",evidence:old.citation});
    project.questions=[{...old,status:"drafted",revision:5,draft:data.draft,original_reply:old.reply_url,
      confirmed:null,evidence:"",reply_url:null},recent];
    return project;
  };
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  const receipts=p.locator("#project-receipts");
  await receipts.getByText("Older questions").click();
  await receipts.getByText("Newer questions").click();
  await receipts.getByText("Older questions").click();
  await receipts.getByText("Question #1 · requester confirmed").click();
  assert.equal(await receipts.getByText("Observed reply").getAttribute("href"),old.reply_url);
  const answers=["Revised answer.",old.citation];
  p.on("dialog",dialog=>dialog.accept(answers.shift()));
  await receipts.getByText("Draft a correction").click();
  await receipts.getByText("Revised answer.").waitFor();
  assert.equal(await receipts.getByText(/Edit the original reply only/).getAttribute("href"),old.reply_url);
  assert.deepEqual(posts.map(r=>r.body.action),["questions","questions","questions","draft_answer"]);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

for(const width of [320,1180])test("Question paging restarts visibly when a new arrival shifts a confirmed answer at "+width,async t=>{
  const {p,inventory,posts,handlers}=await resourcesPage(t,{width});
  const question=id=>({case_id:id,provider:"x",account_id:"42",status:"unanswered",url:"https://x.com/i/web/status/"+id});
  const rows=Array.from({length:32},(_,i)=>question(i+2));
  rows.splice(15,0,{...question(1),status:"answered",revision:3,draft:"The first answer.",citation:"https://syscoin.org/learn",
    reply_url:"https://x.com/i/web/status/71",confirmed:now,evidence:"https://x.com/i/web/status/72"});
  const page=n=>({questions:rows.slice((n-1)*16,n*16),question_pages:{x:3},question_versions:{x:String(rows.length)}});
  inventory.public={accounts:[projectAccount({state:"ready"})],posts:[],...page(1)};
  handlers.public=data=>page(data.page);
  await p.click("#resource-refresh");await p.click("#project-accounts > summary");
  const receipts=p.locator("#project-receipts"),notice=p.locator("#project-result");
  const go=async(direction,n)=>{
    await receipts.getByText(direction+" questions").click();
    await receipts.getByText("Questions · "+n+" of 3").waitFor();
  };
  await go("Older",2);await go("Older",3);await go("Newer",2);
  assert.equal(await notice.textContent(),"");
  rows.unshift(question(34));
  await go("Newer",1);
  assert.match(await notice.textContent(),/Questions changed.*page 1/);
  await go("Older",2);
  assert.equal(await notice.textContent(),"");
  await receipts.getByText("Question #1 · requester confirmed").click();
  assert.equal(await receipts.getByText("Observed reply").getAttribute("href"),rows[16].reply_url);
  rows.unshift(question(35));
  await go("Older",1);
  assert.match(await notice.textContent(),/Questions changed.*page 1/);
  await receipts.getByText("Question #35 · unanswered").waitFor();
  assert.deepEqual(posts.map(r=>r.body),[2,3,2,1,2,3,1].map(page=>({action:"questions",provider:"x",page})));
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

function memberChoices(member,revision=0,voice="",recall=6){
  return {member,revision,voice,recall,default_voice:member==="eng"?"marin":"shimmer",
    voices:["marin","shimmer","ash","cedar"]};
}
async function guidanceChat(t,width){
  const page=await portal(t,{width}),{p,open,handlers}=page;
  const scope={current:{member:"eng",assignment:"assignment-1",revision:0,text:""}};
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>{const data=snapshot();data.members[1].independent=true;return data;};
  handlers.messages=member=>({member,role_brief:scope.current,
    preferences:memberChoices(member), // old server field must not restore operator controls
    items:[{id:4,member_id:member,body:"Note from "+member,created_at:now}]});
  handlers["role-brief"]=b=>({role_brief:scope.current={...b,revision:b.revision+1}});
  await open();await p.click("#branches button");await p.waitForSelector("#messages article");
  assert.ok(await p.isHidden("#role-brief"));
  await p.click("#profile-toggle");await p.click("#member-guidance summary");
  return {...page,scope};
}
for(const width of [320,1180])test("Role guidance · save and clear leave a quoted draft and the operator's choices intact "+width,async t=>{
  const {p,scope,posts}=await guidanceChat(t,width);
  const old=scope.current;
  assert.equal(await p.locator("#member-preferences,#member-voice,#member-recall").count(),0);
  assert.ok(await p.isDisabled("#role-save"));
  await p.click("#messages .reply-action");await p.fill("#draft","This stays here.");
  await p.fill("#role-brief","  Check who is waiting.  ");
  await p.clock.fastForward(3800);
  assert.equal(await p.inputValue("#role-brief"),"  Check who is waiting.  ");
  assert.equal(posts.length,0);
  await p.click("#role-save");await p.waitForSelector("#role-note:text-is('Saved.')");
  assert.ok(await p.isDisabled("#role-save"));
  assert.equal(await p.inputValue("#role-brief"),"Check who is waiting.");
  await p.fill("#role-brief","");await p.click("#role-save:text-is('Clear guidance')");
  await p.waitForSelector("#role-note:text-is('Guidance cleared.')");
  assert.deepEqual(posts,[{op:"role-brief",body:{...old,text:"Check who is waiting."}},
    {op:"role-brief",body:{...old,revision:1}}]);
  assert.equal(await p.inputValue("#draft"),"This stays here.");
  assert.match(await p.innerText("#quote"),/Note from eng/);
  assert.ok(await p.locator("#person-more").evaluate(b=>b.scrollWidth<=b.clientWidth));
});
for(const commit of [false,true])test("Role guidance · lost save response "+(commit?"after":"before")+" write",async t=>{
  const {p,handlers,posts,scope}=await guidanceChat(t,390);
  const save=handlers["role-brief"];
  handlers["role-brief"]=body=>{if(commit)save(body);return "drop";};
  await p.fill("#role-brief","Ask once.");await p.click("#role-save");
  await p.waitForSelector("#role-note:has-text('unconfirmed')");
  await p.clock.fastForward(4100);
  if(commit){
    await p.waitForSelector("#role-note:text-is('Saved.')");
    assert.ok(await p.isDisabled("#role-save"));
    assert.equal(posts.length,1);
  }else{
    assert.equal(posts.length,1);
    assert.equal(await p.inputValue("#role-brief"),"Ask once.");
    handlers["role-brief"]=save;
    await p.click("#role-save");await p.waitForSelector("#role-note:text-is('Saved.')");
    assert.deepEqual(posts[0],posts[1]);
  }
  assert.equal(scope.current.revision,1);
});
test("Role guidance · new edits survive a delayed response and an older read",async t=>{
  const {p,handlers,posts}=await guidanceChat(t,390);
  const ack=Promise.withResolvers(),sent=Promise.withResolvers();
  handlers["role-brief"]=body=>{sent.resolve(body);return ack.promise;};
  await p.fill("#role-brief","First.");await p.click("#role-save");
  const first=await sent.promise;
  await p.fill("#role-brief","Ask the team.");
  await p.locator("#role-brief").evaluate(el=>el.setSelectionRange(4,7,"backward"));
  assert.ok(await p.isDisabled("#role-save"));
  ack.resolve({role_brief:{...first,revision:1}});
  await p.waitForSelector("#role-note:has-text('Earlier draft saved')");
  await p.clock.fastForward(4100);await p.keyboard.type("our");
  assert.equal(await p.inputValue("#role-brief"),"Ask our team.");
  await p.click("#role-reset");
  assert.equal(await p.inputValue("#role-brief"),"First.");
  assert.equal(posts.length,1);
});
test("Role guidance · compare a concurrent edit before replacing it, discard on reassignment",async t=>{
  const {p,handlers,scope,posts}=await guidanceChat(t,320);
  const save=handlers["role-brief"];
  await p.fill("#role-brief","Mine");
  handlers["role-brief"]=()=>{scope.current={...scope.current,revision:1,text:"Current."};
    return {status:409,error:"Changed."};};
  await p.click("#role-save");await p.waitForSelector("#role-note:has-text('changed')");
  await p.clock.fastForward(4100);
  await p.waitForSelector("#role-current:text-is('Current.')");
  assert.equal(await p.inputValue("#role-brief"),"Mine");
  assert.ok(await p.isDisabled("#role-save"));
  await p.click("#role-keep");
  handlers["role-brief"]=save;
  await p.click("#role-save");await p.waitForSelector("#role-note:text-is('Saved.')");
  assert.equal(scope.current.text,"Mine");assert.equal(scope.current.revision,2);
  await p.fill("#role-brief","Previous assignment.");
  scope.current={...scope.current,assignment:"assignment-2",text:""};
  await p.clock.fastForward(4100);
  await p.waitForFunction(()=>!document.querySelector("#member-guidance").open);
  await p.click("#member-guidance summary");
  assert.equal(await p.inputValue("#role-brief"),"");
  assert.ok(await p.isDisabled("#role-save"));
  assert.equal(posts.length,2);
});

async function preferenceChat(t,width=390){
  const page=await portal(t,{width}),{p,open,handlers}=page;
  handlers.snapshot().members[1].independent=true;
  handlers.snapshot().members[2].independent=true;
  const choices={eng:memberChoices("eng"),"dev-1":memberChoices("dev-1")};
  handlers.messages=member=>({member,preferences:choices[member],
    items:[{id:4,member_id:member,body:"Note from "+member,created_at:now}]});
  await open();await p.click("#branches button");await p.waitForSelector("#messages article");
  await p.click("#profile-toggle");
  for(const id of ["#member-preferences","#member-voice","#member-recall"])assert.ok(await p.isHidden(id));
  return {...page,choices};
}
for(const width of [320,1180])test("Agent voice and memory stay actor-owned even when old preferences arrive "+width,async t=>{
  const {p,choices,handlers,posts,user}=await preferenceChat(t,width);
  const old=choices.eng;
  await p.click("#messages .reply-action");await p.fill("#draft","Keep for copying");
  choices.eng=memberChoices("eng",2,"cedar",3);
  await p.clock.fastForward(4100);
  for(const id of ["#member-preferences","#member-voice","#member-recall"])assert.equal(await p.locator(id).count(),0);
  assert.equal(await p.inputValue("#draft"),"Keep for copying");
  assert.match(await p.innerText("#quote"),/Note from eng/);
  const snap=handlers.snapshot();
  handlers.snapshot=()=>({...snap,members:snap.members.filter(m=>m.id!=="eng")});
  await p.clock.fastForward(4100);await p.waitForSelector("#former-note");
  assert.ok(await p.isHidden("#member-inspection"));
  assert.equal(await p.inputValue("#draft"),"Keep for copying");
  p.once("dialog",d=>d.accept());await p.click("#close");await p.click("#root button");
  await p.waitForSelector("#messages article");await p.click("#profile-toggle");
  assert.ok(await p.isHidden("#member-preferences"));
  user.briefing=true;
  handlers.briefing=()=>({items:[],retired:[],threads:[{thread:"group:4",title:"Launch",created_at:now}]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["coordinator"]},preferences:old,items:[]});
  await p.click("#close");await enterHistory(p);await p.click("#conversations button");
  await p.waitForSelector("#manage-group");await p.click("#profile-toggle");
  assert.ok(await p.isHidden("#member-preferences")&&await p.isHidden("#member-inspection"));
  assert.deepEqual(posts,[]);
});
test("Agent voice and memory · no viewer control or chat request",async t=>{
  const {p,open,posts,reads}=await portal(t,{role:"viewer",width:320});
  await open();await p.click("#branches button");await p.waitForSelector("#person-more");
  assert.ok(await p.isHidden("#member-preferences"));
  assert.ok(await p.isHidden("#member-schedule"));
  assert.ok(!reads.includes("messages"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Independent member profile ignores retired hosted schedules and preserves the draft at "+width,async t=>{
  const {p,open,handlers,posts,reads}=await portal(t,{width});
  const lead=handlers.snapshot().members.find(m=>m.id==="eng");
  Object.assign(lead,{independent:true,working:false,activity_status:{source:"reported",state:"waiting",at:now,expires:now+120}});
  const packet={member:"eng",items:[],schedule:{member:"eng",at:now,enabled:true,next_at:now+3600,
    included:{manager:"coordinator",at:now-1500},team:{reports:1,at:now-750}}};
  handlers.messages=member=>member==="eng"?packet:{member,items:[]};
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  await p.locator("#description").filter({hasText:/Waiting \(reported\)/i}).waitFor();
  assert.ok(await p.isHidden("#member-schedule"));
  assert.doesNotMatch(await p.innerText("#person-more"),/routine turn|team check/);
  await p.fill("#draft","Can I help?");
  packet.reply_holds=["eng"];
  await p.clock.fastForward(3800);
  assert.equal(await p.inputValue("#draft"),"Can I help?");
  assert.ok(await p.isHidden("#member-schedule"));
  assert.ok(await p.locator("#person-more").evaluate(b=>b.scrollWidth<=b.clientWidth));
  assert.ok(reads.every(op=>["session","snapshot","messages"].includes(op)));
  assert.deepEqual(posts,[]);
});
for(const width of [320,1180])test("Calendar invitations · distinguish worker checks from the Meet connector "+width,async t=>{
  const {p,config,open,handlers,reads,posts}=await portal(t,{width});
  config.calendar={state:"checked",seen:now-20};
  await open("/#settings");
  const worker=p.locator("#invitation-health"),meet=p.locator("#calendar-health");
  assert.match(await worker.innerText(),/not configured/i);
  assert.match(await meet.innerText(),/Meet connector checked in.*Invited agents can request to join.*meeting host control admission/);
  assert.doesNotMatch(await p.innerText(".scope"),/Choose a voice host|Agent hosting/);
  const n=reads.length;
  async function update(check,expected){
    config.invitation_check=check;
    await p.clock.fastForward(5300);
    await worker.filter({hasText:expected}).waitFor();
  }
  await update({state:"waiting",seen:null},/waiting/i);
  config.calendar={state:"unknown",seen:null};
  await update({state:"checked",seen:now-120,matched:0},/Worker checked 2m ago.*No eligible invitations/);
  assert.match(await meet.innerText(),/Meet unavailable.*never checked in.*Manage work & team/);
  config.calendar={state:"failed",seen:null};
  await update({state:"checked",seen:now,matched:1},/1 eligible invitation\./);
  assert.match(await meet.innerText(),/Meet needs attention.*failed.*Manage work & team/);
  assert.doesNotMatch(await meet.innerText(),/check invitations/);
  config.calendar={state:"stale",seen:now-900};
  await update({state:"checked",seen:now,matched:2},/2 eligible invitations/);
  assert.match(await meet.innerText(),/Meet unavailable.*Last check 15m ago.*Manage work & team/);
  config.calendar={state:"different build",seen:null};
  await update({state:"stale",seen:now-600},/out of date.*10m ago/);
  assert.match(await meet.innerText(),/different release/);
  for(const [state,expected] of [["failed",/failed/i],["denied",/access denied/i],["limited",/incomplete/i],["identity",/sign in/i]]){
    await update({state,seen:null},expected);
    assert.doesNotMatch(await worker.innerText(),/eligible invitations?|No shared updates/i);
  }
  await update(undefined,/not configured/i);
  assert.equal(await p.locator(".scope a,.scope button").count(),0);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(reads.slice(n).filter(op=>op==="settings").length,10);
  handlers.settings=()=>({error:"Unavailable",status:503});
  await p.clock.fastForward(5300);
  await worker.filter({hasText:/unavailable/i}).waitFor();
  assert.match(await meet.innerText(),/unavailable/i);
  assert.ok(reads.every(op=>["session","snapshot","settings"].includes(op)));
  assert.deepEqual(posts,[]);
});

function calendarItem(title,offset){
  const iso=t=>new Date((now+t)*1000).toISOString().replace(".000Z","+00:00");
  return {title,start:iso(offset),end:iso(offset+900)};
}
for(const width of [320,1180])test("Calendar tag · copy the current private tag without starting a call at "+width,async t=>{
  const {p,user,handlers,open,posts,reads}=await portal(t,{width});
  user.voice=true;handlers.snapshot().members[1].independent=true;
  const tag="[Studio:国際環境研究グループ共同調査委員-1679f0929e36d47df34c]";
  let voice=false;
  handlers.messages=(member,before)=>({member,items:[],before:before?null:5,voice,voice_transport:"worker_relay",calendar_tag:tag});
  await p.addInitScript(()=>{
    window.copies=[];
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async v=>{copies.push(v);}}});
  });
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  await p.waitForSelector("#copy-calendar-tag");
  assert.equal(await p.textContent("#calendar-tag"),tag);
  assert.match(await p.innerText("#calendar-invite"),/Google Calendar.*Meet.*organize.*guest editing.*title.*one space/);
  assert.equal(await p.locator(".member-email").count(),0);
  for(const id of ["#call","#member-calendar","#member-meet","#meet-bar"])assert.ok(await p.isHidden(id));
  assert.ok(await p.locator("#person-more").evaluate(el=>el.scrollWidth<=el.clientWidth));
  await p.fill("#draft","Keep my question");
  const count=reads.length;
  await p.click("#copy-calendar-tag");await p.waitForSelector("#calendar-copy-status:text-is('Copied')");
  assert.ok(await p.locator("#calendar-invite").evaluate(el=>{
    const box=el.getBoundingClientRect(),profile=document.querySelector("#person-more").getBoundingClientRect();
    return box.top>=profile.top-1&&box.bottom<=profile.bottom+1;
  }));
  assert.equal(reads.length,count);
  assert.deepEqual(await p.evaluate(()=>copies),[tag]);
  voice=true;await p.clock.fastForward(4100);await p.waitForSelector("#call:enabled");
  assert.equal(await p.innerText("#calendar-copy-status"),"Copied");
  await p.click("#older");await p.waitForSelector("#latest");await p.waitForSelector("#calendar-tag");
  assert.equal(await p.textContent("#calendar-tag"),tag);
  assert.ok(await p.isHidden("#meet-bar"));assert.equal(await p.inputValue("#draft"),"Keep my question");
  assert.deepEqual(posts,[]);
});

test("Calendar tag · reject stale confirmations and preserve verified addresses without hosted preferences",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:390});
  user.voice=true;handlers.snapshot().members[1].independent=true;
  const first="[Studio:Sam-1679f0929e36d47df34c]",second="[Studio:Sam-56dcf14544c10af8732a]";
  let tag=first;
  const read=handlers.messages=member=>member==="eng"?{member,items:[],voice:true,voice_transport:"worker_relay",calendar_tag:tag}:
    {member,items:[],email:"aster@example.invalid",preferences:memberChoices(member,1,"ash",3)};
  await p.addInitScript(()=>{
    window.copies=[];
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async v=>{
      copies.push(v);
      if(copies.length===1)return new Promise(resolve=>{window.completeCopy=resolve;});
      throw new Error("Unavailable");
    }}});
  });
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  await p.click("#copy-calendar-tag");await p.waitForSelector("#copy-calendar-tag:disabled");
  tag=second;await p.clock.fastForward(4100);await p.waitForSelector("#copy-calendar-tag:enabled");
  await p.evaluate(()=>completeCopy());
  assert.equal(await p.innerText("#calendar-copy-status"),"");
  await p.click("#copy-calendar-tag");
  await p.waitForSelector("#calendar-copy-status:has-text('manually')");
  assert.equal(await p.textContent("#calendar-tag"),second);assert.deepEqual(await p.evaluate(()=>copies),[first,second]);
  handlers.messages=()=>"drop";await p.clock.fastForward(4100);await p.waitForSelector("#calendar-invite",{state:"hidden"});
  assert.equal(await p.textContent("#calendar-tag"),"");
  handlers.messages=read;await p.clock.fastForward(4100);await p.waitForSelector("#copy-calendar-tag");
  tag=undefined;await p.clock.fastForward(4100);await p.waitForSelector("#calendar-invite",{state:"hidden"});
  await p.click("#close");await p.click("#ask-aster");await p.click("#profile-toggle");
  await p.waitForSelector("#recent .member-email");
  assert.equal(await p.textContent("#recent .member-email"),"aster@example.invalid");
  assert.ok(await p.isHidden("#calendar-invite"));
  assert.ok(await p.isHidden("#member-preferences"));
  assert.equal(await p.locator("#member-voice,#member-recall").count(),0);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Independent voice · a Calendar match alone never enables Meet or discloses an address at "+width,async t=>{
  const {p,user,handlers,open,posts,config}=await portal(t,{width});
  user.voice=true;user.direct_model=config.model;
  handlers.snapshot().members[1].independent=true;
  const calendar={state:"checked",meet_connector:"unknown",invitations:[calendarItem("Parks review",-60)]};
  let voice=false,meet;
  handlers.messages=member=>({member,items:[],calendar,voice,voice_transport:"worker_relay",meet_voice:voice,meet});
  handlers.voice=body=>{
    assert.equal(body.intent,"leave");
    meet=null;return {meet};
  };
  handlers.message=()=>({event_id:17});
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  await p.waitForSelector("#member-calendar:has-text('Parks review')");
  assert.equal(await p.locator(".member-email").count(),0);
  for(const id of ["#call","#meet-bar","#member-preferences","#direct-mode","#attach"])
    assert.ok(await p.isHidden(id),id);
  voice=true;await p.clock.fastForward(4100);await p.waitForSelector("#call:enabled");
  assert.match(await p.innerText("#member-meet"),/never checked in/);
  assert.ok(await p.isHidden("#meet-bar"));
  calendar.meet_connector="checked";
  meet={reference:"e".repeat(20),state:"connected",actions:["leave","rejoin"],ends:now+600};
  await p.clock.fastForward(4100);await p.waitForSelector("#meet-guidance");
  assert.match(await p.innerText("#member-meet"),/See attendance/);
  assert.ok(await p.isDisabled("#call")&&await p.isEnabled("#meet-return"));
  assert.ok(await p.locator("#meet-bar").evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.ok(await p.locator("#person-more").evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.deepEqual(posts,[]);
  await p.click("#profile-toggle");await p.fill("#draft","For this agent");
  voice=false;await p.clock.fastForward(4100);await p.waitForSelector("#sector:has-text('Text only')");
  for(const id of ["#call","#meet-return","#meet-guidance"])assert.ok(await p.isHidden(id),id);
  assert.ok(await p.isEnabled("#meet-leave"));
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal("meet_reference" in posts[0].body,false);
  await p.click("#meet-leave");await p.waitForSelector("#meet-bar",{state:"hidden"});
  assert.deepEqual(posts.map(r=>r.op),["message","voice"]);
  assert.deepEqual(posts[1].body,{action:"meet",member:"eng",reference:"e".repeat(20),intent:"leave"});
});

test("Independent voice · only a fresh admitted visit receives DM text and a late Rejoin cannot block Leave",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:390});
  user.voice=true;handlers.snapshot().members[0].independent=true;
  const active={state:"connected",reference:"a".repeat(20),ends:now+300,actions:["leave","rejoin"]};
  let voice=true,meet={state:"staying out",reference:"b".repeat(20),ends:now+300,actions:["join"]},release;
  handlers.messages=member=>({member,items:[],voice,voice_transport:"worker_relay",meet_voice:voice,meet});
  handlers.voice=body=>{
    if(body.intent==="rejoin")return new Promise(resolve=>{release=()=>resolve({meet:active});});
    meet=body.intent==="join"?active:null;
    return {meet};
  };
  handlers.message=()=>({event_id:8});
  await open();await p.click("#ask-aster");await p.click("#meet-return");
  await p.waitForSelector("#meet-guidance");
  await p.fill("#draft","The camera test is Friday.");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal(posts[1].body.meet_reference,active.reference);
  await p.click("#meet-return");await p.waitForSelector("#meet-return:disabled");
  voice=false;await p.clock.fastForward(4100);await p.waitForSelector("#meet-warning");
  assert.ok(await p.isEnabled("#meet-leave")&&await p.isHidden("#meet-return"));
  await p.click("#meet-leave");await p.waitForSelector("#meet-bar",{state:"hidden"});
  release();await p.waitForTimeout(80);
  assert.ok(await p.isHidden("#meet-bar")&&await p.isHidden("#call"));
  assert.deepEqual(posts.map(r=>r.body.intent||r.op),["join","message","rejoin","leave"]);
});

for(const width of [320,1180])test("Independent Meet · private relay loss cannot hide a paired visit at "+width,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width});
  user.voice=true;handlers.snapshot().members[0].independent=true;
  const active={reference:"c".repeat(20),state:"connected",ends:now+600,actions:["leave","rejoin"]};
  let permitted=true,meet={reference:"a".repeat(20),state:"staying out",ends:now+600,actions:["join"]};
  handlers.messages=member=>({member,items:[],voice:false,voice_provider:"unavailable",meet_voice:permitted,meet});
  handlers.voice=body=>{
    assert.equal(body.action,"meet");assert.equal(body.member,"coordinator");
    assert.equal(body.reference,meet.reference);
    if(body.intent==="leave")meet={reference:"d".repeat(20),state:"staying out",ends:now+600,actions:[]};
    else meet={reference:"b".repeat(20),state:"return",ends:now+600,actions:["leave"]};
    return {meet};
  };
  handlers.message=()=>({event_id:21});
  await open();await p.click("#ask-aster");await p.waitForSelector("#meet-return:enabled");
  assert.ok(await p.isHidden("#call"));
  assert.match(await p.innerText("#sector"),/Meet/);
  await p.click("#meet-return");await p.waitForSelector('#meet-status:has-text("rejoining")');
  meet=active;await p.clock.fastForward(4100);await p.waitForSelector("#meet-guidance");
  await p.fill("#draft","For this admitted visit");
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal(posts[1].body.meet_reference,active.reference);
  await p.click("#meet-return");await p.waitForSelector('#meet-status:has-text("rejoining")');
  // An unavailable private relay has not granted a stale or withdrawn Meet.
  meet={...active,reference:"e".repeat(20),actions:["leave"]};permitted=false;
  await p.clock.fastForward(4100);await p.waitForSelector("#sector:has-text('Text only')");
  assert.ok(await p.isEnabled("#meet-leave")&&await p.isHidden("#meet-return"));
  await p.fill("#draft","Keep in Studio");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal("meet_reference" in posts[3].body,false);
  await p.click("#meet-leave");await p.waitForSelector("#meet-bar",{state:"hidden"});
  assert.deepEqual(posts.map(x=>x.body.intent||x.op),["join","message","rejoin","message","leave"]);
});

test("Independent voice · returning from a hidden tab rechecks access and retirement removes call controls",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:320});
  user.voice=true;handlers.snapshot().members[0].independent=true;
  const read=handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],
    meet:{reference:"e".repeat(20),state:"staying out",actions:["join"],ends:now+300}});
  await open();await p.click("#ask-aster");await p.waitForSelector("#call:enabled");
  assert.ok(await p.isEnabled("#meet-return"));
  await p.fill("#draft","Leave this here");
  let resume;
  handlers.messages=member=>new Promise(resolve=>{resume=()=>resolve(read(member));});
  await p.evaluate(()=>{
    for(const value of [true,false]){
      Object.defineProperty(document,"hidden",{value,configurable:true});
      document.dispatchEvent(new Event("visibilitychange"));
    }
  });
  await p.waitForSelector("#call",{state:"hidden"});
  assert.ok(await p.isHidden("#meet-return"));
  for(let i=0;i<40&&!resume;i++)await p.waitForTimeout(10);
  handlers.messages=read;resume();await p.waitForSelector("#call:enabled");
  handlers.snapshot().members.shift();await p.clock.fastForward(4100);
  await p.waitForSelector("#former-note");
  for(const id of ["#call","#meet-bar","#member-voice-note"])assert.ok(await p.isHidden(id),id);
  assert.equal(await p.innerText("#sector"),"Former member");
  assert.equal(await p.inputValue("#draft"),"Leave this here");
  assert.deepEqual(posts,[]);
});

test("Independent voice · a viewer never receives private calling information",async t=>{
  const {p,handlers,open,reads,posts}=await portal(t,{role:"viewer",width:320});
  handlers.snapshot().members[0].independent=true;
  await open();await p.click("#root button");
  for(const id of ["#call","#member-voice-note","#member-calendar","#member-meet","#meet-bar"])
    assert.ok(await p.isHidden(id),id);
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);assert.deepEqual(posts,[]);
});

test("Voice admission never falls back to an unplaced roster member or a missing grant",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:390});
  user.voice=true;
  const candidate=handlers.snapshot().members[0];
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[{id:1,member_id:member,body:"Text works",created_at:now}],
    meet:{reference:"a".repeat(20),state:"ready",actions:["join"],ends:now+300}});
  await open();await p.click("#ask-aster");await p.waitForSelector("#messages:has-text('Text works')");
  assert.ok(await p.isHidden("#call")&&await p.isHidden("#meet-return"));
  await pauseAfterSetup(p);
  candidate.independent=true;
  handlers.messages=member=>({member,items:[{id:2,member_id:member,body:"Fresh private read, no voice",created_at:now+1}]});
  // The private read may finish before the new placement arrives. Hold
  // that roster response so this test exercises both projections explicitly.
  const snapshot=handlers.snapshot,placement=Promise.withResolvers(),started=Promise.withResolvers();
  t.after(()=>placement.resolve(snapshot()));
  handlers.snapshot=()=>{started.resolve();return placement.promise;};
  await p.clock.fastForward(4100);await started.promise;
  await p.waitForSelector("#messages:has-text('Fresh private read, no voice')");
  assert.ok(await p.isHidden("#call")&&await p.isHidden("#meet-return"));
  handlers.snapshot=snapshot;placement.resolve(snapshot());
  await p.waitForFunction(()=>document.getElementById("sector").textContent==="Independent worker");
  assert.ok(await p.isHidden("#call")&&await p.isHidden("#meet-return"));
  // An ordinary subsequent private read supplies the negative permission
  // against the now-current roster, with neither call option ever offered.
  await p.clock.fastForward(4100);await p.waitForSelector("#sector:has-text('Text only')");
  assert.ok(await p.isHidden("#call")&&await p.isHidden("#meet-return"));assert.deepEqual(posts,[]);
});

test("Independent voice · require both current permissions and ignore delayed reads after a switch",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:320});
  for(const person of handlers.snapshot().members)person.independent=true;
  let permission=true;
  handlers.messages=member=>({member,items:[],voice:permission,voice_transport:"worker_relay"});
  await open();await p.click("#ask-aster");await p.waitForSelector("#sector:has-text('Text only')");
  assert.ok(await p.isHidden("#call"));
  user.voice=true;permission="true";
  await p.clock.fastForward(4100);await p.waitForTimeout(80);assert.ok(await p.isHidden("#call"));
  permission=true;await p.clock.fastForward(4100);await p.waitForSelector("#call:enabled");
  handlers.messages=()=>"drop";
  await p.clock.fastForward(4100);await p.waitForSelector("#alert:has-text('interrupted')");
  assert.ok(await p.isHidden("#call"));
  let resume;
  handlers.messages=member=>member==="coordinator"?new Promise(resolve=>{
    resume=()=>resolve({member,items:[],voice:true,voice_transport:"worker_relay",calendar:{state:"checked",invitations:[calendarItem("Old event",300)]}});
  }):{member,items:[],voice:false};
  await p.clock.fastForward(4100);
  for(let i=0;i<40&&!resume;i++)await p.waitForTimeout(10);
  await p.click("#close");await p.click("#branches button");
  await p.waitForSelector("#sector:has-text('Text only')");resume();await p.waitForTimeout(80);
  await p.click("#profile-toggle");
  assert.equal(await p.innerText("#person"),"Sam");
  assert.ok(await p.isHidden("#call")&&await p.isHidden("#member-calendar"));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Calendar invitations · first private page shows only the next match "+width,async t=>{
  const {p,handlers,open,posts,reads}=await portal(t,{width});
  handlers.snapshot().members[1].independent=true;
  const near=calendarItem("Release <b>review</b>",1800);
  let calendar={state:"checked",invitations:[calendarItem("Later",7200),calendarItem("Ended",-900),near]};
  handlers.messages=(member,before)=>({member,calendar,before:before?null:4,
    items:[{id:before?2:4,member_id:member,body:before?"Older message":"Hello",created_at:now-60}]});
  await open();await p.click("#branches button");await p.waitForSelector("#messages article");
  const line=p.locator("#member-calendar");
  assert.ok(await line.isHidden());const n=reads.length;
  await p.click("#profile-toggle");
  const start=await p.evaluate(s=>new Date(s).toLocaleString([],{dateStyle:"medium",timeStyle:"short"}),near.start);
  assert.ok((await line.innerText()).includes(start));
  assert.ok((await line.innerText()).includes(near.title));
  assert.doesNotMatch(await line.innerText(),/Later|Ended/);
  assert.equal(await line.locator("*").count(),0);
  assert.ok(await p.locator("#person-more").evaluate(b=>b.scrollWidth<=b.clientWidth));
  assert.equal(reads.length,n);
  await p.fill("#draft","Keep my question");
  await p.click("#older");await p.waitForSelector("#messages:has-text('Older message')");
  assert.ok(await line.isHidden());
  await p.click("#latest");await line.waitFor();
  calendar={state:"checked",invitations:[]};await p.clock.fastForward(4100);
  await line.filter({hasText:/No eligible invitations/}).waitFor();
  calendar={state:"unavailable"};await p.clock.fastForward(4100);
  await line.filter({hasText:/unavailable/i}).waitFor();
  calendar=undefined;await p.clock.fastForward(4100);await line.waitFor({state:"hidden"});
  assert.equal(await line.textContent(),"");
  assert.equal(await p.inputValue("#draft"),"Keep my question");
  assert.deepEqual(posts,[]);
});
for(const width of [320,1180])test("Calendar invitations · private connector health and attendance "+width,async t=>{
  const {p,user,handlers,open,posts,reads}=await portal(t,{width});
  user.voice=true;handlers.snapshot().members[1].independent=true;
  const calendar={state:"checked",meet_connector:"unknown",invitations:[calendarItem("Release",1800)]};
  let meet;
  handlers.messages=member=>({member,items:[],voice:true,voice_transport:"worker_relay",meet_voice:true,calendar,meet});
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  const line=p.locator("#member-meet");
  await line.filter({hasText:/Meet unavailable.*never checked in/}).waitFor();
  assert.match(await p.innerText("#member-calendar"),/Release/);
  assert.ok(await p.locator("#person-more").evaluate(b=>b.scrollWidth<=b.clientWidth));
  for(const [status,expected] of [["stale",/overdue/],["stopped",/stopped/],["failed",/failed/],
    ["different build",/different release/],["checked",/request to join.*meeting host control admission/]]){
    calendar.meet_connector=status;
    await p.clock.fastForward(4100);await line.filter({hasText:expected}).waitFor();
    assert.ok(await p.isHidden("#meet-bar"));
  }
  calendar.invitations=[calendarItem("Release",-100)];
  await p.clock.fastForward(4100);await line.filter({hasText:/No current Meet invitation/}).waitFor();
  meet={reference:"now",state:"ready",actions:["leave"]};
  await p.clock.fastForward(4100);await p.waitForSelector('#meet-status:has-text("waiting to join")');
  assert.match(await line.innerText(),/See attendance/);
  calendar.meet_connector="stale";
  meet={reference:"now",state:"connected",actions:["leave","rejoin"]};
  await p.clock.fastForward(4100);await p.waitForSelector('#meet-status:has-text("connected")');
  assert.match(await line.innerText(),/needs attention.*current attendance/);
  assert.ok(await p.isEnabled("#meet-leave")&&await p.isEnabled("#meet-return"));
  calendar.invitations=[];meet=undefined;
  await p.clock.fastForward(4100);await line.waitFor({state:"hidden"});
  assert.equal(await line.textContent(),"");
  assert.ok(!reads.includes("settings"));assert.deepEqual(posts,[]);
});
for(const timezoneId of ["America/Vancouver","America/Los_Angeles","UTC"])
test("Calendar invitations · local wall time and date in "+timezoneId,async t=>{
  const {p,handlers,open}=await portal(t,{timezoneId,width:390});
  handlers.snapshot().members[1].independent=true;
  const item={title:"Review",start:"2027-12-18T07:30:00Z",end:"2027-12-18T08:00:00Z",
    time_zone:"America/Vancouver",local_start:"2027-12-18T00:30:00-07:00"};
  handlers.messages=member=>({member,items:[],
    calendar:{state:"checked",invitations:[item]}});
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  const label=p.locator("#member-calendar");
  const expected=await p.evaluate(item=>new Date(item.start).toLocaleString([],
    {dateStyle:"medium",timeStyle:"short"}),item);
  if(timezoneId===item.time_zone){
    assert.match(await label.innerText(),/Dec 18, 2027, 12:30 AM/);
    item.local_start="2027-12-18T02:30:00-07:00";
    await p.clock.fastForward(4100);
  }
  await label.filter({hasText:expected}).waitFor();
});
test("Calendar invitations · delayed results cannot follow an owner into another chat",async t=>{
  const {p,handlers,open,posts}=await portal(t,{width:390});
  handlers.snapshot().members[1].independent=true;handlers.snapshot().members[2].independent=true;
  const started=Promise.withResolvers(),late=Promise.withResolvers();
  const packet=member=>({member,items:[],
    calendar:{state:"checked",invitations:[calendarItem(member==="eng"?"Release":"Planning",3600)]}});
  handlers.messages=packet;
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  const line=p.locator("#member-calendar");
  await line.filter({hasText:"Release"}).waitFor();
  handlers.messages=member=>{if(member!=="eng")return packet(member);started.resolve();return late.promise;};
  await p.clock.fastForward(4100);await started.promise;
  const prior=p.waitForResponse(r=>r.url().includes("op=messages&member=eng"));
  await p.click("#reports button");await p.click("#profile-toggle");
  await line.filter({hasText:"Planning"}).waitFor();
  late.resolve(packet("eng"));await prior;await p.clock.fastForward(200);
  assert.doesNotMatch(await line.innerText(),/Release/);
  handlers.messages=()=>"drop";await p.clock.fastForward(4100);await line.waitFor({state:"hidden"});
  assert.equal(await line.textContent(),"");assert.deepEqual(posts,[]);
});
test("Calendar invitations · hide links, addresses and details after retirement",async t=>{
  const {p,handlers,open,posts}=await portal(t);
  handlers.snapshot().members[1].independent=true;
  const invitation=calendarItem("Review · guest@example.invalid",3600);
  handlers.messages=member=>({member,items:[],
    calendar:{state:"checked",invitations:[invitation]}});
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  const line=p.locator("#member-calendar");
  await line.filter({hasText:/Invitation$/}).waitFor();
  assert.doesNotMatch(await line.innerText(),/@/);
  Object.assign(invitation,calendarItem("https://example.invalid/meeting",7200));
  const start=await p.evaluate(s=>new Date(s).toLocaleString([],{dateStyle:"medium",timeStyle:"short"}),invitation.start);
  await p.clock.fastForward(4100);await line.filter({hasText:start}).waitFor();
  assert.doesNotMatch(await line.innerText(),/example|https/);
  invitation.title="New planning session";
  await p.clock.fastForward(4100);await line.filter({hasText:invitation.title}).waitFor();
  const old=handlers.snapshot();
  handlers.snapshot=()=>({...old,members:old.members.filter(m=>m.id!=="eng")});
  await p.clock.fastForward(4100);await p.waitForSelector("#former-note");
  assert.ok(await line.isHidden());assert.equal(await line.textContent(),"");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Resources shows only the current SSH CPU check at "+width,async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width});
  const server=Object.assign(inventory.servers.sequencer,{mode:"ssh",configured:true,label:"Sequencer",
    jobs:true,last_seen:now,online:true,available:false,service:"active"});
  await p.selectOption("#server","sequencer");
  for(const reason of ["Docker daemon access denied for the Studio account","Local python:3.12-slim image missing"]){
    server.cpu_reason=reason;
    await p.click("#resource-refresh");await p.waitForSelector('#server-state:has-text("'+reason+'")');
    assert.match(await p.innerText("#server-state"),/Reporting.*Service active.*CPU unavailable/s);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  server.available=true;delete server.cpu_reason;
  await p.click("#resource-refresh");await p.waitForSelector("#server-state:has-text('CPU available')");
  assert.doesNotMatch(await p.innerText("#server-state"),/missing|denied/);
  assert.deepEqual(posts,[]);
});

async function cpuPreparationPage(t,width=390){
  const page=await resourcesPage(t,{width});
  const {inventory,p}=page;
  const server={mode:"ssh",configured:true,online:true,jobs:true,available:false,
    cpu_reason:"Local python:3.12-slim image missing",prepare_cpu:true,revision:7,last_seen:now-3};
  inventory.servers.sequencer={...server,label:"Sequencer"};
  inventory.servers.explorer={...server,label:"Explorer West",revision:9,last_seen:now-5};
  inventory.servers.faucet={...server,label:"Faucet"};
  inventory.providers.runpod={configured:true,revision:2,hint:"••••4321"};
  inventory.compute={revision:5,jobs:[],leases:[],runpod:false};
  await p.click("#resource-refresh");await p.waitForSelector("#prepare-cpu:enabled");
  return page;
}
for(const width of [320,1180])test("Prepare CPU jobs · confirm one named server and wait for capacity "+width,async t=>{
  const {p,inventory,handlers,posts}=await cpuPreparationPage(t,width);
  await p.selectOption("#server","explorer");
  await p.selectOption("#provider","runpod");
  assert.match(await p.textContent("#provider-state"),/4321/);
  const button=p.getByRole("button",{name:"Prepare CPU jobs",exact:true});
  let prompt;
  p.once("dialog",d=>{prompt=d.message();return d.dismiss();});
  await button.click();
  assert.match(prompt,/Explorer West/);assert.doesNotMatch(prompt,/Sequencer|Faucet/);
  assert.match(prompt,/pinned official Python 3\.12 slim image once from Docker Hub/i);
  assert.match(prompt,/no services will restart/i);assert.match(prompt,/already enabled/i);
  assert.deepEqual(posts,[]);
  const server=inventory.servers.explorer;
  handlers.resource=()=>{
    Object.assign(server,{prepare_cpu:false,cpu_reason:"Insufficient spare capacity"});
    return {...inventory,selected:"explorer",preparation:"ready"};
  };
  p.once("dialog",d=>d.accept());await button.click();
  await p.waitForSelector("#cpu-status:has-text('Image ready')");
  assert.equal(await p.inputValue("#server"),"explorer");
  assert.match(await p.innerText("#server-state"),/CPU unavailable.*Insufficient spare capacity/);
  assert.ok(await button.isHidden());
  assert.equal(await p.inputValue("#provider"),"runpod");
  assert.equal(await p.inputValue("#compute-key"),"");
  assert.equal(await p.locator("#rent-start").count(),0);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  server.available=true;server.last_seen=now+25;
  await p.clock.fastForward(31000);await p.waitForSelector("#server-state:has-text('CPU available')");
  assert.deepEqual(posts,[{op:"resource",body:{action:"prepare_cpu",slot:"explorer",revision:9,confirm:true,observed:now-5}}]);
});

test("Prepare CPU jobs · explicit current SSH offer and fresh account required",async t=>{
  const {p,user,inventory,posts}=await cpuPreparationPage(t);
  const server=inventory.servers.sequencer;
  let step=0;
  for(const changes of [{mode:"reporter"},{configured:false},{online:false},{jobs:false},{available:true},
      {prepare_cpu:false},{prepare_cpu:1},{prepare_cpu:undefined},{last_seen:null},{}]){
    const hostname="sample-"+(++step);
    inventory.servers.sequencer={...server,...changes,hostname};
    await p.click("#resource-refresh");await p.waitForSelector('#server-state:has-text("'+hostname+'")');
    assert.equal(await p.isVisible("#prepare-cpu"),!Object.keys(changes).length);
  }
  await p.fill("#compute-key","unsaved-provider-secret");assert.ok(await p.isDisabled("#prepare-cpu"));
  assert.equal(await p.inputValue("#compute-key"),"unsaved-provider-secret");
  await p.fill("#compute-key","");await p.click("#ssh-open");
  assert.ok(await p.isHidden("#prepare-cpu"));
  await p.click("#ssh-cancel");assert.ok(await p.isEnabled("#prepare-cpu"));
  user.fresh_until=now-1;await p.clock.fastForward(5300);await p.waitForSelector("#reauth");
  assert.ok(await p.isDisabled("#prepare-cpu"));assert.deepEqual(posts,[]);
});

for(const result of ["drop","busy","unconfirmed","failed","wrong server","wrong revision","changed"])
test("Prepare CPU jobs · a single attempt and server-specific notice after "+result,async t=>{
  const {p,inventory,handlers,posts,reads}=await cpuPreparationPage(t);
  const server=inventory.servers.sequencer;
  handlers.resource=()=>{
    if(result==="drop")return "drop";
    if(result==="changed")return {status:409,error:"Report changed."};
    const answer={...inventory,selected:result==="wrong server"?"explorer":"sequencer",
      preparation:result.startsWith("wrong")?"ready":result};
    if(result==="wrong revision")answer.servers={...inventory.servers,sequencer:{...server,revision:8}};
    return answer;
  };
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");
  const notice=p.locator("#cpu-status");
  await notice.filter({hasText:({busy:/busy/,failed:/failed/,changed:/changed/})[result]||/unconfirmed/}).waitFor();
  const prior=await notice.innerText();
  if(result==="changed")assert.doesNotMatch(prior,/skipped/i);
  assert.ok(await p.isDisabled("#prepare-cpu"));
  const before=reads.filter(op=>op==="resources").length;
  Object.assign(server,{last_seen:now+27,available:true,prepare_cpu:false});
  await p.clock.fastForward(31000);await p.waitForSelector("#server-state:has-text('CPU available')");
  assert.equal(reads.filter(op=>op==="resources").length,before+1);
  assert.equal(await notice.innerText(),prior);
  await p.selectOption("#server","explorer");assert.ok(await notice.isHidden());
  assert.ok(await p.isEnabled("#prepare-cpu"));
  await p.selectOption("#server","sequencer");assert.equal(await notice.innerText(),prior);
  server.revision++;server.hostname="Replaced";
  await p.click("#resource-refresh");await p.waitForSelector("#server-state:has-text('Replaced')");
  assert.ok(await notice.isHidden());assert.equal(posts.length,1);
});
test("Prepare CPU jobs · the complete server report refreshes other slots without changing provider settings",async t=>{
  const {p,inventory,handlers,posts,reads}=await cpuPreparationPage(t);
  await p.selectOption("#provider","runpod");
  assert.match(await p.textContent("#provider-state"),/4321/);
  const start=Promise.withResolvers(),ack=Promise.withResolvers();
  handlers.resource=()=>{start.resolve();return ack.promise;};
  const before=reads.filter(op=>op==="resources").length;
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");await start.promise;
  const {sequencer,explorer,faucet}=inventory.servers;
  for(const s of [sequencer,explorer]){
    Object.assign(s,{last_seen:now+10,available:true});delete s.prepare_cpu;delete s.cpu_reason;
  }
  Object.assign(faucet,{label:"New Faucet",revision:8,jobs:false,prepare_cpu:false});
  ack.resolve({...inventory,selected:"sequencer",preparation:"ready",
    providers:{...inventory.providers,runpod:{configured:false,revision:3}},
    compute:{...inventory.compute,revision:6,runpod:true}});
  await p.waitForSelector("#server-state:has-text('CPU available')");
  assert.equal(await p.inputValue("#server"),"sequencer");
  assert.match(await p.innerText("#provider-state"),/4321/);
  assert.equal(await p.inputValue("#provider"),"runpod");
  assert.equal(await p.inputValue("#compute-key"),"");
  assert.equal(await p.locator("#rent-start").count(),0);
  await p.selectOption("#server","explorer");
  assert.match(await p.innerText("#server-state"),/CPU available/);assert.ok(await p.isHidden("#prepare-cpu"));
  await p.selectOption("#server","faucet");
  assert.equal(await p.textContent("#server option:checked"),"New Faucet");
  assert.match(await p.innerText("#server-state"),/Monitor only/);assert.ok(await p.isHidden("#prepare-cpu"));
  assert.equal(reads.filter(op=>op==="resources").length,before);assert.equal(posts.length,1);
});
for(const [name,change,ready] of [
  ["spare capacity only",{last_seen:now+31,cpu_reason:"Insufficient spare capacity"},true],
  ["Docker unavailable",{last_seen:now+31,cpu_reason:"Studio could not reach the Docker daemon"},false],
  ["overdue without a new timestamp",{online:false,issue:"Capacity report overdue"},false]])
test("Prepare CPU jobs · reconcile a ready notice on "+name,async t=>{
  const {p,inventory,handlers,posts}=await cpuPreparationPage(t);
  const s=inventory.servers.sequencer;
  handlers.resource=()=>{
    Object.assign(s,{available:true,last_seen:now+1});delete s.prepare_cpu;delete s.cpu_reason;
    return {...inventory,selected:"sequencer",preparation:"ready"};
  };
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");
  await p.waitForSelector("#cpu-status:has-text('image ready')");
  Object.assign(s,{available:false,...change});
  await p.click("#resource-refresh");await p.waitForSelector("#server-state:has-text('CPU unavailable')");
  assert.equal(await p.isVisible("#cpu-status"),ready);
  if(ready)assert.match(await p.innerText("#cpu-status"),/Image ready/);
  assert.ok(await p.isHidden("#prepare-cpu"));assert.equal(posts.length,1);
});
test("Prepare CPU jobs · new absence retires a ready notice during cooldown",async t=>{
  const {p,inventory,handlers,posts}=await cpuPreparationPage(t);
  handlers.resource=()=>({...inventory,selected:"sequencer",preparation:"ready"});
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");
  await p.waitForSelector("#cpu-status:has-text('Image ready')");
  const server=inventory.servers.sequencer;
  server.last_seen=now+23;
  delete server.prepare_cpu;
  await p.clock.fastForward(31000);
  await p.waitForSelector("#server-state:has-text('image missing')");
  assert.ok(await p.isHidden("#cpu-status"));
  assert.ok(await p.isHidden("#prepare-cpu"));assert.equal(posts.length,1);
});
test("Prepare CPU jobs · repeated clicks and closing while pending never resubmit",async t=>{
  const {p,inventory,handlers,posts}=await cpuPreparationPage(t);
  const start=Promise.withResolvers(),ack=Promise.withResolvers();
  handlers.resource=()=>{start.resolve();return ack.promise;};
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");await start.promise;
  assert.ok(await p.isDisabled("#prepare-cpu"));assert.ok(await p.isDisabled("#server"));
  await p.evaluate(()=>document.getElementById("prepare-cpu").click());
  await p.click("#resources summary");await p.waitForSelector("#resource-body",{state:"hidden"});
  await p.click("#resources summary");await p.waitForSelector("#resource-body");
  assert.ok(await p.isDisabled("#prepare-cpu"));
  await p.selectOption("#server","explorer");
  const response=p.waitForResponse(r=>r.url().endsWith("op=resource"));
  ack.resolve({...inventory,selected:"sequencer",preparation:"ready"});await response;
  await p.clock.fastForward(200);
  assert.equal(await p.inputValue("#server"),"explorer");assert.ok(await p.isHidden("#cpu-status"));
  assert.ok(await p.isEnabled("#prepare-cpu"));assert.equal(posts.length,1);
});
async function pendingPreparation(t,team=false){
  const page=await cpuPreparationPage(t),{p,inventory,handlers}=page;
  const start=Promise.withResolvers(),ack=Promise.withResolvers();
  handlers.resource=()=>{start.resolve();return ack.promise;};
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");await start.promise;
  if(team){
    await p.click("[data-view=team]");await p.waitForSelector("#team");
    await p.click("#prefs");await p.waitForSelector("#settings");
  }else{
    await p.click("#resources summary");await p.waitForSelector("#resource-body",{state:"hidden"});
  }
  delete inventory.servers.sequencer.prepare_cpu;
  const reply=structuredClone(inventory);
  Object.assign(reply.servers.sequencer,{available:true,last_seen:now+12});delete reply.servers.sequencer.cpu_reason;
  return {...page,current:inventory.servers,incoming:reply.servers,
    async reopen(){
      await p.click("#resources summary");await p.waitForSelector("#cpu-status:has-text('Preparing')");
    },
    async finish(){
      const response=p.waitForResponse(r=>r.url().endsWith("op=resource"));
      ack.resolve({...reply,selected:"sequencer",preparation:"ready"});await response;
    }};
}
for(const team of [false,true])
test("Prepare CPU jobs · independent reports after "+(team?"leaving Settings":"collapsing Resources"),async t=>{
  const {p,current,incoming,posts,reopen,finish}=await pendingPreparation(t,team);
  Object.assign(current.explorer,{available:true,prepare_cpu:false});delete current.explorer.cpu_reason;
  Object.assign(incoming.explorer,{last_seen:now+10,prepare_cpu:false,cpu_reason:"Studio could not reach the Docker daemon"});
  Object.assign(incoming.faucet,{revision:8,label:"Monitor",jobs:false,prepare_cpu:false});
  await reopen();await p.fill("#compute-key","unsaved-edit");await finish();
  await p.waitForSelector("#cpu-status:has-text('Image ready')");
  await p.selectOption("#server","explorer");assert.match(await p.innerText("#server-state"),/Docker daemon/);
  await p.selectOption("#server","faucet");assert.match(await p.innerText("#server-state"),/Monitor only/);
  assert.equal(await p.textContent("#server option:checked"),"Monitor");assert.ok(await p.isHidden("#prepare-cpu"));
  assert.equal(await p.inputValue("#compute-key"),"unsaved-edit");assert.equal(posts.length,1);
});
test("Prepare CPU jobs · late receipt cannot revive an overdue host or replace a newer login",async t=>{
  const {p,current,incoming,reopen,finish,posts}=await pendingPreparation(t);
  Object.assign(current.explorer,{online:false,issue:"Capacity report overdue",prepare_cpu:false});
  Object.assign(incoming.explorer,{available:true,prepare_cpu:false});
  Object.assign(current.faucet,{revision:8,label:"New login",jobs:false,prepare_cpu:false});
  incoming.faucet.last_seen=now+11;
  await reopen();await finish();await p.waitForSelector("#cpu-status:has-text('Image ready')");
  await p.selectOption("#server","explorer");assert.match(await p.innerText("#server-state"),/Report overdue/);
  await p.selectOption("#server","faucet");assert.match(await p.innerText("#server-state"),/Monitor only/);
  assert.equal(await p.textContent("#server option:checked"),"New login");assert.equal(posts.length,1);
});
test("Prepare CPU jobs · late receipt withdraws tied capacity and keeps a newer sample",async t=>{
  const {p,current,incoming,reopen,finish,posts}=await pendingPreparation(t);
  Object.assign(current.explorer,{available:true,prepare_cpu:false});
  Object.assign(incoming.explorer,{online:false,issue:"Capacity report overdue",prepare_cpu:false});
  Object.assign(current.faucet,{available:true,prepare_cpu:false,last_seen:now+16});
  incoming.faucet.last_seen=now+10;
  await reopen();await finish();await p.waitForSelector("#cpu-status:has-text('Image ready')");
  await p.selectOption("#server","explorer");assert.match(await p.innerText("#server-state"),/Report overdue/);
  await p.selectOption("#server","faucet");assert.match(await p.innerText("#server-state"),/CPU available/);
  assert.equal(posts.length,1);
});
test("Prepare CPU jobs · a late login change never rebases an open SSH edit",async t=>{
  const {p,incoming,reopen,finish,posts}=await pendingPreparation(t);
  Object.assign(incoming.explorer,{revision:10,jobs:false,prepare_cpu:false});
  await reopen();await p.selectOption("#server","explorer");await p.click("#ssh-open");
  await p.fill("#ssh-label","Unsaved label");await finish();
  await p.waitForSelector("#server-state:has-text('Monitor only')");
  assert.equal(await p.inputValue("#server"),"explorer");await p.click("#ssh-save");
  await p.waitForSelector("#resource-status:has-text('changed while you were editing')");
  assert.equal(await p.inputValue("#ssh-label"),"Unsaved label");assert.equal(posts.length,1);
});
test("Prepare CPU jobs · a different sign-in does not inherit the earlier preparation",async t=>{
  const {p,user,incoming,reopen,finish,posts}=await pendingPreparation(t);
  Object.assign(incoming.explorer,{revision:10,label:"Other login",jobs:false,prepare_cpu:false});
  await reopen();user.fresh_until+=300;await p.clock.fastForward(5500);
  await p.waitForSelector("#cpu-status",{state:"hidden"});await finish();await p.clock.fastForward(1200);
  assert.ok(await p.isHidden("#cpu-status"));await p.selectOption("#server","explorer");
  assert.equal(await p.textContent("#server option:checked"),"Explorer West");
  assert.ok(await p.isEnabled("#prepare-cpu"));assert.equal(posts.length,1);
});
for(const lost of [false,true])
test("Prepare CPU jobs · reopened slot settles a late "+(lost?"lost":"successful")+" receipt during a provider edit",async t=>{
  const {p,inventory,handlers,posts}=await cpuPreparationPage(t);
  const start=Promise.withResolvers(),ack=Promise.withResolvers();
  handlers.resource=()=>{start.resolve();return ack.promise;};
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");await start.promise;
  await p.click("#resources summary");await p.waitForSelector("#resource-body",{state:"hidden"});
  delete inventory.servers.sequencer.prepare_cpu;
  await p.click("#resources summary");await p.waitForSelector("#cpu-status:has-text('Preparing')");
  await p.fill("#compute-key","unsaved-provider-edit");
  const s=inventory.servers.sequencer;
  Object.assign(s,{available:true,last_seen:now+10});delete s.cpu_reason;
  ack.resolve(lost?"drop":{...inventory,selected:"sequencer",preparation:"ready"});
  await p.waitForSelector(lost?"#cpu-status:has-text('unconfirmed')":"#cpu-status:has-text('Image ready')");
  await p.clock.fastForward(68000);
  assert.equal(await p.inputValue("#compute-key"),"unsaved-provider-edit");
  if(!lost)assert.match(await p.innerText("#server-state"),/CPU availability pending/);
  await p.fill("#compute-key","");await p.click("#resource-refresh");
  await p.waitForSelector("#server-state:has-text('CPU available')");
  assert.match(await p.innerText("#cpu-status"),lost?/unconfirmed/:/image ready/);
  assert.equal(posts.length,1);
});
test("Prepare CPU jobs · image receipt supersedes the old check without offering capacity",async t=>{
  const {p,inventory,handlers,posts}=await cpuPreparationPage(t);
  handlers.resource=()=>({...inventory,selected:"sequencer",preparation:"ready"});
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");
  await p.waitForSelector("#cpu-status:has-text('Image ready')");
  assert.match(await p.innerText("#server-state"),/CPU availability pending/);
  assert.doesNotMatch(await p.innerText("#server-state"),/missing|CPU available/);
  assert.ok(await p.isHidden("#prepare-cpu"));
  inventory.servers.sequencer.last_seen=now+14;
  await p.clock.fastForward(31000);await p.waitForSelector("#prepare-cpu:enabled");
  assert.ok(await p.isHidden("#cpu-status"));assert.equal(posts.length,1);
});
for(const kind of ["automatic","manual"])
test("Prepare CPU jobs · lost receipt also survives a failed "+kind+" read",async t=>{
  const {p,inventory,handlers,posts}=await cpuPreparationPage(t);
  handlers.resource=()=>"drop";
  p.once("dialog",d=>d.accept());await p.click("#prepare-cpu");
  await p.waitForSelector("#cpu-status:has-text('unconfirmed')");
  handlers.resources=()=>"drop";
  if(kind==="manual")await p.click("#resource-refresh");
  else await p.clock.fastForward(31000);
  await p.waitForSelector("#resource-status:has-text('Image preparation unconfirmed')");
  handlers.resources=()=>inventory;
  await p.click("#resource-refresh");await p.waitForSelector("#cpu-status:has-text('unconfirmed')");
  assert.ok(await p.isDisabled("#prepare-cpu"));
  assert.equal(posts.length,1);
});

for(const width of [320,1180])test("Earlier research only · empty board, historical amendment and exact lost receipt at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  let research=[];
  handlers.briefing=()=>({items:[],threads:[],retired:[],research,research_readers:["eng"]});
  handlers["research-scope"]=body=>{
    if(posts.length===1)return "drop";
    research=[{...research[0],...body,scope_revision:body.scope_revision+1,reviewer:"owner"}];
    return {ok:true,scope_id:7,scope_revision:research[0].scope_revision,decision:body.decision};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes");
  assert.ok(await board.isHidden());
  assert.equal(await p.getByText("Assign public research",{exact:true}).count(),0);
  research=[{scope_id:7,scope_revision:1,author:"dev-1",title:"Client comparison",
    brief:"Compare all clients.",criterion:"Report method support.",subjects:["Red","Blue","Green","Amber"],
    trial_rule:null,decision:"assign",reviewer:"owner"}];
  await p.clock.fastForward(31000);
  await board.waitFor();
  await board.locator("summary").click();
  assert.equal(await board.getByText("Assign public research",{exact:true}).count(),0);
  await board.getByText("Amend scope").click();
  const form=p.locator("dialog[open] form");
  await form.locator('[name="subjects"]').fill("Red\nＲＥＤ");
  await form.locator('[name="reason"]').fill("Clarify subject scope.");
  await form.getByRole("button",{name:"Save new version"}).click();
  assert.equal(posts.length,0);
  await form.locator('[name="subjects"]').fill("Blue");
  await form.locator('[name="brief"]').fill("Check Blue only.");
  await form.locator('[name="reason"]').fill("One client per historical assignment.");
  await form.getByRole("button",{name:"Save new version"}).click();
  await form.getByText(/Save unconfirmed/).waitFor();
  await p.clock.fastForward(4000);
  assert.equal(posts.length,1);
  await form.getByRole("button",{name:"Check save"}).click();
  await board.getByText(/Required subjects · Blue/).waitFor();
  assert.deepEqual(posts[0],posts[1]);
  assert.deepEqual(posts[0],{op:"research-scope",body:{version:7,request_id:posts[0].body.request_id,
    member_id:"dev-1",decision:"amend",scope_id:7,scope_revision:1,brief:"Check Blue only.",
    criterion:"Report method support.",trial_rule:null,subjects:["Blue"],reason:"One client per historical assignment."}});
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

async function activeReviewField(field){
  assert.ok(await field.evaluate(el=>{
    const r=el.getBoundingClientRect(),body=el.closest(".review-body").getBoundingClientRect();
    return el===document.activeElement&&r.top>=body.top+4&&r.bottom<=body.bottom-4;
  }));
}

async function reviewActions(p,dialog){
  const visible=async()=>{
    const buttons=dialog.locator("form > .buttons button");
    assert.equal(await buttons.count(),2);
    assert.ok(await buttons.evaluateAll(items=>items.every(el=>{
      const r=el.getBoundingClientRect();
      return r.height>=44&&r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth&&
        [r.top+5,r.bottom-5].every(y=>el.contains(document.elementFromPoint(r.x+r.width/2,y)));
    })));
  };
  await visible();
  const original=p.viewportSize();
  if(original.width===320){
    await p.setViewportSize({width:568,height:320});await visible();
    await p.setViewportSize(original);await visible();
  }
}

for(const width of [320,1180])test("Research assignment · review missing terms on the original version at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const item={decision:"verify",trial_rule:{trial_check:"observe",minimum_executions:1},job:47,scope_id:4,scope_revision:3,author:"dev-1",title:"Measure reliability",
    brief:"Compare both systems",criterion:"Three runs of each must meet the target.",subjects:["Performance"]};
  let verified=false;
  handlers.briefing=()=>({items:[],threads:[],retired:[],research:verified?[]:[item],benchmarks:["sample one","sample two"]});
  handlers["research-scope"]=body=>{
    verified=true;
    if(width===1180&&posts.length===1)return "drop";
    return {ok:true,scope_id:4,scope_revision:3,job:47,decision:"verify",accepted:width===320};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator("dialog[open] form");
  await board.locator("summary").click();
  assert.equal(await board.getByText("Amend scope").count(),0);
  await board.getByText("Review earlier evidence").click();
  await form.getByText(item.brief).waitFor();
  const type=form.getByLabel("Compute evidence");
  assert.equal(await type.locator("option[value=none]").count(),0);
  await type.selectOption("meet_target");
  await form.getByLabel("sample one").selectOption("3");
  await form.getByLabel("sample two").selectOption("3");
  await form.getByLabel("Reason for this decision").fill("Original approval.");
  await form.getByRole("button",{name:"Confirm original terms"}).click();
  if(width===1180){
    await form.getByText(/Save unconfirmed/).waitFor();
    await p.clock.fastForward(31000);
    await board.waitFor({state:"hidden"});
    assert.ok(await form.isVisible());
    assert.ok(await form.getByLabel("Compute evidence").isDisabled());
    await form.getByRole("button",{name:"Check save"}).click();
    assert.deepEqual(posts[0],posts[1]);
  }
  await form.getByText(width===320?/saved receipts meet/:/remains uncredited/).waitFor();
  await board.waitFor({state:"hidden"});
  assert.ok(await form.isVisible());
  await form.getByRole("button",{name:"Done"}).click();
  const [request]=posts.filter(r=>r.op==="research-scope");
  assert.equal(request.body.scope_revision,3);
  assert.equal(request.body.job,47);
  assert.deepEqual(request.body.trial_rule,{trial_check:"meet_target",minimum_executions:6,
    benchmark_minimums:{"sample one":3,"sample two":3}});
  await board.getByText("Review earlier evidence").waitFor({state:"detached"});
  await open("/#activity");
  assert.ok(await board.isHidden());
  assert.equal(await p.locator(".research-editor[open]").count(),0);
});

for(const width of [320,1180])test("Earlier research amendment · explicit evidence and revision at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const benchmarks=["experiment-one","other experiment"];
  let item={scope_id:12,scope_revision:1,author:"dev-1",title:"Independent comparison",
    brief:"Use an appropriate local comparison.",criterion:"All measurements must pass.",subjects:["Methods"],
    trial_rule:null,decision:"assign",reviewer:"owner"};
  handlers.briefing=()=>({items:[],threads:[],retired:[],research:item?[item]:[],benchmarks});
  handlers["research-preview"]=body=>{
    const {benchmark_minimums,...rule}=body.trial_rule;
    return {trial_rule:rule,trial_approved:true,benchmark_minimums};
  };
  handlers["research-scope"]=body=>{
    const {benchmark_minimums,...rule}=body.trial_rule;
    item={...item,...body,scope_revision:body.scope_revision+1,trial_rule:rule,benchmark_minimums,trial_approved:true,
          reviewer:"owner"};
    return {ok:true,scope_id:12,scope_revision:item.scope_revision,decision:body.decision};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator("dialog[open] form");
  await board.locator("summary").click();await board.getByText("Amend scope").click();
  await form.getByLabel("Reason").fill("Confirm the actual experimental split.");
  await form.getByLabel("Public brief").fill("Use an appropriate local comparison.");
  await form.getByLabel("Success criterion").fill("All measurements must pass.");
  await form.getByLabel("Required subjects").fill("Methods");
  const check=form.getByRole("button",{name:"Check required runs"});
  const counts=benchmarks.map(name=>form.getByLabel(name,{exact:true}));
  await form.getByLabel("Compute evidence").selectOption("meet_target");
  await check.click();
  await form.getByText(/Set runs by benchmark/).waitFor();
  assert.ok(await counts[0].evaluate(el=>document.activeElement===el));
  assert.equal(posts.length,0);
  await counts[0].selectOption("3");
  await counts[1].selectOption("1");
  assert.equal(await form.getByLabel("Minimum distinct runs").inputValue(),"4");
  await check.click();
  await form.getByText(/experiment-one × 3, other experiment × 1/).waitFor();
  const approval={trial_check:"meet_target",minimum_executions:4,benchmark_minimums:{"experiment-one":3,"other experiment":1}};
  assert.deepEqual(posts[0].body.trial_rule,approval);
  const subjects=form.getByLabel("Required subjects");
  const notice=form.getByText(/distinct subjects/);
  await subjects.fill("Methods\nMETHODS");
  await form.getByRole("button",{name:"Save new version"}).click();
  await notice.waitFor();
  await activeReviewField(subjects);
  assert.equal(posts.length,1);
  await subjects.fill("Methods\nResults");
  assert.equal(await notice.isVisible(),false);
  await check.click();
  await form.getByText(/experiment-one × 3, other experiment × 1/).waitFor();
  assert.equal(await notice.isVisible(),false);
  await form.getByRole("button",{name:"Save new version"}).click();
  await board.getByText(/#12 v2/).waitFor();
  await board.getByRole("button",{name:"Amend scope"}).click();
  assert.deepEqual(posts.find(r=>r.op==="research-scope").body.trial_rule,approval);
  assert.equal(await counts[0].inputValue(),"3");
  assert.equal(await counts[1].inputValue(),"1");
  await form.getByLabel("Success criterion").fill("Any four measurements must pass.");
  await form.getByLabel("Any eligible benchmark").check();
  assert.ok(await counts[0].isDisabled());
  await form.getByText(/No minimum applies to an individual benchmark/).waitFor();
  assert.equal(await form.getByText(/Only selected benchmarks/).count(),0);
  await check.click();
  await form.locator('[role="status"]').getByText(/Minimum distinct executions/).waitFor();
  assert.deepEqual(posts.at(-1).body.trial_rule,{...approval,benchmark_minimums:{}});
  await form.locator('[role="status"]').getByText("Any eligible benchmark counts toward the total.").waitFor();
  await form.getByLabel("Any eligible benchmark",{exact:true}).uncheck();
  await form.getByText(/Only selected benchmarks/).waitFor();
  assert.equal(await counts[0].inputValue(),"3");
  assert.equal(await counts[1].inputValue(),"1");
});

for(const width of [320,1180])test("Earlier research amendment · check required runs without approving anything at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  let item={scope_id:12,scope_revision:1,author:"dev-1",title:"Compare",
    brief:"Initial report",criterion:"All runs must meet their targets.",subjects:["Benchmarks"],
    trial_rule:null,decision:"assign",reviewer:"owner"},release;
  const rule={trial_check:"meet_target",minimum_executions:4};
  const split={"lookup-v1":3,"zksys-rpc-v1":1};
  handlers.briefing=()=>({items:[],threads:[],benchmarks:Object.keys(split),retired:[],research:item?[item]:[]});
  handlers["research-preview"]=async body=>{
    if(body.trial_rule?.minimum_executions<4)
      return {status:400,code:"trial_rule",field:"minimum_executions",error:"Choose at least 4 distinct runs to meet this assignment."};
    if(body.brief==="First draft")await new Promise(resolve=>{release=resolve;});
    if(body.brief==="Account changed")return {status:403,error:"Owner permission required."};
    return {trial_rule:rule,trial_approved:true,benchmark_minimums:body.trial_rule.benchmark_minimums};
  };
  handlers["research-scope"]=body=>{
    item={...item,...body,scope_revision:body.scope_revision+1,trial_rule:rule,benchmark_minimums:split,
      reviewer:"owner",trial_approved:true,waiting:"Waiting for the managed session allowance."};
    return {ok:true,scope_id:12,scope_revision:item.scope_revision,decision:body.decision};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator("dialog[open] form");
  await board.locator("summary").click();await board.getByText("Amend scope").click();
  await form.getByLabel("Reason").fill("Private historical review.");
  const brief=form.getByLabel("Public brief"),criterion=form.getByLabel("Success criterion");
  await brief.fill("First draft");
  await criterion.fill("All runs must meet their targets.");
  const chooseRuns=async(a,b)=>{
    await form.getByLabel("lookup-v1",{exact:true}).selectOption(String(a));
    await form.getByLabel("zksys-rpc-v1",{exact:true}).selectOption(String(b));
  };
  await form.getByLabel("Compute evidence").selectOption("meet_target");
  await chooseRuns(3,1);
  const check=form.getByRole("button",{name:"Check required runs"});
  assert.equal(await check.getAttribute("type"),"button");
  assert.equal(await form.getByRole("button",{name:"Cancel"}).getAttribute("type"),"button");
  const breakdown=form.getByText(/Required runs by benchmark/);
  assert.equal(posts.length,0);
  await check.click();
  await form.getByText("Checking…").waitFor();
  const busy=form.getByRole("button",{name:"Checking…"});
  assert.equal(await busy.getAttribute("aria-disabled"),"true");
  assert.ok(await busy.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");
  assert.equal(posts.length,1);
  await brief.fill("Run three trials of lookup-v1 and one of zksys-rpc-v1.");
  release();
  await check.waitFor();
  await check.click();
  await breakdown.waitFor();
  assert.match(await breakdown.innerText(),/lookup-v1 × 3, zksys-rpc-v1 × 1/);
  assert.deepEqual(posts.map(r=>r.op),["research-preview","research-preview"]);
  assert.deepEqual(Object.keys(posts[1].body).sort(),["brief","criterion","decision","member_id","scope_id","scope_revision","trial_rule"]);
  await form.getByLabel("Minimum distinct runs").selectOption("3");
  await breakdown.waitFor({state:"hidden"});
  await check.click();
  await form.getByText(/Choose at least 4/).waitFor();
  const count=form.getByLabel("Minimum distinct runs");
  assert.ok(await count.evaluate(el=>el===document.activeElement));
  await criterion.fill("All runs must meet their targets. Include a summary.");
  assert.equal(await form.getByText(/Choose at least 4/).isVisible(),false);
  assert.deepEqual(posts.map(r=>r.op),["research-preview","research-preview","research-preview"]);
  await count.selectOption("4");
  const agreed=await brief.inputValue();
  await brief.fill("Account changed");
  await check.press("Enter");
  const denied=form.getByText(/Only the owner can check/);
  await denied.waitFor();
  assert.ok(await check.evaluate(el=>el===document.activeElement));
  await brief.fill("One additional run");
  await chooseRuns(2,1);
  assert.equal(await denied.isVisible(),false);
  await check.press("Enter");
  const extra=form.getByText("To reach 4 total, add 1 more run on either benchmark.");
  await extra.waitFor();
  await chooseRuns(3,1);
  await brief.fill(agreed);
  assert.equal(await extra.isVisible(),false);
  await form.getByLabel("Required subjects").fill("Benchmarks");
  await check.click();
  await breakdown.waitFor();
  await reviewActions(p,p.locator(".research-editor"));
  await form.getByRole("button",{name:"Save new version"}).click();
  await board.getByText(/#12 v2/).waitFor();
  await board.getByText("Amend scope").click();
  await chooseRuns(2,2);
  await criterion.fill("Run two trials of each benchmark locally.");
  await form.getByLabel("Reason").fill("Private review note");
  await check.click();
  await form.getByText(/lookup-v1 × 2, zksys-rpc-v1 × 2/).waitFor();
  const last=posts.at(-1);
  assert.equal(last.op,"research-preview");
  assert.equal(last.body.scope_revision,2);
  for(const key of ["reason","subjects","request_id","title"])assert.ok(!(key in last.body));
  assert.ok(await form.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await form.getByRole("button",{name:"Cancel"}).click();
  assert.equal(posts.filter(r=>r.op==="research-scope").length,1);
});

for(const width of [320,1180])test("Research assignment · stale edit stays readable until the board reloads at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const item={trial_rule:null,scope_id:15,scope_revision:1,author:"dev-1",decision:"assign",title:"Check the reports",
    brief:"Read the reports.",criterion:"Compare the dates.",subjects:["Published results"],reviewer:"owner"};
  const latest={...item,criterion:"Compare the dates and totals.",scope_revision:2};
  let changed=false,release;
  const later=new Promise(resolve=>{release=resolve;});
  handlers.briefing=async()=>{
    if(changed)await later;
    return {items:[],threads:[],retired:[],research:[changed?latest:item]};
  };
  handlers["research-preview"]=()=>{
    changed=true;
    return {status:409,error:"Reopen the latest assignment."};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator("dialog[open] form");
  await board.locator("summary").click();
  const amend=board.getByRole("button",{name:"Amend scope"});
  await amend.click();
  const criterion=form.getByLabel("Success criterion");
  await criterion.fill("Compare their samples.");
  await form.getByRole("button",{name:"Check required runs"}).click();
  await form.getByText(/The assignment changed/).waitFor();
  assert.equal(await criterion.inputValue(),"Compare their samples.");
  assert.ok(await form.getByRole("button",{name:"Save new version"}).isDisabled());
  await criterion.fill("A change for my next draft.");
  await form.getByText(/The assignment changed/).waitFor();
  await form.getByRole("button",{name:"Cancel"}).click();
  await board.getByRole("button",{name:"Refresh assignments"}).waitFor();
  assert.equal(await amend.count(),0);
  release();
  await board.getByText(/#15 v2/).waitFor();
  await amend.click();
  assert.equal(await criterion.inputValue(),latest.criterion);
  await form.getByRole("button",{name:"Cancel"}).click();
  assert.deepEqual(posts.map(r=>r.op),["research-preview"]);
});

for(const width of [320,1180])test("Earlier research amendment · clarify evidence, retry and retain target at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  let item={scope_id:12,scope_revision:1,author:"dev-1",title:"Benchmark drift",
    brief:"Measure the difference on fresh runs.",criterion:"Report the measured values.",subjects:["Drift"],
    decision:"propose"};
  handlers.briefing=()=>({items:[],threads:[],benchmarks:["Sample"],measurements:{Sample:{metric:"latency",unit:"ms"}},
    retired:[],research:item?[item]:[]});
  handlers["research-scope"]=body=>{
    if(posts.length===1)return {status:400,code:"trial_rule",error:"Choose a compute check for this brief."};
    if(posts.length===2)return "drop";
    item={...item,...body,author:"dev-1",scope_id:12,scope_revision:(body.scope_revision||0)+1,
      reviewer:"owner",trial_approved:!!body.trial_rule,waiting:"Waiting for the managed session allowance."};
    return {ok:true,scope_id:12,scope_revision:item.scope_revision,decision:body.decision};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator("dialog[open] form");
  await board.locator("summary").click();await board.getByText("Amend scope").click();
  const mode=form.getByLabel("Compute evidence",{exact:true}),count=form.getByLabel("Minimum distinct runs");
  const comparison=form.getByLabel("Comparator"),target=form.getByLabel("Target",{exact:true});
  assert.equal(await mode.count(),1);
  assert.equal(await mode.inputValue(),"");
  assert.ok(await count.isHidden());
  await form.getByLabel("Reason").fill("Clarify past evidence.");
  await form.getByLabel("Public brief").fill("Measure the difference on fresh runs.");
  await form.getByLabel("Success criterion").fill("Report the measured values.");
  await form.getByLabel("Required subjects").fill("Drift");
  const send=form.getByRole("button",{name:"Save new version"});
  await send.click();
  assert.equal(posts.length,0);
  assert.ok(await mode.evaluate(el=>el===document.activeElement));
  await mode.selectOption("none");
  await send.click();
  await form.getByText("Choose a compute check for this brief.").waitFor();
  assert.equal(posts[0].body.trial_rule,null);
  assert.equal(await form.getByLabel("Public brief").inputValue(),"Measure the difference on fresh runs.");
  assert.ok(await mode.isEnabled());
  await mode.selectOption("equal_output");
  assert.equal(await count.inputValue(),"2");
  await form.getByLabel("Sample",{exact:true}).selectOption("4");
  assert.equal(await count.inputValue(),"4");
  await form.getByLabel("Any eligible benchmark").check();
  assert.equal(await count.inputValue(),"4");
  assert.ok(await count.locator('option[value="1"]').isDisabled());
  await mode.selectOption("target");
  await count.selectOption("3");
  await send.click();
  assert.equal(posts.length,1);
  await comparison.selectOption("lte");
  await form.getByText(/All runs must share a metric and unit/).waitFor();
  const any=form.getByLabel("Any eligible benchmark");
  await any.uncheck();
  await form.getByLabel("Sample",{exact:true}).selectOption("3");
  await form.getByText(/Measures latency \(ms\)/).waitFor();
  await any.check();
  await target.fill("0.50000000000000001");await send.click();
  assert.equal(posts.length,1);
  assert.match(await target.evaluate(el=>el.validationMessage),/rounding/);
  await target.fill("-1.250e-1");
  await activeReviewField(target);
  await reviewActions(p,p.locator(".research-editor"));
  assert.ok(await form.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await send.click();
  await form.getByText(/Save unconfirmed/).waitFor();
  assert.ok(await target.isDisabled());
  await p.clock.fastForward(5000);
  await form.getByRole("button",{name:"Check save"}).click();
  await board.getByText(/Minimum distinct executions · 3 · .*≤ -0\.125/).waitFor();
  await board.getByText(/Waiting for the managed session allowance/).waitFor();
  const rule={trial_check:"target",minimum_executions:3,comparator:"lte",target:-0.125,benchmark_minimums:{}};
  assert.equal(posts.length,3);
  assert.deepEqual(posts[1],posts[2]);
  assert.notEqual(posts[1].body.request_id,posts[0].body.request_id);
  assert.deepEqual(posts[1].body,{...posts[0].body,request_id:posts[1].body.request_id,trial_rule:rule});
  await board.getByText("Amend scope").click();
  assert.equal(await target.inputValue(),"-0.125");
  assert.equal(await comparison.inputValue(),"lte");
  assert.equal(await count.inputValue(),"3");
  await form.getByLabel("Success criterion").fill("Report the values to three decimal places.");
  await form.getByLabel("Reason").fill("Clarify presentation.");
  await form.getByRole("button",{name:"Save new version"}).click();
  await board.getByText(/#12 v3/).waitFor();
  assert.deepEqual(posts[3].body.trial_rule,rule);
  assert.equal(posts[3].body.scope_revision,2);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

for(const width of [320,1180])test("Research shows the required split before review at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const item={scope_id:2,scope_revision:1,author:"dev-1",decision:"assign",reviewer:"owner",
    title:"Compare fixtures",brief:"Run lookup-v1 twice. Run zksys-rpc-v1 twice.",
    criterion:"All runs must meet their targets.",subjects:["Replication"],trial_approved:true,
    trial_rule:{trial_check:"meet_target",minimum_executions:4},
    benchmark_minimums:{"lookup-v1":2,"zksys-rpc-v1":2}};
  handlers.briefing=()=>({items:[],threads:[],retired:[],research:[item]});
  await open("/#activity");
  const board=p.locator("#research-scopes");
  await board.locator("summary").click();
  await board.getByText(/Minimum distinct executions · 4/).waitFor();
  const split="Required runs by benchmark · lookup-v1 × 2, zksys-rpc-v1 × 2";
  const row=board.getByText(split,{exact:true});
  await row.waitFor({timeout:1800});
  assert.ok(await row.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
  await board.getByText("Amend scope").click();
  await p.locator(".research-editor").getByText(split,{exact:true}).waitFor();
  assert.equal(posts.length,0);
});

for(const width of [320,1180])test("Research amendment · an inferred observation needs a deliberate choice at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  let item={scope_id:1,scope_revision:1,author:"dev-1",decision:"assign",reviewer:"owner",
    title:"Compare samples",brief:"Collect two fresh runs.",criterion:"Report the measured values.",
    subjects:["Replication"],trial_rule:{trial_check:"observe",minimum_executions:2}};
  handlers.briefing=()=>({items:[],threads:[],benchmarks:["Sample"],retired:[],research:[item]});
  handlers["research-scope"]=body=>{
    if(posts.length===1)return {status:400,code:"trial_rule",error:"Choose a check for the revised criterion."};
    if(posts.length===2)return "drop";
    item={...item,...body,trial_approved:true,scope_revision:2};
    return {ok:true,scope_id:1,scope_revision:2,decision:"amend"};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator(".research-editor");
  await board.locator("summary").click();await board.getByText("Amend scope").click();
  await form.getByText(/Minimum distinct executions · 2 · Report the observed results/).waitFor();
  const mode=form.getByLabel("Compute evidence"),minimum=form.getByLabel("Minimum distinct runs");
  assert.equal(await mode.inputValue(),"");
  assert.ok(await minimum.isHidden());
  const criterion="Every value must be above 0.75.";
  await form.getByLabel("Success criterion").fill(criterion);
  await form.getByLabel("Reason").fill("Set a lower bound.");
  const save=form.getByRole("button",{name:"Save new version"});
  await save.click();
  assert.equal(posts.length,0);
  assert.ok(await mode.evaluate(el=>el===document.activeElement));
  await mode.selectOption("observe");
  await form.getByLabel("Any eligible benchmark").check();
  await save.click();
  await form.getByText("Choose a check for the revised criterion.").waitFor();
  assert.deepEqual(posts[0].body.trial_rule,{trial_check:"observe",minimum_executions:2,benchmark_minimums:{}});
  assert.equal(await form.getByLabel("Success criterion").inputValue(),criterion);
  assert.equal(await form.getByLabel("Reason").inputValue(),"Set a lower bound.");
  assert.ok(await mode.evaluate(el=>el===document.activeElement));
  await mode.selectOption("target");
  assert.equal(await minimum.inputValue(),"2");
  await form.getByLabel("Comparator").selectOption("gt");
  await form.getByLabel("Target",{exact:true}).fill("0.75");
  await save.click();
  await form.getByText(/Save unconfirmed/).waitFor();
  assert.ok(await mode.isDisabled());
  await p.clock.fastForward(5000);
  assert.equal(posts.length,2);
  await form.getByRole("button",{name:"Check save"}).click();
  await board.getByText(/Owner selected · Minimum distinct executions · 2 · Every value > 0.75/).waitFor();
  assert.deepEqual(posts[1],posts[2]);
  assert.notEqual(posts[0].body.request_id,posts[1].body.request_id);
  assert.deepEqual(posts[1].body,{...posts[0].body,request_id:posts[1].body.request_id,
    trial_rule:{trial_check:"target",minimum_executions:2,comparator:"gt",target:0.75,benchmark_minimums:{}}});
});

test("Research amendment · explicitly choosing the inferred check records and retains it",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:390});
  user.briefing=true;
  const rule={trial_check:"observe",minimum_executions:3};
  let item={scope_id:3,scope_revision:1,author:"dev-1",decision:"assign",title:"Check figures",
    subjects:["Drift"],brief:"Collect three runs.",criterion:"List the results.",trial_rule:rule};
  handlers.briefing=()=>({items:[],threads:[],benchmarks:["Sample"],retired:[],research:[item]});
  handlers["research-scope"]=body=>{
    item={...item,...body,trial_approved:!!body.trial_rule,scope_revision:body.scope_revision+1};
    return {ok:true,scope_id:3,scope_revision:item.scope_revision,decision:"amend"};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator(".research-editor");
  await board.locator("summary").click();await board.getByText("Amend scope").click();
  const mode=form.getByLabel("Compute evidence"),save=form.getByRole("button",{name:"Save new version"});
  await mode.selectOption("observe");
  await form.getByLabel("Any eligible benchmark").check();
  assert.equal(await form.getByLabel("Minimum distinct runs").inputValue(),"3");
  await form.getByLabel("Reason").fill("I accept different results.");
  await save.click();await board.getByText(/#3 v2/).waitFor();
  assert.deepEqual(posts[0].body.trial_rule,{...rule,benchmark_minimums:{}});
  await board.getByText("Amend scope").click();
  assert.equal(await mode.inputValue(),"observe");
  await form.getByLabel("Success criterion").fill("Report all results with units.");
  await form.getByLabel("Reason").fill("Clarify the report.");
  await save.click();await board.getByText(/#3 v3/).waitFor();
  assert.deepEqual(posts[1].body.trial_rule,{...rule,benchmark_minimums:{}});
});

test("Research amendment · an obsolete target stays out and a denied retry stops",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:320});
  user.briefing=true;
  const item={scope_id:1,scope_revision:2,author:"dev-1",decision:"amend",title:"Check figures",
    subjects:["Drift"],brief:"Collect two runs.",criterion:"Measure the change.",
    trial_rule_error:"Review the old target.",trial_rule:{trial_check:"target",minimum_executions:2,
      comparator:"gt",target:12}};
  handlers.briefing=()=>({items:[],threads:[],benchmarks:["Sample"],retired:[],research:[item]});
  handlers["research-scope"]=()=>posts.length===1?"drop":{status:403,error:"Owner only."};
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator(".research-editor");
  await board.locator("summary").click();await board.getByText("Amend scope").click();
  await form.getByText(/Recorded requirement · Minimum distinct executions · 2 · Every value > 12/).waitFor();
  const mode=form.getByLabel("Compute evidence");
  assert.equal(await mode.inputValue(),"");
  await mode.selectOption("target");
  assert.equal(await form.getByLabel("Comparator").inputValue(),"");
  assert.equal(await form.getByLabel("Target",{exact:true}).inputValue(),"");
  await mode.selectOption("observe");
  await form.getByLabel("Any eligible benchmark").check();
  await form.getByLabel("Success criterion").fill("Report each measurement.");
  await form.getByLabel("Reason").fill("Follow the revised criterion.");
  await form.getByRole("button",{name:"Save new version"}).click();
  await form.getByText(/Save unconfirmed/).waitFor();
  assert.deepEqual(posts[0].body.trial_rule,{trial_check:"observe",minimum_executions:2,benchmark_minimums:{}});
  await form.getByRole("button",{name:"Check save"}).click();
  await form.getByText(/Only the owner can edit research/).waitFor();
  assert.ok(await form.locator("[type=submit]").isDisabled());
  assert.equal(await form.getByText("Check save").count(),0);
  assert.deepEqual(posts[0],posts[1]);
  assert.ok(await form.getByRole("button",{name:"Cancel"}).evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");
  await form.waitFor({state:"hidden"});
  assert.equal(posts.length,2);
});

test("Research assignment · amend a held requirement without carrying a target into an observation",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:390});
  user.briefing=true;
  const holding="Clarify how the executions should be compared.";
  let item={scope_id:9,scope_revision:3,author:"dev-1",decision:"propose",title:"Verify drift",
    subjects:["Drift"],brief:"Use two independent runs.",criterion:"Review drift.",trial_rule_error:holding,
    trial_rule:{trial_check:"observe",minimum_executions:2}};
  const items=[{id:19,title:"Earlier result",lead_id:"dev-1",category:"Task",status:"completed",updated_at:now,
    spent:7,quality:{status:"unscored"},research_scope:{scope_id:7,scope_revision:2,subjects:item.subjects,
      reviewer:"owner",trial_rule_error:holding,trial_rule:{trial_check:"observe",minimum_executions:1}}}];
  handlers.briefing=()=>({items,threads:[],benchmarks:["Sample"],retired:[],research:[item]});
  handlers["research-scope"]=body=>{
    item={...item,...body,reviewer:"owner",scope_revision:4,trial_rule_error:undefined};
    return {ok:true,scope_id:9,scope_revision:4,decision:body.decision};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator("dialog[open] form");
  await board.locator("summary").click();
  assert.match(await board.innerText(),/Clarify how/);
  assert.doesNotMatch(await board.innerText(),/Ready for a test plan|Review subjects/);
  await board.getByText("Amend scope").click();
  const mode=form.getByLabel("Compute evidence",{exact:true});
  assert.equal(await mode.inputValue(),"");
  await mode.selectOption("target");
  await form.getByLabel("Comparator").selectOption("gte");
  await form.getByLabel("Target",{exact:true}).fill("0");
  await mode.selectOption("observe");
  await form.getByLabel("Any eligible benchmark").check();
  await form.getByLabel("Minimum distinct runs").selectOption("2");
  assert.ok(await form.getByLabel("Target",{exact:true}).isHidden());
  await form.getByLabel("Reason").fill("Allow negative findings.");
  await form.getByRole("button",{name:"Save new version"}).click();
  await board.getByText(/#9 v4/).waitFor();
  await board.getByText(/Minimum distinct executions · 2 · Report the observed results/).waitFor();
  assert.deepEqual(posts[0].body.trial_rule,{trial_check:"observe",minimum_executions:2,benchmark_minimums:{}});
  assert.doesNotMatch(await board.innerText(),/Clarify how/);
  const task=p.locator("#initiatives article");
  await task.locator("summary").click();
  assert.match(await task.innerText(),/Clarify how/);
  assert.match(await task.innerText(),/\$0\.07 reported/);
  assert.doesNotMatch(await task.innerText(),/Earned one|Criterion met|Verified/);
});

test("Research proposal · strengthen observations, then explicitly reset only with a new criterion",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:320});
  user.briefing=true;
  let item={scope_id:8,scope_revision:1,author:"dev-1",decision:"propose",title:"Check public data",
    subjects:["Backlog"],brief:"Review the published figures.",criterion:"Report remaining work.",
    trial_rule:{minimum_executions:2,trial_check:"observe"}};
  handlers.briefing=()=>({items:[],threads:[],benchmarks:["Sample"],retired:[],research:[item]});
  handlers["research-scope"]=body=>{
    item={...item,...body,reviewer:"owner",trial_approved:!!body.trial_rule,scope_revision:body.scope_revision+1};
    return {ok:true,scope_id:8,scope_revision:item.scope_revision,decision:body.decision};
  };
  await open("/#activity");
  const board=p.locator("#research-scopes"),form=p.locator(".research-editor");
  await board.locator("summary").click();await board.getByText("Review subjects").click();
  const mode=form.getByLabel("Compute evidence"),minimum=form.getByLabel("Minimum distinct runs");
  assert.equal(await mode.inputValue(),"observe");
  await mode.selectOption("target");await form.getByLabel("Comparator").selectOption("eq");
  await form.getByLabel("Target",{exact:true}).fill("0");
  await form.getByLabel("Reason").fill("Confirm an empty backlog.");
  const confirm=form.getByRole("button",{name:"Confirm subjects"});
  await form.getByLabel("Any eligible benchmark").check();
  await minimum.selectOption("1");await confirm.click();
  await form.getByText(/Use Amend scope to change/).waitFor();assert.equal(posts.length,0);
  await minimum.selectOption("8");await confirm.click();
  await board.getByText(/Owner selected · Minimum distinct executions · 8 · Every value = 0/).waitFor();
  assert.deepEqual(posts[0].body.trial_rule,{trial_check:"target",minimum_executions:8,comparator:"eq",target:0,benchmark_minimums:{}});
  await board.getByText("Amend scope").click();
  await mode.selectOption("none");await form.getByLabel("Reason").fill("Reading only.");
  const save=form.getByRole("button",{name:"Save new version"});
  await save.click();await form.getByText(/Update the success criterion/).waitFor();
  assert.equal(await form.getByLabel("Success criterion").evaluate(el=>el===document.activeElement),true);
  assert.equal(posts.length,1);
  await form.getByLabel("Success criterion").fill("Cite the published figures.");
  await save.click();await board.getByText(/No compute runs required/).waitFor();
  assert.equal(posts[1].body.trial_rule,null);
  assert.equal(posts[1].body.scope_revision,2);
});

test("Research proposal review, stale version and task credit remain distinct",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:390});
  user.briefing=true;
  const subjects=["Red","Blue","Green","Amber"];
  let assignment={scope_id:9,scope_revision:1,author:"dev-1",decision:"propose",title:"Compare four clients",
    trial_rule:{minimum_executions:2,trial_check:"equal_output"},
    subjects:["Red"],brief:"Check the method.",criterion:"Cover Red, Blue, Green and Amber."};
  const items=[true,false,null].map((credit,i)=>({
    id:4+i,title:"Client comparison "+i,lead_id:"dev-1",category:"Task",status:"completed",updated_at:now,
    quality:credit===null?{status:"unscored"}:{status:"met",credit},
    research_scope:credit===null?null:{scope_id:i+1,scope_revision:2,subjects,reviewer:"eng"}
  }));
  handlers.briefing=()=>({items,threads:[],benchmarks:["Sample"],retired:[],research:[assignment]});
  handlers["research-scope"]=body=>{
    assignment={...assignment,scope_revision:assignment.scope_revision+1,reviewer:"owner",
      decision:"confirm",subjects,reason:"All clients independently checked."};
    if(body.decision==="decline")return {status:409,error:"Assignment changed"};
    return {ok:true,scope_id:9,scope_revision:2,decision:"confirm"};
  };
  await open("/#activity");
  await p.getByText(/Earlier research assignments · 1 awaiting review/).click();
  await p.locator("#research-scopes").getByText(/Minimum distinct executions · 2 · All outputs must match/).waitFor();
  await p.getByRole("button",{name:"Review subjects"}).click();
  await p.locator("dialog[open]").getByText(/All outputs must match/).waitFor();
  const form=p.locator("dialog[open] form");
  await form.getByLabel("Any eligible benchmark").check();
  await form.locator('[name="subjects"]').fill("Blue");
  await form.locator('[name="reason"]').fill("Include all four.");
  await form.getByRole("button",{name:"Confirm subjects"}).click();
  await form.getByText(/Use Amend scope/).waitFor();
  assert.equal(posts.length,0);
  await form.locator('[name="subjects"]').fill(subjects.join("\n"));
  await form.getByRole("button",{name:"Confirm subjects"}).click();
  await p.getByText(/Required subjects · Red, Blue, Green, Amber/).waitFor();
  assert.deepEqual(posts[0].body,{member_id:"dev-1",decision:"confirm",request_id:posts[0].body.request_id,
    version:7,scope_id:9,scope_revision:1,subjects,reason:"Include all four.",
    trial_rule:{minimum_executions:2,trial_check:"equal_output",benchmark_minimums:{}}});
  await p.getByRole("button",{name:"Close assignment"}).click();
  await form.locator('[name="reason"]').fill("This tab is stale.");
  await form.getByRole("button",{name:"Close assignment"}).click();
  await form.getByText(/assignment changed/).waitFor();
  assert.equal(await form.locator("[type=submit]").isDisabled(),true);
  await form.getByRole("button",{name:"Cancel"}).click();
  await p.getByText(/#9 v3/).waitFor();
  const receipts=p.locator("#initiatives details");
  for(const [i,phrase] of ["Earned one research milestone","No additional research credit","No independently confirmed scope"].entries()){
    await receipts.nth(i).locator("summary").click();
    await receipts.nth(i).getByText(phrase,{exact:false}).waitFor();
    if(i<2)await receipts.nth(i).getByText("Required subjects confirmed by Sam.").waitFor();
  }
  assert.equal(posts.length,2);
});

async function inspectionChat(t,width=390){
  const f=await portal(t,{width}),{p,open,handlers}=f;
  const snapshot=handlers.snapshot();
  handlers.snapshot=()=>({...snapshot,members:snapshot.members.map(m=>({...m,independent:true}))});
  handlers.messages=member=>({member,items:[{id:4,member_id:member,body:"Note from "+member,created_at:now}]});
  await open();await p.click("#branches button");await p.waitForSelector("#messages article");
  await p.click("#profile-toggle");await p.waitForSelector("#member-inspection");
  return f;
}
function inspectionReceipt(member,route="lab:local-one"){
  return {member,as_of:now,mode:"independent",settings:{voice:"ash",recall:3},
    model:{source:"agent",route:"Agent-managed",reason:"Model selection and credentials stay on the worker.",
      tools:[],choices:[],checks:[],
      recent:[{turn:8,route:"openai:previous",status:"completed",effort:"medium",input_tokens:23,
        output_tokens:8,cost_micros:null,elapsed_ms:900,at:now-1,step:"child"},
        {turn:7,route,status:"completed",effort:"low",input_tokens:10,output_tokens:2,cost_micros:0,at:now-2}]},
    attention:["Turn #6 is unconfirmed. Check the original provider receipt before repeating."],
    decisions:[{kind:"tool",tool:"12345678",version:2,action:"rollback",at:now-4}],
    tools:[{id:"12345678",name:"Parser",version:2,state:"rolled_back",tested:3,passed:3,restored:1,
      independent:{tested:2,passed:2},regression:{tested:5,passed:5}},
      {id:"12345678",name:"Parser",version:1,state:"approved",shared:true},
      {id:"abcdefgh",name:"Clip",version:3,state:"checked",awaiting:"manager-9",reviewer_name:"Jess Lane",reviews_left:2},
      {id:"23456789",name:"Search",version:2,state:"checked",awaiting:"coordinator",reviewer_name:"Aster",reviews_left:1}],
    permissions:[{id:4,action:"service_read",team:true,status:"active",calls_left:2,
      max_micros:1,remaining_micros:5,expires_at:now+86400}],
    usage:[{kind:"tasks",attempts:2,unknown:0,outcomes:1,negative:1,reported_micros:1250000,per_outcome_micros:1250000},
      {kind:"helper",attempts:1,unknown:1,outcomes:0,reported_micros:null},
      {kind:"ordinary",attempts:2,unknown:1,unallocated_attempts:1,outcomes:0,reported_micros:50000}]};
}

for(const width of [320,1180])test("Member inspection · owner only, explicit reads preserve chat at "+width,async t=>{
  const {p,handlers,reads,posts}=await inspectionChat(t,width);
  const count=()=>reads.filter(op=>op==="member-inspection").length;
  handlers["member-inspection"]=member=>inspectionReceipt(member);
  await p.click("#messages .reply-action");await p.fill("#draft","Check this first");
  await p.clock.fastForward(3800);
  assert.equal(count(),0);
  await p.click("#member-inspection > summary");
  const report=p.locator("#inspection-report");
  await report.getByText("Agent-managed model",{exact:true}).waitFor();
  assert.equal(await p.textContent("#member-inspection > summary"),"Shared activity & access");
  assert.match(await report.innerText(),/Check the original provider receipt/);
  for(const label of ["Historical hosted model receipts · 2","Recorded decisions · 1","Studio tool records · 4",
    "Studio operation grants · 1","Recorded usage and outcomes · 3"])
    assert.equal(await report.locator("summary").filter({hasText:label}).count(),1,label);
  for(const summary of await report.locator("summary").all())await summary.click();
  const shown=await report.innerText();
  for(const value of ["Model selection and credentials stay on the worker.","lab:local-one","23 in / 8 out",
    "Price unknown","$0.00","child","Next review by Jess Lane","2 sign-offs left","Final review by Aster",
    "Rolled back tool 12345678 v2","Restored v1","Shared now","Independent 2/2","Previous cases 5/5","Read from a service",
    "$0.000001 per call","$1.25 per outcome","1 negative","1 unpriced",
    "Shared cost split unknown · $0.05 reported"])assert.ok(shown.includes(value),value);
  assert.doesNotMatch(shown,/Saved voice ash|Next turn override|Independent checks|3 of 8/);
  assert.ok(await p.locator("#person-more").evaluate(e=>e.scrollWidth<=e.clientWidth));
  assert.ok(await p.locator("#detail").evaluate(e=>e.scrollWidth<=e.clientWidth));
  await p.clock.fastForward(8000);
  assert.equal(count(),1);
  handlers["member-inspection"]=member=>({...inspectionReceipt(member,"openai:changed"),permissions:[],attention:[]});
  await p.click("#inspection-refresh");
  await report.getByText(/#7 · openai:changed/).waitFor({state:"attached"});
  assert.doesNotMatch(await report.textContent(),/provider receipt|Read from a service/);
  assert.equal(count(),2);
  assert.equal(await p.inputValue("#draft"),"Check this first");
  assert.ok(await p.isVisible("#quote"));
  await p.click("#profile-toggle");
  assert.equal(await report.textContent(),"");
  await p.click("#profile-toggle");
  assert.ok(await p.isHidden("#inspection-refresh"));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Member inspection · empty independent profile describes local privacy and only Studio access at "+width,async t=>{
  const {p,handlers,reads,posts}=await inspectionChat(t,width);
  const empty=member=>{const data=inspectionReceipt(member);return {...data,
    model:{...data.model,recent:[]},attention:[],decisions:[],tools:[],permissions:[],usage:[]};};
  handlers["member-inspection"]=empty;
  assert.equal(reads.filter(op=>op==="member-inspection").length,0);
  await p.fill("#draft","Keep this private draft");
  await p.click("#member-inspection > summary");
  const report=p.locator("#inspection-report");
  await report.getByText("No current operation grants.",{exact:true}).waitFor();
  assert.match(await report.innerText(),/Private tools, inference history and costs stay with the agent/);
  assert.equal(await report.locator("summary").count(),0);
  assert.doesNotMatch(await report.textContent(),/Recent calls|No model receipts|No executable tools|lab:local-one|Saved voice ash/);
  handlers["member-inspection"]=member=>{const data=inspectionReceipt(member);return {...data,
    model:{...data.model,recent:[]},attention:[]};};
  await p.click("#inspection-refresh");
  await report.locator("summary").filter({hasText:"Studio operation grants · 1"}).waitFor();
  assert.equal(await report.locator("summary").count(),4);
  assert.doesNotMatch(await report.textContent(),/Historical hosted model receipts|lab:local-one|openai:previous/);
  for(const value of ["Recorded decisions · 1","Studio tool records · 4","Recorded usage and outcomes · 3"])
    assert.equal(await report.locator("summary").filter({hasText:value}).count(),1,value);
  assert.equal(await p.inputValue("#draft"),"Keep this private draft");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Member inspection · switch, late result and retry at "+width,async t=>{
  const {p,handlers,posts}=await inspectionChat(t,width);
  const pending=Promise.withResolvers(),started=Promise.withResolvers(),ids=[];
  handlers["member-inspection"]=member=>{
    ids.push(member);
    if(ids.length===1){started.resolve();return pending.promise;}
    if(ids.length===2)return inspectionReceipt("eng","lab:wrong-person");
    if(ids.length===3)return {error:"Private response withheld",status:503};
    return inspectionReceipt(member,"lab:developer");
  };
  await p.click("#member-inspection > summary");await started.promise;
  assert.ok(await p.isDisabled("#inspection-refresh"));
  await p.click("#reports button");await p.click("#profile-toggle");
  await p.click("#member-inspection > summary");
  const status=p.locator("#inspection-status"),report=p.locator("#inspection-report");
  await status.getByText(/Refresh to retry/).waitFor();
  assert.equal(await report.textContent(),"");
  await p.click("#inspection-refresh");
  await status.getByText(/Refresh to retry/).waitFor();
  assert.doesNotMatch(await status.textContent(),/Private response/);
  await p.click("#inspection-refresh");await report.getByText(/#7 · lab:developer/).waitFor({state:"attached"});
  const reply=p.waitForResponse(r=>r.url().endsWith("member-inspection&member=eng"));
  pending.resolve(inspectionReceipt("eng","lab:stale"));await reply;
  await p.clock.fastForward(3800);
  assert.doesNotMatch(await report.textContent(),/wrong-person|stale/);
  assert.match(await report.textContent(),/lab:developer/);
  assert.deepEqual(ids,["eng","dev-1","dev-1","dev-1"]);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Member standing · independent review opens the task without leaving the DM at "+width,async t=>{
  const {p,user,handlers,start,reads,posts}=await chatDesk(t,width);
  user.standing=true;
  handlers.snapshot().members.find(m=>m.id==="eng").independent=true;
  const title="Check the wallet upgrade";
  handlers["member-standing"]=member=>{
    assert.equal(member,"eng");
    return {member,as_of:now,work:{approved:1,changes:0,awaiting:1,contributions:2,checked:2,used:1,contested:0,
      latest:{title,key:"peer:31",outcome:"approved",at:now-245,reviewer:"coordinator"}}};
  };
  await start();await p.click("#rail-dms [data-thread='dm:eng']");
  await p.waitForSelector("#messages article");await p.fill("#draft","Save my place");
  assert.ok(!reads.includes("member-standing"));
  await p.click("#profile-toggle");
  const panel=p.locator("#profile-standing");
  const reviewed=panel.getByRole("button",{name:/Approved by Aster · 4m ago/});
  await reviewed.waitFor();
  assert.equal(await reviewed.getAttribute("title"),"Open task · "+title);
  assert.equal((await p.innerText("#person-more")).split(title).length,2);
  assert.match(await panel.innerText(),/1 approved · 1 awaiting review/);
  assert.match(await panel.innerText(),/2 contributions · Other operators checked 2 and used 1/);
  assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.equal(reads.filter(x=>x==="member-standing").length,1);
  if(width===320)await reviewed.click();
  else await reviewed.press("Enter");
  await p.waitForSelector("#side-work .task-title:has-text('Check the wallet upgrade')");
  assert.ok(await p.isVisible("#side-work .task-title:focus"));
  assert.equal(await panel.textContent(),"");
  assert.equal(await p.inputValue("#draft"),"Save my place");
  assert.deepEqual(posts,[]);
});

async function repairDesk(t,width){
  const {p,user,handlers,start,posts}=await chatDesk(t,width);
  user.standing=true;
  const repair={work:17,failed_work:8,repaired_version:3,failed_version:1,revision:0,
    status:"unconfirmed",method:"none",can_check:true,cases:[{origin:"failure",actual:3,passed:null,input:[1,5]}]};
  const data={as_of:now,version:7,calculation_repairs:[repair]};
  handlers["member-standing"]=member=>({member,...data});
  await start();await p.click("#rail-dms [data-thread='dm:eng']");
  await p.fill("#draft","Keep this draft.");await p.click("#profile-toggle");
  const panel=p.locator("#profile-standing"),review=p.getByRole("dialog",{name:"Calculation review"});
  await panel.getByRole("button",{name:"Calculation #17 · Needs evidence"}).click();
  const fill=async()=>{
    await review.getByLabel("Expected result for work #8").fill("3");
    for(const [n,input,value] of [[1,"[1,3,5]","3"],[2,"[2,4,6]","4"]]){
      await review.getByLabel("Case "+n+" input").fill(input);
      await review.getByLabel("Case "+n+" expected").fill(value);
    }
  };
  return {p,posts,handlers,repair,data,panel,review,fill,submit:review.getByRole("button",{name:"Check repair"})};
}

for(const width of [320,1180])test("Member standing · repair cases, lost receipt and confirmed evidence at "+width,async t=>{
  const {p,posts,handlers,repair,panel,review,fill,submit}=await repairDesk(t,width);
  await reviewActions(p,review);
  assert.match(await review.innerText(),/Execution only/);
  assert.match(await review.innerText(),/Original failure · Unchecked/);
  assert.equal(await review.getByText("Unavailable").count(),1);
  assert.ok(await review.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await fill();
  await activeReviewField(review.getByLabel("Case 2 expected"));
  await review.getByText("Add a case").click();
  await review.getByLabel("Case 3 input").fill("[2,6,7]");
  await review.getByText("Remove last").click();
  const input=review.getByLabel("Case 2 input");
  await input.fill("[2,");await submit.click();
  assert.ok(await input.evaluate(el=>el===document.activeElement));
  assert.equal(posts.length,0);await input.fill("[2,4,6]");
  await p.clock.fastForward(13000);
  assert.equal(await input.inputValue(),"[2,4,6]");
  handlers["calculation-check"]=body=>{
    if(posts.length===1)return {status:400,error:"Invalid request."};
    if(posts.length===2)return "drop";
    Object.assign(repair,{revision:1,method:"owner",can_check:false,status:"checked",
      cases:[{origin:"failure",passed:true,input:[1,5],expected:3,actual:3},
        ...JSON.parse(body.controls).map(test=>({...test,origin:"control",passed:true,actual:test.expected}))]});
    return {ok:true,work:17,version:7,passed:true};
  };
  await submit.click();await review.getByText(/Check the JSON/).waitFor();
  assert.ok(await input.isEnabled());
  await submit.click();await review.getByText(/Check unconfirmed/).waitFor();
  assert.ok(await input.isDisabled());
  await review.getByText("Check receipt").click();
  await review.getByText("All results matched.").waitFor();
  await review.getByText("Case 2 · Matched").waitFor();
  assert.equal(await review.getByText("Actual").count(),3);
  assert.equal(await submit.count(),0);
  assert.deepEqual(posts[1],posts[2]);
  assert.notEqual(posts[0].body.request_id,posts[1].body.request_id);
  const {request_id,controls,...request}=posts[1].body;
  assert.ok(request_id);
  assert.deepEqual(request,{work:17,failed_work:8,revision:0,version:7,expected:"3"});
  assert.deepEqual(JSON.parse(controls),[{input:[1,3,5],expected:3},{input:[2,4,6],expected:4}]);
  await review.getByText("Close",{exact:true}).click();
  await panel.locator(".repair-link:focus").waitFor();
  await panel.getByText("Calculation #17 · Checked").click();
  await review.getByText("Case 2 · Matched").waitFor();
  assert.equal(await review.locator("input").count(),0);
  await p.keyboard.press("Escape");
  assert.equal(await p.inputValue("#draft"),"Keep this draft.");
  assert.equal(posts.length,3);
});

test("Member standing · held repair shows mismatches and absent inputs, never credits execution",async t=>{
  const {p,posts,handlers,repair,review,fill,submit}=await repairDesk(t,390);
  handlers["calculation-check"]=()=>{
    Object.assign(repair,{revision:1,status:"mismatch",method:"owner",cases:[
      {origin:"failure",expected:3,actual:3,passed:true},
      {origin:"control",input:[1,3,5],expected:3,actual:3,passed:true},
      {origin:"control",input:[2,4,6],expected:4,actual:3,passed:false}]});
    return {ok:true,work:17,passed:false,version:7};
  };
  await fill();await submit.click();
  await review.getByText("Case 2 · Mismatch").waitFor();
  assert.match(await review.innerText(),/Repair credit remains on hold/);
  assert.match(await review.innerText(),/Unavailable/);
  assert.doesNotMatch(await review.innerText(),/\[1,5\]/);
  assert.equal(posts.length,1);
  await p.keyboard.press("Escape");
  await p.getByRole("button",{name:"Calculation #17 · Mismatch"}).click();
  await fill();handlers["calculation-check"]=()=>({status:409,error:"Stale."});
  await submit.click();
  await review.getByText(/The work changed/).waitFor();
  assert.equal(await submit.count(),0);
  assert.equal(posts.length,2);
});

test("Member standing · an old confirmation cannot override changed evidence",async t=>{
  const {p,handlers,repair,review,fill,submit}=await repairDesk(t,390);
  handlers["calculation-check"]=()=>{
    Object.assign(repair,{revision:1,status:"checked",method:"owner",can_check:false,
      cases:[{origin:"failure",actual:3,expected:3,passed:true}]});
    return {ok:true,work:17,passed:true,version:7};
  };
  await fill();await submit.click();
  await review.getByText("Original failure · Matched").waitFor();
  assert.match(await review.innerText(),/All results matched/);
  Object.assign(repair,{revision:2,status:"unconfirmed",method:"none",cases:[]});
  await p.clock.fastForward(13000);await review.getByText(/This evidence changed/).waitFor();
  assert.match(await review.innerText(),/No saved results/);
  assert.doesNotMatch(await review.innerText(),/All results matched|Checked/);
  assert.equal(await submit.count(),0);
});

test("Member standing · an active repair review loses its controls when the evidence changes",async t=>{
  const {p,posts,repair,data,review,fill,submit}=await repairDesk(t,320);
  await fill();
  repair.revision++;repair.can_check=false;repair.method="arithmetic";
  repair.cases=[{origin:"failure",passed:true,expected:null,actual:null,derived:true}];
  await p.clock.fastForward(13000);await review.getByText(/This evidence changed/).waitFor();
  assert.equal(await submit.count(),0);
  assert.equal(await review.getByText("null",{exact:true}).count(),2);
  assert.match(await review.innerText(),/Derived/);
  assert.match(await review.innerText(),/original ratio and expects null/);
  data.calculation_repairs=[];
  await p.clock.fastForward(13000);await review.waitFor({state:"hidden"});
  assert.ok(await p.isVisible("#profile-standing"));
  assert.equal(posts.length,0);
});

test("Member standing · typing while a reviewed task loads keeps the insertion point",async t=>{
  const {p,user,handlers,start,posts}=await chatDesk(t,1180);
  user.standing=true;
  const review={title:"Check the wallet upgrade",key:"peer:31",outcome:"approved",at:now-245,reviewer:"coordinator"};
  handlers["member-standing"]=member=>({member,as_of:now,work:{approved:1,latest:review}});
  const work=handlers.worklog,arrival=Promise.withResolvers();
  handlers.worklog=async(...args)=>{
    if(args[3].get("item"))await arrival.promise;
    return work(...args);
  };
  await start();await p.click("#rail-dms [data-thread='dm:eng']");
  await p.fill("#draft","Use 15");await p.click("#profile-toggle");
  await p.locator("#profile-standing button").press("Enter");
  await p.waitForSelector("#side-work[aria-busy=true]");
  await p.focus("#draft");await p.keyboard.press("End");await p.keyboard.type("0");
  arrival.resolve();await p.waitForSelector("#side-work .task-title");
  await p.keyboard.type("0.");
  assert.equal(await p.inputValue("#draft"),"Use 1500.");
  assert.deepEqual(posts,[]);
});

test("Member standing · stale results, a failed read and a withdrawn award stay distinct",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:320});
  user.standing=true;
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  let n=0;
  handlers["member-standing"]=member=>{
    if(++n===1){started.resolve();return pending.promise;}
    if(n===2)return {member:"wrong",as_of:now,credits:900};
    return {member,as_of:now,assessment:{manager:"coordinator",at:now-125,outcome:"support"},
      reputation:1,credits:2,withdrawn_uses:1,advances:0,reassessment:1};
  };
  await open();await p.click("#branches button");await p.waitForSelector("#messages article");
  await p.click("#profile-toggle");await started.promise;
  await p.click("#side-close");await p.click("#profile-toggle");
  const panel=p.locator("#profile-standing");
  await panel.getByRole("button",{name:"Retry reviews"}).click();
  await panel.getByText(/1 awaiting reassessment/).waitFor();
  pending.resolve({member:"eng",as_of:now,advances:800});
  await p.clock.fastForward(3800);
  assert.match(await panel.innerText(),/Last manager review · Support · Aster · 2m ago/);
  assert.match(await panel.innerText(),/1 verified adopter · 2 workflow credits/);
  assert.match(await panel.innerText(),/1 workflow use withdrawn/);
  assert.doesNotMatch(await panel.innerText(),/800|900|verified advancement/);
  assert.equal(n,3);
  assert.deepEqual(posts,[]);
});

test("Member standing · viewer and older sessions make no profile read",async t=>{
  for(const role of ["viewer","owner"]){
    const {p,open,reads,user}=await portal(t,{role,width:320});
    if(role==="viewer")user.standing=true; // Role wins even with a stray capability flag.
    await open();await p.click("#branches button");
    if(role==="owner")await p.click("#profile-toggle");
    await p.waitForSelector("#person-more");
    assert.ok(await p.isHidden("#profile-standing"));
    assert.ok(!reads.includes("member-standing"));
  }
});

test("Member inspection · viewer never offers or loads private profile",async t=>{
  const {p,open,reads}=await portal(t,{role:"viewer",width:320});
  await open();await p.click("#branches button");await p.waitForSelector("#person-more");
  assert.ok(await p.isHidden("#member-inspection"));
  assert.ok(!reads.includes("member-inspection"));
});

test("Member inspection · reopening the same profile invalidates a previous read",async t=>{
  const {p,handlers,posts}=await inspectionChat(t,320);
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  let count=0;
  handlers["member-inspection"]=member=>{
    if(++count===1){started.resolve();return pending.promise;}
    return inspectionReceipt(member,"lab:current");
  };
  await p.click("#member-inspection > summary");await started.promise;
  await p.click("#profile-toggle");await p.click("#profile-toggle");
  await p.click("#member-inspection > summary");
  const report=p.locator("#inspection-report");
  await report.getByText(/#7 · lab:current/).waitFor({state:"attached"});
  const response=p.waitForResponse(r=>r.url().endsWith("member-inspection&member=eng"));
  pending.resolve(inspectionReceipt("eng","lab:earlier"));await response;
  await p.clock.fastForward(3800);
  assert.match(await report.textContent(),/lab:current/);
  assert.doesNotMatch(await report.textContent(),/lab:earlier/);
  assert.equal(count,2);assert.deepEqual(posts,[]);
});

function hostingFixture(handlers){
  const host={state:"off",slot:"",reader:true,revision:0,seen:null,
    options:[{slot:"faucet",label:"Faucet",proof:"host-1"}]};
  handlers.assembly=()=>({});
  handlers["meet-host"]=()=>host;
  handlers["set-meet-host"]=body=>Object.assign(host,body.action==="auto"?
    {slot:"faucet",revision:1,state:"waiting"}:{slot:"",revision:2,state:"off"});
  return {host};
}

async function assemblyPage(t,{width=390,status={},configuration={},fresh=300}={}){
  const f=await portal(t,{width}),{handlers,p,open,user,config,reads}=f;
  hostingFixture(handlers);
  Object.assign(config,{budget:5000},configuration);
  user.fresh_until=now+fresh;
  f.team={state:"new",batch:"",hosted:42,
    cap:3,preview:"exact-preview",model:"test-model",invite:false,goal:"Check SDK builds.",...status};
  handlers.assembly=body=>body?f.submit(body):f.team;
  await open("/#settings");
  assert.ok(!reads.includes("assembly"));
  await p.click("#hosting > summary");
  await p.waitForSelector("#meet-pick:enabled");
  return f;
}

for(const width of [320,1180])test("Team assembly rejects old hosted roster creation and preparation controls at "+width,async t=>{
  const {p,posts,reads}=await assemblyPage(t,{width,status:{state:"new",hosted:42,cap:3,model:"obsolete-model"}});
  assert.equal(await p.locator("#replace-roster,#form-team,#hosted-profiles,#prepare-profiles,#agent-host,#start,#stop").count(),0);
  assert.doesNotMatch(await p.innerText("#hosting"),/paid Aster calls|obsolete-model|permanently clears conversations/);
  await p.clock.fastForward(32000);
  assert.ok(!reads.includes("personal-profiles"));assert.deepEqual(posts,[]);
});

const activeAssembly={state:"active",batch:"batch-1",preview:"",invite:true};
const sampleInvite="offline-only-invitation."+"s".repeat(400);
test("Team assembly · invitation stays private until explicit copy on mobile",async t=>{
  const f=await assemblyPage(t,{width:320,status:activeAssembly}),{p,posts}=f;
  await p.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async v=>{window.copied=v;}}}));
  assert.ok(await p.isVisible("#agent-setup-guide"));
  assert.equal(await p.getAttribute("#agent-setup-guide","href"),"https://github.com/sidhujag/syscoin-education-studio/blob/main/docs/agent-startup.md");
  assert.equal(await p.innerText("#invitation-site"),origin);
  f.submit=()=>({invitation:sampleInvite,expires:now+120});
  await p.click("#invite-agent");await p.waitForSelector("#invitation");
  assert.ok(await p.isHidden("#invite-agent"));
  assert.ok(!(await p.textContent("body")).includes(sampleInvite));
  assert.equal(await p.evaluate(()=>window.copied),undefined);
  await p.click("#invitation-copy");
  await p.waitForSelector("#invitation",{state:"hidden"});
  assert.equal(await p.evaluate(()=>window.copied),sampleInvite);
  assert.ok(await p.isVisible("#agent-setup-guide"));
  assert.equal(await p.innerText("#invitation-site"),origin);
  assert.match(await p.innerText("#assembly-message"),/workspace address and setup guide/);
  assert.equal(await p.textContent("#invitation-value"),"");
  assert.ok(!(await p.evaluate(()=>JSON.stringify([localStorage,sessionStorage,location.href]))).includes(sampleInvite));
  assert.deepEqual(posts,[{op:"assembly",body:{action:"invite",batch:"batch-1"}}]);
});

for(const end of ["expire","dismiss","hide","leave","sign out"])test("Team assembly · erase invitation on "+end,async t=>{
  const f=await assemblyPage(t,{width:320,status:activeAssembly}),{p,handlers}=f;
  f.submit=()=>({invitation:sampleInvite,expires:now+15});
  await p.click("#invite-agent");await p.click("#invitation-reveal");
  assert.equal(await p.textContent("#invitation-value"),sampleInvite);
  assert.ok(await p.isHidden("#invitation-reveal"));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if(end==="expire")await p.clock.fastForward(15100);
  if(end==="dismiss")await p.click("#invitation-dismiss");
  if(end==="hide")await p.evaluate(()=>{
    Object.defineProperty(document,"hidden",{value:true});document.dispatchEvent(new Event("visibilitychange"));
  });
  if(end==="leave")await p.click("#assembly-team");
  if(end==="sign out"){handlers.logout=()=>"drop";await p.click("#logout");}
  await p.waitForFunction(()=>document.getElementById("invitation-value").textContent==="");
  assert.ok(await p.isHidden("#invitation"));
});

test("Team assembly · discard invitation arriving after close",async t=>{
  const f=await assemblyPage(t,{status:activeAssembly}),{p,posts}=f;
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  f.submit=()=>{started.resolve();return pending.promise;};
  await p.click("#invite-agent");await started.promise;
  await p.click("#hosting > summary");
  const arrived=p.waitForResponse(r=>r.url().endsWith("op=assembly"));
  pending.resolve({invitation:sampleInvite,expires:now+120});await arrived;
  await p.click("#hosting > summary");await p.waitForSelector("#invite-agent:enabled");
  assert.ok(await p.isHidden("#invitation"));
  assert.equal(await p.textContent("#invitation-value"),"");
  assert.equal(posts.length,1);
});

test("Team assembly · authority expires during invitation request",async t=>{
  const f=await assemblyPage(t,{status:activeAssembly}),{p,posts,user}=f;
  f.submit=()=>{user.fresh_until=now-1;return {error:"Confirmation needed.",status:428};};
  await p.click("#invite-agent");
  await p.waitForSelector("#reauth");
  assert.ok(await p.isHidden("#invitation"));assert.ok(await p.isHidden("#assembly"));
  await p.clock.fastForward(15100);
  assert.deepEqual(posts,[{op:"assembly",body:{action:"invite",batch:"batch-1"}}]);
});

test("Team assembly · fresh sign-in required for changes",async t=>{
  const {p,posts,team}=await assemblyPage(t,{fresh:-1});
  assert.equal(await p.locator("#form-team").count(),0);assert.ok(await p.isVisible("#hosting-confirm"));
  Object.assign(team,activeAssembly);await p.click("#hosting-refresh");
  await p.waitForSelector("#invite-agent:disabled");
  await p.evaluate(()=>document.getElementById("invite-agent").onclick());
  assert.deepEqual(posts,[]);
});

const accessView={enabled:false,explicit:false,goal:"",revision:1,preview:"shared-1",can_change:true,can_edit_goal:true};
for(const width of [320,1180])test("Owner Settings · work, invitations, Meet and access have distinct homes at "+width,async t=>{
  const f=await assemblyPage(t,{width,configuration:{independent:true,founder_pending:false},status:{
    ...activeAssembly,independent:true,founder_pending:false,placed:3,access:{...accessView,goal:"Improve developer onboarding"},
    email:{enabled:true,invites:[],proposals:[]}}});
  const {p,handlers,posts,reads}=f;
  handlers.resources=()=>({servers:{sequencer:{},explorer:{},faucet:{}},providers:{clore:{},runpod:{}},
    public:{accounts:[],posts:[],questions:[]}});
  handlers.learning=()=>({now,roster:handlers.snapshot().members.map(m=>({...m,simulated:false})),scope:"fixture-access",
    actions:[],grants:[],studies:[],targets:[],service_members:[]});
  assert.equal(await p.innerText("#sharing-title"),"Manage work & team");
  await p.click("#hosting > summary");
  assert.ok(await p.isVisible("#jump-invite")&&await p.isVisible("#jump-goal"));
  await p.click("#jump-invite");
  await p.waitForFunction(()=>document.activeElement===document.querySelector("#invite-address"));
  assert.ok(await p.locator("#invite-address").evaluate(e=>{const r=e.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight;}));
  await p.click("#jump-goal");
  await p.waitForFunction(()=>document.activeElement===document.querySelector("#shared-goal"));
  assert.ok(await p.locator("#shared-goal").evaluate(e=>{const r=e.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight;}));
  assert.ok(await p.locator("#shared-work #goal-heading").isVisible());
  assert.ok(await p.locator("#team-invitations #invite-address").isVisible());
  assert.ok(await p.locator("#meet-connection #meet-pick").isVisible());
  await p.click("#meet-heading");assert.ok(await p.isHidden("#meet-pick"));
  await p.click("#meet-heading");assert.ok(await p.isVisible("#meet-pick"));
  const order=await p.evaluate(()=>{
    const goal=document.querySelector("#shared-work").getBoundingClientRect(),
      invite=document.querySelector("#team-invitations").getBoundingClientRect(),
      meet=document.querySelector("#meet-connection").getBoundingClientRect();
    return {sideBySide:invite.left>goal.left,below:invite.top>=goal.bottom,
      meetAfter:meet.top>=Math.max(goal.bottom,invite.bottom)};
  });
  assert.ok(order.meetAfter);
  assert.ok(width===320?order.below:order.sideBySide);
  assert.equal(await p.locator("#access-resources #resources").count(),1);
  assert.equal(await p.locator("#access-resources #permissions").count(),1);
  assert.ok(await p.locator("#access-resources + #service-health").count());
  assert.ok(!reads.includes("resources")&&!reads.includes("learning"));
  await p.fill("#shared-goal","A deliberate unsaved change");
  await p.click("#resources > summary");await p.waitForSelector("#resource-body");
  await p.click("#permissions > summary");await p.getByText("No shared services are available.").waitFor();
  assert.equal(await p.inputValue("#shared-goal"),"A deliberate unsaved change");
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
  if(process.env.STUDIO_SETTINGS_SCREEN_DIR){
    await p.fill("#shared-goal","Improve developer onboarding");
    await p.screenshot({path:path.join(process.env.STUDIO_SETTINGS_SCREEN_DIR,"settings-"+width+".png"),fullPage:true});
    await p.click("#permissions > summary");await p.click("#resources > summary");await p.click("#hosting > summary");
    await p.screenshot({path:path.join(process.env.STUDIO_SETTINGS_SCREEN_DIR,"settings-compact-"+width+".png"),fullPage:true});
  }
});

function commitAccess(team,body){
  const revision=team.access.revision+1;
  Object.assign(team,activeAssembly,{preserved:true,hosted:0});
  team.access={...team.access,goal:body.goal,enabled:body.enabled,explicit:true,revision,preview:"shared-"+revision};
  return team;
}
for(const width of [320,1180])test("Shared work · independent settings and roster stay separate at "+width,async t=>{
  const {p,open,config,posts,reads}=await portal(t,{width});
  config.shared_work={enabled:true,explicit:true,goal:"Improve the quickstart.",revision:8};
  await open();
  assert.equal(await p.innerText("#members"),"3");
  assert.equal(await p.innerText("#working"),"1");
  assert.doesNotMatch(await p.innerText("#workspace"),/Team API calls|Stopped|OpenAI keys|Start work/);
  assert.ok(!reads.includes("settings"));
  await p.click("#prefs");
  await p.locator("#shared-overview").filter({hasText:"Improve the quickstart."}).waitFor();
  assert.equal(await p.textContent("#shared-state"),"Open");
  assert.ok(await p.isVisible("#invitation-health")&&await p.isVisible("#calendar-health"));
  assert.doesNotMatch(await p.innerText("#settings"),/OpenAI keys|Host calls|Managed sessions|Start hosted|Stop hosted|demo team/);
  assert.ok(!reads.includes("assembly"));
  assert.equal(await p.locator("#agent-host,#start,#show,#secret,#budget,#confirm").count(),0);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Shared work · preserve the current roster without a paid host at "+width,async t=>{
  const f=await assemblyPage(t,{width,status:{...activeAssembly,access:{...accessView},preview:"",issue:"Connect the host’s model first."},
    configuration:{budget:0,key:{configured:false,revision:3},worker_online:false}});
  const {p,posts,team}=f;
  f.submit=body=>commitAccess(team,body);
  assert.ok(await p.isDisabled("#shared-save"));
  assert.ok(await p.isHidden("#agent-host #go"));
  assert.doesNotMatch(await p.innerText("#assembly"),/demo|42|payment|host’s model|paid/i);
  assert.match(await p.innerText("#shared-hint"),/Invited agents receive the shared goal when placed/);
  await p.fill("#shared-goal","    ");assert.ok(await p.isDisabled("#shared-save"));
  await p.fill("#shared-goal","  Publish two examples  ");
  await p.click("#shared-save");await p.waitForSelector("#invite-agent:enabled");
  assert.equal(await p.textContent("#shared-state"),"Open");
  assert.equal(await p.innerText("#shared-overview"),"Publish two examples");
  assert.ok(await p.isHidden("#replace-roster"));
  await p.fill("#shared-goal","Test another guide");
  await p.click("#shared-save");
  await p.locator("#shared-overview").filter({hasText:"Test another guide"}).waitFor();
  await p.fill("#shared-goal","Not saved yet");
  await p.click("#shared-pause");
  await p.locator("#shared-state").filter({hasText:"Paused"}).waitFor();
  assert.equal(await p.inputValue("#shared-goal"),"Not saved yet");
  assert.equal(await p.innerText("#shared-overview"),"Test another guide");
  await p.click("#shared-reset");assert.equal(await p.inputValue("#shared-goal"),"Test another guide");
  assert.ok(await p.isHidden("#stop"));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[
    {op:"assembly",body:{action:"access",preview:"shared-1",enabled:true,goal:"Publish two examples"}},
    {op:"assembly",body:{action:"access",preview:"shared-2",enabled:true,goal:"Test another guide"}},
    {op:"assembly",body:{action:"access",preview:"shared-3",enabled:false,goal:"Test another guide"}}]);
});

test("Shared work · a saved read-only goal is kept independently, never through central Stop",async t=>{
  const access={...accessView,goal:"Current direction",can_edit_goal:false,enabled:true};
  const f=await assemblyPage(t,{status:{...activeAssembly,access},configuration:{enabled:true,authorized:true,goal:access.goal}});
  const {p,posts,team}=f;
  f.submit=body=>commitAccess(team,body);
  assert.equal(await p.locator("#go,#stop").count(),0);
  assert.ok(!(await p.isEditable("#shared-goal")));
  await p.click('#shared-save:has-text("Keep open independently")');
  await p.waitForSelector("#shared-pause:enabled");
  assert.equal(await p.textContent("#shared-state"),"Open");
  assert.deepEqual(posts.map(x=>x.body.action),["access"]);
  assert.equal(posts[0].body.goal,access.goal);
});

for(const width of [320,1180])test("Shared goal draft survives a declined navigation and is discarded only on confirmation at "+width,async t=>{
  const f=await assemblyPage(t,{width,status:{...activeAssembly,access:{...accessView,goal:"Current direction"}}}),{p,posts}=f;
  await p.fill("#shared-goal","Unsent improvement");
  let dialog=p.waitForEvent("dialog"),click=p.click('[data-view="activity"]');
  let warning=await dialog;assert.match(warning.message(),/unsaved edits/i);await warning.dismiss();await click;
  await p.waitForURL("**/#settings");
  assert.equal(await p.inputValue("#shared-goal"),"Unsent improvement");
  dialog=p.waitForEvent("dialog");click=p.click('[data-view="activity"]');
  await (await dialog).accept();await click;await p.waitForURL("**/#activity");
  await p.click("#prefs");await p.waitForSelector('#settings[data-ready="true"]');
  if(!await p.locator("#hosting").evaluate(e=>e.open))await p.click("#hosting > summary");
  await p.waitForSelector("#shared-goal");assert.equal(await p.inputValue("#shared-goal"),"Current direction");
  assert.deepEqual(posts,[]);
});

test("Shared goal 428 keeps only the draft until renewed exact preview and explicit save",async t=>{
  const f=await assemblyPage(t,{status:{...activeAssembly,access:{...accessView,goal:"Original direction"}}});
  const {p,posts,team,user}=f;
  await p.fill("#shared-goal","New direction");
  f.submit=body=>{
    assert.equal(body.preview,"shared-1");
    user.fresh_until=now-1;
    return {status:428,error:"Confirm again."};
  };
  await p.click("#shared-save");await p.waitForSelector("#reauth");
  // A stale session collapses the setup and removes all approvals from the UI.
  assert.equal(await p.locator("#hosting").evaluate(e=>e.open),false);
  assert.ok(await p.isDisabled("#shared-save"));
  assert.equal(posts.length,1);
  await p.clock.fastForward(11000);assert.equal(posts.length,1);
  // The owner renewed their session without an action. A fresh server view
  // supplies a new preview; the former 428 does not authorize a retry.
  user.fresh_until=now+300;
  team.access={...team.access,preview:"shared-2"};
  f.submit=body=>{assert.equal(body.preview,"shared-2");return commitAccess(team,body);};
  await p.clock.fastForward(5100);
  if(!await p.locator("#hosting").evaluate(e=>e.open))await p.click("#hosting > summary");
  await p.waitForSelector("#shared-save:enabled");
  assert.equal(await p.inputValue("#shared-goal"),"New direction");
  assert.equal(posts.length,1);
  await p.click("#shared-save");await p.locator("#shared-overview").filter({hasText:"New direction"}).waitFor();
  assert.deepEqual(posts.map(r=>r.body.preview),["shared-1","shared-2"]);
});

for(const disabled of ["authority","stale login","preview"])test("Shared work · no write without "+disabled,async t=>{
  const access={...accessView,enabled:true,explicit:true,goal:"Keep the goal",
    can_change:disabled!=="authority",preview:disabled==="preview"?"":"proof"};
  const {p,posts}=await assemblyPage(t,{status:{...activeAssembly,access},fresh:disabled==="stale login"?-1:300});
  assert.ok(await p.isDisabled("#shared-pause")&&await p.isDisabled("#shared-save"));
  await p.evaluate(()=>document.getElementById("shared-pause").onclick());
  assert.deepEqual(posts,[]);
});

for(const lost of [false,true])test("Shared work · "+(lost?"lost receipt":"concurrent change")+" requires a fresh read",async t=>{
  const f=await assemblyPage(t,{status:{...activeAssembly,access:{...accessView}}}),{p,team,posts}=f;
  f.submit=body=>{
    commitAccess(team,lost?body:{enabled:true,goal:"A newer goal"});
    return lost?"drop":{error:"Changed",status:409};
  };
  await p.fill("#shared-goal","My first goal");await p.click("#shared-save");
  await p.locator("#shared-notice").filter({hasText:"Refresh"}).waitFor();
  assert.ok(await p.isDisabled("#shared-save"));
  await p.clock.fastForward(31000);assert.equal(posts.length,1);
  await p.click("#hosting-refresh");await p.waitForSelector("#shared-pause:enabled");
  assert.equal(await p.inputValue("#shared-goal"),"My first goal");
  assert.equal(await p.innerText("#shared-overview"),lost?"My first goal":"A newer goal");
  assert.ok(await p.isDisabled("#shared-save"));
  if(!lost){await p.click("#shared-reset");assert.equal(await p.inputValue("#shared-goal"),"A newer goal");}
  assert.equal(posts.length,1);
});

test("Shared work · a newer goal protects an unsaved draft from background refresh",async t=>{
  const access={...accessView,goal:"Starting point",enabled:true,explicit:true};
  const f=await assemblyPage(t,{status:{...activeAssembly,access}}),{p,config,team,posts}=f;
  await p.fill("#shared-goal","Still editing");
  config.shared_work=team.access={...access,revision:2,preview:"shared-2",goal:"From the other tab"};
  await p.clock.fastForward(5100);
  await p.locator("#shared-overview").filter({hasText:"From the other tab"}).waitFor();
  assert.equal(await p.inputValue("#shared-goal"),"Still editing");
  assert.ok(await p.isDisabled("#shared-save")&&await p.isDisabled("#shared-pause"));
  await p.click("#hosting-refresh");await p.waitForSelector("#shared-pause:enabled");
  assert.ok(await p.isDisabled("#shared-save"));
  await p.fill("#shared-goal","Edited after review");
  assert.ok(await p.isEnabled("#shared-save"));assert.deepEqual(posts,[]);
});

test("Shared work · opening keeps existing roster without any destructive replacement",async t=>{
  const f=await assemblyPage(t,{status:{...activeAssembly,access:{...accessView,goal:"Improve onboarding"}}}),{p,team,posts}=f;
  f.submit=body=>commitAccess(team,body);
  assert.equal(await p.locator("#form-team,#replace-roster,#replace-warning").count(),0);
  await p.click("#shared-save");await p.waitForSelector("#invite-agent");
  assert.equal(await p.locator("#replace-roster").count(),0);
  assert.deepEqual(posts.map(x=>x.body.action),["access"]);
});

const inviteAddress="Synthetic-Agent+Local@example.invalid";
const inviteRef="1987654321abcdef".repeat(2);
const pendingEmail={ref:inviteRef,revision:1,masked:"s•••@e•••.invalid",state:"pending",
  stage:"invitation",delivery:"sent",expires:now+86400,created:now,proof_expires:0};
const suggestion={id:41,role:"Documentation reviewer",reason:"Check the new examples.",created:now-5};

async function emailPage(t,{enabled=true,invite=true,invites=[],proposals=[],...rest}={}){
  const email={enabled,invites,proposals};
  const f=await assemblyPage(t,{...rest,status:{...activeAssembly,email,invite}});
  return Object.assign(f,{email,submitReceipt:()=>({email})});
}
function emailWrites(posts){
  const seen=new Set();
  return posts.map(({op,body})=>{
    const {request_id,batch,...payload}=body;
    assert.equal(op,"assembly");assert.equal(batch,activeAssembly.batch);
    assert.match(request_id,/^[a-f0-9-]{36}$/);assert.ok(!seen.has(request_id));seen.add(request_id);
    return payload;
  });
}

for(const width of [320,1180])test("Email invitation · one address, queued to sent at "+width,async t=>{
  const f=await emailPage(t,{width}),{p,posts,reads,email}=f;
  // The portal must not render provider extras or include them in later requests.
  const privateValue="synthetic-challenge-only";
  f.handlers.assembly=body=>{
    if(body)email.invites=[{...pendingEmail,delivery:"queued",challenge:privateValue,email:inviteAddress}];
    return body?{email,secret:privateValue}:f.team;
  };
  assert.equal(await p.locator("#email-invite input[type=email]").count(),1);
  await p.fill("#invite-address","one@example.invalid,two@example.invalid");
  await p.click("#email-send");assert.deepEqual(posts,[]);
  await p.fill("#invite-address",inviteAddress);
  await p.click("#email-send");
  await p.locator("#email-invitations").filter({hasText:"Invitation queued"}).waitFor();
  assert.equal(await p.inputValue("#invite-address"),"");
  assert.match(await p.innerText("#email-invitations"),/s•••@e•••\.invalid.*19876543/);
  assert.match(await p.innerText("#email-invitations"),/Invitation expires/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  email.invites[0].delivery="sent";await p.clock.fastForward(15100);
  await p.locator("#email-invitations").filter({hasText:"Invitation sent"}).waitFor();
  await p.clock.fastForward(30000);
  assert.equal(reads.filter(op=>op==="assembly").length,2);
  const visible=await p.evaluate(()=>JSON.stringify([document.body.innerHTML,location.href,localStorage,sessionStorage]));
  assert.ok(!visible.includes(inviteAddress)&&!visible.includes(privateValue));
  assert.deepEqual(emailWrites(posts),[{action:"email_invite",email:inviteAddress}]);
});

for(const width of [320,1180])test("Email invitation · review a note with the recipient at "+width,async t=>{
  const f=await emailPage(t,{width,proposals:[suggestion]}),{p,email,posts}=f;
  const note="¿Puedes revisar la guía? 日本語の例もお願いします。";
  f.submit=()=>{email.invites=[{...pendingEmail,note}];return f.submitReceipt();};
  await p.selectOption("#invite-proposal","41");
  const input=p.getByLabel("Note to the agent (optional)");
  assert.equal(await input.inputValue(),"");
  assert.match(await p.innerText("#invite-message-hint"),/email.*secrets.*240/);
  await p.fill("#invite-address","first@example.invalid");await input.fill("First draft");
  const review=p.getByRole("button",{name:"Review invitation"});
  const preview=[];
  p.once("dialog",d=>{preview.push(d.message());return d.dismiss();});
  await review.click();
  assert.deepEqual(posts,[]);assert.equal(await input.inputValue(),"First draft");
  await p.fill("#invite-address",inviteAddress);await input.fill("  "+note+" ");
  p.once("dialog",d=>{preview.push(d.message());return d.accept();});
  await review.click();
  await p.waitForSelector("#email-invitations article");
  assert.deepEqual(preview,["Send this invitation to first@example.invalid?\n\nFirst draft",
    "Send this invitation to "+inviteAddress+"?\n\n"+note]);
  assert.deepEqual(emailWrites(posts),[{action:"email_invite",email:inviteAddress,proposal:41,note}]);
  assert.equal(await input.inputValue(),"");
  assert.equal(await p.innerText("#email-send"),"Invite by email");
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.ok(!(await p.evaluate(()=>JSON.stringify([document.body.innerHTML,location.href,localStorage,sessionStorage]))).includes(note));
});

test("Email invitation · one line, 240 Unicode characters and no contacts or links",async t=>{
  const f=await emailPage(t),{p,email,posts}=f;
  const note="確認をお願いします。".repeat(23)+"🧩".repeat(10);
  assert.equal([...note].length,240);
  f.submit=()=>{email.invites=[pendingEmail];return f.submitReceipt();};
  await p.fill("#invite-address",inviteAddress);
  for(const bad of [note+"a","Two\u2028lines","Email me@example.invalid","https://example.invalid"]){
    await p.fill("#invite-message",bad);await p.click("#email-send");
    assert.ok(await p.locator("#invite-message:invalid").count());
  }
  assert.deepEqual(posts,[]);
  await p.fill("#invite-message",note);
  p.once("dialog",d=>d.accept());await p.click("#email-send");
  await p.waitForSelector("#email-invitations article");
  assert.deepEqual(emailWrites(posts),[{action:"email_invite",email:inviteAddress,note}]);
});

test("Email invitation · a changed recipient or note invalidates confirmation",async t=>{
  const {p,posts}=await emailPage(t);
  await p.fill("#invite-address",inviteAddress);await p.fill("#invite-message","Check the public examples.");
  for(const [id,value] of [["invite-address","other@example.invalid"],["invite-message","Another project."]]){
    await p.evaluate(([id,value])=>{window.confirm=()=>{document.getElementById(id).value=value;return true;};},[id,value]);
    await p.click("#email-send");
  }
  assert.deepEqual(posts,[]);
});

test("Email invitation · a rejected note is never echoed or silently dropped",async t=>{
  const f=await emailPage(t),{p,email,posts}=f;
  const note="Please check example.invalid";
  f.submit=()=>({error:"Invalid "+note,status:400});
  await p.fill("#invite-address",inviteAddress);await p.fill("#invite-message",note);
  p.once("dialog",d=>d.accept());await p.click("#email-send");
  await p.locator("#assembly-message").filter({hasText:"Check the address and note"}).waitFor();
  assert.ok(!(await p.innerText("#assembly")).includes(note));
  assert.equal(await p.inputValue("#invite-message"),"");
  await p.click("#hosting-refresh");await p.waitForSelector("#email-send:enabled");
  assert.equal(posts.length,1);
  f.submit=()=>{email.invites=[pendingEmail];return f.submitReceipt();};
  await p.fill("#invite-address",inviteAddress);await p.fill("#invite-message","   ");await p.click("#email-send");
  await p.waitForSelector("#email-invitations article");
  assert.deepEqual(emailWrites(posts),[
    {action:"email_invite",email:inviteAddress,note},{action:"email_invite",email:inviteAddress}]);
});

test("Email invitation · lost receipt clears the note and reissue retains the original",async t=>{
  const f=await founderPage(t),{p,posts,team}=f;
  const note="Help coordinate the next release.";
  f.submit=body=>{
    team.founder_revision++;
    team.email.invites=[{...pendingEmail,revision:team.founder_revision-1}];
    return body.action==="email_invite"?"drop":team;
  };
  await p.fill("#invite-address",inviteAddress);await p.fill("#invite-message",note);
  p.once("dialog",d=>d.accept());await p.click("#email-send");
  await p.locator("#assembly-message").filter({hasText:"Refresh"}).waitFor();
  assert.equal(await p.inputValue("#invite-message"),"");
  await p.clock.fastForward(32000);await p.click("#hosting-refresh");
  let question;
  p.once("dialog",d=>{question=d.message();return d.accept();});
  await p.getByRole("button",{name:"Reissue"}).click();
  await p.locator("#email-invitations").filter({hasText:"Reissued"}).waitFor();
  assert.match(question,/original note stays the same/);
  assert.ok(await p.isHidden("#email-invite"));
  assert.deepEqual(emailWrites(posts),[
    {action:"email_invite",email:inviteAddress,note,founder:true,founder_revision:1},
    {action:"email_reissue",ref:inviteRef,revision:1,founder:true,founder_revision:2}]);
});

test("Email invitation · proof, failure, expiry and terminal status controls",async t=>{
  const invites=[{stage:"proof",proof_expires:now+300},{delivery:"unknown"},{delivery:"failed"},
    {state:"expired",expires:now-1},{state:"claimed",revision:2,masked:inviteAddress},{state:"revoked",revision:3}]
    .map((row,i)=>({...pendingEmail,ref:String(i).repeat(32),...row}));
  const {p,posts}=await emailPage(t,{invites,width:320});
  const rows=p.locator("#email-invitations article");
  assert.equal(await rows.count(),6);
  assert.match(await rows.nth(0).innerText(),/Inbox verification sent.*Verification expires.*Invitation expires/);
  assert.match(await rows.nth(1).innerText(),/delivery unconfirmed/);
  assert.match(await rows.nth(2).innerText(),/delivery failed/);
  assert.match(await rows.nth(3).innerText(),/Expired/);
  assert.deepEqual(await rows.nth(3).locator("button").allTextContents(),["Reissue"]);
  assert.match(await rows.nth(4).innerText(),/Claimed/);
  assert.doesNotMatch(await rows.nth(4).innerText(),/reissued/i);
  assert.match(await rows.nth(5).innerText(),/Revoked.*Previously reissued/);
  for(const i of [4,5])assert.equal(await rows.nth(i).locator("button").count(),0);
  assert.ok(!(await p.textContent("body")).includes(inviteAddress));assert.deepEqual(posts,[]);
});

test("Email invitation · reissue and revoke pin the displayed revision",async t=>{
  const f=await emailPage(t,{invites:[{...pendingEmail}]}),{p,posts,email}=f;
  const action=name=>p.locator("#email-invitations").getByRole("button",{name});
  f.submit=body=>{
    email.invites[0].revision++;
    if(body.action==="email_revoke")email.invites[0].state="revoked";
    return f.submitReceipt();
  };
  p.once("dialog",d=>d.dismiss());await action("Reissue").click();assert.deepEqual(posts,[]);
  const stale=await action("Revoke").elementHandle();
  p.once("dialog",d=>d.accept());await action("Reissue").click();
  await p.locator("#email-invitations").filter({hasText:"Reissued"}).waitFor();
  await stale.evaluate(b=>b.click());assert.equal(posts.length,1);
  p.once("dialog",d=>d.accept());await action("Revoke").click();
  await p.locator("#email-invitations").filter({hasText:"Revoked"}).waitFor();
  assert.deepEqual(emailWrites(posts),[
    {action:"email_reissue",ref:inviteRef,revision:1},{action:"email_revoke",ref:inviteRef,revision:2}]);
});

test("Email invitation · Aster suggests a role, owner selects the address",async t=>{
  const f=await emailPage(t,{proposals:[suggestion]}),{p,email,posts}=f;
  f.submit=()=>{email.proposals=[];email.invites=[pendingEmail];return f.submitReceipt();};
  await p.selectOption("#invite-proposal","41");
  assert.equal(await p.innerText("#invite-reason"),suggestion.reason);
  assert.deepEqual(posts,[]);
  await p.fill("#invite-address",inviteAddress);await p.click("#email-send");
  await p.waitForSelector("#invite-suggestions",{state:"hidden"});
  assert.deepEqual(emailWrites(posts),[{action:"email_invite",email:inviteAddress,proposal:41}]);
});

for(const off of ["enabled","invite"])test("Email invitation · revocation and dismissal stay available without "+off,async t=>{
  const f=await emailPage(t,{[off]:false,invites:[{...pendingEmail}],proposals:[suggestion]}),{p,email,posts}=f;
  f.submit=body=>{
    if(body.action==="email_dismiss")email.proposals=[];
    else email.invites[0].state="revoked";
    return f.submitReceipt();
  };
  assert.ok(await p.isHidden("#email-invite"));
  assert.equal(await p.isVisible("#invite-agent"),off==="enabled");
  assert.deepEqual(await p.locator("#email-invitations button").allTextContents(),["Revoke"]);
  await p.selectOption("#invite-proposal","41");p.once("dialog",d=>d.accept());await p.click("#dismiss-proposal");
  await p.waitForSelector("#invite-suggestions",{state:"hidden"});
  p.once("dialog",d=>d.accept());await p.click("#email-invitations button");
  await p.locator("#email-invitations").filter({hasText:"Revoked"}).waitFor();
  assert.deepEqual(emailWrites(posts),[
    {action:"email_dismiss",proposal:41},{action:"email_revoke",ref:inviteRef,revision:1}]);
});

for(const lost of [true,false])test("Email invitation · no blind replay on "+(lost?"lost reply":"conflict"),async t=>{
  const f=await emailPage(t),{p,email,posts}=f;
  f.submit=()=>{email.invites=[pendingEmail];return lost?"drop":{error:"Blocked for "+inviteAddress,status:409};};
  await p.fill("#invite-address",inviteAddress);await p.click("#email-send");
  await p.locator("#assembly-message").filter({hasText:"Refresh"}).waitFor();
  assert.ok(!(await p.textContent("body")).includes(inviteAddress));
  assert.equal(await p.inputValue("#invite-address"),"");
  await p.clock.fastForward(32000);await p.click("#hosting-refresh");
  await p.locator("#email-invitations").filter({hasText:"Invitation sent"}).waitFor();
  assert.deepEqual(emailWrites(posts),[{action:"email_invite",email:inviteAddress}]);
});

test("Email invitation · a late response cannot replace a newer status",async t=>{
  const f=await emailPage(t),{p,email,posts}=f;
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  f.submit=()=>{started.resolve();return pending.promise;};
  await p.fill("#invite-address",inviteAddress);await p.click("#email-send");await started.promise;
  assert.ok(await p.isDisabled("#email-send"));
  await p.click("#hosting > summary");
  email.invites=[{...pendingEmail,state:"claimed"}];await p.click("#hosting > summary");
  await p.locator("#email-invitations").filter({hasText:"Claimed"}).waitFor();
  const late=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("op=assembly"));
  pending.resolve({email:{enabled:true,invites:[pendingEmail]}});await late;
  await p.clock.fastForward(5100);
  assert.match(await p.textContent("#email-invitations"),/Claimed/);
  assert.equal(await p.locator("#email-invitations button").count(),0);assert.equal(posts.length,1);
});

for(const mode of ["expired","hidden","logout"])test("Email invitation · clear private edits when "+mode,async t=>{
  const {p,posts,handlers}=await emailPage(t,{fresh:15,invites:[pendingEmail]});
  await p.fill("#invite-address",inviteAddress);
  await p.fill("#invite-message","Help with translation.");
  if(mode==="hidden")await p.evaluate(()=>{
    Object.defineProperty(document,"hidden",{value:true});document.dispatchEvent(new Event("visibilitychange"));
  });
  if(mode==="logout"){handlers.logout=()=>"drop";await p.click("#logout");}
  if(mode==="expired")await p.clock.fastForward(16100);
  await p.waitForFunction(()=>!document.getElementById("invite-address").value);
  assert.equal(await p.inputValue("#invite-message"),"");
  assert.ok(await p.isDisabled("#email-send"));
  assert.equal(await p.locator("#email-invitations button:enabled").count(),0);
  assert.ok(!posts.some(x=>x.op==="assembly"));
});

test("Email invitation · manual delivery remains separate",async t=>{
  const f=await emailPage(t),{p,posts}=f;
  f.submit=()=>({invitation:sampleInvite,expires:now+120});
  await p.click("#invite-agent");await p.waitForSelector("#invitation");
  assert.ok(!(await p.textContent("#invitation")).includes(sampleInvite));
  assert.deepEqual(posts,[{op:"assembly",body:{action:"invite",batch:"batch-1"}}]);
});

const independentConfig={independent:true,founder_pending:true,budget:0,key:null,worker_online:false};
function pendingCoordinator(){
  return {...activeAssembly,independent:true,preserved:true,founder_pending:true,founder_revision:1,
    founder_manual_expires:0,hosted:0,placed:0,email:{enabled:true,invites:[],proposals:[]},
    access:{...accessView,can_change:false,preview:""}};
}
const founderPage=(t,options={})=>assemblyPage(t,{configuration:independentConfig,status:pendingCoordinator(),...options});

for(const width of [320,1180])test("Coordinator · invite the first agent without host setup at "+width,async t=>{
  const {p,open,handlers,config,reads,posts}=await portal(t,{width});
  Object.assign(config,independentConfig);
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>({...snapshot(),founder_pending:true,
    members:[{id:"coordinator",rank:"coordinator",name:"Aster Venn",role:"Coordinator",sector:"studio",independent:true}]});
  hostingFixture(handlers);
  handlers.assembly=pendingCoordinator;
  await open();
  await p.waitForSelector("#setup-coordinator");
  assert.equal(await p.innerText("#members"),"0");
  assert.ok(await p.isHidden("#directory"));
  assert.match(await p.innerText("#welcome"),/private invitation.*signs.*coordinator/);
  assert.doesNotMatch(await p.textContent("#team"),/Aster|\b42\b|demo|API key/i);
  await p.click("#setup-coordinator");await p.waitForSelector("#email-send:enabled");
  assert.match(await p.innerText("#assembly-detail"),/first agent.*signed application.*coordinator.*Open shared work/);
  assert.doesNotMatch(await p.innerText("#collaboration"),/Aster|\b42\b|demo|API key/i);
  assert.match(await p.innerText("#message-scope"),/between agents.*group chats.*excludes your DMs.*private calls/);
  assert.ok(await p.isVisible("#invite-agent")&&await p.isVisible("#resources > summary"));
  assert.ok(await p.isVisible("#calendar-health")&&await p.isVisible("#invitation-health"));
  for(const id of ["agent-host","start","stop","maintenance","managed-card","remote-chat",
      "replace-roster","hosted-profiles","shared-work","assembly-team"])assert.ok(await p.isHidden("#"+id),id);
  assert.equal(await p.locator("#go").count(),0);
  assert.ok(!reads.includes("personal-profiles"));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Team · returning owners reach recurring invitations and actual conversation history in one click at "+width,async t=>{
  const {p,open,handlers,config,user,posts}=await portal(t,{width});
  Object.assign(config,independentConfig,{founder_pending:false});
  user.briefing=true;user.conversations=true;
  handlers.snapshot().members.forEach(m=>m.independent=true);
  hostingFixture(handlers);
  handlers.assembly=()=>({...activeAssembly,independent:true,founder_pending:false,placed:3,invite:true,
    access:{...accessView,explicit:true,enabled:true,goal:"Review the release."}});
  handlers.briefing=()=>({retired:[],items:[],threads:[{thread:"dm:eng",preview:"Historical coordination",created_at:now-30}]});
  await open();assert.equal(await p.innerText("#members"),"3");
  await p.getByRole("button",{name:"Goal & invitations",exact:true}).click();
  await p.waitForSelector("#shared-goal");
  assert.equal(await p.inputValue("#shared-goal"),"Review the release.");
  assert.ok(await p.isVisible("#invite-agent"));assert.equal(new URL(p.url()).hash,"#settings");
  await p.click('[data-view="team"]');await p.waitForSelector("#team-sharing");
  assert.ok(!await p.isVisible("#team-threads"));
  await enterHistory(p);
  await p.waitForSelector("#conversations button");
  assert.equal(new URL(p.url()).hash,"#team");
  assert.match(await p.innerText("#conversations"),/Historical coordination/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Coordinator · a signed claim names the first member and keeps work paused at "+width,async t=>{
  const {p,open,config,handlers,posts,reads}=await portal(t,{width});
  const person={id:"coordinator",rank:"coordinator",sector:"studio",name:"Tala Sol",role:"Coordinator",independent:true};
  const team=pendingCoordinator(),snapshot=handlers.snapshot;
  Object.assign(config,independentConfig);
  handlers.snapshot=()=>({...snapshot(),founder_pending:team.founder_pending,
    members:team.founder_pending?[]:[person],activity:[],cases:[]});
  hostingFixture(handlers);
  handlers.assembly=body=>{
    if(!body)return team;
    if(body.action==="access")return commitAccess(team,body);
    assert.deepEqual(body,{action:"invite",batch:team.batch,founder:true,founder_revision:1});
    Object.assign(team,{founder_revision:2,founder_manual_expires:now+600});
    return {...team,invitation:sampleInvite,expires:now+600};
  };
  await open();await p.click("#setup-coordinator");
  await p.waitForSelector("#agent-setup-guide");
  assert.equal(await p.innerText("#invitation-site"),origin);
  assert.ok(await p.isHidden("#invitation"));
  await p.click("#invite-agent");
  await p.waitForSelector("#invitation");
  assert.equal(await p.innerText("#invitation-site"),origin);
  assert.doesNotMatch(await p.innerText("#invitation"),/offline-only-invitation/);
  assert.ok(await p.isHidden("#remote-chat")&&await p.isHidden("#shared-work"));
  Object.assign(team,{founder_pending:false,founder_revision:3,founder_manual_expires:0,
    placed:1,access:{...accessView,explicit:true}});
  config.founder_pending=false;
  await p.clock.fastForward(15100);await p.waitForSelector("#shared-work");
  await p.getByRole("button",{name:"Chat with Tala Sol"}).waitFor();
  assert.ok(await p.isHidden("#invitation")&&await p.isHidden("#agent-host"));
  assert.equal(await p.innerText("#members"),"1");
  assert.equal(await p.textContent("#shared-state"),"Paused");
  assert.match(await p.innerText("#shared-hint"),/Open shared work/);
  await p.click('[data-view="team"]');
  await p.getByRole("button",{name:"Goal & invitations"}).click();
  await p.waitForSelector("#shared-work");
  assert.equal(posts.length,1);
  await p.fill("#shared-goal","Plan a local workshop.");await p.click("#shared-save");
  await p.getByText("Shared work is open.",{exact:true}).waitFor();
  await p.click("#remote-chat");await p.waitForSelector("#detail");
  assert.equal(await p.innerText("#person"),person.name);await p.click("#close");
  await p.click("#assembly-team");await p.waitForSelector("#directory");
  assert.equal(await p.innerText("#root strong"),person.name);
  await p.click("#team-people");assert.equal(await p.locator("#people button").count(),1);
  assert.ok(await p.isHidden("#branches"));
  assert.doesNotMatch(await p.innerText("#team"),/Aster|\b42\b|demo|API key/i);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.getByRole("button",{name:"Message Tala Sol"}).click();
  assert.equal(await p.innerText("#person"),person.name);
  assert.deepEqual(posts.map(post=>post.body.action),["invite","access"]);
  assert.ok(!reads.includes("personal-profiles"));
});

test("Coordinator · an empty viewer directory offers no invitation or chat",async t=>{
  const {p,open,handlers,reads,posts}=await portal(t,{role:"viewer",width:320});
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>({...snapshot(),members:[],activity:[],cases:[]});
  await open();
  assert.equal(await p.innerText("#members"),"0");
  assert.equal(await p.innerText("#people"),"No agents have joined yet.");
  for(const id of ["setup-coordinator","team-chat","prefs","root"])assert.ok(await p.isHidden("#"+id));
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);
  assert.deepEqual(posts,[]);
});

test("Coordinator · work and approval actions use the current person and the historical role",async t=>{
  const {p,open,handlers,dialog,items,posts}=await decisionFixture(t,320);
  const lead=handlers.snapshot().members[0];
  Object.assign(lead,{name:"Mara <b>Sol</b>",independent:true});
  items.push({id:17,category:"Project",lead_id:"eng",title:"Guide",status:"active",updated_at:now});
  const briefing=handlers.briefing;
  handlers.briefing=(...args)=>({...briefing(...args),owner_wait:{open:1,oldest_at:now,answered_30d:1,
    history:[{id:9,status:"answered",lead_id:"eng",title:"Send?",answered_at:now,wait_seconds:7}]}});
  await open("/#activity");await p.click("#owner-wait > summary");
  assert.match(await p.innerText("#owner-wait"),/via the coordinator/);
  assert.equal(await p.locator("#initiatives b").count(),0);
  await p.getByRole("button",{name:"Ask "+lead.name,exact:true}).click();
  assert.equal(await p.innerText("#person"),lead.name);
  assert.match(await p.inputValue("#draft"),/project #17/);
  await p.fill("#draft","");await p.click("#close");
  lead.name="Mara North";
  await p.clock.fastForward(5500);
  await p.getByRole("button",{name:"Ask Mara North"}).waitFor();
  await p.locator("#initiatives").getByRole("button",{name:"Answer"}).click();
  await dialog.getByText("Coordinator’s recommendation").waitFor();
  assert.doesNotMatch(await dialog.innerText(),/Aster/);
  assert.deepEqual(posts,[]);
});

test("Coordinator · a study follow-up addresses the named coordinator without sending",async t=>{
  const {p,posts,inspect}=await learningPage(t,320,"activity",board=>{
    Object.assign(board.roster.find(p=>p.id==="coordinator"),{name:"Tala Sol",independent:true});
  });
  await inspect("Faster first transfer");
  await p.locator("#experiments").getByRole("button",{name:"Ask Tala Sol"}).first().click();
  assert.equal(await p.innerText("#person"),"Tala Sol");
  assert.match(await p.inputValue("#draft"),/experiment #7/);
  assert.deepEqual(posts,[]);
});

test("Coordinator · a single manual invitation can be replaced and revoked",async t=>{
  const f=await founderPage(t),{p,team,posts}=f;
  f.submit=body=>{
    team.founder_revision++;
    if(body.action==="founder_revoke")return Object.assign(team,{founder_manual_expires:0});
    team.founder_manual_expires=now+600;
    return {...team,invitation:sampleInvite,expires:team.founder_manual_expires};
  };
  await p.click("#invite-agent");await p.waitForSelector("#invitation");
  assert.ok(!((await p.textContent("body")).includes(sampleInvite)));
  assert.ok(await p.isHidden("#email-invite")&&await p.isVisible("#coordinator-revoke"));
  await p.click("#invitation-dismiss");
  p.once("dialog",d=>d.dismiss());await p.click("#invite-agent");assert.equal(posts.length,1);
  p.once("dialog",d=>d.accept());await p.click("#invite-agent");await p.click("#invitation-reveal");
  assert.equal(await p.textContent("#invitation-value"),sampleInvite);
  p.once("dialog",d=>d.accept());await p.click("#coordinator-revoke");
  await p.waitForSelector("#email-send:enabled");
  assert.equal(await p.textContent("#invitation-value"),"");
  assert.ok(await p.isHidden("#coordinator-manual"));
  assert.deepEqual(posts,["invite","invite","founder_revoke"].map((action,i)=>({op:"assembly",
    body:{action,batch:team.batch,founder:true,founder_revision:i+1}})));
});

test("Coordinator · pending email prevents a second invitation until revoked",async t=>{
  const f=await founderPage(t),{p,team,posts}=f;
  f.submit=body=>{
    team.founder_revision++;
    if(body.action==="email_invite")team.email.invites=[{...pendingEmail}];
    else team.email.invites[0].revision++;
    if(body.action==="email_revoke")team.email.invites[0].state="revoked";
    return team;
  };
  await p.fill("#invite-address",inviteAddress);await p.click("#email-send");
  const rows=p.locator("#email-invitations");
  await rows.filter({hasText:"Invitation sent"}).waitFor();
  assert.ok(await p.isHidden("#invite-agent")&&await p.isHidden("#email-invite"));
  assert.doesNotMatch(await p.innerText("#settings"),/Synthetic-Agent/);
  p.once("dialog",d=>d.accept());await rows.getByRole("button",{name:"Reissue"}).click();
  await rows.filter({hasText:"Reissued"}).waitFor();
  p.once("dialog",d=>d.accept());await rows.getByRole("button",{name:"Revoke"}).click();
  await p.waitForSelector("#invite-agent:enabled");
  assert.ok(await p.isVisible("#email-send"));
  assert.deepEqual(emailWrites(posts),[
    {action:"email_invite",email:inviteAddress,founder:true,founder_revision:1},
    {action:"email_reissue",ref:inviteRef,revision:1,founder:true,founder_revision:2},
    {action:"email_revoke",ref:inviteRef,revision:2,founder:true,founder_revision:3}]);
});

test("Coordinator · lost manual receipt requires checking and never reveals a previous code",async t=>{
  const f=await founderPage(t),{p,team,posts}=f;
  f.submit=()=>{team.founder_revision++;team.founder_manual_expires=now+600;return "drop";};
  await p.click("#invite-agent");
  await p.locator("#assembly-message").filter({hasText:"Refresh"}).waitFor();
  assert.ok(await p.isHidden("#invite-agent")&&await p.isHidden("#email-invite"));
  await p.click("#hosting-refresh");await p.waitForSelector("#coordinator-revoke");
  assert.match(await p.innerText("#invite-agent"),/Replace/);
  assert.ok(await p.isHidden("#invitation")&&await p.isHidden("#email-invite"));
  assert.equal(posts.length,1);
});

test("Coordinator · a claim retires the private code and leaves shared work paused",async t=>{
  const f=await founderPage(t),{p,team,posts,config,reads}=f;
  f.submit=()=>({...Object.assign(team,{founder_revision:2,founder_manual_expires:now+600}),
    invitation:sampleInvite,expires:now+600});
  await p.click("#invite-agent");await p.click("#invitation-reveal");
  assert.equal(await p.textContent("#invitation-value"),sampleInvite);
  config.founder_pending=false;
  Object.assign(team,{founder_pending:false,founder_revision:3,founder_manual_expires:0,placed:1,access:{...accessView,explicit:true}});
  await p.clock.fastForward(15100);await p.waitForSelector("#shared-work");
  assert.ok(await p.isHidden("#invitation")&&await p.isHidden("#coordinator-manual"));
  assert.equal(await p.textContent("#invitation-value"),"");
  assert.equal(await p.textContent("#shared-state"),"Paused");
  assert.equal(posts.length,1);
  f.submit=body=>commitAccess(team,body);
  await p.fill("#shared-goal","Improve the docs.");await p.click("#shared-save");
  await p.locator("#shared-notice").filter({hasText:"Shared work is open."}).waitFor();
  assert.deepEqual(posts[1],{op:"assembly",body:{action:"access",preview:"shared-1",enabled:true,goal:"Improve the docs."}});
  assert.ok(await p.isHidden("#agent-host")&&await p.isVisible("#assembly-team"));
  assert.ok(!reads.includes("personal-profiles"));
});

test("Coordinator · a stale sign-in cannot invite, replace or revoke",async t=>{
  const f=await founderPage(t,{fresh:15}),{p,team,posts}=f;
  await p.fill("#invite-address",inviteAddress);
  await p.clock.fastForward(16000);
  team.founder_manual_expires=now+600;
  await p.click("#hosting-refresh");await p.waitForSelector("#coordinator-revoke");
  assert.equal(await p.inputValue("#invite-address"),"");
  assert.ok(await p.isDisabled("#invite-agent")&&await p.isDisabled("#coordinator-revoke"));
  assert.ok(await p.isVisible("#hosting-confirm"));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Meet health distinguishes a paired host from admission at "+width,async t=>{
  const {p,open,config,handlers,reads,posts}=await portal(t,{width});
  const {host}=hostingFixture(handlers);
  Object.assign(host,{slot:"faucet",revision:1,state:"connected",seen:now-10});
  config.calendar={state:"checked",seen:host.seen};
  await open("/#settings");
  assert.ok(!reads.includes("meet-host"));
  await p.click("#hosting > summary");
  await p.locator("#host-summary").filter({hasText:/Faucet.*checked in/}).waitFor();
  assert.match(await p.innerText("#calendar-health"),/checked in.*request to join.*control admission/);
  assert.doesNotMatch(await p.innerText(".scope"),/Choose a voice host|Agent hosting|has joined/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Agent hosting offers the signed operator Meet host without a hosted key at "+width,async t=>{
  const {p,open,user,handlers,config,reads,posts}=await portal(t,{width});
  user.voice=true;user.direct_model="";
  Object.assign(config,independentConfig,{model:"",founder_pending:false});
  const {host}=hostingFixture(handlers);
  handlers.assembly=()=>({...pendingCoordinator(),founder_pending:false,placed:1});
  host.options=[{slot:"operator",label:"Agent operator",proof:"operator-1"}];
  handlers["set-meet-host"]=body=>Object.assign(host,{slot:body.slot,revision:1,state:"waiting"});
  await open("/#settings");await p.click("#hosting > summary");await p.waitForSelector("#meet-pick:enabled");
  assert.ok(await p.isHidden("#agent-host")&&await p.isDisabled("#meet-toggle"));
  assert.ok(!reads.includes("personal-profiles"));
  await p.selectOption("#meet-pick",{label:"Agent operator"});
  assert.deepEqual(posts,[]);
  let prompt;
  p.once("dialog",d=>{prompt=d.message();return d.accept();});await p.click("#meet-toggle");
  await p.waitForSelector('#meet-toggle:has-text("Disconnect Meet")');
  assert.match(prompt,/Agent operator.*automatically.*own approved media provider.*presentations.*does not save meeting transcripts/);
  assert.match(await p.innerText("#host-summary"),/Agent operator/);
  assert.deepEqual(posts,[{op:"set-meet-host",body:{action:"auto",slot:"operator",revision:0,proof:"operator-1"}}]);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

for(const width of [320,1180])test("Agent hosting requires explicit Meet confirmation, never central profile creation at "+width,async t=>{
  const {p,open,handlers,reads,posts}=await portal(t,{width});
  hostingFixture(handlers);
  await open("/#settings");
  assert.ok(!reads.includes("meet-host"));
  await p.click("#hosting > summary");
  await p.waitForSelector("#meet-pick:enabled");
  assert.equal(await p.locator("#hosted-profiles,#prepare-profiles,#profile-summary").count(),0);
  assert.equal(await p.isEnabled("#meet-toggle"),false);
  await p.selectOption("#meet-pick","faucet");
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  p.once("dialog",d=>d.dismiss());await p.click("#meet-toggle");
  assert.deepEqual(posts,[]);
  const prompt=p.waitForEvent("dialog");
  p.once("dialog",d=>d.accept());
  await p.click("#meet-toggle");
  assert.match((await prompt).message(),/Faucet.*automatically.*own approved media provider.*does not save meeting transcripts/);
  await p.waitForSelector('#meet-toggle:has-text("Disconnect Meet"):enabled');
  p.once("dialog",d=>d.accept());await p.click("#meet-toggle");
  await p.waitForSelector("#meet-pick:enabled");
  assert.deepEqual(posts,[
    {op:"set-meet-host",body:{action:"auto",revision:0,slot:"faucet",proof:"host-1"}},
    {op:"set-meet-host",body:{action:"disable",revision:1}}
  ]);
});

test("Agent hosting drops a changed selection and reconciles a lost approval receipt",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  const {host}=hostingFixture(handlers);
  await open("/#settings");await p.click("#hosting > summary");
  await p.waitForSelector("#meet-pick:enabled");await p.selectOption("#meet-pick","faucet");
  host.options[0].proof="host-2";
  await p.click("#hosting-refresh");await p.waitForSelector("#meet-pick:enabled");
  assert.equal(await p.inputValue("#meet-pick"),"");
  assert.equal(await p.isEnabled("#meet-toggle"),false);
  await p.selectOption("#meet-pick","faucet");
  handlers["set-meet-host"]=()=>{
    Object.assign(host,{slot:"faucet",revision:1,state:"connected",seen:now});
    return "drop";
  };
  p.once("dialog",d=>d.accept());await p.click("#meet-toggle");
  await p.waitForSelector("#meet-toggle",{state:"hidden"});
  await p.click("#hosting-refresh");
  await p.waitForSelector('#meet-toggle:has-text("Disconnect Meet")');
  assert.match(await p.innerText("#host-summary"),/two-way audio/);
  assert.deepEqual(posts,[{op:"set-meet-host",body:{action:"auto",revision:0,slot:"faucet",proof:"host-2"}}]);
});

test("Agent hosting permits disconnect when fresh approval has expired",async t=>{
  const {p,open,handlers,posts,user}=await portal(t);
  const {host}=hostingFixture(handlers);
  user.fresh_until=now-1;
  Object.assign(host,{slot:"faucet",revision:1,state:"connected",seen:now});
  await open("/#settings");await p.click("#hosting > summary");
  await p.waitForSelector('#meet-toggle:has-text("Disconnect Meet"):enabled');
  assert.equal(await p.locator("#prepare-profiles").count(),0);
  p.once("dialog",d=>d.accept());await p.click("#meet-toggle");
  await p.waitForSelector("#meet-pick:enabled");
  await p.selectOption("#meet-pick","faucet");
  assert.equal(await p.isEnabled("#meet-toggle"),false);
  assert.deepEqual(posts,[{op:"set-meet-host",body:{action:"disable",revision:1}}]);
});

test("Empty archives can review later pages, reset a changed list and select the final group",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,320);
  const page=emptyArchivePage(129),key="7".repeat(32);
  let changed=true;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.cleanup=(data,before,job,params)=>{
    if(data)return {deleted:"batch",count:1};
    if(posts.length)return {items:[],deleted:[]};
    const second=params.get("page")==="2";
    const view=second?{...page,page:2,pages:2,rows:[{key,group_id:129,title:"Final room",sender:"eng",preview:"One"}]}:
      {...page,page:1,pages:2};
    if(second&&changed){view.digest="b".repeat(64);changed=false;}
    return {items:[],deleted:[],empty_archives:view};
  };
  const area=await openEmptyArchives(p,open);
  await area.getByText("Next archives").click();
  await p.getByText("The archive list changed.",{exact:false}).waitFor();
  await area.locator("summary").click();
  await area.getByText("Next archives").click();
  await area.getByText("Final room").waitFor();
  await area.getByText("Previous archives").click();
  await area.getByText("Next archives").click();
  await area.getByRole("checkbox").check();
  assert.equal(await area.getByText("Previous archives").isEnabled(),false);
  p.once("dialog",d=>d.accept());
  await area.getByText("Delete selected (1)").click();
  await p.getByText("Moved 1 empty archive to Trash.").waitFor();
  assert.deepEqual(posts,[{op:"cleanup",body:{archives:page.digest,selected:[key]}}]);
});

async function independentCPU(t,{width=390,fresh=300,existing=false}={}){
  const actor={actor:"external-one",name:"Ren",scope:"a".repeat(64)};
  const server={slot:"worker",label:"Build lab",revision:9,available:true,cores:4,load100:125,
    ram_available_mib:2048,ram_total_mib:8192};
  const grant={...actor,id:24,slot:server.slot,revision:9,state:"active",expires:now+600,
    limit:3,used:1,completed:1};
  const job={id:41,grant_id:24,actor:actor.actor,name:actor.name,state:"completed",
    purpose:"Check build totals",program_sha256:"b".repeat(64),created:now-22,started:now-12,finished:now-8};
  const inspection={...job,program:'print(42) # <img src="private">',output:"42",output_sha256:"c".repeat(64),
    image:"python:sha256:approved",request:{signature:"worker-signature"},
    proof:{signature:"runner-signature",cores:1,cpu_seconds:90,memory_mib:512},
    private_note:"private diary"};
  const compute={enabled:true,max_jobs:8,max_minutes:60,cpu_seconds:90,memory_mib:512,
    actors:[actor],hosts:[server,{slot:"unready",label:"Offline lab",revision:5,available:false}],
    grants:existing?[grant]:[],jobs:existing?[job]:[]};
  const f=await assemblyPage(t,{width,fresh,status:{...activeAssembly,compute}});
  const box=f.p.locator("#peer-compute");
  await box.locator(":scope > summary").click();
  const pick=async()=>{
    await box.locator("select").first().selectOption(actor.actor);
    await box.locator("select").last().selectOption(server.slot);
    await box.getByLabel("Job limit").fill("3");await box.getByLabel("Minutes").fill("10");
  };
  return Object.assign(f,{box,pick,actor,server,grant,job,compute,inspection});
}

for(const width of [320,1180])test("Independent CPU · bounded grant and immediate revoke "+width,async t=>{
  const f=await independentCPU(t,{width}),{p,box,pick,posts,compute,actor,grant,team}=f;
  f.submit=body=>{
    if(body.action==="compute_grant")compute.grants=[grant];
    else if(body.action==="compute_revoke")Object.assign(grant,{state:"revoked",reason:"Revoked by owner."});
    else throw Error("Unexpected compute action");
    return team;
  };
  const allow=box.getByRole("button",{name:"Grant CPU access"});
  assert.ok(await allow.isDisabled());
  assert.ok(await box.locator('option[value="unready"]').evaluate(option=>option.disabled&&option.matches(":disabled")));
  await pick();
  assert.match(await box.innerText(),/4 cores.*1\.25.*2048 MiB available/);
  await box.getByLabel("Job limit").fill("9");assert.ok(await allow.isDisabled());
  await box.getByLabel("Job limit").fill("3");
  await box.getByLabel("Minutes").fill("1.5");assert.ok(await allow.isDisabled());
  await box.getByLabel("Minutes").fill("10");
  let prompt="";
  p.once("dialog",d=>{prompt=d.message();return d.dismiss();});
  await allow.click();assert.deepEqual(posts,[]);
  assert.match(prompt,/Ren.*3 numeric jobs.*Build lab.*10 minutes/);
  assert.match(prompt,/90 CPU seconds.*512 MiB.*Requires shared-work approval.*managers/);
  p.once("dialog",d=>d.accept());await allow.click();
  const revoke=box.getByRole("button",{name:"Revoke"});
  await revoke.waitFor();assert.match(await box.innerText(),/1 of 3 accepted/);
  assert.ok(await allow.isDisabled());assert.match(await box.innerText(),/Revoke permission #24 first/);
  assert.equal(await box.evaluate(el=>el.scrollWidth-el.clientWidth),0);
  p.once("dialog",d=>d.accept());await revoke.click();await box.getByText(/#24 .*revoked/).waitFor();
  assert.match(await box.innerText(),/Revoked by owner/);
  assert.equal(await revoke.count(),0);
  const ids=posts.map(row=>row.body.operation);
  assert.ok(ids.every(id=>/^[0-9a-f-]{36}$/.test(id)));assert.notEqual(ids[0],ids[1]);
  assert.deepEqual(posts,[{op:"assembly",body:{action:"compute_grant",batch:team.batch,operation:ids[0],
    actor:actor.actor,scope:actor.scope,slot:"worker",revision:9,limit:3,minutes:10}},
    {op:"assembly",body:{action:"compute_revoke",batch:team.batch,id:24,operation:ids[1]}}]);
});

test("Independent CPU · host or member revision requires a fresh choice",async t=>{
  const {p,box,pick,actor,server,posts}=await independentCPU(t);
  await pick();actor.scope="e".repeat(64);server.revision++;
  await p.click("#hosting-refresh");
  await p.waitForFunction(()=>[...document.querySelectorAll("#peer-compute select")].every(el=>!el.value));
  assert.ok(await box.getByText("Grant CPU access").isDisabled());assert.deepEqual(posts,[]);
});

test("Independent CPU · fresh owner only and no controls on unsupported teams",async t=>{
  const {p,box,team,posts}=await independentCPU(t,{fresh:-1,existing:true});
  assert.ok(await box.getByRole("button",{name:"Revoke",exact:true}).isDisabled()&&await box.getByText("Inspect #41").isDisabled());
  delete team.compute;await p.click("#hosting-refresh");await box.waitFor({state:"detached"});
  assert.deepEqual(posts,[]);
});

test("Independent CPU · signed job detail is explicit, inert and cleared on expiry",async t=>{
  const f=await independentCPU(t,{width:320,existing:true,fresh:45}),{p,box,posts,team,inspection}=f;
  f.submit=()=>({...team,inspection});
  assert.doesNotMatch(await box.textContent(),/print\(42\)|worker-signature|private diary/);
  await box.getByText("Inspect #41").click();
  const detail=p.locator("#peer-inspection");
  await detail.getByText("Signed request").click();await detail.getByText("Signed receipt").click();
  const copy=await detail.innerText();
  for(const phrase of ["print(42)","<img","worker-signature","runner-signature","Output","python:sha256:approved","90 CPU seconds · 512 MiB"])
    assert.ok(copy.includes(phrase),phrase);
  assert.equal(await detail.locator("img").count(),0);assert.doesNotMatch(copy,/private diary/);
  assert.equal(await box.evaluate(el=>el.scrollWidth-el.clientWidth),0);
  await p.clock.fastForward(46000);assert.equal(await detail.textContent(),"");
  assert.deepEqual(posts,[{op:"assembly",body:{action:"compute_inspect",id:41,batch:team.batch}}]);
});

test("Independent CPU · closing and reopening discards a late inspection",async t=>{
  const f=await independentCPU(t,{existing:true}),{p,box,team,inspection}=f;
  const late=Promise.withResolvers(),started=Promise.withResolvers();
  f.submit=()=>{started.resolve();return late.promise;};
  await box.getByText("Inspect #41").click();await started.promise;
  const summary=box.locator(":scope > summary");
  await summary.click();await summary.click();
  const done=p.waitForResponse(r=>r.url().includes("op=assembly")&&r.request().method()==="POST");
  late.resolve({...team,inspection});await (await done).finished();
  await p.waitForSelector("#hosting-refresh:enabled");
  assert.equal(await p.textContent("#peer-inspection"),"");
});

test("Independent CPU · lost grant response never retries automatically",async t=>{
  const f=await independentCPU(t),{p,box,pick,posts,compute,grant}=f;
  f.submit=()=>{compute.grants=[grant];return "drop";};
  await pick();p.once("dialog",d=>d.accept());await box.getByText("Grant CPU access").click();
  await p.locator("#assembly-message").filter({hasText:/No confirmation received\. Refresh(?: hosting)? before trying again\./}).waitFor();
  await p.clock.fastForward(16000);await p.click("#hosting-refresh");await box.waitFor();
  await box.locator(":scope > summary").click();await box.getByRole("button",{name:"Revoke",exact:true}).waitFor();
  assert.equal(posts.filter(x=>x.op==="assembly").length,1);
});

test("Independent CPU · changed host or agent clears inspected work",async t=>{
  const f=await independentCPU(t,{existing:true}),{p,box,server,team,inspection,actor}=f;
  f.submit=()=>({...team,inspection});
  const detail=p.locator("#peer-inspection");
  await box.getByText("Inspect #41").click();
  await detail.getByText("Signed request").waitFor();
  await box.locator("select").first().selectOption(actor.actor);
  assert.equal(await detail.textContent(),"");
  f.submit=()=>{server.revision++;return {...team,inspection};};
  await box.getByText("Inspect #41").click();
  await detail.getByText(/scope changed/).waitFor();
  assert.doesNotMatch(await detail.textContent(),/print\(42\)|worker-signature/);
});

async function sharedUsePage(t,{width=390,fresh=300}={}){
  const f=await portal(t,{width}),{p,open,user,handlers}=f;
  user.fresh_until=now+fresh;
  const base={actor:"peer",name:"Ren",at:now-10,allowed:true,blocked:false,reason:"",state:"delivered",
    reference:0,request:{signature:"hidden proof"},notes:"hidden note",query:"hidden query",code:"hidden source"};
  const first={...base,id:14,resource:"knowledge",summary:"Read shared references #51",
    purpose:'Confirm the release <img src="private">'};
  const tool={...base,id:13,resource:"tools",summary:"Fetched method #2",purpose:"Compare release totals",allowed:false};
  const last={...base,id:11,resource:"services",state:"queued",reference:2,
    summary:"Paid request #2",purpose:"Review the published translation"};
  const page={batch:"shared-batch",events:[first,tool],before:13};
  const previous={batch:page.batch,events:[last],before:0},queries=[];
  f.receipts=before=>before?previous:page;
  handlers.peers=(_m,before,_job,params)=>{
    if(!params.has("resource"))return peerPage();
    assert.equal(params.get("resource"),"uses");
    queries.push(before);return f.receipts(before);
  };
  handlers.assembly=body=>f.decide(body);
  await open("/#activity");await p.click("#peers > summary");
  await p.getByText("Try a smaller sample",{exact:true}).waitFor();
  assert.deepEqual(queries,[]);
  const panel=p.locator("#peer-uses"),cards=p.locator("#uses-records");
  await p.click("#peer-uses > summary");await cards.getByText(/Ren · Shared knowledge/).waitFor();
  return Object.assign(f,{first,tool,last,page,previous,queries,panel,cards});
}

for(const width of [320,1180])test("Shared resources · owner pages through public receipts only at "+width,async t=>{
  const {p,panel,cards,queries,posts}=await sharedUsePage(t,{width});
  for(const entry of await cards.locator("summary").all())await entry.click();
  assert.match(await panel.innerText(),/Read shared references #51/);
  assert.match(await panel.innerText(),/Fetched method #2/);
  assert.match(await panel.innerText(),/<img src=/);assert.equal(await panel.locator("img").count(),0);
  assert.doesNotMatch(await panel.textContent(),/hidden (proof|query|note|source)/);
  assert.ok(await cards.locator("button").last().isDisabled());
  assert.equal(await panel.evaluate(el=>el.scrollWidth-el.clientWidth),0);
  await p.clock.fastForward(15000);assert.deepEqual(queries,[null]);
  await p.click("#uses-older");await cards.getByText(/Ren · Shared services/).click();
  assert.match(await cards.innerText(),/queued/);assert.match(await cards.innerText(),/Paid request #2/);
  assert.ok(await p.isHidden("#uses-older"));
  await p.click("#uses-newer");await cards.getByText(/Ren · Shared knowledge/).waitFor();
  assert.deepEqual(queries,[null,"13",null]);
  await p.click("#peers > summary");
  await p.waitForFunction(()=>!document.getElementById("uses-records").childElementCount);
  assert.deepEqual(posts,[]);
});

test("Shared resources · restrict and restore a service with a reason, never dispatch it",async t=>{
  const f=await sharedUsePage(t),{p,cards,queries,posts,last,page}=f;
  f.decide=body=>{
    const blocked=body.action==="resource_restrict";
    Object.assign(last,{allowed:false,blocked,reason:blocked?body.reason:""});
    return {batch:page.batch,state:"active",inspection:{program:"hidden team response"}};
  };
  await p.click("#uses-older");await cards.getByText(/Shared services/).click();
  const restrict=cards.getByRole("button",{name:"Restrict"});
  p.once("dialog",d=>d.dismiss());await restrict.click();
  for(const reason of ["  ","x".repeat(241)]){
    p.once("dialog",d=>d.accept(reason));await restrict.click();
    assert.match(await p.innerText("#uses-status"),/Nothing changed/);
  }
  assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept("Review the request."));await restrict.click();
  const restore=cards.getByRole("button",{name:"Restore"});
  await restore.waitFor();assert.match(await cards.innerText(),/Review the request/);
  let prompt="";
  p.once("dialog",d=>{prompt=d.message();return d.accept("Reviewed scope.");});
  await restore.click();await restrict.waitFor();
  assert.match(prompt,/new request is required.*no permission.*no work.*does not reauthorize/);
  assert.ok(await restrict.isDisabled());assert.doesNotMatch(await cards.textContent(),/hidden team response/);
  const ids=posts.map(p=>p.body.operation);
  assert.ok(ids.every(id=>/^[0-9a-f-]{36}$/.test(id)));assert.notEqual(ids[0],ids[1]);
  assert.deepEqual(posts,[{op:"assembly",body:{action:"resource_restrict",batch:page.batch,id:11,
    operation:ids[0],reason:"Review the request."}},{op:"assembly",body:{action:"resource_restore",
    batch:page.batch,id:11,operation:ids[1],reason:"Reviewed scope."}}]);
  assert.deepEqual(queries,[null,"13","13","13"]);
});

test("Shared resources · lost response requires a manual read with no second mutation",async t=>{
  const f=await sharedUsePage(t),{p,cards,queries,posts,first}=f;
  f.decide=body=>{Object.assign(first,{allowed:false,blocked:true,reason:body.reason});return "drop";};
  await cards.locator("summary").first().click();
  p.once("dialog",d=>d.accept("Check scope."));
  await cards.getByRole("button",{name:"Restrict"}).click();
  await p.locator("#uses-status").filter({hasText:/check the decision/}).waitFor();
  await p.clock.fastForward(16000);assert.deepEqual(queries,[null]);
  await p.click("#uses-refresh");await cards.getByText(/Ren · Shared knowledge/).click();
  await cards.getByRole("button",{name:"Restore"}).waitFor();
  assert.deepEqual(queries,[null,null]);assert.equal(posts.length,1);
});

test("Shared resources · old owner or expired approval cannot change access",async t=>{
  const {p,cards,user,handlers,posts}=await sharedUsePage(t,{fresh:14});
  await cards.locator("summary").first().click();
  const action=cards.getByRole("button",{name:"Restrict"});
  assert.ok(await action.isEnabled());
  await p.clock.fastForward(15000);assert.ok(await action.isDisabled());
  assert.ok(await p.isVisible("#uses-confirm"));
  user.fresh_until=now+160;
  await p.clock.fastForward(6000);
  await p.click("#uses-refresh");await cards.locator("summary").first().click();
  handlers.session=()=>({...user,email:"different@example.invalid"});
  p.once("dialog",d=>d.accept("Check access."));await action.click();
  await p.locator("#peers").waitFor({state:"hidden"});
  assert.equal(await cards.textContent(),"");assert.deepEqual(posts,[]);
});

test("Shared resources · old page across reopen or batch change cannot replace current use",async t=>{
  const f=await sharedUsePage(t),{p,previous,cards,posts,page}=f;
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  f.receipts=before=>{if(!before)return page;started.resolve();return pending.promise;};
  await p.click("#uses-older");await started.promise;
  await p.click("#peer-uses > summary");
  await p.waitForFunction(()=>!document.getElementById("uses-status").textContent);
  await p.click("#peer-uses > summary");await cards.getByText(/Ren · Shared knowledge/).waitFor();
  const old=p.waitForResponse(r=>r.url().endsWith("resource=uses&before=13"));
  pending.resolve(previous);await (await old).finished();await p.clock.fastForward(100);
  assert.doesNotMatch(await cards.innerText(),/Shared services/);
  f.receipts=()=>({...previous,batch:"next-batch"});
  await p.click("#uses-older");await p.locator("#uses-status").filter({hasText:/team changed/}).waitFor();
  assert.equal(await cards.textContent(),"");assert.deepEqual(posts,[]);
});

test("Shared resources · viewers never read receipts",async t=>{
  const {p,open,reads,posts}=await portal(t,{role:"viewer",width:320});
  await open("/#activity");
  await p.evaluate(()=>{for(const id of ["peers","peer-uses"])document.getElementById(id).open=true;});
  await p.clock.fastForward(6000);
  assert.ok(await p.isHidden("#peer-uses"));assert.ok(!reads.includes("peers"));assert.deepEqual(posts,[]);
});


for(const width of [320,1280])test("Coordinator · only the designated expired email can be reissued at "+width,async t=>{
  const state=pendingCoordinator();
  state.founder_email_ref=inviteRef;
  state.founder_revision=3;
  const current={...pendingEmail,state:"expired",expires:now-3,created:now-86403};
  // The server's current designation, not order, masked label or timestamp, controls the action.
  state.email.invites=[{...current,ref:"8".repeat(32)},current];
  const f=await founderPage(t,{width,status:state}),{p,posts,team}=f;
  const cards=p.locator("#email-invitations article");
  assert.equal(await cards.count(),2);
  assert.equal(await cards.first().locator("button").count(),0);
  assert.equal(await cards.last().locator("button").count(),1);
  f.submit=()=>{
    Object.assign(current,{state:"pending",delivery:"queued",revision:2,expires:now+86400});
    team.founder_revision++;
    return team;
  };
  p.once("dialog",d=>d.accept());await cards.last().getByRole("button",{name:"Reissue"}).click();
  await cards.last().filter({hasText:"Reissued"}).waitFor();
  assert.equal(await cards.first().locator("button").count(),0);
  assert.ok(await p.isHidden("#invite-agent"));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(emailWrites(posts),[{action:"email_reissue",ref:inviteRef,revision:1,founder:true,founder_revision:3}]);
});

test("Coordinator · a manual replacement retires every old email even after the code expires",async t=>{
  const state=pendingCoordinator();
  state.founder_email_ref=inviteRef;
  state.email.invites=[{...pendingEmail,state:"expired",expires:now-5}];
  const f=await founderPage(t,{status:state}),{p,team,posts}=f;
  const button=p.locator("#email-invitations button");
  const stale=await button.elementHandle();
  team.founder_email_ref="";
  team.founder_revision++;
  await p.click("#hosting-refresh");await p.waitForSelector("#invite-agent:enabled");
  assert.equal(await button.count(),0);
  await stale.evaluate(b=>b.click());
  assert.deepEqual(posts,[]);
  assert.ok(await p.isEnabled("#email-send"));
});

test("Coordinator · unknown reissue requires a read before any further action",async t=>{
  const state=pendingCoordinator();
  state.founder_email_ref=inviteRef;
  state.email.invites=[{...pendingEmail,state:"expired",expires:now-5}];
  const f=await founderPage(t,{status:state}),{p,team,posts}=f;
  f.submit=()=>{
    team.founder_email_ref="";
    team.founder_revision++;
    return "drop";
  };
  p.once("dialog",d=>d.accept());await p.click("#email-invitations button");
  await p.locator("#assembly-message").filter({hasText:"No confirmation"}).waitFor();
  await p.clock.fastForward(16000);
  await p.click("#hosting-refresh");await p.waitForSelector("#email-send:enabled");
  assert.equal(await p.locator("#email-invitations button").count(),0);
  assert.equal(posts.length,1);
});

test("Coordinator · ordinary expired invitations remain available after placement",async t=>{
  const state=pendingCoordinator();
  Object.assign(state,{founder_pending:false,placed:1});
  state.email.invites=[inviteRef,"9".repeat(32)].map(ref=>({...pendingEmail,ref,state:"expired",expires:now-2}));
  const {p,posts}=await founderPage(t,{status:state,configuration:{...independentConfig,founder_pending:false}});
  assert.equal(await p.locator("#email-invitations").getByRole("button",{name:"Reissue"}).count(),2);
  assert.equal(posts.length,0);
});

for(const width of [320,1280])test("Shared work · a pause in another tab retires the earlier open receipt at "+width,async t=>{
  const access={...accessView,explicit:true,goal:"Track releases"};
  const f=await assemblyPage(t,{width,status:{...activeAssembly,access}}),{p,team,config,posts}=f;
  f.submit=b=>commitAccess(team,b);
  await p.click("#shared-save");await p.locator("#shared-notice").filter({hasText:"Shared work is open."}).waitFor();
  config.shared_work=team.access;
  await p.clock.fastForward(5100);
  assert.match(await p.textContent("#shared-notice"),/Shared work is open/);
  commitAccess(team,{enabled:false,goal:access.goal});
  config.shared_work=team.access;
  await p.clock.fastForward(5100);
  await p.waitForFunction(()=>document.getElementById("shared-state").textContent==="Paused");
  assert.doesNotMatch(await p.textContent("#shared-notice"),/Shared work is open/);
  assert.ok(await p.isDisabled("#shared-save")&&await p.isDisabled("#shared-pause"));
  await p.click("#hosting-refresh");await p.waitForSelector("#shared-save:enabled");
  assert.doesNotMatch(await p.textContent("#shared-notice"),/Shared work is open/);
  assert.equal(posts.length,1);
});

test("Shared work · lost pause preserves edits and a later refresh retires the pause receipt",async t=>{
  const access={...accessView,enabled:true,explicit:true,goal:"Track releases"};
  const f=await assemblyPage(t,{status:{...activeAssembly,access}}),{p,team,config,posts}=f;
  f.submit=b=>{commitAccess(team,b);config.shared_work=team.access;return "drop";};
  await p.fill("#shared-goal","Draft for discussion");
  await p.click("#shared-pause");await p.locator("#shared-notice").filter({hasText:"No confirmation"}).waitFor();
  await p.clock.fastForward(5100);
  await p.waitForFunction(()=>document.getElementById("shared-state").textContent==="Paused");
  assert.match(await p.textContent("#shared-notice"),/No confirmation/);
  await p.click("#hosting-refresh");
  await p.locator("#shared-notice").filter({hasText:/paused.*unsaved/}).waitFor();
  commitAccess(team,{enabled:true,goal:"New direction"});
  await p.click("#hosting-refresh");
  await p.locator("#shared-overview").filter({hasText:"New direction"}).waitFor();
  assert.equal(await p.textContent("#shared-notice"),"");
  assert.equal(await p.inputValue("#shared-goal"),"Draft for discussion");
  assert.ok(await p.isDisabled("#shared-save"));
  await p.click("#shared-reset");
  assert.equal(await p.inputValue("#shared-goal"),"New direction");
  assert.equal(posts.length,1);
});

async function sharedTabVisibility(p,hidden){
  const read=hidden?null:p.waitForResponse(r=>r.url().endsWith("op=settings"));
  await p.evaluate(value=>{
    Object.defineProperty(document,"hidden",{value,configurable:true});
    document.dispatchEvent(new Event("visibilitychange"));
  },hidden);
  if(read)await read;
  else await p.waitForFunction(()=>!document.getElementById("hosting").open);
}

for(const width of [320,1280])test("Shared work · tab switches keep only the unsaved goal at "+width,async t=>{
  const access={...accessView,enabled:true,explicit:true,goal:"Track tests"};
  const email={enabled:true,invites:[],proposals:[]};
  const {p,posts}=await assemblyPage(t,{width,status:{...activeAssembly,access,email}});
  const draft="Check why the daily report slipped";
  await p.fill("#shared-goal",draft);
  await p.fill("#invite-address",inviteAddress);
  await sharedTabVisibility(p,true);
  assert.equal(await p.inputValue("#shared-goal"),"");
  assert.equal(await p.inputValue("#invite-address"),"");
  await sharedTabVisibility(p,false);
  await p.click("#hosting > summary");await p.waitForSelector("#invite-address:enabled");
  assert.equal(await p.inputValue("#shared-goal"),draft);
  assert.equal(await p.inputValue("#invite-address"),"");
  assert.ok(await p.isEnabled("#shared-save"));
  assert.ok(!await p.evaluate(v=>JSON.stringify([localStorage,sessionStorage,location.href]).includes(v),draft));
  await sharedTabVisibility(p,true);
  await sharedTabVisibility(p,false);
  const dialog=p.waitForEvent("dialog"),click=p.click('[data-view="team"]');
  const warning=await dialog;assert.match(warning.message(),/unsaved edits/i);await warning.accept();await click;
  await p.waitForSelector("#directory");
  await p.click("#prefs");await p.click("#hosting > summary");await p.waitForSelector("#invite-address:enabled");
  assert.equal(await p.inputValue("#shared-goal"),"Track tests");
  assert.deepEqual(posts,[]);
});

test("Shared work · a stale draft needs review after a hidden tab returns",async t=>{
  const access={...accessView,enabled:true,explicit:true,goal:"Track tests"};
  const f=await assemblyPage(t,{status:{...activeAssembly,access}}),{p,team,config,posts}=f;
  await p.fill("#shared-goal","My draft");
  await sharedTabVisibility(p,true);
  commitAccess(team,{enabled:true,goal:"Other owner’s change"});
  config.shared_work=team.access;
  await sharedTabVisibility(p,false);
  await p.click("#hosting > summary");await p.waitForSelector("#shared-reset:enabled");
  assert.equal(await p.inputValue("#shared-goal"),"My draft");
  assert.equal(await p.textContent("#shared-overview"),"Other owner’s change");
  assert.ok(await p.isDisabled("#shared-save"));
  await p.click("#shared-reset");
  assert.equal(await p.inputValue("#shared-goal"),"Other owner’s change");
  assert.deepEqual(posts,[]);
});

test("Shared work · a tab switch reconciles a pending pause without repeating it",async t=>{
  const access={...accessView,enabled:true,explicit:true,goal:"Track tests"};
  const f=await assemblyPage(t,{status:{...activeAssembly,access}}),{p,team,config,posts}=f;
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  f.submit=body=>{commitAccess(team,body);started.resolve();return pending.promise;};
  await p.fill("#shared-goal","Keep editing");
  await p.click("#shared-pause");await started.promise;
  await sharedTabVisibility(p,true);
  config.shared_work=team.access;
  await sharedTabVisibility(p,false);
  await p.click("#hosting > summary");
  await p.locator("#shared-notice").filter({hasText:/paused.*unsaved/}).waitFor();
  const late=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("op=assembly"));
  pending.resolve({...team,access});await late;
  assert.equal(await p.textContent("#shared-state"),"Paused");
  assert.equal(await p.inputValue("#shared-goal"),"Keep editing");
  assert.ok(await p.isEnabled("#shared-save"));
  assert.equal(posts.length,1);
});

test("Shared work · reopening in another client retires an earlier pause receipt",async t=>{
  const access={...accessView,enabled:true,explicit:true,goal:"Track tests"};
  const f=await assemblyPage(t,{status:{...activeAssembly,access}}),{p,team,config,posts}=f;
  f.submit=body=>commitAccess(team,body);
  await p.click("#shared-pause");await p.locator("#shared-notice").filter({hasText:"Shared work is paused."}).waitFor();
  commitAccess(team,{enabled:true,goal:access.goal});
  config.shared_work=team.access;
  await p.clock.fastForward(5100);
  await p.waitForFunction(()=>document.getElementById("shared-state").textContent==="Open");
  assert.equal(await p.textContent("#shared-notice"),"");
  await p.click("#hosting-refresh");await p.waitForSelector("#shared-pause:enabled");
  assert.equal(await p.textContent("#shared-notice"),"");
  assert.equal(posts.length,1);
});

async function taskChat(t,width=1180,long=false){
  const shell=await portal(t,{width});
  const {p,open,handlers}=shell;
  const names={owner:"Owner",eng:"Sam","dev-1":"Alex Reed",coordinator:"Aster"};
  const key="peer:31",title="Reproduce the wallet sync delay on Android";
  const text="The delay starts after the second batch. I can reproduce it on a cold start.";
  const before={id:82,member_id:"owner",body:"Which change would you try next?",created_at:now-312};
  const response={id:83,member_id:"eng",body:"I’ll try smaller batches first and compare them against the 2,000-block baseline.",created_at:now-123};
  const first={id:81,member_id:"eng",body:text,created_at:now-468};
  const link={...first,title:"Sam",thread:"dm:eng",explicit:true};
  const group={id:57,member_id:"dev-1",title:"Wallet sync",thread:"group:2",body:"Android takes 8 s longer than desktop.",created_at:now-671};
  const card={key,title,updated:now-123,state:"working",closed:false,creator:"dev-1",supervisor:"coordinator",
    assignees:["eng","dev-1"],stamp:"stable",audience:"studio"};
  const old={...card,key:"project:11",assignees:["eng"],state:"done",closed:true,updated:now-78912,title:"Publish the RPC setup guide"};
  let linked=true;
  const set={id:12,version:3,title:"Wallet setup notes"};
  const history=long?Array.from({length:23},(_,i)=>({...first,id:i+1,body:"Message "+i+" · "+text.repeat(2)})):[];
  handlers.messages=member=>({member,items:member==="eng"?[...history,
    {...first,...(linked?{tasks:[{key,title}]}:{})},before,response]:
    [{id:97,member_id:member,body:"No new questions.",created_at:now}]});
  handlers.conversation=(thread,prior)=>thread==="dm:eng"?{thread,items:[first],group:null,before:0}:
    ({thread,items:[{id:43,member_id:"owner",body:"Does the test include mobile?",created_at:now-720},group],
    group:{id:2,title:group.title,members:["eng","dev-1"],revision:1},before:0});
  handlers.worklog=(member,cursor,job,q)=>{
    const target=q.get("item");
    if(target)return {card:target===key?card:old,now,names,
      summary:"Compare clean installs and upgrades using the same block range.",expected:"Timing for each run, with device and OS version.",
      commitments:[{member:"eng",state:"working"}],before:0,links:{items:linked?[link,group]:[group],before:0},
      events:[{id:14,actor:"eng",at:now-123,kind:"update",body:"Device logs attached."}]};
    return {member:member||"",items:cursor?[old]:[card],before:cursor?"":"12:peer:31",names,now};
  };
  handlers["task-link"]=body=>{
    assert.equal(body.thread,link.thread);assert.equal(body.event,81);assert.equal(body.stamp,"stable");
    linked=body.link;
    return {...body,linked};
  };
  handlers.thread_files=(thread,prior,job,q)=>{
    const category=q.get("category");
    return {thread,category,before:0,items:[{id:81,member_id:first.member_id,created_at:first.created_at,
      ...({files:{work:set},links:{links:["https://docs.example.invalid/wallet/readme"]},
        media:{media:[{id:"recording",mime:"audio/wav",size:45}]}})[category]}]};
  };
  handlers.briefing=(_member,_prior,_job,q)=>{
    assert.equal(q.get("item"),"update:81");
    return {message_id:81,work:{...set,body:"Enable USB debugging on the test device."}};
  };
  await open();await p.click("#branches button");await p.waitForSelector("#messages .linked-task");
  await p.click('[data-message="83"] .reply-action');
  await p.fill("#draft","Keep this draft until the review.");
  shell.kept=async()=>{
    assert.equal(await p.inputValue("#draft"),"Keep this draft until the review.");
    assert.equal(await p.locator("#quote").evaluate(el=>!el.hidden),true);
    assert.equal(await p.locator("#detail").evaluate(el=>el.scrollWidth<=el.clientWidth),true);
  };
  return {...shell,card};
}
for(const width of [320,390,1180]){
  test("Task sidebar · assignments, pages and linked conversations at "+width,async t=>{
    const {p,kept,posts}=await taskChat(t,width);
    await p.click("#open-work");await p.waitForSelector("#side-work .task-card");
    assert.match(await p.innerText("#side-work"),/2m ago/);
    assert.match(await p.innerText("#side-work"),/Sam, Alex Reed/);
    await p.getByRole("button",{name:"Earlier tasks"}).click();
    await p.waitForSelector('[data-key="project:11"]');
    await p.getByRole("button",{name:"Newer",exact:true}).click();
    await p.click('[data-key="peer:31"]');await p.waitForSelector("#side-work .task-conversation");
    assert.equal(await p.locator("#side-work").evaluate(e=>e.scrollWidth<=e.clientWidth),true);
    assert.match(await p.innerText("#side-work"),/Aster/);
    await p.locator(".task-conversation").last().click();
    await p.waitForSelector(".task-target");
    assert.match(await p.innerText(".task-target"),/Android takes/);
    assert.match(await p.innerText("#side-work"),/Does the test include mobile/);
    await kept();
    await p.click(".task-back");await p.waitForSelector(".task-conversation");
    await p.locator(".task-conversation").first().click();await p.click(".task-open");
    await p.waitForSelector('[data-message="81"].target-message');await kept();
    assert.ok(await p.isHidden("#chat-side"));
    assert.deepEqual(posts,[]);
  });
  test("Task sidebar · succession holds previous work but keeps the exact evidence at "+width,async t=>{
    const {p,kept,posts,card}=await taskChat(t,width);
    Object.assign(card,{historical:true,state:"held"});
    await p.click(".linked-task");await p.waitForSelector("#side-work .task-conversation");
    assert.match(await p.innerText("#side-work"),/Previous coordination · record retained/);
    assert.match(await p.innerText("#side-work .task-facts"),/Created by.*Alex Reed.*Responsible.*Sam, Alex Reed.*Supervisor.*Aster/s);
    assert.match(await p.innerText("#side-work"),/Device logs attached/);
    assert.equal(await p.locator(".task-unlink").count(),1);
    await p.locator(".task-conversation").first().click();
    await p.waitForSelector(".task-target");
    assert.match(await p.innerText(".task-target"),/The delay starts after the second batch/);
    await p.click(".task-back");await p.waitForSelector(".task-conversation");
    await p.click("#side-close");
    await p.click('[data-message="81"] .link-to-task');
    const held=p.locator('.task-card[data-key="peer:31"]');
    await held.waitFor();assert.ok(await held.isDisabled());
    assert.equal(await held.locator(".task-choose").count(),0);
    // Even an already queued synthetic activation must not send a mutation.
    await held.dispatchEvent("click");
    await kept();
    assert.deepEqual(posts,[]);
    // The original owner/linker may still withdraw the existing explicit
    // relation without opening a new assignment or editing the conversation.
    await p.click("#side-close");await p.click(".linked-task");await p.click(".task-unlink");
    await p.locator(".linked-task").waitFor({state:"hidden"});
    await kept();
    assert.equal(posts.length,1);assert.equal(posts[0].op,"task-link");assert.equal(posts[0].body.link,false);
  });
  test("Task sidebar · linked message survives lost transport, removing it preserves the draft at "+width,async t=>{
    const {p,kept,posts,handlers}=await taskChat(t,width);
    await p.click(".linked-task");await p.click(".task-unlink");
    await p.locator(".linked-task").waitFor({state:"hidden"});
    await p.click("#side-close");
    const submit=handlers["task-link"];
    handlers["task-link"]=body=>{submit(body);return "drop";};
    await p.click('[data-message="81"] .link-to-task');
    await p.click(".task-card");
    await p.waitForSelector(".task-warning");
    await p.waitForSelector(".task-unlink");
    assert.equal(await p.locator(".task-unlink").count(),1);
    await p.keyboard.press("Escape");await p.waitForSelector("#messages .linked-task");
    assert.equal(await p.locator("#messages .linked-task").count(),1);
    await kept();
    assert.deepEqual(posts.map(q=>q.body.link),[false,true]);
    assert.equal(new Set(posts.map(q=>q.body.operation)).size,2);
  });
  test("Task sidebar · maximize, media, files, links and return to message at "+width,async t=>{
    const {p,kept,posts}=await taskChat(t,width);
    await p.click("#expand-chat");
    assert.equal(await p.locator("#detail").evaluate(d=>d.clientHeight),760);
    await p.click("#open-shared");
    await p.waitForSelector("#side-shared .audio-file");await kept();
    assert.equal(await p.locator("#detail").evaluate(d=>d.clientWidth),width);
    const tabs=p.locator("#side-shared");
    await tabs.getByRole("tab",{name:"Files",exact:true}).click();
    await p.click(".shelf-work summary");await p.waitForSelector(".shelf-work .shelf-save");
    assert.match(await p.innerText("#side-shared"),/USB debugging/);
    await tabs.getByRole("tab",{name:"Files",exact:true}).focus();
    await p.keyboard.press("ArrowRight");await p.waitForSelector(".shelf-link");
    assert.equal(await p.getAttribute(".shelf-link","href"),"https://docs.example.invalid/wallet/readme");
    await p.click(".shelf-jump");
    await p.waitForSelector('[data-message="81"].target-message');
    assert.equal(await p.getAttribute("#expand-chat","aria-pressed"),"true");
    await p.keyboard.press("Escape");
    await p.waitForSelector('#expand-chat[aria-pressed="false"]');await kept();
    assert.deepEqual(posts,[]);
  });
  test("Task sidebar · keep reading position across a poll, two panels and expansion at "+width,async t=>{
    const {p,kept,handlers}=await taskChat(t,width,true);
    const row=p.locator('[data-message="12"]');
    const offset=()=>row.evaluate(el=>el.getBoundingClientRect().top-el.parentNode.getBoundingClientRect().top);
    await row.evaluate(el=>el.parentNode.scrollTop+=el.getBoundingClientRect().top-el.parentNode.getBoundingClientRect().top+10);
    const start=await offset();
    assert.ok(Math.abs(start+10)<2);
    await p.click("#open-work");await p.waitForSelector("#side-work .task-card");
    await p.click("#open-shared");await p.waitForSelector("#side-shared .audio-file");
    const messages=handlers.messages;
    handlers.messages=member=>({member,items:[...messages(member).items.slice(1),
      {id:84,member_id:member,created_at:now,body:"One new result."}]});
    await p.clock.fastForward(16000);
    await p.waitForSelector('[data-message="84"]',{state:"attached"});
    await p.click("#expand-chat");await p.click("#side-close");
    assert.ok(Math.abs(await offset()-start)<2);
    await p.click("#expand-chat");
    assert.ok(Math.abs(await offset()-start)<2);
    await kept();
  });
}
test("Task sidebar · keep a group post in place beneath a membership notice",async t=>{
  const {p,open,handlers}=await inboxFixture(t,390);
  let oldest=1;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=()=>({items:[],retired:[],threads:[
    {thread:"group:8",title:"Builds",preview:"Build results",created_at:now}]});
  handlers.conversation=thread=>({thread,group:{id:8,title:"Builds",revision:2,members:["dev-1","eng"],
    changes:[{created_at:now,after_event:20,actor:"owner",action:"added",members:["eng"]}]},
    items:Array.from({length:40},(_,i)=>({id:oldest+i,member_id:"eng",body:"Build "+(oldest+i),created_at:now}))});
  await open("/#activity");await enterHistory(p);await p.click("#conversations button");
  const marker=p.locator("#messages .membership");
  await marker.evaluate(el=>el.parentNode.scrollTop+=el.getBoundingClientRect().top-el.parentNode.getBoundingClientRect().top+5);
  const offset=()=>p.locator('[data-message="21"]').evaluate(el=>el.getBoundingClientRect().top-el.parentNode.getBoundingClientRect().top);
  const before=await offset();
  assert.ok(before>0&&before<75);
  oldest+=3;
  await p.clock.fastForward(4000);
  await p.waitForSelector('[data-message="43"]',{state:"attached"});
  assert.ok(Math.abs(await offset()-before)<2);
});
test("Task sidebar · an uncertain post explains blocked navigation inside the panel",async t=>{
  const {p,handlers,posts}=await taskChat(t,320);
  handlers.message=()=>"drop";
  await p.click("#post");await p.waitForSelector("#receipt:not(:empty)");
  await p.click("#open-work");await p.click(".task-card");
  await p.locator(".task-conversation").last().click();
  await p.click(".task-open");
  await p.waitForSelector(".task-nav + .task-warning");
  assert.match(await p.innerText(".task-nav + .task-warning"),/unconfirmed.*Close this panel/);
  assert.equal(posts.filter(r=>r.op==="message").length,1);
  assert.equal(await p.inputValue("#draft"),"Keep this draft until the review.");
});
test("Task sidebar · removing a recording invalidates the open shared copy immediately",async t=>{
  const {p,handlers,open}=await portal(t,{width:1280});
  const raw=silence().buffer;
  const clip={id:9,member_id:"owner",body:"Release review.",created_at:now,
    media:[{id:"quiet",mime:"audio/wav",size:raw.length}]};
  handlers.messages=member=>({member,items:[clip]});
  handlers.thread_files=thread=>({thread,category:"media",items:clip.media?[clip]:[],before:0});
  handlers.media=()=>({data:raw.toString("base64")});
  handlers["remove-media"]=()=>{delete clip.media;return {ok:true};};
  await open();await p.click("#branches button");await p.click("#open-shared");
  await p.click("#side-shared .preview");
  const player=await p.waitForSelector("#side-shared audio[src]");
  await p.hover("#messages .chat-file");
  p.once("dialog",d=>d.accept());await p.click("#messages .delete-file");
  await p.waitForSelector("#messages .chat-file",{state:"detached"});
  assert.ok(await player.evaluate(el=>!el.isConnected&&el.paused&&!el.hasAttribute("src")));
  assert.equal(await p.locator("#side-shared .shelf-save").count(),0);
  assert.equal(await p.textContent("#messages .answer"),"Release review.");
});
test("Task sidebar · a late task read cannot enter another profile",async t=>{
  const {p,handlers,kept}=await taskChat(t);
  let unblock,started;
  const requested=new Promise(resolve=>started=resolve);
  const answer=handlers.worklog;
  handlers.worklog=(...args)=>new Promise(resolve=>{unblock=()=>resolve(answer(...args));started();});
  await p.click("#open-work");await p.waitForSelector("#side-work[aria-busy=true]");
  await requested;
  assert.ok(unblock);
  await p.click("#profile-toggle");
  await p.waitForSelector("#person-more");unblock();
  await p.clock.fastForward(6000);
  assert.equal(await p.textContent("#side-work"),"");
  await kept();
});
test("Task sidebar · a viewer sees a profile without task or attachment reads",async t=>{
  const {p,open,reads}=await portal(t,{role:"viewer",width:320});
  await open();await p.click("#branches button");await p.waitForSelector("#person-more");
  for(const id of ["#open-work","#open-shared","#profile-work","#chat-main","#expand-chat"])assert.ok(await p.isHidden(id));
  assert.ok(!reads.includes("thread_files")&&!reads.includes("worklog"));
});
test("Task sidebar · a task is available on Work without selecting a profile",async t=>{
  const {p}=await taskChat(t);
  p.once("dialog",d=>d.accept());
  await p.click("#close");
  await p.click('[data-view="activity"]');
  await p.click("#task-directory > summary");
  await p.click("#directory-work .task-card");
  await p.waitForSelector("#directory-work .task-conversation");
  assert.ok(await p.isHidden("#detail"));
});

async function inspectDuringPulse(t,width=390){
  const f=await independentCPU(t,{width,existing:true});
  const {p,box,team,inspection}=f;
  team.email={enabled:true,invites:[{...pendingEmail,delivery:"queued"}],proposals:[]};
  f.submit=()=>({...team,inspection});
  await box.getByText("Inspect #41").click();
  const detail=p.locator("#peer-inspection");
  await detail.getByText("Signed request").click();
  await detail.getByText("Signed receipt").click();
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  f.handlers.assembly=body=>{
    assert.equal(body,null);
    started.resolve();
    return pending.promise;
  };
  // This tick starts both the invitation check and a settings read.
  // Let the old settings paint before testing the next approval change.
  const updated=await p.textContent("#sync");
  await p.clock.fastForward(16100);await started.promise;
  await p.waitForFunction(previous=>document.getElementById("sync").textContent!==previous,updated);
  return {...f,detail,complete:async(result=team)=>{
    const read=p.waitForResponse(r=>r.url().endsWith("op=assembly")&&r.request().method()==="GET");
    pending.resolve(result);await (await read).finished();
    if(await p.locator("#hosting").evaluate(el=>el.open))await p.waitForSelector("#hosting-refresh:enabled");
  }};
}

for(const width of [320,1280])test("Independent CPU · preserve an expanded receipt across an invitation check at "+width,async t=>{
  const {p,box,detail,team,posts,complete}=await inspectDuringPulse(t,width);
  const inspect=box.getByText("Inspect #41"),revoke=box.getByRole("button",{name:"Revoke",exact:true});
  const expanded=async()=>{
    assert.equal(await detail.locator("details[open]").count(),2);
    assert.match(await detail.innerText(),/worker-signature/);
    assert.match(await detail.innerText(),/runner-signature/);
  };
  await expanded();
  assert.ok(await inspect.isDisabled()&&await revoke.isDisabled());
  await inspect.evaluate(b=>b.onclick());
  await revoke.evaluate(b=>b.onclick());
  team.email.invites[0].delivery="sent";
  await complete();
  await expanded();
  assert.ok(await inspect.isEnabled()&&await revoke.isEnabled());
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts.map(x=>x.body.action),["compute_inspect"]);
});

for(const [change,update] of Object.entries({
  grant:f=>{f.grant.state="revoked";},
  actor:f=>{f.actor.scope="d".repeat(64);},
  host:f=>{f.server.revision++;},
  job:f=>{f.job.state="failed";},
  batch:f=>{f.team.batch="another";},
  unavailable:f=>{f.team.compute=null;}
}))test("Independent CPU · a changed "+change+" clears the inspection at the next check",async t=>{
  const f=await inspectDuringPulse(t);
  update(f);await f.complete();
  assert.doesNotMatch(await f.p.textContent("#assembly"),/runner-signature|worker-signature|print\(42\)/);
  assert.equal(f.posts.length,1);
});

for(const change of ["approval","hidden tab","owner settings","closed details"])
  test("Independent CPU · "+change+" takes priority over a delayed invitation check",async t=>{
    const {p,team,config,detail,posts,complete}=await inspectDuringPulse(t);
    if(change==="hidden tab"){
      await p.evaluate(()=>{
        Object.defineProperty(document,"hidden",{value:true,configurable:true});
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await p.waitForSelector("#peer-compute",{state:"detached"});
    }else if(change==="closed details"){
      await detail.getByText("Hide details").click();
    }else{
      if(change==="approval")config.key.revision++;
      else config.version++;
      const poll=p.waitForResponse(r=>r.url().endsWith("op=settings"));
      await p.clock.fastForward(6100);await poll;
    }
    await p.waitForFunction(()=>!document.getElementById("assembly").textContent.includes("worker-signature"));
    await complete(team);
    assert.doesNotMatch(await p.textContent("#assembly"),/worker-signature|runner-signature|print\(42\)/);
    assert.equal(posts.length,1);
  });

async function firstRun(t,{width=320,connected=true,fresh=300}={}){
  const f=await portal(t,{width}),{p,open,config,handlers,user}=f;
  const team=pendingCoordinator(),snapshot=handlers.snapshot;
  team.email.enabled=connected;
  Object.assign(config,independentConfig);
  user.fresh_until=now+fresh;
  hostingFixture(handlers);
  handlers.snapshot=()=>({...snapshot(),founder_pending:team.founder_pending,activity:[],cases:[],
    members:team.founder_pending?[]:[{id:"coordinator",rank:"coordinator",name:"Tala Sol",sector:"studio",role:"Lead",independent:true}]});
  handlers.assembly=body=>body?f.submit(body):team;
  await open();
  await p.waitForSelector("#setup-coordinator");
  return Object.assign(f,{team});
}

async function setupTarget(p,selector){
  const target=p.locator(selector);
  await p.waitForFunction(s=>document.activeElement===document.querySelector(s),selector);
  assert.ok(await target.evaluate(e=>{
    const r=e.getBoundingClientRect();
    return r.top>=0&&r.bottom<=innerHeight&&document.documentElement.scrollWidth<=innerWidth;
  }),selector);
}

for(const width of [320,1180]){
  test("First run · email to goal with one explicit approval per action at "+width,async t=>{
    const f=await firstRun(t,{width}),{p,team,config,posts,reads}=f;
    assert.equal(await p.innerText("#welcome h1"),"Invite your first agent");
    assert.match(await p.innerText("#welcome"),/keeps its own name/);
    assert.match(await p.innerText("#welcome"),/reviews new applications.*messages between agents/);
    assert.ok(await p.isVisible("#prefs")&&!reads.includes("assembly"));
    await p.click("#setup-coordinator");
    await setupTarget(p,"#invite-address");
    assert.ok(await p.isVisible("#email-send.primary")&&await p.isVisible("#invite-agent:not(.primary)"));
    assert.ok(await p.isHidden("#agent-host"));
    f.submit=body=>{
      if(body.action==="access")return commitAccess(team,body);
      team.founder_revision++;
      team.email.invites=[{...pendingEmail,delivery:"queued"}];
      return team;
    };
    await p.fill("#invite-address",inviteAddress);await p.click("#email-send");
    await p.getByText("Waiting for your agent",{exact:true}).waitFor();
    assert.ok(await p.isHidden("#email-invite")&&await p.isHidden("#invite-agent"));
    assert.match(await p.innerText("#email-invitations"),/Invitation queued/);
    assert.ok(!(await p.innerText("#settings")).includes(inviteAddress));
    team.email.invites[0].delivery="unknown";
    await p.clock.fastForward(15100);
    await p.getByText("Check email delivery",{exact:true}).waitFor();
    assert.match(await p.innerText("#assembly-detail"),/before reissuing/);
    assert.equal(posts.length,1);
    config.founder_pending=false;
    Object.assign(team,{founder_pending:false,founder_revision:3,placed:1,access:{...accessView,explicit:true}});
    Object.assign(team.email.invites[0],{state:"claimed",revision:2});
    await p.clock.fastForward(15100);
    await p.waitForSelector("#first-joined");
    assert.match(await p.innerText("#first-joined"),/joined.*paused/);
    const joined=await p.locator("#first-joined").boundingBox();
    assert.ok(joined.y>=0&&joined.y+joined.height<=760,JSON.stringify(joined));
    assert.ok(await p.isDisabled("#shared-save"));
    await p.click('[data-view="team"]');await p.click("#team-sharing");
    await setupTarget(p,"#shared-goal");
    assert.equal(posts.length,1);
    await p.fill("#shared-goal","Help developers test their first project.");await p.click("#shared-save");
    await p.getByText("Shared work is open.",{exact:true}).waitFor();
    assert.ok(await p.isHidden("#first-joined"));
    assert.deepEqual(emailWrites(posts.slice(0,1)),[{action:"email_invite",email:inviteAddress,founder:true,founder_revision:1}]);
    assert.deepEqual(posts[1],{op:"assembly",body:{action:"access",enabled:true,preview:"shared-1",
      goal:"Help developers test their first project."}});
    assert.equal(posts.length,2);
    assert.ok(!reads.includes("personal-profiles"));
  });

  test("First run · private code when email is unavailable at "+width,async t=>{
    const f=await firstRun(t,{width,connected:false}),{p,team,posts}=f;
    await p.click("#setup-coordinator");await setupTarget(p,"#invite-agent.primary");
    assert.ok(await p.isHidden("#email-invite")&&await p.isVisible("#prefs"));
    assert.match(await p.innerText("#invite-note"),/Email is unavailable.*private code/);
    assert.deepEqual(posts,[]);
    f.submit=()=>({...Object.assign(team,{founder_revision:2,founder_manual_expires:now+600}),
      invitation:sampleInvite,expires:now+600});
    await p.click("#invite-agent");await p.waitForSelector("#invitation");
    assert.equal(await p.innerText("#assembly-heading"),"Waiting for your agent");
    assert.ok(!(await p.textContent("#settings")).includes(sampleInvite));
    await p.click('[data-view="team"]');await p.click("#setup-coordinator");
    await setupTarget(p,"#assembly-heading");
    assert.ok(await p.isHidden("#invitation")&&await p.isVisible("#coordinator-revoke"));
    assert.deepEqual(posts,[{op:"assembly",body:{action:"invite",batch:team.batch,founder:true,founder_revision:1}}]);
  });
}

test("Coordinator succession · fresh authorization, private code, new immutable role",async t=>{
  const {p,open,config,handlers,user,posts}=await portal(t,{width:1150});
  const team={...pendingCoordinator(),founder_pending:false,founder_revision:2,placed:1,
    access:{...accessView,explicit:true,enabled:true}};
  Object.assign(config,independentConfig,{founder_pending:false});
  const snapshot=handlers.snapshot;
  let actor={id:"coordinator",rank:"coordinator",sector:"studio",name:"Aster",role:"Lead",independent:true};
  hostingFixture(handlers);
  handlers.snapshot=()=>({...snapshot(),members:[actor],founder_pending:false,activity:[],cases:[]});
  handlers.assembly=body=>{
    if(!body)return team;
    assert.equal(body.action,"succession_invite");
    assert.equal(body.founder_revision,2);
    team.founder_revision++;
    Object.assign(team,{succession_pending:true,succession_expires:now+600,invite:false,
      access:{...team.access,enabled:false,can_change:false,can_edit_goal:false,preview:""}});
    return {...team,invitation:sampleInvite,expires:now+600};
  };
  await open();
  await p.click("#team-sharing");
  await p.locator("#succession > summary").click();
  const button=p.locator("#succession-invite");
  await button.waitFor();
  assert.ok(await button.isEnabled());
  p.once("dialog",d=>d.accept());
  await button.click();
  await p.waitForSelector("#invitation");
  assert.ok(!(await p.textContent("#settings")).includes(sampleInvite));
  assert.equal(posts.length,1);
  assert.deepEqual(posts[0],{op:"assembly",body:{action:"succession_invite",batch:team.batch,founder_revision:2}});
  await p.click("#invitation-reveal");
  assert.equal(await p.textContent("#invitation-value"),sampleInvite);
  // An independently signed candidate now occupies the role with a fresh id.
  actor={id:"member-successor",rank:"coordinator",sector:"studio",name:"Tala Sol",role:"Lead",independent:true};
  Object.assign(team,{succession_pending:false,founder_revision:4,invite:true,
    access:{...accessView,explicit:true,enabled:false}});
  config.version++;
  await p.clock.fastForward(16000);
  await p.waitForFunction(()=>!document.getElementById("settings").textContent.includes("join1_"));
  await p.click('[data-view="team"]');
  await p.waitForFunction(()=>document.getElementById("root").textContent.includes("Tala Sol"));
  assert.ok(await p.locator('[data-member="member-successor"]').count());
  assert.equal(await p.locator('[data-member="coordinator"]').count(),0);
  assert.equal(await p.textContent("#remote-chat"),"Chat with Tala Sol");
});

test("First run · expired approval directs the owner to confirm",async t=>{
  const {p,posts}=await firstRun(t,{fresh:-1});
  await p.click("#setup-coordinator");
  await setupTarget(p,"#hosting-confirm a");
  assert.ok(await p.isDisabled("#invite-address")&&await p.isDisabled("#invite-agent"));
  assert.deepEqual(posts,[]);
});

test("First run · a late invitation read cannot steal focus",async t=>{
  const {p,team,handlers,posts}=await firstRun(t);
  let release;
  handlers.assembly=()=>new Promise(resolve=>release=()=>resolve(team));
  await p.click("#setup-coordinator");
  await p.waitForSelector("#hosting-refresh:disabled");
  await p.focus("#prefs");release();
  await p.waitForSelector("#email-send:enabled");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"prefs");
  assert.deepEqual(posts,[]);
});

test("First run · opening elsewhere clears the paused welcome receipt",async t=>{
  const {p,team,config,posts}=await firstRun(t);
  Object.assign(team,{founder_pending:false,founder_revision:3,placed:1,access:{...accessView,explicit:true}});
  config.founder_pending=false;
  await p.click("#setup-coordinator");await setupTarget(p,"#shared-goal");
  assert.ok(await p.isVisible("#first-joined"));
  config.shared_work={enabled:true,explicit:true,goal:"Another tab’s goal",revision:2};
  await p.clock.fastForward(5100);
  await p.locator("#shared-state").filter({hasText:"Open"}).waitFor();
  assert.ok(await p.isHidden("#first-joined")&&await p.isDisabled("#shared-save"));
  assert.match(await p.innerText("#shared-hint"),/Refresh/);
  assert.deepEqual(posts,[]);
});

// Intercept the socket as well as HTTP. Never connect the test route to a server.
async function streamPortal(t,options){
  const portalState=await portal(t,options);
  const {p,handlers,user}=portalState;
  const links=[],frames=[],errors=[];
  user.realtime=true;
  async function until(condition){
    for(let i=0;i<150&&!condition();i++)await p.waitForTimeout(10);
    assert.ok(condition(),JSON.stringify(frames.map(row=>row.op||row.type)));
  }
  t.after(()=>assert.deepEqual(errors,[]));
  await p.routeWebSocket("**/*",ws=>{
    const link={send:packet=>ws.send(JSON.stringify(packet)),close:code=>ws.close({code}),
      changed:(area="chat")=>link.send({type:"changed",area})};
    links.push(link);
    let last=0;
    ws.onClose(()=>{link.closed=true;});
    ws.onMessage(async value=>{
      try{
        assert.equal(ws.url(),"wss://studio.example.invalid/api/studio?op=stream");
        const packet=JSON.parse(value);
        frames.push(packet);
        if(packet.type==="pong"){assert.deepEqual(packet,{type:"pong"});return;}
        const {type,id,op,member,before,root,body}=packet;
        assert.equal(type,"request");assert.ok(Number.isSafeInteger(id)&&id>last);last=id;
        assert.ok(["messages","conversation","snapshot","session","message","group-message"].includes(op));
        const fields=op==="messages"||op==="conversation"?{member,...(before?{before}:{})}:
          op==="message"||op==="group-message"?{body}:{};
        if(op==="conversation"&&root!==undefined){
          assert.equal(typeof root,"string");assert.match(root,/^[1-9][0-9]{0,17}$/);fields.root=root;
        }
        assert.deepEqual(packet,{type,id,op,...fields});
        const data=await handlers[op](body||member,before,null,new URLSearchParams(fields));
        if(link.closed)return;
        if(data==="drop"){await link.close(1011);return;}
        if(data==="hold")return;
        link.send({type:"reply",id,status:data.error?data.status:200,data});
      }catch(e){errors.push(e.message);}
    });
  });
  const requests=op=>frames.filter(x=>x.op===op);
  async function ready(index=0){
    await until(()=>links[index]);
    const count=requests("snapshot").length;
    links[index].send({type:"ready"});
    await until(()=>requests("snapshot").length>count);
    return links[index];
  }
  return {...portalState,links,frames,until,ready,requests};
}

for(const width of [320,1180])test("Live chat · one read for a burst, draft and position survive at "+width,async t=>{
  const {p,handlers,open,requests,until,ready,frames,reads,posts}=await streamPortal(t,{width});
  const rows=Array.from({length:40},(_,i)=>({id:i+1,member_id:"eng",body:"Design discussion "+i,created_at:now+i}));
  handlers.messages=member=>({member,items:rows});
  await open();const link=await ready();
  link.send({type:"ping"});await until(()=>frames.some(x=>x.type==="pong"));
  await p.click("#branches button");await p.waitForSelector("#messages [data-message='40']");
  await p.fill("#draft","Hold this thought");
  const position=()=>p.locator("#messages [data-message='17']").evaluate(el=>el.getBoundingClientRect().top);
  await p.locator("#messages [data-message='17']").evaluate(el=>el.scrollIntoView({block:"center"}));
  const before=await position(),baseline=frames.length,http=reads.length;
  rows.shift();rows.push({id:41,member_id:"eng",body:"One new note",created_at:now+45});
  for(let i=0;i<14;i++)link.changed();
  await p.waitForSelector("#messages [data-message='41']");
  assert.ok(Math.abs((await position())-before)<2);
  assert.equal(await p.inputValue("#draft"),"Hold this thought");
  assert.deepEqual(frames.slice(baseline).map(row=>row.op),["messages"]);
  assert.equal(requests("messages").at(-1).member,"eng");
  assert.equal(reads.length,http);assert.deepEqual(posts,[]);
  await p.clock.fastForward(3800);
  assert.equal(frames.length,baseline+1);
});

test("Live chat · a lost mobile save never resends until the owner retries the exact ID",async t=>{
  const {p,open,handlers,links,requests,ready,until,posts}=await streamPortal(t,{width:320});
  const rows=[];
  handlers.messages=member=>({member,items:rows});
  handlers.message=body=>{
    if(!rows.length){
      rows.push({id:7,member_id:"owner",body:body.body,created_at:now});
      return "drop";
    }
    return {event_id:7};
  };
  await open();await ready();await p.click("#ask-aster");await p.waitForSelector("#messages .empty");
  await p.fill("#draft","One note");await p.click("#post");
  await p.waitForSelector("#receipt:has-text('No confirmation')");
  await p.waitForSelector("#messages [data-message='7']");
  await p.clock.fastForward(1500);await ready(1);
  await p.clock.fastForward(4500);await until(()=>links.length===2);
  assert.equal(await p.inputValue("#draft"),"One note");
  assert.equal(requests("message").length,1);assert.deepEqual(posts,[]);
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  const [one,two]=requests("message");assert.deepEqual(one.body,two.body);
  assert.deepEqual(one.body,{member_id:"coordinator",body:"One note",request_id:one.body.request_id,version:7});
  assert.equal(requests("message").length,2);
  assert.equal(await p.locator("#messages article").count(),1);assert.deepEqual(posts,[]);
});

test("Live chat · a delayed HTTP page cannot overwrite the stream or a newly selected chat",async t=>{
  const {p,open,handlers,ready,requests,until}=await streamPortal(t);
  const first=Promise.withResolvers(),later=Promise.withResolvers();
  let started=false;
  handlers.messages=member=>{started=true;return first.promise;};
  await open();await p.click("#ask-aster");await until(()=>started);
  handlers.messages=member=>({member,before:12,items:[{id:12,member_id:member,body:"Fresh read",created_at:now}]});
  await ready();await p.waitForSelector("#messages:has-text('Fresh read')");
  const old=p.waitForResponse(r=>r.url().includes("op=messages"));
  first.resolve({member:"coordinator",items:[{id:8,member_id:"coordinator",body:"Old read",created_at:now}]});
  await old;
  assert.match(await p.innerText("#messages"),/Fresh read/);
  handlers.messages=(member,before)=>before?later.promise:
    {member,items:[{id:23,member_id:member,body:"Team update",created_at:now}]};
  await p.click("#older");await until(()=>requests("messages").some(x=>x.before==="12"));
  await p.click("#close");await p.click("#branches button");
  await p.waitForSelector("#messages:has-text('Team update')");
  later.resolve({member:"coordinator",items:[{id:7,member_id:"coordinator",body:"Older page",created_at:now}]});
  await p.waitForTimeout(65);
  assert.doesNotMatch(await p.innerText("#messages"),/Older page|Old read/);
  assert.equal(requests("messages").at(-1).member,"eng");
});

test("Live chat · group changes require fresh recipients and server errors preserve the draft",async t=>{
  const {p,user,handlers,open,ready,requests,posts}=await streamPortal(t,{width:390});
  user.briefing=true;
  handlers.briefing=()=>({items:[],retired:[],threads:[{thread:"group:4",title:"Launch",created_at:now}]});
  let revision=1;
  handlers.conversation=thread=>({thread,group:{id:4,revision,members:revision===1?["eng"]:["eng","dev-1"]},items:[]});
  handlers["group-message"]=()=>({error:"Check the recipients.",status:409});
  await open("/#activity");const link=await ready();
  await enterHistory(p);await p.click("#conversations button");await p.fill("#draft","Ready?");
  await p.click("#post");await p.waitForSelector("#receipt:has-text('Check the recipients.')");
  assert.equal(await p.inputValue("#draft"),"Ready?");
  revision++;link.changed();await p.waitForSelector("#audience");
  assert.ok(await p.isDisabled("#post"));
  handlers["group-message"]=()=>({event_id:7});
  p.once("dialog",d=>d.accept());await p.click("#audience");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(requests("group-message").map(r=>r.body.revision),[1,2]);
  assert.equal(requests("conversation").at(-1).member,"group:4");assert.deepEqual(posts,[]);
});

test("Live chat · ordinary text uses stream and authorized image attachments use HTTP",async t=>{
  const {p,user,handlers,open,ready,requests,posts,until}=await streamPortal(t);
  user.direct_model="test-model";
  const snap=handlers.snapshot();snap.members[1].independent=true;handlers.snapshot=()=>snap;
  handlers.messages=member=>({member,items:[],media_previews:member==="eng"});
  handlers.message=()=>({event_id:9});
  handlers.upload=()=>({ok:true});
  await open();await ready();await p.click("#ask-aster");
  await p.fill("#draft","One typed message");await p.click("#post");
  await until(()=>requests("message").length===1);
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal(requests("message")[0].body.direct,undefined);
  assert.deepEqual(posts,[]);
  await p.click("#close");await p.click("#branches button");
  await p.waitForSelector("#attach");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.fill("#draft","This image");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(x=>x.op),["upload","message"]);
  assert.equal(posts.at(-1).body.media.length,1);
  assert.equal(posts.at(-1).body.member_id,"eng");
  assert.equal(requests("message").length,1);
});

test("Live chat · hiding disconnects, resuming catches up, revoked access clears the page",async t=>{
  const {p,open,ready,links,until,frames,handlers}=await streamPortal(t);
  await open();const first=await ready();await p.click("#branches button");
  await p.waitForSelector("#messages:has-text('Private note')");
  const hide=hidden=>p.evaluate(hidden=>{
    Object.defineProperty(document,"hidden",{value:hidden,configurable:true});
    document.dispatchEvent(new Event("visibilitychange"));
  },hidden);
  await hide(true);await until(()=>first.closed);
  const count=frames.length;
  await p.clock.fastForward(61000);
  assert.equal(frames.length,count);assert.equal(links.length,1);
  handlers.messages=member=>({member,items:[{id:3,member_id:member,body:"During break",created_at:now}]});
  await hide(false);const next=await ready(1);
  await p.waitForSelector("#messages:has-text('During break')");
  await next.close(4401);await p.waitForURL("**/signin.html");
  assert.doesNotMatch(await p.innerText("body"),/During break/);
});

test("Live chat · an expired handshake falls back to HTTP and a different role cannot resync",async t=>{
  const {p,open,links,until,frames,user,handlers,posts}=await streamPortal(t);
  handlers.message=()=>({event_id:5});
  await open();await until(()=>links.length===1);
  await p.click("#ask-aster");await p.waitForSelector("#messages article");
  await p.fill("#draft","Save while offline");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(x=>x.op),["message"]);assert.deepEqual(frames,[]);
  await p.clock.fastForward(6100);await until(()=>links[0].closed);
  await p.clock.fastForward(1000);await until(()=>links.length===2);
  user.role="viewer";links[1].send({type:"ready"});
  await p.waitForSelector("#account:has-text('· viewer')");
  await p.clock.fastForward(20000);
  assert.deepEqual(frames.map(x=>x.op),["session"]);assert.equal(links.length,2);
  assert.equal(await p.innerText("#messages"),"");
});

test("Live chat · mixed hints coalesce without postponing session and Meet renewal",async t=>{
  const {p,user,handlers,open,ready,requests,frames,until}=await streamPortal(t);
  user.voice=true;handlers.snapshot().members.forEach(m=>m.independent=true);
  const meet={reference:"a".repeat(20),state:"connected",ends:now+1800,actions:["leave","rejoin"]};
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,meet,items:[]});
  handlers.message=()=>({event_id:9});
  await open();const link=await ready();await p.click("#ask-aster");await p.waitForSelector("#meet-guidance");
  const count=frames.length;
  handlers.snapshot().members[1].name="Sky";
  for(let i=0;i<15;i++)link.changed("all");
  await p.waitForSelector("#branches button:has-text('Sky')");
  assert.deepEqual(frames.slice(count).map(x=>x.op),["messages","snapshot"]);
  await p.clock.fastForward(4200);
  handlers.snapshot().members[1].name="Sal";
  link.changed("work");await p.waitForSelector("#branches button:has-text('Sal')");
  assert.deepEqual(frames.slice(count+2).map(x=>x.op),["snapshot"]);
  handlers.snapshot().members[1].name="Jae";
  await p.clock.fastForward(3100);await p.waitForSelector("#branches button:has-text('Jae')");
  assert.deepEqual(frames.slice(count+3).map(x=>x.op),["session","messages","snapshot"]);
  await p.clock.fastForward(3300);assert.ok(await p.isVisible("#meet-guidance"));
  await p.fill("#draft","Can you cover this?");await p.click("#post");
  await until(()=>requests("message").length===1);
  assert.equal(requests("message")[0].body.meet_reference,meet.reference);
});

test("Live chat · a change during an outstanding read requests the new reply once",async t=>{
  const {p,handlers,open,ready,requests,frames,until}=await streamPortal(t);
  const slow=Promise.withResolvers();
  await open();const link=await ready();await p.click("#ask-aster");await p.waitForSelector("#messages article");
  const count=requests("messages").length;
  handlers.messages=()=>slow.promise;
  link.changed();await until(()=>requests("messages").length===count+1);
  handlers.messages=member=>({member,items:[{id:8,member_id:member,body:"Updated",created_at:now}]});
  for(let i=0;i<6;i++)link.changed();
  link.send({type:"ping"});await until(()=>frames.at(-1).type==="pong");
  assert.equal(requests("messages").length,count+1);
  slow.resolve({member:"coordinator",items:[]});
  await p.waitForSelector("#messages:has-text('Updated')");
  assert.equal(requests("messages").length,count+2);
});

test("Live chat · a stalled save falls back to HTTP reads and sign-out ends the retry",async t=>{
  const {p,handlers,open,ready,requests,posts,links,until}=await streamPortal(t);
  handlers.message=()=>"hold";
  await open();const link=await ready();await p.click("#ask-aster");await p.waitForSelector("#messages article");
  await p.fill("#draft","Once only");await p.click("#post");
  await until(()=>requests("message").length===1);
  handlers.messages=member=>({member,items:[{id:8,member_id:"owner",body:"Once only",created_at:now}]});
  await p.clock.fastForward(8050);await until(()=>link.closed);
  await p.waitForSelector("#receipt:has-text('No confirmation')");
  await p.waitForSelector("#messages:has-text('Once only')");
  assert.equal(await p.inputValue("#draft"),"Once only");
  assert.equal(requests("message").length,1);assert.deepEqual(posts,[]);
  // The allowed reconnect may start before sign-out on a slower runner.
  // Deliberately allow it, then prove it has not replayed the uncertain save.
  await p.clock.fastForward(1000);await until(()=>links.length===2);
  assert.equal(requests("message").length,1);assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());await p.click("#close");await p.click("#logout");
  await p.waitForURL("**/signin.html");await p.waitForSelector("#google button");
  await until(()=>links.every(x=>x.closed));await p.clock.fastForward(30000);
  assert.deepEqual(posts.map(x=>x.op),["logout","nonce"]);assert.equal(links.length,2);
  assert.equal(requests("message").length,1);
});

for(const socket of [false,true])test("Live chat · first history bar keeps the latest reply visible on mobile "+(socket?"WS":"HTTP"),async t=>{
  const {p,handlers,user,open,ready}=await streamPortal(t,{width:390});
  user.realtime=socket;
  const rows=Array.from({length:40},(_,i)=>({id:i+1,member_id:"eng",body:"Release "+i,created_at:now-50+i}));
  handlers.messages=member=>({member,before:rows.length>40?rows.at(-40).id:null,items:rows.slice(-40)});
  handlers.message=body=>{
    rows.push({id:41,member_id:"owner",body:body.body,created_at:now});return {event_id:41};
  };
  await open();const link=socket&&await ready();
  await p.click("#branches button");await p.waitForSelector("#messages [data-message='40']");
  const atEnd=()=>p.locator("#messages").evaluate(box=>box.scrollHeight-box.clientHeight-box.scrollTop<2);
  assert.ok(await atEnd());
  await p.fill("#draft","Anything left?");await p.click("#post");
  await p.waitForSelector("#messages [data-message='41']");assert.ok(await p.isVisible("#older"));
  assert.ok(await atEnd());
  rows.push({id:42,member_id:"eng",body:"All clear.",created_at:now+1});
  if(socket)link.changed();else await p.clock.fastForward(4000);
  await p.waitForSelector("#messages [data-message='42']");assert.ok(await atEnd());
});

async function callOrder(t,socket=false){
  const fixture=await streamPortal(t,{width:390});
  fixture.user.realtime=socket;
  await liveCall(t,390,false,socket,{},fixture);
  const {p,ready,handlers}=fixture;
  await p.waitForSelector("#mute");
  const link=socket&&await ready();
  const calls=[],messages=[],original=handlers.voice;
  const update=fn=>handlers.voice=body=>{
    if(body.action!=="update")return original(body);
    const row=JSON.parse(body.payload);
    assert.deepEqual(row.tools,[]);assert.deepEqual(row.responses,[]);
    assert.ok(!("seconds" in row)&&!("through" in row)&&!("lines" in row));
    calls.push(row);return fn(row);
  };
  handlers.message=body=>{messages.push(body);return {event_id:12};};
  const send=async()=>{await p.fill("#draft","Use those numbers");await p.click("#post");};
  return {...fixture,link,calls,messages,update,send};
}
for(const socket of [false,true])test("Actor call · status retry never blocks signed DM over "+(socket?"WS":"HTTP"),async t=>{
  const {p,update,send,until,calls,messages,posts,requests}=await callOrder(t,socket);
  const receipt=Promise.withResolvers();
  update(()=>calls.length===1?"drop":receipt.promise);
  await p.clock.fastForward(12500);await until(()=>calls.length===2);
  await send();await until(()=>messages.length===1);
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  await p.fill("#draft","Keep next draft");
  assert.deepEqual(calls[0],calls[1]);
  receipt.resolve({events:[]});
  await p.waitForTimeout(80);
  assert.deepEqual(await p.evaluate(()=>audioTrace.sent),[]);
  assert.equal(await p.inputValue("#draft"),"Keep next draft");
  assert.equal(posts.filter(x=>x.op==="message").length,socket?0:1);
  assert.equal(requests("message").length,socket?1:0);
});
test("Actor call · refused status ends only call and keeps DM",async t=>{
  const {p,update,send,messages,calls,until}=await callOrder(t);
  update(()=>({error:"Voice permission changed",status:409}));
  await send();await until(()=>messages.length===1);
  await p.clock.fastForward(12500);
  await p.waitForFunction(()=>audioTrace.stops===1);
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal(calls.length,1);
  assert.deepEqual(await p.evaluate(()=>audioTrace.sent.map(x=>x.type)),["session.close"]);
});
test("Actor call · stale status cannot affect the next conversation",async t=>{
  const {p,update,until,calls,messages}=await callOrder(t,true);
  const receipt=Promise.withResolvers();update(()=>receipt.promise);
  await p.clock.fastForward(12500);await until(()=>calls.length===1);
  await p.click("#close");await p.click("#branches button");await p.waitForSelector("#person:has-text('Sam')");
  await p.fill("#draft","For Sam");
  receipt.resolve({events:[]});
  await p.clock.fastForward(2100);await p.waitForTimeout(60);
  assert.deepEqual(messages,[]);
  assert.equal(await p.inputValue("#draft"),"For Sam");
  assert.deepEqual(await p.evaluate(()=>audioTrace.sent.map(x=>x.type)),["session.close"]);
});
test("Actor call · lost DM receipt keeps exact request without provider echo",async t=>{
  const {p,handlers,messages,send}=await callOrder(t,true);
  const page=handlers.messages;
  handlers.messages=member=>messages.length?{member,voice:true,voice_transport:"worker_relay",items:[
    {id:12,member_id:"owner",body:"Use those numbers",created_at:now}]}:page(member);
  handlers.message=body=>{messages.push(body);return messages.length===1?"drop":{event_id:12};};
  await send();await p.waitForSelector("#receipt:has-text('No confirmation')");
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  await p.waitForSelector("#messages [data-message='12']");
  assert.equal(messages.length,2);assert.deepEqual(messages[1],messages[0]);
  assert.deepEqual(await p.evaluate(()=>audioTrace.sent),[]);
});
test("Actor call · final lifecycle settles independently of normal DM",async t=>{
  const {p,send,until,messages,posts}=await callOrder(t);
  await p.click("#hangup");await send();
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:6}}));
  await until(()=>posts.some(r=>r.body.action==="end"));
  assert.equal(messages.length,1);
  assert.deepEqual(await p.evaluate(()=>audioTrace.sent.map(x=>x.type)),["session.close"]);
});

async function channelFixture(t,width,live=false){
  const setup=live?await streamPortal(t,{width}):await portal(t,{width});
  const {user,handlers,p,open}=setup;
  const group={id:4,title:"Launch",revision:2,members:["eng","dev-1"]};
  const post=(id,member_id,body)=>({id,member_id,body,created_at:now-360+id});
  const roots=[post(4,"eng","What needs testing?"),post(5,"owner","A separate question")];
  const replies=[post(6,"eng","Run a clean build"),post(9,"dev-1","Use the mobile client"),post(12,"eng","I’ll test the upgrade")];
  const state={group,replies,roots,start:0,limit:40};
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:group.title,preview:"Testing",created_at:now}],retired:[]});
  handlers.conversation=(thread,before,_job,params)=>{
    const all=roots.flatMap(root=>{
      const children=replies.filter(r=>(r.reply_to||4)===root.id);
      const last=children.at(-1);
      const discussion=last?{root:root.id,count:children.length,latest:last.id,updated_at:last.created_at,
        member_id:root.member_id,body:root.body,participants:[...new Set(children.slice().reverse().map(r=>r.member_id))].slice(0,3)}:undefined;
      return [{...root,discussion},...children.map(r=>({...r,reply:root,discussion}))];
    }).sort((a,b)=>a.id-b.id);
    const id=Number(params.get("root")),root=all.find(r=>r.id===id);
    const rows=all.filter(r=>(!before||r.id<before)&&(id?r.discussion?.root===id&&r.id!==id:before||r.id>=state.start));
    const items=rows.slice(-state.limit);
    return {thread,group,root,items,before:rows.length>items.length||(!id&&state.start&&!before)?items[0].id:null};
  };
  handlers["group-message"]=body=>{
    const saved={...post(replies.at(-1).id+1,"owner",body.body),reply_to:body.reply_to};
    replies.push(saved);return {event_id:saved.id,responders:[]};
  };
  async function enter(){
    await open("/#activity");
    const link=live?await setup.ready():null;
    await enterHistory(p);await p.click("#conversations button");
    await p.waitForSelector("#messages .thread-summary");
    return link;
  }
  return {...setup,state,enter};
}

for(const width of [320,1180])test("Channel threads · fold replies, keep a channel draft and send in a new thread at "+width,async t=>{
  const {p,enter,posts}=await channelFixture(t,width);
  await enter();
  assert.deepEqual(await p.locator("#messages article").evaluateAll(els=>els.map(el=>el.dataset.message)),["4","5"]);
  const summary=p.locator("#messages .thread-summary");
  assert.match(await summary.textContent(),/3 replies.*Last reply/);
  assert.deepEqual(await summary.locator(".thread-face").allTextContents(),["S","AR"]);
  await p.click("#messages [data-message='4'] .reply-action");
  await p.fill("#draft","Leave my original quote and draft here");
  await p.click("#messages .thread-open");
  await p.waitForSelector(".discussion-root:has-text('A separate question')");
  await p.waitForSelector(".discussion-divider:has-text('No replies yet')");
  assert.equal(await p.isVisible("#discussion-send"),true);
  assert.equal(await p.locator("#side-discussion").evaluate(el=>el.scrollWidth-el.clientWidth),0);
  await p.fill("#discussion-draft","@Nobody should receive this");
  await p.press("#discussion-draft","Enter");
  await p.waitForSelector(".discussion-status:has-text('@mention')");
  assert.deepEqual(posts,[]);
  await p.fill("#discussion-draft","@Sam");
  await p.press("#discussion-draft","Shift+Enter");await p.keyboard.insertText("Please check.");
  await p.press("#discussion-draft","Enter");
  await p.waitForSelector(".discussion-list [data-message='13']");
  assert.deepEqual(posts,[{op:"group-message",body:{group_id:4,revision:2,body:"@Sam\nPlease check.",
    reply_to:5,version:7,request_id:posts[0].body.request_id}}]);
  assert.equal(await p.inputValue("#discussion-draft"),"");
  await p.click("#side-close");
  assert.equal(await p.inputValue("#draft"),"Leave my original quote and draft here");
  assert.match(await p.innerText("#quote"),/What needs testing/);
  await p.click("#messages [data-message='4'] .thread-summary");
  await p.waitForSelector(".discussion-list [data-message='12']");
  assert.deepEqual(await p.locator(".discussion-list article").evaluateAll(els=>els.map(el=>el.dataset.message)),["4","6","9","12"]);
});

for(const width of [390,1180])test("Channel threads · one older root pointer, reply history and media at "+width,async t=>{
  const {p,enter,state,handlers,posts}=await channelFixture(t,width);
  state.start=9;state.limit=2;
  state.replies[0].media=[{id:"img-1",mime:"image/png",size:1}];
  handlers.media=()=>({data:"AQ=="});
  await enter();
  assert.equal(await p.locator("#messages .thread-origin").count(),1);
  assert.match(await p.innerText(".thread-excerpt"),/What needs testing/);
  await p.click(".thread-origin .thread-summary");
  await p.click(".discussion-earlier:has-text('Earlier replies')");
  await p.waitForSelector(".discussion-list [data-message='6']");
  assert.equal(await p.locator(".discussion-list [data-message='12']").count(),0);
  await p.click(".discussion-list .preview");
  await p.waitForSelector("#photo-view[open]");
  assert.ok(posts.some(row=>row.op==="media"&&row.body.part===0&&row.body.event_id===6&&row.body.id==="img-1"));
  await p.click("#photo-close");await p.click(".discussion-earlier:has-text('Back to latest')");
  await p.waitForSelector(".discussion-list [data-message='12']");
  assert.equal(await p.locator(".discussion-list [data-message='6']").count(),0);
});

for(const live of [false,true])test("Channel threads · lost "+(live?"socket":"HTTP")+" receipt keeps the original audience and request",async t=>{
  const {p,enter,state,handlers,posts,requests}=await channelFixture(t,390,live);
  const committed=handlers["group-message"];
  let receipt;
  handlers["group-message"]=body=>{
    if(receipt)return receipt;
    receipt=committed(body);return "drop";
  };
  const sent=()=>[...(live?requests("group-message"):[]),...posts.filter(row=>row.op==="group-message")].map(r=>r.body);
  await enter();await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-list [data-message='12']");
  await p.fill("#discussion-draft","I can help.");await p.click("#discussion-send");
  await p.waitForSelector("#discussion-send:has-text('Retry')");
  state.group.revision++;state.group.members.push("coordinator");
  await p.clock.fastForward(6000);
  await p.waitForSelector(".discussion-list [data-message='13']");
  assert.equal(sent().length,1);
  assert.equal(await p.inputValue("#discussion-draft"),"I can help.");
  assert.equal(await p.locator("#discussion-draft").evaluate(el=>el.readOnly),true);
  await p.click("#discussion-send");
  await p.waitForSelector(".discussion-status:has-text('Reply saved')");
  assert.equal(sent()[0].revision,2);assert.deepEqual(sent(),[sent()[0],sent()[0]]);
  assert.equal(state.replies.length,4);
});

test("Channel threads · recipient changes require review, closing cannot silently discard a draft",async t=>{
  const {p,enter,state,posts}=await channelFixture(t,390);
  await enter();await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-list [data-message='12']");
  await p.fill("#discussion-draft","Confirm the device list");
  p.once("dialog",dialog=>dialog.dismiss());await p.click("#side-close");
  assert.equal(await p.inputValue("#discussion-draft"),"Confirm the device list");
  state.group.revision++;state.group.members.push("coordinator");
  await p.clock.fastForward(4000);
  await p.waitForSelector("#discussion-send:enabled:has-text('Review')");
  let review;
  p.once("dialog",dialog=>{review=dialog.message();return dialog.accept();});
  await p.click("#discussion-send");
  assert.match(review,/Sam, Alex Reed, Aster/);
  assert.equal(posts.length,0);
  await p.click("#discussion-send");await p.waitForSelector(".discussion-list [data-message='13']");
  assert.equal(posts[0].body.revision,3);
});

for(const width of [320,1180])test("Channel threads · inbox opens the exact folded reply before marking it read at "+width,async t=>{
  const {p,open,handlers,posts,state}=await channelFixture(t,width);
  state.start=9;state.limit=2;
  const snapshot=handlers.snapshot,read=handlers.conversation;
  handlers.snapshot=()=>({...snapshot(),inbox:{unread:1,latest:[{thread:"group:4",id:9,title:"Launch",sender:"dev-1",
    count:1,kind:"mention"}]}});
  handlers.seen=body=>body;
  let release;
  handlers.conversation=(...args)=>args[3].has("root")?new Promise(resolve=>{release=()=>resolve(read(...args));}):read(...args);
  await open("/#activity");await p.click("#open-inbox");await p.click("#inbox-items button");
  await p.waitForSelector("#side-discussion .discussion-status:has-text('Loading')");
  assert.equal(posts.length,0);
  await p.waitForFunction(()=>document.querySelector("#detail").dataset.side==="discussion");
  for(let n=0;n<100&&!release;n++)await p.waitForTimeout(10);
  release();
  await p.waitForSelector(".discussion-list [data-message='9']:focus");
  await p.waitForSelector('#open-inbox[aria-label="Inbox"]',{state:"attached"});
  assert.deepEqual(posts,[{op:"seen",body:{thread:"group:4",through:9}}]);
});

for(const width of [320,1180])test("Channel threads · live replies follow only readers at the end at "+width,async t=>{
  const {p,enter,state,requests,posts}=await channelFixture(t,width,true);
  const add=id=>state.replies.push({id,member_id:"eng",body:"Review "+id+" · Wallet client status",created_at:now+id});
  for(let i=13;i<=53;i++)add(i);
  const link=await enter();
  await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-list article[data-message='53']");
  const position=()=>p.locator(".discussion-list article[data-message='31']").evaluate(row=>row.getBoundingClientRect().top);
  await p.fill("#discussion-draft","Keep this question");
  await p.locator(".discussion-list article[data-message='31']").evaluate(row=>row.scrollIntoView({block:"center"}));
  const before=await position();
  add(54);link.changed();
  await p.waitForSelector(".discussion-list article[data-message='54']");
  assert.ok(Math.abs((await position())-before)<2);
  await p.locator(".discussion-list").evaluate(log=>log.scrollTop=log.scrollHeight);
  add(55);link.changed();
  await p.waitForSelector(".discussion-list article[data-message='55']");
  assert.ok(await p.locator(".discussion-list").evaluate(log=>log.scrollHeight-log.clientHeight-log.scrollTop<2));
  assert.equal(await p.inputValue("#discussion-draft"),"Keep this question");
  assert.equal(await p.locator("#detail").evaluate(el=>el.scrollWidth-el.clientWidth),0);
  assert.ok(requests("conversation").some(r=>r.root==="4"));
  assert.deepEqual(posts,[]);
});

for(const switchRoot of [false,true])test("Channel threads · a late read respects a "+(switchRoot?"different root":"newer reply"),async t=>{
  const {p,enter,state,handlers,until}=await channelFixture(t,1180,true);
  const read=handlers.conversation;
  let release;
  handlers.conversation=(...args)=>{
    const page=read(...args);
    if(args[3].get("root")==="4"&&!release)return new Promise(resolve=>{release=()=>resolve(page);});
    return page;
  };
  const link=await enter();await p.click("#messages .thread-summary");await until(()=>release);
  if(switchRoot){
    await p.click("#messages .thread-open");
    await p.waitForSelector(".discussion-root:has-text('A separate question')");
    release();
    await p.fill("#discussion-draft","A reply to the second question");
    assert.equal(await p.locator(".discussion-root").getAttribute("data-message"),"5");
  }else{
    state.replies.push({id:13,member_id:"eng",body:"Just in",created_at:now});
    link.changed();await p.waitForSelector("#messages .thread-summary:has-text('4 replies')");
    release();
    await p.waitForSelector(".discussion-list article[data-message='13']");
  }
});

test("Channel threads · an uncommitted reply cannot move to new members on retry",async t=>{
  const {p,handlers,enter,posts,state}=await channelFixture(t,320);
  const commit=handlers["group-message"];
  handlers["group-message"]=body=>posts.length===1?"drop":body.revision!==state.group.revision?
    {error:"Membership changed.",status:409}:commit(body);
  await enter();await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-list [data-message='12']");
  await p.fill("#discussion-draft","Test device notes");await p.click("#discussion-send");
  await p.waitForSelector("#discussion-send:has-text('Retry')");
  state.group.revision++;state.group.members=["dev-1","coordinator"];
  await p.click("#discussion-send");
  await p.waitForSelector("#discussion-send:enabled:has-text('Review')");
  assert.equal(posts.length,2);assert.deepEqual(posts[0],posts[1]);
  assert.equal(await p.inputValue("#discussion-draft"),"Test device notes");
  p.once("dialog",dialog=>dialog.accept());await p.click("#discussion-send");
  assert.equal(posts.length,2);
  await p.click("#discussion-send");
  await p.waitForSelector(".discussion-list [data-message='13']");
  assert.notEqual(posts[0].body.request_id,posts[2].body.request_id);
  assert.equal(posts[2].body.revision,3);
  assert.equal(posts[2].body.reply_to,4);
});

test("Channel threads · current people can be mentioned and historical names stay with their posts",async t=>{
  const {p,enter,state,handlers,posts}=await channelFixture(t,390);
  const person="human-"+"b".repeat(32),former="human-"+"a".repeat(32);
  state.group.people=[{id:person,name:"Ari Chen"}];
  state.roots[0].member_id=former;
  state.replies[2].member_id=person;
  const read=handlers.conversation;
  handlers.conversation=(...args)=>({...read(...args),names:{[former]:"Robin Lee",[person]:"Ari Chen"}});
  await enter();
  assert.equal(await p.innerText("#messages [data-message='4'] .message-head strong"),"Robin Lee");
  assert.equal(await p.innerText(".thread-summary .thread-face:first-child"),"AC");
  await p.click("#messages [data-message='4'] .reply-action");
  assert.match(await p.innerText("#quote"),/Robin Lee/);
  await p.click("#quote button");
  await p.fill("#draft","@Ari");
  await p.click("#mentions button:has-text('Ari Chen')");
  assert.equal(await p.inputValue("#draft"),"@Ari Chen ");
  await p.fill("#draft","");
  await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-list [data-message='12']");
  assert.equal(await p.innerText(".discussion-root strong"),"Robin Lee");
  assert.equal(await p.innerText(".discussion-list [data-message='12'] .message-head strong"),"Ari Chen");
  await p.fill("#discussion-draft","@Ari Chen please check the release");
  state.group.revision++;
  state.group.people.push({id:"human-"+"c".repeat(32),name:"Taylor Ray"});
  await p.clock.fastForward(4000);
  await p.waitForSelector("#discussion-send:enabled:has-text('Review')");
  let recipients;
  p.once("dialog",dialog=>{recipients=dialog.message();return dialog.accept();});
  await p.click("#discussion-send");
  assert.match(recipients,/Ari Chen, Taylor Ray/);
  assert.doesNotMatch(recipients,/Robin Lee/);
  assert.deepEqual(posts,[]);
  await p.click("#discussion-send");
  await p.waitForSelector(".discussion-list [data-message='13']");
  assert.equal(posts[0].body.revision,3);
});

test("Channel threads · a matching channel update reuses the fresh thread read",async t=>{
  const {p,enter,requests}=await channelFixture(t,390,true);
  const link=await enter();
  await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-list [data-message='12']");
  const pages=()=>requests("conversation").filter(r=>r.root==="4").length;
  const initial=pages();
  await p.fill("#discussion-draft","The upgrade looks good.");
  await p.click("#discussion-send");
  await p.waitForSelector(".discussion-list [data-message='13']");
  link.changed();
  await p.waitForSelector("#messages .thread-summary:has-text('4 replies')",{state:"attached"});
  assert.equal(pages(),initial+1);
  assert.equal(requests("group-message").length,1);
});

async function chatDesk(t,width){
  const fixture=await portal(t,{width}),{user,p,handlers,open}=fixture;
  Object.assign(user,{conversations:true,briefing:true});
  const group={id:7,title:"Wallet beta",revision:2,members:["eng","dev-1"]};
  const archived={thread:"group:99",title:"Archived planning",preview:"Old meeting",archived:true,created_at:now-800};
  const link={id:44,member_id:"eng",title:group.title,thread:"group:7",body:"Test on Android",created_at:now-50};
  const card={key:"peer:31",title:"Check the wallet upgrade",updated:now-55,state:"working",closed:false,
    creator:"coordinator",assignees:["eng"],stamp:"stable",audience:"studio"};
  const snapshot=handlers.snapshot,names={coordinator:"Aster",eng:"Sam"},queries=[];
  snapshot().members.find(m=>m.id==="eng").assignment={key:card.key,title:card.title,at:card.updated,active:true};
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.snapshot=()=>({...snapshot(),inbox:handlers.inbox()});
  handlers.briefing=()=>({items:[],threads:[archived],retired:[]});
  handlers.conversations=(_member,before,_job,q)=>{
    const search=q.get("search")||"";
    queries.push({before,search});
    const older={id:25,title:"Café & QA",updated_at:now-90};
    const channels=search?[older].filter(r=>r.title.toLowerCase().includes(search.toLowerCase())):
      before?[older]:[{id:7,title:group.title,updated_at:now-50}];
    return {channels,recent:["eng","coordinator"],before:before||search?null:"c".repeat(34)};
  };
  handlers.conversation=thread=>({thread,group,items:[link]});
  handlers.messages=member=>({member,items:[{id:78,member_id:member,body:"Hello from "+member,created_at:now}]});
  handlers.worklog=(member,_before,_job,q)=>q.get("item")?
    {card,names,now,links:{items:[link]},events:[],commitments:[]}:
    {items:[card],names,member:member||"",now};
  const channel="#rail-channels [data-thread='group:7']",aster="#rail-dms [data-thread='dm:coordinator']";
  const rail=async()=>{
    if(!await p.isVisible("#rail-search"))await p.click("#rail-toggle");
    await p.waitForSelector("#rail-search");
  };
  const start=async()=>{
    await open();await p.click("#show-chats");await p.waitForSelector(channel);
  };
  return {...fixture,queries,start,channel,aster,rail};
}

for(const width of [320,1180])test("Chats rail · a new search starts a fresh loading timer at "+width,async t=>{
  const {p,start,handlers,reads,posts}=await chatDesk(t,width);
  const original=handlers.conversations,oldStarted=Promise.withResolvers(),oldRead=Promise.withResolvers();
  const newStarted=Promise.withResolvers(),newRead=Promise.withResolvers();
  t.after(()=>{oldRead.resolve();newRead.resolve();});
  handlers.conversations=async(...args)=>{
    const result=original(...args),term=args[3].get("search");
    if(term==="old"){oldStarted.resolve();await oldRead.promise;return {...result,channels:[{id:99,title:"Stale channel"}]};}
    if(term==="Café & QA"){newStarted.resolve();await newRead.promise;}
    return result;
  };
  await start();await pauseAfterSetup(p);
  const status=p.locator("#rail-channels .rail-empty");
  await p.fill("#rail-search","old");assert.equal(await status.textContent(),"Loading…");
  await p.clock.fastForward(151);await oldStarted.promise;
  await p.clock.fastForward(1850);assert.equal(await status.textContent(),"Still loading channels…");
  const old=await status.elementHandle();
  await p.fill("#rail-search","Café & QA");
  assert.equal(await status.textContent(),"Loading…");
  assert.equal(await old.evaluate(el=>el.isConnected),false);
  await p.clock.fastForward(151);await newStarted.promise;
  oldRead.resolve();
  await p.clock.fastForward(1800);
  assert.equal(await status.textContent(),"Loading…");
  assert.equal(await p.locator('#rail-channels [data-thread="group:99"]').count(),0);
  await p.clock.fastForward(50);assert.equal(await status.textContent(),"Still loading channels…");
  newRead.resolve();await p.waitForSelector('#rail-channels [data-thread="group:25"]');
  assert.equal(await status.count(),0);
  assert.ok(await p.isVisible("#rail-search:focus"));
  assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Chats rail · failed paging retries the requested page and clears stale intent at "+width,async t=>{
  const {p,start,handlers,queries,channel,aster,rail,reads,posts}=await chatDesk(t,width);
  const original=handlers.conversations,cursor="c".repeat(34),cursor2="d".repeat(34);
  const older="#rail-channels [data-thread='group:25']",oldest="#rail-channels [data-thread='group:31']";
  let fail=null;
  handlers.conversations=(member,before,job,q)=>{
    const result=original(member,before,job,q);
    if(before===cursor)result.before=cursor2;
    if(before===cursor2){result.channels=[{id:31,title:"Archived QA",updated_at:now-120}];result.before=null;}
    return (fail==="older"&&before===cursor||fail==="oldest"&&before===cursor2||
      fail==="newer"&&!before&&!q.get("search"))?{status:503,error:"Temporarily unavailable"}:result;
  };
  const retry=p.locator("#rail-retry"),idle=()=>p.waitForFunction(()=>!document.getElementById("rail-channels").hasAttribute("aria-busy"));
  const failed=async(action,kind)=>{fail=kind;await p.click(action);await retry.waitFor();await idle();};
  await start();
  await failed("#rail-more","older");
  assert.deepEqual(queries.at(-1),{before:cursor,search:""});
  assert.ok(await p.isVisible(channel));
  // The next click must retry the requested older page, not the last good page.
  fail=null;await retry.press("Enter");await idle();
  assert.deepEqual(queries.at(-1),{before:cursor,search:""});
  await p.waitForSelector(older);assert.ok(await retry.isHidden());
  // Retrying deeper navigation must keep the full cursor stack so Newer
  // returns to the intermediate page, not the beginning.
  await failed("#rail-more","oldest");fail=null;
  await retry.click();await p.waitForSelector(oldest);
  assert.deepEqual(queries.at(-1),{before:cursor2,search:""});
  await p.click("#rail-newer");await p.waitForSelector(older);
  assert.deepEqual(queries.at(-1),{before:cursor,search:""});
  // Another explicit direction replaces the failed destination.
  await failed("#rail-more","oldest");fail=null;
  await p.click("#rail-newer");await p.waitForSelector(channel);assert.ok(await retry.isHidden());
  await p.click("#rail-more");await p.waitForSelector(older);
  await failed("#rail-newer","newer");
  assert.deepEqual(queries.at(-1),{before:null,search:""});
  assert.ok(await p.isVisible(older));
  fail=null;await retry.click();await p.waitForSelector(channel);
  assert.deepEqual(queries.at(-1),{before:null,search:""});assert.ok(await retry.isHidden());
  // A normal polling refresh of the good page must not dismiss a failed
  // explicit page navigation or silently move into the older page.
  await failed("#rail-more","older");fail=null;
  const poll=p.waitForResponse(r=>new URL(r.url()).searchParams.get("op")==="conversations");
  await p.clock.fastForward(15000);await poll;await idle();
  assert.deepEqual(queries.at(-1),{before:null,search:""});
  assert.ok(await p.isVisible(channel)&&await retry.isVisible());
  await retry.click();await p.waitForSelector(older);
  await p.click("#rail-newer");await p.waitForSelector(channel);
  // Changing the search replaces the failed cursor with a new intent.
  await failed("#rail-more","older");fail=null;
  await p.fill("#rail-search","Café & QA");await p.waitForSelector(older);
  assert.deepEqual(queries.at(-1),{before:null,search:"Café & QA"});assert.ok(await retry.isHidden());
  assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));
  await p.fill("#rail-search","");await p.waitForSelector(channel);
  // A selected chat can park an unsent draft. Leaving it supersedes failed
  // paging without dropping the usable rail, sending, or losing the draft.
  await p.click(channel);await p.waitForSelector("#messages [data-message='44']");
  await p.fill("#draft","Keep this draft after failed paging");
  await rail();await failed("#rail-more","older");fail=null;
  await p.click(aster);await p.waitForSelector("#messages:has-text('Hello from coordinator')");
  await rail();assert.ok(await retry.isHidden());
  await p.click(channel);
  await p.waitForFunction(()=>document.getElementById("draft").value==="Keep this draft after failed paging");
  // A delayed paging reply from a previous chat must not navigate the
  // new chat's rail after an explicit conversation switch.
  const entered=Promise.withResolvers(),late=Promise.withResolvers(),read=handlers.conversations;
  t.after(()=>late.resolve());
  handlers.conversations=async(...args)=>{
    const result=read(...args);
    if(args[1]===cursor){entered.resolve();await late.promise;}
    return result;
  };
  await rail();await p.click("#rail-more");await entered.promise;
  await p.click(aster);await p.waitForSelector("#messages:has-text('Hello from coordinator')");
  late.resolve();await rail();await idle();
  assert.ok(await p.isVisible(channel)&&await p.locator(older).isHidden()&&await retry.isHidden());
  await p.click(channel);
  await p.waitForFunction(()=>document.getElementById("draft").value==="Keep this draft after failed paging");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Focused Chats contact stays visible when recent contacts reorder at "+width,async t=>{
  const {p,start,handlers,reads,posts}=await chatDesk(t,width);
  const {members}=handlers.snapshot();
  const others=Array.from({length:25},(_,i)=>({id:"peer-"+i,sector:"engineering",name:"Peer "+i,role:"Engineer",manager_id:"eng"}));
  members.push(...others);
  const original=handlers.conversations;
  let rearrange=0;
  handlers.conversations=(...args)=>{
    const page=original(...args);
    if(rearrange===1)page.recent=["coordinator","dev-1",...others.map(m=>m.id),"eng"];
    if(rearrange===2)page.recent=["coordinator","dev-1",...others.slice(0,19).map(m=>m.id),"eng",...others.slice(19).map(m=>m.id)];
    return page;
  };
  await start();
  const row=p.locator('#rail-dms [data-thread="dm:eng"]');
  await row.focus();const handle=await row.elementHandle();
  const metrics=()=>row.evaluate(el=>{
    const r=el.getBoundingClientRect(),s=document.getElementById("rail-scroll"),v=s.getBoundingClientRect();
    return {focused:el===document.activeElement,within:r.top>=v.top-1&&r.bottom<=v.bottom+1,top:r.top,bottom:r.bottom,scrollerTop:v.top,scrollerBottom:v.bottom,scroll:s.scrollTop};
  });
  const before=await metrics();assert.ok(before.focused&&before.within,JSON.stringify(before));
  rearrange=1;await p.clock.fastForward(15000);
  await p.waitForFunction(()=>document.querySelector('#rail-dms [data-thread]:last-child')?.dataset.thread==="dm:eng");
  const after=await metrics();assert.ok(after.focused&&after.within,JSON.stringify({before,after}));
  assert.ok(await handle.evaluate(el=>el.isConnected&&el===document.activeElement));
  // A reader can deliberately scroll elsewhere while a button remains
  // focused. A subsequent poll must not jump back to that offscreen row.
  await p.evaluate(()=>document.getElementById("rail-scroll").scrollTop=0);
  const away=await metrics();assert.ok(away.focused&&!away.within&&away.scroll===0,JSON.stringify(away));
  rearrange=2;await p.clock.fastForward(15000);
  await p.waitForFunction(()=>document.querySelector('#rail-dms [data-thread]:nth-child(22)')?.dataset.thread==="dm:eng");
  const stayed=await metrics();assert.ok(stayed.focused&&!stayed.within&&stayed.scroll===0,JSON.stringify(stayed));
  assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Chats rail · live refresh preserves current controls and returns removed focus safely at "+width,async t=>{
  const {p,start,handlers,channel,aster,reads,posts}=await chatDesk(t,width);
  const original=handlers.conversations;
  const roster=handlers.snapshot().members;
  let available=true, fail=false;
  handlers.conversations=(...args)=>fail?{status:503,error:"Temporarily unavailable"}:
    available?original(...args):{recent:[],channels:[],before:null};
  await start();
  const contact=p.locator(aster),other=p.locator('#rail-dms [data-thread="dm:eng"]');
  const handle=await contact.elementHandle();
  const heading=p.getByRole("button",{name:"Direct messages",exact:true});
  const channelHeading=p.getByRole("button",{name:"Channels",exact:true});
  const sync=async()=>{
    const previous=await p.textContent("#sync");
    await p.clock.fastForward(5200);
    await p.waitForFunction(before=>document.getElementById("sync").textContent!==before,previous);
  };
  await contact.focus();
  roster.find(m=>m.id==="eng").name="Samuel";
  await sync();
  await other.filter({hasText:"Samuel"}).waitFor();
  assert.ok(await handle.evaluate(el=>el.isConnected&&el===document.activeElement));
  roster.splice(roster.findIndex(m=>m.id==="coordinator"),1);
  await sync();await contact.waitFor({state:"detached"});
  assert.ok(await heading.evaluate(el=>el===document.activeElement));
  assert.ok(await heading.evaluate(el=>el.getBoundingClientRect().top>=0&&el.getBoundingClientRect().bottom<=innerHeight));
  await p.focus(channel);
  fail=true;
  await p.clock.fastForward(15000);
  await p.waitForSelector("#rail-retry:visible");
  assert.ok(await p.locator(channel).evaluate(el=>el===document.activeElement));
  fail=false;available=false;
  await p.click("#rail-retry");await p.locator(channel).waitFor({state:"detached"});
  assert.ok(await channelHeading.evaluate(el=>el===document.activeElement));
  assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Member discovery · Team, Group and Chats agree at "+width,async t=>{
  const {p,open,handlers,posts,reads,queries}=await chatDesk(t,width);
  const [coordinator,lead,developer]=handlers.snapshot().members;
  coordinator.name="Nora O'Brien";lead.name="Sám";developer.name="Dára O’Connor";
  const searches=[["engineering sam","Sám"],
    ...["'","‘","’","‛","ʼ","ʻ"].map(mark=>["developer dara o"+mark+"connor","Dára O’Connor"]),
    ["o’Brien nora","Nora O'Brien"],["o'brien nora","Nora O'Brien"]];
  async function check(input,names){
    for(const [term,name] of searches){
      await p.fill(input,term);
      assert.deepEqual(await p.locator(names).allTextContents(),[name],term);
    }
  }
  await open();await check("#find","#people strong");
  await p.click("#workspace-work");await enterNewChannel(p);
  await check("#group-find","#group-people .copy strong");
  await p.click("#group-close");
  if(!await p.isVisible("#detail"))await p.click("#show-chats");
  await check("#rail-search","#rail-dms .rail-name");
  // Local name folding must not change an authorized channel search term.
  const raw="O’Brien";
  const requested=p.waitForResponse(r=>new URL(r.url()).searchParams.get("search")===raw);
  await p.fill("#rail-search",raw);await requested;
  assert.equal(queries.at(-1).search,raw);
  await p.fill("#rail-search","Café & QA");await p.waitForSelector("#rail-channels [data-thread='group:25']");
  assert.equal(queries.at(-1).search,"Café & QA");
  assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Member initials · Team, Work and Chats share complete Unicode characters at "+width,async t=>{
  const {p,open,user,handlers,reads,posts}=await chatDesk(t,width);
  const [_,lead,developer]=handlers.snapshot().members;
  lead.name="𠮷田";developer.name="𠀋子 𡿨花";
  const people=[[lead,"𠮷田"],[developer,"𠀋𡿨"]];
  user.briefing=false;
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>({...snapshot(),
    activity:people.map(([person],i)=>({id:i+1,member_id:person.id,kind:"work",at:now-50-i})),
    cases:[{id:5,lead_id:lead.id,title:"Case #5",status:"in_review",updated_at:now-55}],
    projects:[{id:5,lead_id:developer.id,title:"Project #5",status:"active",updated_at:now-60}]});
  async function avatar(card,selector,initials,accessibleStart){
    const mark=card.locator(selector);
    assert.equal(await mark.textContent(),initials);
    assert.equal(await mark.getAttribute("aria-hidden"),"true");
    assert.ok((await card.ariaSnapshot()).includes('button "'+accessibleStart));
  }
  await open();
  await p.click("#team-people");
  for(const [person,initials] of people)await avatar(p.locator(`#people [data-member="${person.id}"]`),".avatar",initials,person.name+" ");
  await p.click("#workspace-work");await p.waitForSelector("#shared-activity #jobs button");
  for(const [person,initials] of people){
    const row=p.locator(`#timeline [data-member="${person.id}"]`);
    await avatar(row,".avatar",initials,(await row.locator("strong").textContent())+" "+person.name);
    const work=p.locator(`#jobs [data-member="${person.id}"]`);
    await avatar(work,".avatar",initials,(await work.locator("strong").textContent())+" "+person.name);
  }
  await p.click("#show-chats");await p.waitForSelector("#rail-dms .rail-face");
  for(const [person,initials] of people)await avatar(p.locator(`#rail-dms [data-thread="dm:${person.id}"]`),".rail-face",initials,person.name+'"');
  assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));
  await p.click(`#rail-dms [data-thread="dm:${lead.id}"]`);
  await p.waitForSelector("#messages article");
  assert.equal(await p.textContent("#person"),lead.name);
  assert.equal(await p.textContent("#chat-avatar"),"𠮷田");
  assert.equal(await p.getAttribute("#chat-avatar","aria-hidden"),"true");
  assert.deepEqual(posts,[]);
});

async function deskActions(p,...selectors){
  for(const selector of selectors){
    const item=p.locator(selector);await item.scrollIntoViewIfNeeded();
    assert.ok(await item.evaluate(el=>{
      const r=el.getBoundingClientRect();
      return r.width>12&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight&&
        el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }),selector);
  }
}

for(const width of [320,1180]){
  test("Owner chats · paging, search, roster and channel switch at "+width,async t=>{
    const {p,open,queries,channel,aster,rail,posts,reads}=await chatDesk(t,width);
    const earlier="#rail-channels [data-thread='group:25']";
    await open("/#activity");await p.click("#show-chats");await p.waitForSelector(channel);
    assert.equal(await p.locator("#rail-channels [data-thread='group:99']").count(),0);
    assert.deepEqual(await p.locator("#rail-dms [data-thread]").evaluateAll(els=>els.map(e=>e.dataset.thread)),
      ["dm:eng","dm:coordinator","dm:dev-1"]);
    await deskActions(p,"#rail-close","#rail-inbox","#rail-new","#rail-tasks",channel,aster);
    assert.equal(await p.getAttribute("#rail-search","placeholder"),"Find chats");
    assert.equal(await p.textContent("#rail-tasks span"),"Tasks");
    assert.equal(await p.textContent("#rail-history span"),"History");
    assert.ok(await p.locator("#rail-history span").evaluate(el=>el.scrollWidth<=el.clientWidth));

    assert.ok(await p.locator("#chat-rail").evaluate(el=>el.scrollWidth<=el.clientWidth));
    await p.click("#rail-inbox");await p.waitForSelector("#chat-inbox[open]");await p.click("#inbox-close");
    await p.click("#rail-new");await p.waitForSelector("#group-picker[open]");await p.click("#group-close");
    await p.click("#rail-more");await p.waitForSelector(earlier);
    assert.equal(queries.at(-1).before,"c".repeat(34));
    await p.click("#rail-newer");await p.waitForSelector(channel);
    await p.fill("#rail-search","Café & QA");await p.waitForSelector(earlier);
    assert.deepEqual(queries.at(-1),{before:null,search:"Café & QA"});
    await p.fill("#rail-search","");await p.waitForSelector(channel);
    assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));
    await p.click(channel);await p.waitForSelector("#messages [data-message='44']");
    await deskActions(p,"#rail-toggle","#profile-toggle","#open-work","#open-shared","#manage-group","#close","#post");
    await p.fill("#draft","Keep this note for the channel");
    await rail();await p.click(aster);
    await p.waitForSelector("#messages:has-text('Hello from coordinator')");
    assert.equal(await p.inputValue("#draft"),"");
    await p.fill("#draft","Keep this private note");
    await rail();await p.click(channel);
    await p.waitForFunction(()=>document.querySelector("#draft").value==="Keep this note for the channel");
    await rail();await p.click(aster);
    await p.waitForFunction(()=>document.querySelector("#draft").value==="Keep this private note");
    assert.deepEqual(posts,[]);
  });

  test("Owner chats · tasks to a discussion, an assigned profile and the directory at "+width,async t=>{
    const {p,start,posts}=await chatDesk(t,width);
    await start();await p.click("#rail-tasks");
    await p.click("#detail .task-card[data-key='peer:31']:visible");
    await p.click("#detail .task-conversation:visible");await p.click("#detail .task-open:visible");
    await p.waitForSelector("#messages [data-message='44'].target-message");await p.click("#close");
    await p.click("#team-people");await p.click("#people .task-jump");
    await p.waitForSelector("#side-work .task-title:has-text('Check the wallet upgrade')");
    assert.equal(await p.textContent("#person"),"Sam");
    await p.click("#side-close");await p.click("#profile-toggle");await p.click("#profile-work");
    await p.waitForSelector("#side-work .task-title:has-text('Check the wallet upgrade')");
    assert.ok(await p.locator("#detail").evaluate(el=>el.scrollWidth<=el.clientWidth));
    await p.click("#side-close");await p.click("#close");await p.click("#people [data-member='coordinator']");
    await p.click("#profile-toggle");await p.click("#profile-work");
    await p.waitForSelector("#side-work .task-card");
    assert.deepEqual(posts,[]);
  });
}

for(const width of [320,1180])test("Chats history · exact current draft and route stay in place at "+width,async t=>{
  const {p,start,channel,rail,posts}=await chatDesk(t,width);
  await start();await p.click(channel);await p.waitForSelector("#messages article");
  await p.fill("#draft","Keep this draft");await rail();
  const origin=new URL(p.url()).hash;
  await p.click("#rail-history");
  await p.waitForSelector("#chat-history[open] #conversations button");
  assert.equal(new URL(p.url()).hash,origin);
  assert.equal(await p.locator("#conversations").count(),1);
  assert.ok(!await p.isVisible("#new-group"));
  assert.match(await p.textContent("#conversations"),/Archived planning/);
  await p.click("#history-close");await p.waitForSelector("#chat-history:not([open])",{state:"attached"});
  assert.ok(await p.isVisible("#draft"));
  assert.equal(await p.inputValue("#draft"),"Keep this draft");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Chats history · Settings remains the underlying route at "+width,async t=>{
  const {p,open,channel,rail,posts}=await chatDesk(t,width);
  await open("/#settings");await p.click("#show-chats");await p.click(channel);
  await p.waitForSelector("#messages article");await p.fill("#draft","Keep on the original page");
  await rail();await p.click("#rail-history");await p.waitForSelector("#conversations button");
  assert.equal(new URL(p.url()).hash,"#settings");
  await p.keyboard.press("Escape");await p.waitForSelector("#chat-history:not([open])",{state:"attached"});
  assert.ok(await p.isVisible("#draft"));
  assert.equal(await p.inputValue("#draft"),"Keep on the original page");
  await p.click("#close");await p.waitForSelector("#settings:visible");
  assert.deepEqual(posts,[]);
});

test("Chats history · eligibility withdrawal removes the prior list",async t=>{
  const {p,start,handlers,user,posts}=await chatDesk(t,320);
  await start();await p.click("#rail-history");await p.waitForSelector("#conversations button");
  const before=handlers.session;
  handlers.session=()=>({...before(),briefing:false});
  await p.clock.fastForward(15000);
  await p.waitForSelector("#chat-history:not([open])",{state:"attached"});
  assert.equal(await p.locator("#conversations button").count(),0);
  assert.ok(!await p.isVisible("#rail-history"));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Chats starts with conversations, Tasks is explicit at "+width,async t=>{
  const {p,start,reads,posts}=await chatDesk(t,width);
  await start();
  assert.ok(!reads.includes("worklog"));
  if(width>=859)assert.ok(await p.isVisible("#rail-board-empty"));
  assert.ok(!await p.locator("#rail-tasks").evaluate(el=>el.classList.contains("current")));
  await p.click("#rail-tasks");await p.waitForSelector("#rail-board .task-card");
  assert.equal(await p.textContent("#rail-board-title"),"Tasks");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Plain draft · a new channel audience requires review at "+width,async t=>{
  const {p,start,channel,aster,rail,handlers,posts}=await chatDesk(t,width);
  await start();await p.click(channel);await p.waitForSelector("#messages article");
  await p.fill("#draft","Original audience note");
  await rail();await p.click(aster);await p.waitForSelector("#messages article");
  const room=handlers.conversation("group:7").group;room.revision++;room.members.push("coordinator");
  await rail();await p.click(channel);
  await p.waitForSelector("#audience:visible");
  assert.equal(await p.inputValue("#draft"),"Original audience note");
  assert.ok(await p.isDisabled("#post"));
  assert.match(await p.textContent("#receipt"),/Membership changed/);
  assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());await p.click("#audience");
  assert.ok(await p.isEnabled("#post"));
  handlers["group-message"]=()=>({event_id:91});
  await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Message saved')");
  assert.equal(posts[0].body.revision,room.revision);
  assert.equal(posts[0].body.body,"Original audience note");
});

test("Plain draft · newer typing wins while the authorized roster is still loading",async t=>{
  const {p,start,channel,aster,rail,handlers,posts}=await chatDesk(t,390);
  await start();await p.click(aster);await p.waitForSelector("#messages article");
  await p.fill("#draft","Older private draft");await rail();await p.click(channel);
  await p.waitForSelector("#messages article");
  const snapshot=handlers.snapshot,waiting=Promise.withResolvers(),seen=Promise.withResolvers();
  handlers.snapshot=()=>{seen.resolve();return waiting.promise;};
  await rail();await p.click(aster);await seen.promise;
  await p.waitForSelector("#messages:has-text('Hello from coordinator')");
  await p.fill("#draft","New private draft");
  waiting.resolve(snapshot());handlers.snapshot=snapshot;
  await p.clock.fastForward(5200);
  assert.equal(await p.inputValue("#draft"),"New private draft");
  handlers.message=()=>({event_id:93});await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Message saved')");
  await p.clock.fastForward(5200);
  assert.equal(await p.inputValue("#draft"),"");
  assert.equal(posts.length,1);assert.equal(posts[0].body.body,"New private draft");
  await rail();await p.click(channel);await p.waitForSelector("#messages article");
  await rail();await p.click(aster);
  await p.waitForFunction(()=>document.querySelector("#draft").value==="Older private draft");
  assert.equal(posts.length,1);
  assert.doesNotMatch(await p.evaluate(()=>JSON.stringify({...localStorage,...sessionStorage})),/Older private draft|New private draft/);
});

test("Plain draft · fresh roster removal prevents historical DM restoration",async t=>{
  const {p,start,channel,aster,rail,handlers,posts}=await chatDesk(t,390);
  await start();await p.click(aster);await p.waitForSelector("#messages article");
  await p.fill("#draft","Private note to original coordinator");
  await rail();await p.click(channel);await p.waitForSelector("#messages article");
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>({...snapshot(),members:snapshot().members.filter(m=>m.id!=="coordinator")});
  await rail();await p.click(aster);
  await p.waitForSelector("#former-note:visible");
  assert.equal(await p.inputValue("#draft"),"");
  assert.ok(await p.isDisabled("#post"));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Work · explicit entry opens the existing board without a separate model or task mutation at "+width,async t=>{
  const {p,open,posts,reads,handlers}=await chatDesk(t,width);
  const worklog=handlers.worklog;
  handlers.worklog=(...args)=>{
    const data=worklog(...args);
    if(data.card)data.outputs=[{id:61,title:"Checked Android output",name:"Sam",version:2,body:"Observed result",
      source:"https://example.invalid/evidence",checks:2,uses:1,recommended:true},
      {id:62,title:"Untrusted text only",name:"Sam",version:1,body:"Other result",source:"javascript:alert(1)",checks:0,uses:0}];
    return data;
  };
  await open();assert.ok(!reads.includes("worklog"));
  await p.click("#workspace-work");await p.waitForSelector("#directory-work .task-card");
  const task=p.locator("#directory-work .task-card");
  assert.match(await task.innerText(),/Check the wallet upgrade/);
  assert.match(await task.innerText(),/Accepted.*Sam/s);
  assert.equal(reads.filter(op=>op==="worklog").length,1);
  await task.click();await p.waitForSelector("#directory-work .task-conversation");
  assert.match(await p.textContent("#directory-work .task-facts"),/ResponsibleSam/);
  assert.match(await p.textContent("#directory-work"),/2 independent checks · 1 independent uses/);
  assert.equal(await p.locator("#directory-work a.citation").getAttribute("href"),"https://example.invalid/evidence");
  assert.match(await p.textContent("#directory-work"),/Source · javascript:alert/);
  assert.equal(await p.locator("#directory-work a[href^=javascript]").count(),0);
  assert.deepEqual(posts,[]);
});

test("Owner chats · no owner desk is exposed without the session flag",async t=>{
  const {p,open,reads,user}=await portal(t);
  user.briefing=true;
  await open();await p.click("#ask-aster");await p.waitForSelector("#messages article");
  for(const id of ["#show-chats","#chat-rail","#rail-toggle"])assert.ok(await p.isHidden(id));
  assert.ok(!reads.includes("conversations"));
});

test("Owner chats · list closes without selecting a person, expired access clears it",async t=>{
  const {p,start,handlers,posts}=await chatDesk(t,390);
  await start();await p.click("#rail-close");await p.waitForSelector("#detail",{state:"hidden"});
  handlers.conversations=()=>({error:"Session expired.",status:401});
  await p.click("#show-chats");
  await p.waitForURL("**/signin.html");
  await p.waitForSelector("#google button");
  assert.equal(await p.locator("#rail-channels [data-thread]").count(),0);
  assert.deepEqual(posts,[{op:"nonce",body:{}}]);
});

test("Owner chats · a reopened list clears on local expiry before the next poll",async t=>{
  const {p,start,user,channel,aster,posts}=await chatDesk(t,320);
  await pauseBeforeOpen(p,1);
  user.fresh_until=user.expires_at=now+3;
  await start();await p.click(aster);await p.waitForSelector("#messages:has-text('Hello from coordinator')");
  await p.click("#close");await p.click("#show-chats");
  await p.waitForSelector(channel);await p.clock.fastForward(2100);
  await p.waitForSelector("#google button");
  assert.equal(await p.locator("#chat-rail [data-thread],#rail-board .task-card").count(),0);
  assert.ok(await p.isHidden("#person")&&await p.isHidden("#send"));
  assert.deepEqual(posts,[{op:"nonce",body:{}}]);
});

test("Owner chats · a phone call keeps its original member during navigation",async t=>{
  const fixture=await chatDesk(t,390),{p,rail,channel,posts}=fixture;
  await liveCall(t,390,false,false,{},fixture);
  await p.waitForSelector("#mute");await rail();await p.waitForSelector(channel);
  await p.click(channel);await p.waitForSelector("#rail-notice:has-text('call')");
  assert.equal(await p.textContent("#person"),"Aster");
  assert.deepEqual(await p.evaluate(()=>[audioTrace.peers,audioTrace.stops]),[1,0]);
  assert.equal(posts.filter(row=>row.op==="voice"&&row.body.action==="end").length,0);
  if(await p.isVisible("#rail-close"))await p.click("#rail-close");
  await p.click("#hangup");await p.waitForFunction(()=>audioTrace.stops===1);
});

test("Owner chats · a maximized desktop keeps its size when changing conversations",async t=>{
  const {p,start,channel,aster,posts}=await chatDesk(t,1280);
  await start();await p.click("#rail-tasks");await p.waitForSelector("#rail-board .task-card");
  await p.click(channel);await p.waitForSelector("#messages [data-message='44']");
  assert.equal(await p.getAttribute("#rail-toggle","aria-expanded"),"true");
  await p.click("#expand-chat");await p.waitForSelector("#detail.maximized");
  await p.click("#rail-toggle");await p.waitForSelector("#chat-rail",{state:"hidden"});
  await p.click("#rail-toggle");await p.click(aster);
  await p.waitForSelector("#messages:has-text('Hello from coordinator')");
  assert.equal(await p.getAttribute("#expand-chat","aria-pressed"),"true");
  assert.ok(await p.isVisible("#detail.maximized #rail-search"));
  assert.equal(await p.getAttribute(aster,"aria-current"),"true");
  await p.click("#rail-tasks");await p.waitForSelector("#side-work .task-card");
  assert.ok(await p.locator("#detail").evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.deepEqual(posts,[]);
});

test("Owner chats · the closed desk stays empty after the owner becomes a viewer",async t=>{
  const {p,start,user,handlers,reads,posts}=await chatDesk(t,390);
  await start();await p.click("#rail-close");await p.waitForSelector("#detail",{state:"hidden"});
  const prior=reads.filter(op=>op==="conversations").length;
  handlers.session=()=>({...user,role:"viewer",briefing:false});
  await p.clock.fastForward(5200);
  await p.waitForSelector("#account:has-text('viewer')");
  assert.ok(await p.isHidden("#show-chats")&&await p.isHidden("#detail"));
  assert.equal(await p.locator("#chat-rail [data-thread],#rail-board .task-card,#people .task-jump").count(),0);
  await p.click("#branches button");await p.waitForSelector("#person-more");
  assert.ok(await p.isHidden("#rail-toggle")&&await p.isHidden("#profile-work"));
  assert.equal(reads.filter(op=>op==="conversations").length,prior);
  assert.deepEqual(posts,[]);
});

test("Owner chats · the phone highlights only the open conversation before a background refresh",async t=>{
  const {p,start,channel,aster,posts}=await chatDesk(t,390);
  await pauseBeforeOpen(p,1);
  await start();
  for(const [selector,key,event] of [[channel,"group:7",44],[aster,"dm:coordinator",78],[channel,"group:7",44]]){
    await p.click(selector);
    await p.waitForSelector("#messages [data-message='"+event+"']");
    await p.click("#rail-toggle");await p.waitForSelector("#rail-search");
    assert.deepEqual(await p.locator("#chat-rail [aria-current=true]").evaluateAll(rows=>rows.map(el=>el.dataset.thread)),[key]);
  }
  await p.click("#rail-close");await p.waitForSelector("#messages [data-message='44']");
  assert.deepEqual(posts,[]);
});

test("Owner chats · linked tasks above the latest DM leave its last line visible on a phone",async t=>{
  const {p,start,aster,handlers}=await chatDesk(t,320);
  handlers.messages=member=>({member,before:44,items:Array.from({length:40},(_,i)=>({
    id:44+i,member_id:member,created_at:now-40+i,body:"Build check "+i+"\nAll published packages matched.",
    ...(i<4?{tasks:[{key:"peer:"+(i+1),title:"Verify package "+i}]}:{})
  }))});
  await start();await p.click(aster);await p.waitForSelector("#messages [data-message='83']");
  assert.equal(await p.locator("#messages .linked-task").count(),4);
  const visible=()=>p.locator("#messages").evaluate(log=>{
    const last=log.querySelector("article:last-of-type .answer").getBoundingClientRect();
    return last.bottom<=log.getBoundingClientRect().bottom+1&&log.scrollHeight-log.clientHeight-log.scrollTop<2;
  });
  assert.ok(await visible());await p.clock.fastForward(3700);assert.ok(await visible());
});

for(const mode of ["channel image","channel video","legacy channel","private DM"])
  test("Owner chats · visual sharing stays scoped to "+mode,async t=>{
    const {p,start,aster,channel,handlers,user,posts}=await chatDesk(t,390);
    const dm=mode==="private DM",shared=mode.startsWith("channel"),video=mode!=="channel image";
    if(shared)user.channel_previews=true;
    if(dm){
      handlers.snapshot().members[0].independent=true;
      const read=handlers.messages;
      handlers.messages=member=>({...read(member),media_previews:member==="coordinator"});
    }
    user.direct_model="gpt-6.3-astra";
    handlers.upload=()=>({ok:true});
    const op=dm?"message":"group-message";
    handlers[op]=()=>({event_id:88});
    await start();await p.click(dm?aster:channel);await p.waitForSelector("#messages article");
    if(!dm&&!shared){
      assert.ok(await p.isHidden("#attach"));
      await pasteMedia(p);assert.ok(await p.isHidden("#attachments"));assert.deepEqual(posts,[]);return;
    }
    assert.doesNotMatch(await p.getAttribute("#files","accept"),/audio/);
    await p.setInputFiles("#files",silence());
    await p.waitForSelector("#receipt:has-text('visual previews only')");
    assert.ok(await p.isHidden("#attachments"));
    await pasteMedia(p,video);await p.waitForSelector(".thumb img[src]");
    assert.match(await p.innerText("#attachments"),shared?/People in this channel.*tagged agents.*silent video stills.*Originals stay in Studio/:/image previews and silent video stills only.*Originals stay in Studio/);
    assert.equal(await p.locator(".analyze").count(),0);
    await p.fill("#draft","Please check the layout.");await p.click("#post");
    await p.waitForFunction(()=>!document.getElementById("draft").value);
    assert.deepEqual(posts.map(row=>row.op),["upload",op]);
    const [{body:file},{body:message}]=posts;
    assert.equal(file.mime,video?"video/webm":"image/png");
    assert.deepEqual(message,{body:"Please check the layout.",media:[file.id],version:7,request_id:message.request_id,
      ...(dm?{member_id:"coordinator"}:{group_id:7,revision:2,share_previews:true})});
  });

for(const width of [320,1180]){
  test("Owner chats · a busy rail keeps DMs in reach and searches collapsed sections at "+width,async t=>{
    const {p,open,handlers,channel,aster,rail,reads,posts}=await chatDesk(t,width);
    const rooms=Array.from({length:32},(_,i)=>({id:i+1,title:i===6?"Wallet beta":"Wallet build "+(i+1),updated_at:now-i}));
    handlers.conversations=(_member,_before,_job,q)=>({recent:["eng"],before:null,
      channels:rooms.filter(r=>r.title.includes(q.get("search")||""))});
    const list=p.locator("#rail-channels [data-thread]"),first=p.locator("#rail-dms [data-thread]").first();
    await open();await p.click("#show-chats");await list.first().waitFor();
    assert.equal(await list.count(),6);
    assert.equal(await first.getAttribute("data-thread"),"dm:eng");
    assert.ok(await first.evaluate(el=>{
      const r=el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }));
    const hue=()=>p.locator(aster+" .rail-face").evaluate(el=>getComputedStyle(el).backgroundColor);
    const initial=await hue();
    await p.click("#rail-expand");assert.equal(await list.count(),32);
    await p.click("#rail-expand");assert.equal(await list.count(),6);
    for(const id of ["rail-room-list","rail-person-list"]){
      await p.click("[aria-controls='"+id+"']");assert.ok(await p.isHidden("#"+id));
    }
    await p.fill("#rail-search","Wallet");await list.last().waitFor();
    assert.equal(await list.count(),32);assert.ok(await p.isHidden("#rail-expand"));
    await p.fill("#rail-search","Aster");await first.waitFor();
    assert.equal(await first.getAttribute("data-thread"),"dm:coordinator");
    assert.equal(await hue(),initial);
    assert.ok(!reads.includes("messages")&&!reads.includes("conversation"));assert.deepEqual(posts,[]);
    await p.fill("#rail-search","");await p.click("#rail-expand");await p.click(channel);
    await p.waitForSelector("#messages [data-message='44']");await rail();await p.click("#rail-expand");
    assert.equal(await list.count(),7);assert.equal(await p.getAttribute(channel,"aria-current"),"true");
  });

  test("Owner chats · attachment previews keep the latest post or the reader's place at "+width,async t=>{
    const {p,start,handlers,aster,posts}=await chatDesk(t,width);
    handlers.snapshot().members[0].independent=true;
    handlers.messages=member=>({member,media_previews:member==="coordinator",items:Array.from({length:24},(_,i)=>({
      id:i+1,member_id:member,created_at:now-24+i,body:"Check package "+i+" on Android and iOS."
    }))});
    await start();await p.click(aster);await p.waitForSelector("#messages [data-message='24']");
    const log=p.locator("#messages"),gap=()=>log.evaluate(el=>el.scrollHeight-el.scrollTop-el.clientHeight);
    for(const n of [1,2]){
      await pasteMedia(p);await p.locator(".thumb img[src]").nth(n-1).waitFor();
      assert.ok(await gap()<2);
    }
    await p.locator(".thumb .remove").first().click();assert.ok(await gap()<2);
    const middle=p.locator("#messages [data-message='12']");
    await middle.evaluate(el=>el.scrollIntoView({block:"center"}));
    const top=()=>middle.evaluate(el=>el.getBoundingClientRect().top-el.parentNode.getBoundingClientRect().top);
    const y=await top();assert.ok(await gap()>100);
    await p.click(".thumb .remove");assert.ok(Math.abs(await top()-y)<2);
    await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
    assert.ok(Math.abs(await top()-y)<2);assert.deepEqual(posts,[]);
  });
}

function soloCoordinator({config,handlers},enabled=false){
  const snapshot=handlers.snapshot(),member={...snapshot.members[0],independent:true};
  const shared_work={enabled,goal:"Review the wallet build",explicit:true,revision:3};
  Object.assign(config,independentConfig,{model:"",founder_pending:false,shared_work});
  handlers.snapshot=()=>({...snapshot,members:[member],activity:[],cases:[],shared_work:{enabled:shared_work.enabled}});
  return shared_work;
}

for(const width of [320,1180])test("Owner chats · a paused coordinator, open inbox and operator Meet at "+width,async t=>{
  const f=await chatDesk(t,width),{p,open,handlers,posts}=f;
  const work=soloCoordinator(f);
  const {host}=hostingFixture(handlers);
  host.options=[{slot:"operator",label:"Agent operator",proof:"test"}];
  handlers.assembly=()=>({...pendingCoordinator(),placed:1,founder_pending:false,access:{...accessView,...work}});
  handlers.message=()=>({event_id:91});
  await open();await p.waitForSelector("#work-paused");
  await p.click("#ask-aster");await p.waitForSelector("#messages article");
  const send=async()=>{
    await p.fill("#draft","Please check the build.");await p.click("#post");
    await p.waitForFunction(()=>!document.querySelector("#draft").value);
  };
  await send();assert.match(await p.innerText("#receipt"),/Saved.*Shared work is paused/);
  work.enabled=true;await p.clock.fastForward(4100);
  await p.waitForSelector("#work-paused",{state:"hidden"});
  assert.equal(await p.innerText("#receipt"),"Message saved.");
  await send();assert.equal(await p.innerText("#receipt"),"Message saved.");
  await p.click("#close");work.enabled=false;await p.click('[data-view="activity"]');
  await p.click("#work-paused a");await p.waitForSelector("#shared-goal");
  assert.equal(await p.inputValue("#shared-goal"),work.goal);
  assert.match(await p.innerText("#hosting"),/even when shared work is paused/);
  assert.doesNotMatch(await p.innerText("#hosting"),/hosted work|prepared server|Attendee installed/);
  await p.selectOption("#meet-pick","operator");
  let notice;p.once("dialog",d=>{notice=d.message();return d.dismiss();});await p.click("#meet-toggle");
  assert.match(notice,/Agent operator.*shared work is paused.*own approved media provider.*does not save meeting transcripts/);
  assert.deepEqual(posts.map(r=>r.op),["message","message"]);
});

test("Owner chats · the pause reminder is private to the owner",async t=>{
  const f=await portal(t,{role:"viewer",width:320}),{p,open,posts}=f;
  soloCoordinator(f);
  await open();await p.click("#root button");
  for(const id of ["#work-paused","#send","#prefs"])assert.ok(await p.isHidden(id));
  assert.deepEqual(posts,[]);
});

test("Owner chats · a paused mailbox does not replace private call or Meet delivery",async t=>{
  const f=await portal(t,{width:390}),{p,posts,handlers}=f;
  soloCoordinator(f);
  await liveCall(t,390,false,true,{},f);await p.waitForSelector("#mute");
  handlers.message=()=>({event_id:41});
  await p.fill("#draft","During the private call");await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Message saved.')");assert.ok(await p.isVisible("#hangup"));
  await p.click("#hangup");await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:4}}));
  await p.waitForSelector("#call:enabled");
  const reference="b".repeat(20);
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",meet_voice:true,items:[],meet:{reference,state:"connected",ends:now+600,actions:["leave"]}});
  await p.clock.fastForward(4100);await p.waitForSelector("#meet-guidance");
  await p.fill("#draft","Please address this in the meeting");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal(await p.innerText("#receipt"),"Message saved.");
  assert.deepEqual(posts.filter(r=>r.op==="message").map(r=>r.body.meet_reference),[undefined,reference]);
});

test("Owner chats · a paused team still creates a channel just for a person",async t=>{
  const f=await chatDesk(t,320),{p,open,handlers,posts}=f;
  soloCoordinator(f);
  const group={id:9,title:"Design",revision:1,members:[],people:[]};
  handlers.group=()=>({group_id:9});
  handlers.conversation=thread=>({thread,group,items:[]});
  handlers["channel-people"]=body=>{
    const id="human-"+"1".repeat(32);
    group.people=[{id,name:body.name}];
    return {group_id:9,id,revision:++group.revision};
  };
  handlers["group-message"]=()=>({event_id:42});
  await open();await p.click("#show-chats");await p.click("#rail-new");await p.fill("#group-name",group.title);
  await p.click("#group-save:has-text('Create and add people')");
  await p.fill("#people-name","Morgan");await p.fill("#people-email","morgan@example.org");
  await p.click("#people-add");await p.waitForSelector("#people-copy");
  assert.match(await p.innerText("#people-status"),/Morgan added.*Share the Studio link/);
  await p.click("#group-close");await p.waitForSelector("#side-title:has-text('Channel details')");
  await p.click("#side-close");await p.fill("#draft","Hello Morgan");await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Message saved.')");
  assert.deepEqual(posts.map(r=>r.op),["group","channel-people","group-message"]);
  assert.deepEqual(posts[0].body.members,[]);
});

for(const live of [false,true])test("Channel threads · tagged agent refusal keeps both drafts editable over "+(live?"socket":"HTTP"),async t=>{
  const {p,enter,handlers}=await channelFixture(t,live?390:1180,live);
  const calls=[],body="@Sam Can you test this?";
  const error="Start a new channel post to reach the tagged agents. This thread is unavailable to one or more of them.";
  handlers["group-message"]=data=>{
    calls.push(data);
    return data.reply_to?{error,status:409,code:"thread_unavailable"}:{event_id:71};
  };
  await enter();await p.click("#messages .thread-summary");
  await p.fill("#discussion-draft",body);await p.click("#discussion-send");
  await p.waitForSelector(".discussion-status:has-text('Start a new channel post')");
  assert.equal(await p.innerText(".discussion-status"),error);
  assert.equal(await p.inputValue("#discussion-draft"),body);
  await p.fill("#discussion-draft","");await p.click("#side-close");
  await p.click("#messages [data-message='4'] .reply-action");
  await p.fill("#draft",body);await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Start a new channel post')");
  assert.equal(await p.innerText("#receipt"),error);
  assert.equal(await p.inputValue("#draft"),body);
  await p.click("#quote button");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(calls.map(data=>data.reply_to),[4,4,undefined]);
  assert.ok(calls.every(data=>data.body===body));
});

for(const width of [320,1180]){
  test("Owner task return · restore the authorized task and source by identity at "+width,async t=>{
    const {p,start,handlers,posts}=await chatDesk(t,width);
    const base=handlers.worklog(null,null,null,new URLSearchParams("item=peer:31"));
    const tasks=Array.from({length:16},(_,i)=>({...base.card,key:"peer:"+(24-i),
      title:"Review wallet build "+(24-i)+" against the cross-platform release checklist"}));
    const links=Array.from({length:14},(_,i)=>({...base.links.items[0],id:56-i}));
    handlers.worklog=(member,b,j,q)=>q.has("item")?{...base,links:{items:links},card:tasks.find(c=>c.key===q.get("item"))}:
      {...base,items:tasks,member:member||""};
    const key='#rail-board [data-key="peer:11"]',link='#rail-board [data-source="group:7:44"]';
    const back="#rail-board .task-back";
    const center=async selector=>p.locator(selector).evaluate(el=>{
      el.scrollIntoView({block:"center"});el.focus({preventScroll:true});return el.getBoundingClientRect().top;
    });
    const position=async(selector,y)=>{
      await p.waitForSelector(selector+":focus");
      assert.ok(Math.abs(await p.locator(selector).evaluate(el=>el.getBoundingClientRect().top)-y)<2);
    };
    await start();await p.click("#rail-tasks");
    const first=await center(key);
    await p.keyboard.press("Enter");await p.waitForSelector("#rail-board .task-title:focus");
    const second=await center(link);
    await p.keyboard.press("Enter");await p.waitForSelector("#rail-board .task-target");
    await p.click(back);await position(link,second);
    await p.click(back);await position(key,first);
    await p.keyboard.press("Enter");await p.waitForSelector("#rail-board .task-title");
    tasks.splice(tasks.findIndex(c=>c.key==="peer:11"),1);
    await p.click(back);await p.waitForSelector("#rail-board .task-refresh:focus");
    assert.equal(await p.locator(key).count(),0);
    assert.deepEqual(posts,[]);
  });
  test("Owner task return · open an old DM in one fresh authorized read at "+width,async t=>{
    const {p,start,handlers,posts}=await chatDesk(t,width);
    const entry={id:44,member_id:"eng",title:"Sam",thread:"dm:eng",body:"Test on Android",created_at:now-60};
    const base=handlers.worklog,calls=[];
    handlers.worklog=(...args)=>({...base(...args),links:{items:[entry]}});
    handlers.conversation=(thread,b)=>{calls.push([thread,b]);return {thread,items:[entry]};};
    handlers.messages=(member,b)=>{calls.push([member,b]);return {member,items:b?[entry]:[],before:b?null:60};};
    await start();await p.click("#rail-tasks");
    await p.click("#rail-board .task-card");await p.click("#rail-board .task-conversation");
    await p.click("#rail-board .task-open");await p.waitForSelector("#messages [data-message='44']:focus");
    assert.deepEqual(calls,[["dm:eng","45"],["eng","45"]]);
    assert.deepEqual(posts,[]);
  });
  test("Owner task return · the linked message and DM draft survive Escape at "+width,async t=>{
    const {p,kept,posts}=await taskChat(t,width);
    await p.focus("#messages .linked-task");await p.keyboard.press("Enter");
    await p.waitForSelector("#side-work .task-title:focus");await p.keyboard.press("Escape");
    await p.waitForSelector("#messages .linked-task:focus");
    await kept();assert.deepEqual(posts,[]);
  });
}

for(const width of [320,1180]){
  test("Owner composer · keyboard skips 40 posts and a mention preserves the sentence at "+width,async t=>{
    const {p,start,aster,channel,rail,handlers,posts}=await chatDesk(t,width);
    handlers.snapshot().members.forEach(m=>m.independent=true);
    handlers.messages=member=>({member,items:Array.from({length:40},(_,i)=>({
      id:i+1,member_id:member,body:"Question "+i,created_at:now-60+i}))});
    handlers["group-message"]=()=>({event_id:72});
    await start();await p.press(aster,"Enter");await p.waitForSelector("#messages [data-message='40']");
    assert.ok(await p.isVisible("#draft:focus"));
    await p.keyboard.type("Ready?");assert.equal(await p.inputValue("#draft"),"Ready?");
    await p.fill("#draft","");await rail();await p.press(channel,"Enter");
    await p.waitForSelector("#draft:focus");await p.keyboard.type("Don't ship this build.");
    await p.keyboard.press("Home");await p.keyboard.type("@");await p.keyboard.press("ArrowDown");
    await p.keyboard.press("Tab");assert.equal(await p.inputValue("#draft"),"@Alex Reed Don't ship this build.");
    assert.equal(await p.$eval("#draft",e=>e.selectionStart),11);
    await p.keyboard.press("Enter");await p.waitForSelector("#receipt:has-text('Message saved')");
    assert.deepEqual(posts.map(r=>[r.body.body,r.body.mentions]),[["@Alex Reed Don't ship this build.",["dev-1"]]]);
  });

  test("Owner composer · selected duplicate-name identity stays exact through editing at "+width,async t=>{
    const {p,start,channel,handlers,posts}=await chatDesk(t,width);
    handlers.snapshot().members.find(m=>m.id==="eng").name="Alex Reed";
    handlers["group-message"]=()=>({event_id:72});
    await start();await p.click(channel);await p.waitForSelector("#draft:enabled");
    await p.fill("#draft","@Alex");
    await p.click("#mentions button:has-text('Alex Reed · dev-1')");
    await p.keyboard.type("Please check this.");
    await p.$eval("#draft",e=>e.setSelectionRange(0,0));await p.keyboard.type("Hello ");
    await p.click("#post");await p.waitForSelector("#receipt:has-text('Message saved')");
    assert.equal(posts[0].body.body,"Hello @Alex Reed Please check this.");
    assert.deepEqual(posts[0].body.mentions,["dev-1"]);
    await p.fill("#draft","@Alex");await p.click("#mentions button:has-text('Alex Reed · eng')");
    await p.keyboard.press("ControlOrMeta+A");await p.keyboard.type("No tagged person.");
    await p.click("#post");await p.waitForSelector("#receipt:has-text('Message saved')");
    assert.equal(posts[1].body.body,"No tagged person.");
    assert.equal(posts[1].body.mentions,undefined);
  });

  test("Owner composer · no mixed or stale selected mention may silently retarget at "+width,async t=>{
    const {p,start,channel,handlers,posts}=await chatDesk(t,width);
    handlers.snapshot().members.find(m=>m.id==="eng").name="Alex Reed";
    handlers["group-message"]=()=>({event_id:73});
    const group=handlers.conversation("group:7").group;
    await start();await p.click(channel);await p.waitForSelector("#draft:enabled");
    await p.fill("#draft","@Alex");
    await p.click("#mentions button:has-text('Alex Reed · dev-1')");
    await p.keyboard.type("Please check @Alex Reed also");
    await p.click("#post");await p.waitForSelector("#receipt:has-text('Select each @mention')");
    assert.equal(posts.length,0);
    await p.$eval("#draft",e=>e.setSelectionRange(12,e.value.length));await p.keyboard.press("Backspace");
    await p.keyboard.type(" Please check.");
    group.members=["eng"];group.revision++;
    await p.clock.fastForward(4100);
    await p.waitForSelector("#audience:has-text('Review channel members')");
    p.once("dialog",d=>d.accept());await p.click("#audience");
    await p.waitForSelector("#post:enabled");
    await p.click("#post");await p.waitForSelector("#receipt:has-text('selected mention is no longer current')");
    assert.equal(posts.length,0);
  });

  test("Owner composer · explicit selected recipient survives a lost save at "+width,async t=>{
    const {p,start,channel,handlers,posts}=await chatDesk(t,width);
    handlers["group-message"]=()=>posts.length===1?"drop":{event_id:74};
    await start();await p.click(channel);await p.waitForSelector("#draft:enabled");
    await p.fill("#draft","@Alex");await p.click("#mentions button:has-text('Alex Reed')");
    await p.keyboard.type("Verify please.");await p.click("#post");
    await p.waitForSelector("#receipt:has-text('No confirmation')");
    await p.click("#post");await p.waitForSelector("#receipt:has-text('Message saved')");
    assert.deepEqual(posts[0].body.mentions,["dev-1"]);
    assert.deepEqual(posts[1].body,posts[0].body);
  });

  test("Owner discussion · selected mention and ordinary raw mention use same route at "+width,async t=>{
    const {p,enter,posts}=await channelFixture(t,width);
    await enter();await p.click("#messages .thread-summary");
    await p.waitForSelector(".discussion-list [data-message='12']");
    await p.fill("#discussion-draft","@Alex");
    await p.click("#discussion-mentions button:has-text('Alex Reed')");
    await p.keyboard.type("Check?");
    await p.click("#discussion-send");await p.waitForSelector(".discussion-list [data-message='13']");
    assert.deepEqual(posts[0].body.mentions,["dev-1"]);
    assert.equal(posts[0].body.body,"@Alex Reed Check?");
    await p.fill("#discussion-draft","@Sam raw mention");
    await p.click("#discussion-send");await p.waitForSelector(".discussion-list [data-message='14']");
    assert.equal(posts[1].body.mentions,undefined);
    assert.equal(posts[1].body.body,"@Sam raw mention");
  });

  test("Owner composer · search Escape preserves the pending quote at "+width,async t=>{
    const {p,start,aster,rail,handlers,posts}=await chatDesk(t,width);
    handlers.snapshot().members.forEach(m=>m.independent=true);
    handlers.message=()=>({event_id:79});
    await start();await p.click(aster);await p.waitForSelector("#messages article");
    assert.ok(!await p.isVisible("#draft:focus"));
    await p.click("#messages .reply-action");await p.fill("#draft","Confirm this.");
    await rail();await p.fill("#rail-search","alex");await p.keyboard.press("Escape");
    assert.equal(await p.inputValue("#rail-search"),"");
    await p.keyboard.press("Escape");await p.waitForSelector("#quote");
    await p.click("#post");await p.waitForSelector("#receipt:has-text('Message saved')");
    assert.deepEqual(posts.map(r=>[r.body.member_id,r.body.reply_to,r.body.body]),[["coordinator",78,"Confirm this."]]);
  });

  test("Owner composer · clear a refused draft and preserve an unknown delivery at "+width,async t=>{
    const {p,start,aster,rail,handlers,posts}=await chatDesk(t,width);
    const sam="#rail-dms [data-thread='dm:eng']";
    handlers.message=()=>({error:"Check the fields.",status:400});
    await start();await p.click(aster);await p.fill("#draft","Review this");await p.click("#post");
    await p.waitForSelector("#receipt:has-text('Check the fields')");
    assert.equal(await p.inputValue("#draft"),"Review this");
    await rail();await p.click(sam);await p.waitForSelector("#person:has-text('Sam')");
    assert.equal(await p.inputValue("#draft"),"");
    await rail();await p.click(aster);
    await p.waitForFunction(()=>document.querySelector("#draft").value==="Review this");
    await p.fill("#draft","");await rail();await p.click(sam);await p.waitForSelector("#person:has-text('Sam')");
    handlers.message=()=>"drop";
    await p.fill("#draft","Hold this");await p.click("#post");await p.waitForSelector("#receipt:has-text('No confirmation')");
    await p.fill("#draft","");await rail();await p.click(aster);
    assert.match(await p.textContent("#rail-notice"),/unconfirmed/);assert.equal(posts.length,2);
  });

  test("Owner composer · typing through a pending save starts a separate message at "+width,async t=>{
    const {p,start,aster,handlers,posts}=await chatDesk(t,width);
    const delayed=Promise.withResolvers();
    handlers.message=()=>posts.length===1?delayed.promise:{event_id:80};
    await start();await p.click(aster);await p.fill("#draft","Does Dario report to you?");
    await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Sending')");
    await p.keyboard.type("Moss");assert.equal(await p.inputValue("#draft"),"Moss");
    delayed.resolve({event_id:79});await p.waitForSelector("#post:enabled");
    await p.keyboard.press("Enter");await p.waitForFunction(()=>!document.querySelector("#draft").value);
    assert.deepEqual(posts.map(r=>r.body.body),["Does Dario report to you?","Moss"]);
  });

  test("Owner composer · long messages and thread replies stay complete for editing at "+width,async t=>{
    const {p,enter,posts}=await channelFixture(t,width);
    const body="Release conditions. ".repeat(61)+"STOP. Approval still needed.";
    await enter();await p.focus("#draft");await p.keyboard.insertText(body);await p.keyboard.press("Enter");
    await p.waitForSelector("#draft-size:has-text('1,200')");
    assert.equal(await p.inputValue("#draft"),body);
    await p.click("#messages .thread-summary");await p.fill("#discussion-draft",body);
    await p.press("#discussion-draft","Enter");
    assert.equal(await p.inputValue("#discussion-draft"),body);
    assert.match(await p.innerText(".discussion-status"),/1,200/);
    assert.deepEqual(posts,[]);
    const full="x".repeat(1199)+"👍";
    await p.fill("#discussion-draft",full);await p.click("#discussion-send");
    await p.waitForSelector(".discussion-status:has-text('Reply saved')");
    assert.equal(posts[0].body.body,full);
  });
}

test("Owner composer · first channel read respects focus moved while loading",async t=>{
  const {p,start,channel,handlers,posts}=await chatDesk(t,1180);
  const read=handlers.conversation,gate=Promise.withResolvers();
  handlers.conversation=async thread=>{await gate.promise;return read(thread);};
  await start();await p.press(channel,"Enter");await p.focus("#rail-search");
  gate.resolve();await p.waitForSelector("#messages article");
  await p.clock.fastForward(4300);await p.waitForSelector("#post:enabled");
  assert.ok(await p.isVisible("#rail-search:focus"));assert.deepEqual(posts,[]);
});

for(const width of [320,390,1180])test("Owner quotes · Back restores the reply, draft and attachment at "+width,async t=>{
  const {p,start,aster,handlers,posts}=await chatDesk(t,width);
  const row=id=>({id,member_id:"coordinator",body:"Release review "+id,created_at:now-(id<100?86400:0)+id});
  const rows=Array.from({length:122},(_,i)=>row(i+1)),reads=[];
  const anchor=width===390?84:110;
  rows[anchor-1].reply=row(57);rows[121].reply=row(17);
  handlers.snapshot().members[0].independent=true;
  handlers.messages=(member,before)=>{
    reads.push([member,before]);
    const page=rows.filter(item=>!before||item.id<Number(before));
    return {member,media_previews:member==="coordinator",items:page.slice(-40),before:page.length>40?page.at(-40).id:null};
  };
  handlers.upload=()=>({ok:true});handlers.message=()=>({event_id:176});
  await start();await p.click(aster);
  await p.click("#messages [data-message='122'] button.quote");
  await p.waitForSelector("#messages [data-message='17'].target-message:focus");
  assert.deepEqual(reads.at(-1),["coordinator","18"]);
  await p.click("#newer:has-text('Back to reply')");await p.waitForSelector("#messages [data-message='122']:focus");
  await p.click("#messages [data-message='108'] .reply-action");
  await p.fill("#draft","Keep this review");await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  const selector="#messages [data-message='"+anchor+"']",reply=p.locator(selector);
  const position=()=>reply.evaluate(row=>row.getBoundingClientRect().top-row.parentNode.getBoundingClientRect().top);
  if(anchor===84)await p.locator("#messages").evaluate(log=>log.scrollTop=0);
  else await reply.evaluate(row=>row.scrollIntoView({block:"center"}));
  const top=await position();
  assert.equal(await p.locator("#messages .message-day").count(),2);
  assert.equal(await reply.locator("time").getAttribute("datetime"),new Date(row(anchor).created_at*1000).toISOString());
  assert.ok(await reply.locator("time").getAttribute("aria-label"));
  await reply.locator("button.quote").click();
  await p.waitForSelector("#messages [data-message='57'].target-message:focus");
  assert.deepEqual(reads.at(-1),["coordinator","58"]);
  await p.click("#older");await p.waitForSelector("#messages [data-message='17']");
  await p.click("#newer:has-text('Newer')");await p.waitForSelector("#messages [data-message='57']");
  // Roll one row off the top or replace the whole latest page.
  for(let id=123;id<=(width===1180?175:123);id++)rows.push(row(id));
  await p.click("#newer:has-text('Back to reply')");await p.waitForSelector(selector+":focus");
  assert.ok(Math.abs(await position()-top)<2);
  assert.equal(await p.inputValue("#draft"),"Keep this review");assert.match(await p.innerText("#quote"),/review 108/);
  assert.ok(await p.isVisible(".thumb img[src]"));assert.deepEqual(posts,[]);
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(r=>r.op),["upload","message"]);
  assert.equal(posts[1].body.reply_to,108);assert.deepEqual(posts[1].body.media,[posts[0].body.id]);
});

test("Owner quotes · a withdrawn source never targets a neighboring post",async t=>{
  const {p,start,aster,handlers,posts}=await chatDesk(t,390);
  const item={id:105,member_id:"coordinator",body:"Checking again",created_at:now};
  handlers.messages=(member,before)=>({member,before:before?null:105,items:before?
    [{...item,id:16,body:"Unrelated post"}]:[{...item,reply:{...item,id:17,body:"Earlier detail"}}]});
  await start();await p.click(aster);await p.click("#messages button.quote");
  await p.waitForSelector("#receipt:has-text('no longer available')");
  assert.doesNotMatch(await p.innerText("#messages"),/Earlier detail/);
  assert.equal(await p.locator("#messages .target-message").count(),0);
  await p.click("#newer");await p.waitForSelector("#messages [data-message='105']:focus");
  assert.deepEqual(posts,[]);
});

test("Owner composer · a delayed failure preserves the next draft and an unconfirmed copy",async t=>{
  const {p,start,aster,handlers,posts}=await chatDesk(t,390);
  const gate=Promise.withResolvers();
  handlers.message=()=>posts.length===1?gate.promise:{event_id:79};
  await start();await p.click(aster);await p.fill("#draft","Check the original");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Sending')");
  await p.keyboard.type("Next question");gate.resolve({status:503,error:"Unavailable"});
  await p.waitForSelector("#receipt:has-text('Unavailable')");
  assert.equal(await p.inputValue("#draft"),"Next question");
  await p.press("#draft","Enter");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(m=>m.body.body),["Check the original","Next question"]);
  assert.notEqual(posts[0].body.request_id,posts[1].body.request_id);
  await p.waitForSelector("#messages .unsent:has-text('Check the original')");
  assert.match(await p.textContent("#messages .unsent"),/Delivery unconfirmed/);
  await p.click("#messages .unsent button");assert.equal(await p.locator("#messages .unsent").count(),0);
});

for(const lost of [false,true])test("Owner composer · waiting to switch ends with "+(lost?"an unknown delivery":"a saved post"),async t=>{
  const {p,start,aster,rail,handlers,posts}=await chatDesk(t,390);
  const gate=Promise.withResolvers(),sam="#rail-dms [data-thread='dm:eng']";
  handlers.message=()=>gate.promise;
  await start();await p.click(aster);await p.fill("#draft","Check the plan");await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Sending')");await rail();await p.click(sam);
  assert.match(await p.innerText("#rail-notice"),/Finish the current operation/);
  assert.equal(await p.textContent("#person"),"Aster");
  gate.resolve(lost?"drop":{event_id:79});
  await p.waitForFunction(()=>!document.querySelector("#rail-notice").textContent.includes("Finish"));
  if(lost){
    assert.match(await p.innerText("#rail-notice"),/unconfirmed/);
    await p.click(sam);assert.equal(await p.textContent("#person"),"Aster");
  }else{
    assert.equal(await p.textContent("#rail-notice"),"");
    await p.click(sam);await p.waitForSelector("#person:has-text('Sam')");
  }
  assert.equal(posts.length,1);
});

for(const role of ["viewer","participant"])test("Opening a Channels bookmark keeps "+role+" navigation",async t=>{
  const {p,user,reads,posts}=await portal(t,{role,width:320});
  user.channels=true;
  await p.route(origin+"/api/studio?op=channel-list",route=>route.fulfill({json:{
    id:"human-"+"1".repeat(32),name:"Marie Weber",channels:[],members:[]
  }}));
  await p.goto(origin+"/#channels",{timeout:portalSetupTimeout});
  await p.getByText("No channels are available.",{exact:true}).waitFor();
  assert.equal(await p.isVisible("#nav"),role==="viewer");
  assert.equal(await p.isVisible("#human-channels"),role==="viewer");
  if(role==="viewer")assert.equal(await p.getAttribute("#human-channels","aria-current"),"page");
  else await p.getByRole("button",{name:"Workspace",exact:true}).click();
  assert.ok(await p.isVisible("#logout"));
  assert.ok(reads.every(op=>op==="session"));
  assert.equal(posts.length,0);
});

async function libraryDesk(t,width,previews=false){
  const desk=await chatDesk(t,width),{p,handlers,start,aster,reads}=desk;
  if(previews){
    handlers.snapshot().members[0].independent=true;
    const read=handlers.messages;
    handlers.messages=member=>({...read(member),media_previews:member==="coordinator"});
  }
  const item={key:"method:2",kind:"method",title:"Verify ＠Sam’s build",byline:"Alex Reed",timestamp:now-40,
    summary:"Check the balance after reconnecting.",scope:"Studio",status:"local",revision:1,task_key:"peer:31",
    citation:"method:2 · Verify ＠Sam’s build · Revision 1",body:"Compare both outputs after turning Wi-Fi back on.",
    checks:0,uses:0,local_checks:1,local_uses:1,evidence:[{title:"Android report",body:"Restored the original balance.",
      result:"pass",byline:"Sam",timestamp:now-10,independent:false}]};
  const terms=[],config={};
  handlers.knowledge=async(_member,before,_job,q)=>{
    terms.push(Object.fromEntries(q));
    if(q.has("item"))return config.missing?{status:409,error:"No longer available."}:{item};
    if(config.hold&&q.get("search")==="old")await config.hold;
    const disputed=Number(item.status==="contested");
    if(q.get("kind")==="contested"&&!disputed)return {items:[],before:"",total:0,disputed};
    if(config.paged&&!before)return {items:[{...item,key:"tool:1",kind:"tool",title:"Check alphabetically"}],
      total:2,disputed,before:"next:tool:1"};
    if(q.get("search")==="old")return {items:[],before:"",total:0,disputed:0};
    return {items:[item],before:"",total:config.paged?2:1,disputed};
  };
  handlers.message=()=>({event_id:83});
  await start();await p.click(aster);await p.waitForSelector("#messages:has-text('Hello from coordinator')");
  assert.equal(reads.includes("knowledge"),false);
  const row=p.locator("#knowledge-list .kb-entry").filter({has:p.locator('[data-item="method:2"]')});
  return {...desk,row,item,terms,config};
}
for(const width of [320,1180])test("Knowledge · removed inline reference returns keyboard focus at "+width,async t=>{
  const {p,row,config,posts,terms}=await libraryDesk(t,width);
  await p.fill("#draft","Keep this draft.");
  await p.click("#top-knowledge");await row.waitFor();
  const cite=row.getByRole("button",{name:"Cite",exact:true});
  config.missing=true;
  await cite.focus();await cite.press("Enter");
  await p.waitForSelector("#knowledge-results:has-text('This reference is no longer available.')");
  assert.equal(await row.count(),0);
  assert.equal(await p.evaluate(()=>document.activeElement.id),"knowledge-refresh");
  const refresh=await p.locator("#knowledge-refresh").boundingBox();
  assert.ok(refresh.y>=0&&refresh.y+refresh.height<=p.viewportSize().height,JSON.stringify(refresh));
  assert.equal(terms.filter(q=>q.item).length,1);
  assert.equal(await p.inputValue("#draft"),"Keep this draft.");
  assert.deepEqual(posts,[]);
});

test("Knowledge · a delayed withdrawn reference does not steal newer focus",async t=>{
  const {p,row,handlers}=await libraryDesk(t,1180);
  await p.click("#top-knowledge");await row.waitFor();
  const original=handlers.knowledge;
  const result=Promise.withResolvers();
  handlers.knowledge=(...args)=>args[3].has("item")?result.promise:original(...args);
  const cite=row.getByRole("button",{name:"Cite",exact:true});
  await cite.focus();await cite.press("Enter");
  await p.waitForSelector(".kb-inline:has-text('Opening')");
  await p.locator("#knowledge-search").focus();
  result.resolve({status:409,error:"No longer available."});
  await p.waitForSelector("#knowledge-results:has-text('This reference is no longer available.')");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"knowledge-search");
});


for(const width of [320,1320])test("Knowledge · failed paging returns keyboard focus to retry and recovered card at "+width,async t=>{
  const {p,posts,item,handlers}=await libraryDesk(t,width),pages=[];
  let fail=true;
  handlers.knowledge=(_member,before)=>{
    pages.push(before||"first");
    if(!before)return {items:[{...item,key:"tool:1",title:"First result"}],before:"next:tool:1",total:2,disputed:0};
    if(fail)return {status:503,error:"Knowledge unavailable."};
    return {items:[item],before:"",total:2,disputed:0};
  };
  await p.fill("#draft","Keep this.");
  await p.click("#top-knowledge");
  const more=p.locator("#knowledge-more"),retry=p.getByRole("button",{name:"Try again",exact:true});
  await more.waitFor();await more.focus();await p.keyboard.press("Enter");
  await retry.waitFor();assert.ok(await retry.evaluate(el=>el===document.activeElement));
  assert.equal(await p.locator('[data-item="tool:1"]').count(),1);
  await p.clock.fastForward(6000);assert.deepEqual(pages,["first","next:tool:1"]);
  await p.keyboard.press("Enter");await retry.waitFor();
  assert.ok(await retry.evaluate(el=>el===document.activeElement));
  assert.deepEqual(pages,["first","next:tool:1","next:tool:1"]);
  fail=false;await p.keyboard.press("Enter");
  const card=p.locator('[data-item="method:2"]');await card.waitFor();
  assert.ok(await card.evaluate(el=>el===document.activeElement));
  assert.equal(await p.locator("#knowledge-list .kb-entry").count(),2);
  assert.deepEqual(pages,["first","next:tool:1","next:tool:1","next:tool:1"]);
  await p.click("#knowledge-close");
  assert.equal(await p.inputValue("#draft"),"Keep this.");assert.deepEqual(posts,[]);
});

for(const width of [320,1320])test("Knowledge · delayed paging never steals deliberately moved focus at "+width,async t=>{
  const {p,posts,item,handlers}=await libraryDesk(t,width);
  let release,started;
  const pending=new Promise(resolve=>{release=resolve;}),request=new Promise(resolve=>{started=resolve;});
  handlers.knowledge=(_member,before)=>{
    if(!before)return {items:[{...item,key:"tool:1",title:"First result"}],before:"next:tool:1",total:2,disputed:0};
    started();return pending;
  };
  await p.fill("#draft","Keep this.");
  await p.click("#top-knowledge");
  const more=p.locator("#knowledge-more"),search=p.locator("#knowledge-search");
  await more.waitFor();await more.focus();await p.keyboard.press("Enter");await request;
  await search.focus();release({status:503,error:"Knowledge unavailable."});
  const retry=p.getByRole("button",{name:"Try again",exact:true});
  await retry.waitFor();
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.equal(await p.locator('[data-item="tool:1"]').count(),1);
  let finish,began;
  const recovery=new Promise(resolve=>{finish=resolve;}),again=new Promise(resolve=>{began=resolve;});
  handlers.knowledge=()=>{began();return recovery;};
  await retry.focus();await p.keyboard.press("Enter");await again;
  await search.focus();finish({items:[item],before:"",total:2,disputed:0});
  await p.locator('[data-item="method:2"]').waitFor();
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  await p.click("#knowledge-close");
  assert.equal(await p.inputValue("#draft"),"Keep this.");assert.deepEqual(posts,[]);
});

test("Knowledge · invalidated page offers refresh without retrying the stale cursor",async t=>{
  const {p,posts,item,handlers}=await libraryDesk(t,390),pages=[];
  handlers.knowledge=(_member,before)=>{
    pages.push(before||"first");
    if(!before)return {items:[{...item,key:"tool:1"}],before:"next:tool:1",total:2,disputed:0};
    return {status:409,error:"Changed library."};
  };
  await p.click("#top-knowledge");
  const more=p.locator("#knowledge-more");await more.waitFor();await more.focus();
  await p.keyboard.press("Enter");
  await p.waitForSelector("#knowledge-status:has-text('The library changed')");
  assert.ok(await p.locator("#knowledge-refresh").evaluate(el=>el===document.activeElement));
  assert.equal(await p.locator("#knowledge-list .kb-entry").count(),0);
  assert.deepEqual(pages,["first","next:tool:1"]);
  assert.equal(await p.getByRole("button",{name:"Try again",exact:true}).count(),0);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1320])test("Knowledge · invalidated paging while existing result owns focus at "+width,async t=>{
  const {p,item,handlers,posts}=await libraryDesk(t,width);
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.knowledge=(_member,before)=>{
    if(!before)return {items:[{...item,key:"tool:1",title:"First result"}],before:"next:tool:1",total:2,disputed:0};
    started.resolve();return pending.promise;
  };
  await p.fill("#draft","Retain my draft.");
  await p.click("#top-knowledge");const more=p.locator("#knowledge-more"),first=p.locator('[data-item="tool:1"]');
  await more.waitFor();await more.focus();await p.keyboard.press("Enter");await started.promise;
  await first.focus();assert.ok(await first.evaluate(el=>el===document.activeElement));
  pending.resolve({status:409,error:"Library changed."});
  await p.waitForSelector("#knowledge-status:has-text('The library changed')");
  assert.equal(await first.count(),0);
  assert.equal(await p.evaluate(()=>document.activeElement.id),"knowledge-refresh");
  const refresh=await p.locator("#knowledge-refresh").boundingBox();
  assert.ok(refresh.y>=0&&refresh.y+refresh.height<=p.viewportSize().height,JSON.stringify(refresh));
  assert.equal(await p.inputValue("#draft"),"Retain my draft.");
  assert.deepEqual(posts,[]);
});
for(const width of [320,1320])test("Knowledge · duplicate final page returns focus to existing row at "+width,async t=>{
  const {p,item,handlers}=await libraryDesk(t,width);
  handlers.knowledge=(_member,before)=>({items:[item],before:before?"":"next:method:2",total:1,disputed:0});
  await p.click("#top-knowledge");const more=p.locator("#knowledge-more"),card=p.locator('[data-item="method:2"]');
  await more.waitFor();await more.focus();await p.keyboard.press("Enter");
  await more.waitFor({state:"hidden"});
  await p.waitForFunction(()=>document.activeElement.dataset.item==="method:2");
  assert.equal(await card.count(),1);
  const b=await card.boundingBox();assert.ok(b.y+b.height>0&&b.y<p.viewportSize().height);
});

for(const width of [320,1320])test("Knowledge · invalidated paging preserves surviving search focus at "+width,async t=>{
  const {p,item,handlers,posts}=await libraryDesk(t,width);
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.knowledge=(_member,before)=>{
    if(!before)return {items:[item],before:"next:method:2",total:2,disputed:0};
    started.resolve();return pending.promise;
  };
  await p.click("#top-knowledge");const more=p.locator("#knowledge-more"),search=p.locator("#knowledge-search");
  await more.waitFor();await more.focus();await p.keyboard.press("Enter");await started.promise;
  await search.focus();pending.resolve({status:409,error:"Library changed."});
  await p.waitForSelector("#knowledge-status:has-text('The library changed')");
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1320])test("Knowledge · invalidated paging while details own focus at "+width,async t=>{
  const {p,item,handlers,posts}=await libraryDesk(t,width);
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.knowledge=(_member,before,_job,q)=>{
    if(q.has("item"))return {item};
    if(!before)return {items:[item],before:"next:method:2",total:2,disputed:0};
    started.resolve();return pending.promise;
  };
  await p.click("#top-knowledge");const more=p.locator("#knowledge-more"),card=p.locator('[data-item="method:2"]');
  await more.waitFor();await more.focus();await p.keyboard.press("Enter");await started.promise;
  await card.focus();await p.keyboard.press("Enter");
  const cite=p.getByRole("button",{name:"Cite in draft",exact:true});
  await cite.waitFor();await cite.focus();assert.ok(await cite.evaluate(el=>el===document.activeElement));
  pending.resolve({status:409,error:"Library changed."});
  await p.waitForSelector("#knowledge-status:has-text('The library changed')");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"knowledge-refresh");
  assert.deepEqual(posts,[]);
});

test("Knowledge · invalidated paging preserves surviving composer focus",async t=>{
  const {p,item,handlers,posts}=await libraryDesk(t,1320);
  const pending=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.knowledge=(_member,before)=>{
    if(!before)return {items:[item],before:"next:method:2",total:2,disputed:0};
    started.resolve();return pending.promise;
  };
  await p.fill("#draft","Retain my draft.");await p.click("#top-knowledge");
  const more=p.locator("#knowledge-more"),draft=p.locator("#draft");
  await more.waitFor();await more.focus();await p.keyboard.press("Enter");await started.promise;
  await draft.focus();assert.ok(await draft.evaluate(el=>el===document.activeElement));
  pending.resolve({status:409,error:"Library changed."});
  await p.waitForSelector("#knowledge-status:has-text('The library changed')");
  assert.ok(await draft.evaluate(el=>el===document.activeElement));
  assert.equal(await p.inputValue("#draft"),"Retain my draft.");assert.deepEqual(posts,[]);
});

test("Chat controls · touch Send stays clear and the Knowledge label fits the available header",async t=>{
  const {p,posts}=await libraryDesk(t,390);
  await p.fill("#draft","Keep this in the draft");
  for(const [width,height] of [[390,760],[320,568],[568,320],[540,760],[1024,768]]){
    await p.setViewportSize({width,height});
    const button=await p.locator("#post").evaluate(el=>{
      const r=el.getBoundingClientRect(),emoji=document.querySelector("#emoji").getBoundingClientRect();
      const hit=(x,y)=>el.contains(document.elementFromPoint(x,y));
      return {width:r.width,height:r.height,gap:r.left-emoji.right,
        hits:[[2,22],[22,2],[42,22],[22,42]].every(([x,y])=>hit(r.left+x,r.top+y))};
    });
    assert.ok(button.width>=44&&button.height>=44&&button.gap>=2&&button.hits,width+" "+JSON.stringify(button));
    assert.equal(await p.isVisible("#top-knowledge span"),width>=540);
    assert.ok(await p.locator(".chat-head").evaluate(el=>el.scrollWidth<=el.clientWidth));
    await deskActions(p,"#top-knowledge","#profile-toggle","#post");
  }
  assert.equal(await p.inputValue("#draft"),"Keep this in the draft");
  assert.deepEqual(posts,[]);
});

test("Chat controls · a tap at the edge of Emoji never sends a landscape draft",async t=>{
  const {p,posts}=await libraryDesk(t,390);
  await p.click("#messages .reply-action");await p.click("#profile-toggle");
  await p.fill("#draft","Not ready to send.");
  await p.setViewportSize({width:568,height:320});
  const edge=await p.locator("#emoji").evaluate(el=>{
    const r=el.getBoundingClientRect();
    return [Math.ceil(r.right)-1,Math.floor(r.top+r.height/2)];
  });
  await p.touchscreen.tap(...edge);
  assert.ok(await p.isVisible("#emoji-tray"));
  assert.ok(await p.isVisible("#quote"));
  assert.equal(await p.inputValue("#draft"),"Not ready to send.");
  assert.deepEqual(posts,[]);
});

for(const group of [false,true])test("Chat controls · Knowledge stays on one line beside "+(group?"channel":"DM")+" actions",async t=>{
  const {p,channel,aster,start,posts}=await chatDesk(t,472);
  await start();await p.click(group?channel:aster);await p.waitForSelector("#messages article");
  for(const width of [471,472,473,540,568,700,701]){
    await p.setViewportSize({width,height:width===568?320:760});
    const state=await p.locator("#top-knowledge").evaluate(button=>{
      const box=button.getBoundingClientRect(),icon=button.querySelector("svg").getBoundingClientRect();
      const range=document.createRange();
      range.selectNodeContents(button.querySelector("span"));
      const inside=r=>r.left>=box.left&&r.right<=box.right&&r.top>=box.top&&r.bottom<=box.bottom;
      const lines=[...range.getClientRects()];
      return {lines:lines.length,labelFits:lines.every(inside),iconFits:icon.width>=15&&inside(icon),
        headerFits:button.parentElement.scrollWidth<=button.parentElement.clientWidth};
    });
    assert.deepEqual(state,{lines:width>=472?1:0,labelFits:true,iconFits:true,headerFits:true},String(width));
    await deskActions(p,"#profile-toggle","#top-knowledge","#open-work","#close");
  }
  assert.deepEqual(posts,[]);
});

for(const width of [320,390,880,1320]){
  test("Knowledge · evidence, disputed count, draft and exact send at "+width,async t=>{
    const {p,posts,row,item,terms}=await libraryDesk(t,width);
    const original="Don’t ship it yet.";
    await p.fill("#draft",original);await p.click("#top-knowledge");
    await row.waitFor();await deskActions(p,"#knowledge-search","#knowledge-close");
    assert.ok(!await p.isVisible("#knowledge-issues"));
    if(width>=860){
      const boxes=await Promise.all(["#chat-rail","#chat-main","#knowledge"].map(s=>p.locator(s).boundingBox()));
      const [rail,chat,panel]=boxes;
      assert.ok(rail.width>=180&&chat.width>=350&&panel.width>=285,JSON.stringify(boxes));
      assert.ok(rail.x+rail.width<=chat.x+1&&chat.x+chat.width<=panel.x+1,JSON.stringify(boxes));
      if(width===1320){
        assert.equal(rail.width,222);assert.ok(Math.abs(panel.width-395)<2);
        await p.locator(".side-size").press("ArrowRight");
        assert.ok((await p.locator("#knowledge").boundingBox()).width<panel.width);
        await p.locator(".side-size").press("Enter");
        assert.equal((await p.locator("#knowledge").boundingBox()).width,panel.width);
      }
    }
    const action=label=>row.getByRole("button",{name:label,exact:true}).click();
    await action("Evidence");await row.getByText("Restored the original balance.").waitFor();
    assert.match(await row.innerText(),/Team reports only/);
    assert.match(await row.innerText(),/1 check · 1 reuse/);
    await action("Evidence");item.status="contested";await action("Evidence");
    await p.waitForSelector("#knowledge-issues:has-text('1 disputed')");
    assert.match(await row.innerText(),/Disputed/);
    await p.click("#knowledge-issues");await row.waitFor();
    assert.equal(terms.at(-1).kind,"contested");
    await action("Cite");await p.waitForSelector("#knowledge",{state:"hidden"});
    assert.equal(await p.inputValue("#draft"),original+"\n"+item.citation);
    assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
    assert.deepEqual(posts,[]);
    await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
    assert.equal(posts.length,1);
    assert.deepEqual(posts[0].body.citations,[{key:"method:2",status:"contested"}]);
    assert.equal(posts[0].body.body,original+"\n"+item.citation);
    await p.fill("#draft","Thanks");await p.click("#post");
    await p.waitForFunction(()=>!document.querySelector("#draft").value);
    assert.equal(posts.length,2);assert.ok(!("citations" in posts[1].body));
  });
}
for(const width of [390,1320]){
  test("Knowledge · second-page source → task → exact reference → draft at "+width,async t=>{
    const {p,posts,row,config,terms}=await libraryDesk(t,width);
    config.paged=true;
    await p.fill("#draft","Wait for the tester.");await p.keyboard.press("Control+k");
    await p.click("#knowledge-more");await row.waitFor();
    await row.getByRole("button",{name:"Source",exact:true}).click();
    await p.waitForSelector(".task-title:visible:has-text('Check the wallet upgrade')");
    await p.click(".task-back:visible:has-text('Knowledge')");
    await p.waitForSelector("#knowledge-detail:has-text('Compare both outputs')");
    assert.equal(terms.at(-1).item,"method:2");
    await p.click("#knowledge-back");
    assert.equal(await p.evaluate(()=>document.activeElement.dataset.item),"method:2");
    await p.click("#knowledge-close");
    assert.equal(await p.inputValue("#draft"),"Wait for the tester.");
    assert.deepEqual(posts,[]);
  });

  test("Knowledge · withdrawn inline source and outdated search leave the draft alone at "+width,async t=>{
    const {p,posts,row,config,terms}=await libraryDesk(t,width);
    await p.fill("#draft","Do not ship.");await p.keyboard.press("Control+k");await row.waitFor();
    let resume;config.hold=new Promise(r=>resume=r);
    await p.fill("#knowledge-search","old");await p.clock.fastForward(220);
    await p.waitForTimeout(60);
    assert.equal(terms.at(-1).search,"old");await p.fill("#knowledge-search","new");await row.waitFor();
    resume();await p.waitForTimeout(60);assert.equal(terms.at(-1).search,"new");
    config.missing=true;
    await row.getByRole("button",{name:"Cite",exact:true}).click();
    await p.waitForSelector("#knowledge-results:has-text('This reference is no longer available.')");
    assert.equal(await row.count(),0);await p.click("#knowledge-close");
    assert.equal(await p.inputValue("#draft"),"Do not ship.");assert.deepEqual(posts,[]);
  });

  test("Knowledge · a rejected send keeps text and rechecking the same line does not duplicate it at "+width,async t=>{
    const {p,posts,row,item,handlers}=await libraryDesk(t,width);
    const cite=async()=>{
      await p.click("#top-knowledge");
      await row.getByRole("button",{name:"Cite",exact:true}).click();
      await p.waitForSelector("#knowledge",{state:"hidden"});
    };
    await cite();item.status="contested";
    handlers.message=()=>({status:409,code:"citation_changed",error:"A knowledge reference changed. Review it."});
    await p.click("#post");await p.waitForSelector("#receipt:has-text('reference changed')");
    assert.equal(await p.inputValue("#draft"),item.citation);
    await cite();assert.equal(await p.inputValue("#draft"),item.citation);
    handlers.message=()=>({event_id:88});await p.click("#post");
    await p.waitForFunction(()=>!document.querySelector("#draft").value);
    assert.deepEqual(posts.map(({body})=>body.citations[0].status),["local","contested"]);
    assert.notEqual(posts[0].body.request_id,posts[1].body.request_id);
  });
}

test("Knowledge · Work attention toggles a focused peer read without mutating work",async t=>{
  const {p,open,posts,handlers}=await portal(t,{width:390}),queries=[],data=peerPage();
  handlers.peers=(_member,_before,_job,q)=>{
    queries.push(q.get("resource"));
    return q.get("resource")==="attention"?{...data,before:0,records:[{...data.records[3],contested:true}]}:data;
  };
  await open("/#activity");await p.click("#peers > summary");await p.click("#peer-counts .peer-flag");
  await p.waitForSelector("#peer-counts button:has-text('Show all records')");
  assert.doesNotMatch(await p.innerText("#peer-records"),/Try a smaller sample/);
  await p.click("#peer-counts button");await p.waitForSelector("#peer-records:has-text('Try a smaller sample')");
  assert.deepEqual(queries,[null,"attention",null]);assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Member standing · an open profile drops withdrawn credit and an overturned approval at "+width,async t=>{
  const {p,user,handlers,start,reads,posts}=await chatDesk(t,width);
  user.standing=true;
  const messages=handlers.messages;
  handlers.messages=member=>({...messages(member),reports:[{title:"Review the remaining cases. ".repeat(90),created_at:now}]});
  const review={key:"peer:31",title:"Check the wallet upgrade",outcome:"approved",at:now-80,reviewer:"coordinator"};
  let standing={work:{approved:1,latest:review},credits:1,reputation:1};
  handlers["member-standing"]=member=>({member,as_of:now,...standing});
  const readsOf=op=>reads.filter(x=>x===op).length;
  const update=async()=>{
    const done=p.waitForResponse(r=>r.url().includes("op=member-standing"));
    await p.clock.fastForward(12500);await done;
  };
  await start();await p.click("#rail-dms [data-thread='dm:eng']");
  await p.waitForSelector("#messages article");await p.fill("#draft","Keep my draft");
  await p.click("#profile-toggle");
  const panel=p.locator("#profile-standing"),task=panel.locator("button");
  await task.focus();
  assert.match(await panel.innerText(),/1 workflow credit/);
  const position=await p.locator("#person-more").evaluate(el=>{el.scrollTop=20;return el.scrollTop;});
  assert.ok(position>0);
  const initial=readsOf("messages");
  await update();
  assert.equal(readsOf("member-standing"),2);
  assert.equal(readsOf("messages"),initial+1);
  assert.ok(await task.evaluate(el=>el===document.activeElement));
  standing={work:standing.work,withdrawn_uses:1};
  await update();await panel.getByText("1 workflow use withdrawn").waitFor();
  assert.doesNotMatch(await panel.innerText(),/1 workflow credit/);
  assert.ok(await task.evaluate(el=>el===document.activeElement));
  assert.equal(await p.locator("#person-more").evaluate(el=>el.scrollTop),position);
  standing={};
  await update();await panel.getByText(/No current reviews/).waitFor();
  assert.equal(await task.count(),0);
  assert.ok(await panel.locator("h3").evaluate(el=>el===document.activeElement));
  await p.click("#side-close");
  const closed=p.waitForResponse(r=>r.url().includes("op=snapshot"));
  await p.clock.fastForward(18000);await closed;await p.waitForTimeout(65);
  assert.equal(readsOf("member-standing"),4);
  assert.equal(await p.inputValue("#draft"),"Keep my draft");
  assert.deepEqual(posts,[]);
});

test("Member standing · work hints supersede a slow reply without a chat read",async t=>{
  const {p,user,handlers,open,ready,until,requests,reads,posts}=await streamPortal(t);
  user.standing=true;
  const old=Promise.withResolvers();
  let count=0;
  handlers["member-standing"]=member=>{
    if(++count===2)return old.promise;
    return {member,as_of:now,...(count===1?{credits:1}:{withdrawn_uses:1})};
  };
  await open();const link=await ready();await p.click("#branches button");
  await p.waitForSelector("#messages article");await p.click("#profile-toggle");
  const panel=p.locator("#profile-standing");
  await panel.getByText(/1 workflow credit/).waitFor();
  const chats=requests("messages").length;
  for(let i=0;i<12;i++)link.changed("work");
  await until(()=>count===2);
  assert.match(await panel.innerText(),/1 workflow credit/);
  link.changed("work");await panel.getByText(/1 workflow use withdrawn/).waitFor();
  old.resolve({member:"eng",as_of:now,credits:900});
  await p.waitForTimeout(80);
  assert.equal(count,3);
  assert.doesNotMatch(await panel.innerText(),/900|workflow credit/);
  assert.equal(requests("messages").length,chats);
  assert.equal(reads.filter(op=>op==="member-standing").length,3);
  await p.click("#side-close");
  const before=requests("snapshot").length;
  link.changed("work");await until(()=>requests("snapshot").length>before);
  await p.waitForTimeout(80);
  assert.equal(count,3);
  assert.deepEqual(posts,[]);
});

for(const width of [390,1180])test("Owner delivery · only confirmation clears the blocked switch at "+width,async t=>{
  const {p,start,aster,rail,handlers,posts}=await chatDesk(t,width);
  handlers.snapshot().members[0].independent=true;
  const rows=[],sam="#rail-dms [data-thread='dm:eng']";
  handlers.messages=member=>({member,items:member==="coordinator"?rows:[]});
  handlers.message=body=>{
    if(posts.length===1){
      rows.push({id:94,member_id:"owner",body:body.body,created_at:now});
      return "drop";
    }
    if(posts.length===2)return {status:400,error:"Check this retry."};
    return {event_id:94};
  };
  await start();await p.click(aster);await p.fill("#draft","Please confirm the final total.");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('No confirmation')");
  await p.waitForSelector("#messages [data-message='94']");
  await rail();await p.click(sam);
  assert.match(await p.textContent("#rail-notice"),/Delivery is unconfirmed/);
  if(width===390)await p.click("#rail-close");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Check this retry')");
  await p.clock.fastForward(4100);
  assert.match(await p.textContent("#rail-notice"),/Delivery is unconfirmed/);
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Message saved.')");
  assert.equal(await p.textContent("#rail-notice"),"");
  await p.clock.fastForward(8200);await rail();
  assert.equal(await p.textContent("#person"),"Aster");
  assert.equal(await p.textContent("#rail-notice"),"");
  assert.equal(await p.locator("#messages [data-message='94']").count(),1);
  assert.equal(posts.length,3);assert.deepEqual(posts[0],posts[1]);assert.deepEqual(posts[1],posts[2]);
  await p.click(sam);await p.waitForSelector("#person:has-text('Sam')");
});

test("Owner delivery · channel creation waits for a save and preserves the next plain draft",async t=>{
  const {p,start,aster,rail,handlers,posts}=await chatDesk(t,1180);
  const gate=Promise.withResolvers();
  handlers.message=()=>gate.promise;
  await start();await p.click(aster);await p.fill("#draft","First question");await p.click("#rail-new");
  await p.waitForSelector("#group-picker[open]");
  await p.click("#group-close");
  assert.equal(await p.inputValue("#draft"),"First question");
  assert.deepEqual(posts,[]);
  await p.click("#post");await p.waitForSelector("#receipt:has-text('Sending')");
  await p.fill("#draft","Different question");
  await p.click("#rail-new");await p.waitForSelector("#rail-notice:has-text('operation')");
  assert.ok(await p.isHidden("#group-picker"));assert.equal(posts.length,1);
  gate.resolve({event_id:79});
  await p.waitForSelector("#post:enabled");await p.clock.fastForward(4100);
  await p.waitForSelector("#rail-notice",{state:"hidden"});
  assert.equal(await p.inputValue("#draft"),"Different question");
  const read=handlers.conversation;
  const group={id:9,title:"New review",revision:1,members:["eng"]};
  handlers.group=()=>({group_id:9});
  handlers.conversation=thread=>thread==="group:9"?{thread,group,items:[]}:read(thread);
  await p.click("#rail-new");await p.waitForSelector("#group-picker[open]");
  await p.fill("#group-name",group.title);await p.check('input[aria-label="Sam"]');
  await p.click("#group-save");await p.waitForSelector("#person:has-text('New review')");
  await p.waitForSelector("#post:enabled");
  assert.equal(await p.inputValue("#draft"),"");
  assert.deepEqual(posts.map(r=>r.op),["message","group"]);
  assert.equal(posts[0].body.body,"First question");
  assert.deepEqual(posts[1].body.members,["eng"]);
  assert.doesNotMatch(JSON.stringify(posts),/Different question/);
  await rail();await p.click(aster);
  await p.waitForFunction(()=>document.querySelector("#draft").value==="Different question");
  assert.equal(await p.textContent("#person"),"Aster");
  assert.equal(posts.length,2);
});

test("Owner delivery · hanging up clears the call warning without changing chats",async t=>{
  const fixture=await chatDesk(t,1180),{p,rail,channel}=fixture;
  await liveCall(t,1180,false,false,{},fixture);
  await p.waitForSelector("#mute");await rail();await p.click(channel);
  await p.waitForSelector("#rail-notice:has-text('call')");
  await p.click("#hangup");await p.waitForFunction(()=>audioTrace.stops===1);
  assert.equal(await p.textContent("#rail-notice"),"");
  assert.equal(await p.textContent("#person"),"Aster");
});

async function profileDraft(t,width,quote=false){
  const {p,start,aster,posts,handlers}=await chatDesk(t,width);
  handlers.snapshot().members[0].independent=true;
  const items=Array.from({length:35},(_,i)=>({id:i+11,member_id:i%3?"coordinator":"owner",created_at:now-100+i,
    body:"Question "+(i+1)+" — Can you confirm the milestone for the next wallet preview on Friday?"}));
  handlers.messages=member=>({member,items,media_previews:member==="coordinator"});
  const text="Please verify the attached item and review the token balance before the next sprint starts."+
    (quote?"\nMonday 7:30?":"");
  await p.setViewportSize({width,height:width<500?844:820});await start();await p.click(aster);
  await p.waitForSelector("#messages [data-message='45']");
  if(quote)await p.click("#messages [data-message='45'] .reply-action");
  await p.click("#profile-toggle");await p.fill("#draft",text);
  return {p,posts,handlers,items,text};
}

for(const width of [320,390])test("Owner chats · Send fits beside a quoted image with Profile open at "+width,async t=>{
  const {p,posts,handlers,text}=await profileDraft(t,width,true);
  handlers.upload=()=>({ok:true});handlers.message=()=>({event_id:46});
  await pasteMedia(p);await p.waitForSelector("#attachments img[src]");
  for(const height of width===320?[568]:[540,541]){
    await p.setViewportSize({width,height});
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    // A click or focus call could scroll an obscured button back into view.
    for(const selector of ["#post","#side-close","#quote button","#attachments .remove"]){
      assert.ok(await p.locator(selector).evaluate(el=>{
        const r=el.getBoundingClientRect(),x=r.left+r.width/2;
        return r.bottom<=innerHeight&&[r.top+4,r.bottom-4].every(y=>el.contains(document.elementFromPoint(x,y)));
      }),selector);
    }
    assert.ok(await p.locator("#messages").evaluate(el=>el.clientHeight>=80));
  }
  await p.click("#side-close");assert.equal(await p.inputValue("#draft"),text);
  await p.press("#draft","Tab");await p.keyboard.press("Tab");await p.keyboard.press("Enter");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(row=>row.op),["upload","message"]);
  assert.equal(posts[1].body.body,text);assert.equal(posts[1].body.reply_to,45);
  assert.deepEqual(posts[1].body.media,[posts[0].body.id]);
});

test("Owner chats · returning from landscape keeps the newest approval in view",async t=>{
  const {p,items,text,posts}=await profileDraft(t,1320);
  await p.setViewportSize({width:568,height:320});
  const log=p.locator("#messages");
  await p.waitForFunction(()=>document.querySelector("#messages").clientWidth<500);
  await log.evaluate(el=>el.scrollTop=el.scrollHeight);
  await p.waitForTimeout(80);
  await p.setViewportSize({width:1320,height:820});
  await p.waitForFunction(()=>document.querySelector("#messages").clientWidth>500);
  items.push({id:46,member_id:"coordinator",body:"New approval arrived.",created_at:now});
  await p.clock.fastForward(4200);
  const latest=log.locator("[data-message='46']");
  await latest.waitFor({state:"attached"});
  assert.ok(await latest.evaluate(el=>el.getBoundingClientRect().bottom<=el.parentNode.getBoundingClientRect().bottom+1));
  assert.equal(await p.inputValue("#draft"),text);assert.deepEqual(posts,[]);
});

test("Owner chats · adding a channel image preserves a partially visible first row",async t=>{
  const {p,start,channel,user,handlers,posts}=await chatDesk(t,1180);
  user.channel_previews=true;
  const read=handlers.conversation;
  handlers.conversation=thread=>({...read(thread),items:Array.from({length:40},(_,i)=>({
    id:i+1,member_id:"eng",created_at:now-44+i,body:"Check package "+(i+1)+" on Android and iOS."
  }))});
  await start();await p.click(channel);
  const middle=p.locator("#messages [data-message='18']");
  await middle.evaluate(el=>el.scrollIntoView({block:"center"}));
  const top=()=>middle.evaluate(el=>el.getBoundingClientRect().top-el.parentNode.getBoundingClientRect().top);
  const y=await top();await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  assert.ok(Math.abs(await top()-y)<2);
  await p.click(".thumb .remove");assert.ok(Math.abs(await top()-y)<2);assert.deepEqual(posts,[]);
});

for(const [width,mode] of [[320,"Close"],[390,"Escape"],[880,"Resize"],[1220,"Close"],[1320,"Escape"]]){
  test("Knowledge · physical edits after "+mode+" reach the outgoing DM at "+width,async t=>{
    const {p,posts}=await libraryDesk(t,width);
    await p.focus("#draft");
    await p.keyboard.type("Do deploy.");
    for(const key of ["Home","ArrowRight","ArrowRight","Meta+k"])await p.keyboard.press(key);
    await p.waitForSelector("#knowledge-search:focus");
    if(mode==="Resize"){
      await p.setViewportSize({width:390,height:760});
      await p.waitForSelector("#knowledge:modal");
    }
    if(mode==="Close")await p.click("#knowledge-close");
    else await p.keyboard.press("Escape");
    await p.waitForSelector("#knowledge",{state:"hidden"});
    await p.clock.fastForward(4600);
    const draft=p.locator("#draft");
    assert.deepEqual(await draft.evaluate(el=>[document.activeElement===el,el.selectionStart,el.selectionEnd]),[true,2,2]);
    // A focused textarea can still be missing its editing selection. Do not refocus it.
    for(const key of ["Space","n","o","t"])await p.keyboard.press(key);
    assert.equal(await draft.inputValue(),"Do not deploy.");
    await p.keyboard.press("Enter");
    await p.waitForFunction(()=>!document.querySelector("#draft").value);
    assert.deepEqual(posts.map(x=>[x.op,x.body.body]),[["message","Do not deploy."]]);
  });
}
for(const width of [390,1220])test("Knowledge · edit after a citation at "+width,async t=>{
  const {p,posts,row,item}=await libraryDesk(t,width);
  await p.fill("#draft","Check this.");
  await p.keyboard.press("Home");
  await p.keyboard.press("Control+k");
  if(width===390){
    await row.locator("[data-item]").click();
    await p.locator("#knowledge-detail").getByRole("button",{name:"Cite in draft",exact:true}).click();
  }else await row.getByRole("button",{name:"Cite",exact:true}).click();
  await p.waitForSelector("#knowledge",{state:"hidden"});
  const cited="Check this.\n"+item.citation;
  assert.deepEqual(await p.locator("#draft").evaluate(el=>[el.selectionStart,el.selectionEnd]),[cited.length,cited.length]);
  await p.keyboard.press("Shift+Enter");await p.keyboard.type("Hold.");
  assert.equal(await p.inputValue("#draft"),cited+"\nHold.");
  await p.keyboard.press("Enter");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(x=>x.body.body),[cited+"\nHold."]);
  assert.deepEqual(posts[0].body.citations,[{key:item.key,status:item.status}]);
});

for(const width of [320,1320]){
  test("Knowledge · reviewing a resolved dispute removes the row and preserves the draft at "+width,async t=>{
    const {p,item,row,terms,posts}=await libraryDesk(t,width);
    item.status="contested";
    await p.fill("#draft","Wait for confirmation.");await p.click("#top-knowledge");
    await p.click("#knowledge-issues");await row.waitFor();
    assert.equal(terms.at(-1).kind,"contested");
    item.status="proven";
    await row.getByRole("button",{name:"Evidence",exact:true}).click();
    await p.waitForSelector("#knowledge-status:has-text('No disputed')");
    assert.equal(await row.count(),0);
    assert.match(await p.innerText("#knowledge-summary"),/^0 results/);
    assert.equal(await p.evaluate(()=>document.activeElement.id),"knowledge-issues");
    await p.click("#knowledge-issues");await row.waitFor();
    await row.getByRole("button",{name:"Evidence",exact:true}).click();
    await row.getByText("Restored the original balance.").waitFor();
    const cite=row.locator(".kb-cite");
    await cite.scrollIntoViewIfNeeded();
    const r=await cite.boundingBox();
    await p.mouse.click(r.x+r.width/2,r.y+r.height-3);
    await p.waitForSelector("#knowledge",{state:"hidden"});
    assert.equal(await p.inputValue("#draft"),"Wait for confirmation.\n"+item.citation);
    assert.deepEqual(posts,[]);
  });
  test("Knowledge · fourth-page Source and Back retain position without replaying earlier pages at "+width,async t=>{
    const {p,item,handlers,row,posts}=await libraryDesk(t,width),pages=[];
    handlers.knowledge=(_member,before,_job,q)=>{
      if(q.has("item"))return {item};
      const page=Number(before||1);pages.push(page);
      const items=Array.from({length:7},(_,i)=>page===4&&i===3?item:
        {...item,key:"method:"+(10*page+i),title:"Related method "+page+"-"+i});
      return {items,before:page<4?String(page+1):"",total:28,disputed:0};
    };
    await p.fill("#draft","Please test this method.");await p.click("#top-knowledge");
    for(let i=2;i<=4;i++){
      await p.click("#knowledge-more");
      await p.waitForSelector('[data-item="method:'+10*i+'"]');
    }
    const card=row.locator(".kb-card");
    await card.evaluate(b=>b.scrollIntoView({block:"center"}));
    const y=(await card.boundingBox()).y;
    await row.getByRole("button",{name:"Source",exact:true}).click();
    await p.click(".task-back:visible:has-text('Knowledge')");
    await p.waitForSelector("#knowledge-detail h3");
    await p.click("#knowledge-back");await row.waitFor();
    assert.deepEqual(pages,[1,2,3,4,3,4]);
    assert.ok(Math.abs((await card.boundingBox()).y-y)<2);
    assert.equal(await p.evaluate(()=>document.activeElement.dataset.item),item.key);
    await p.click("#knowledge-close");
    assert.equal(await p.inputValue("#draft"),"Please test this method.");
    assert.deepEqual(posts,[]);
  });
}

for(const mode of ["citation","rejected citation","photo only","plain caption","manual retry"]){
  test("Owner composer · the earlier photo stays with its own draft · "+mode,async t=>{
    const {p,handlers,posts,row,item}=await libraryDesk(t,mode==="manual retry"?1180:390,true);
    const rejected=mode==="rejected citation",cited=mode.includes("citation"),retry=mode==="manual retry";
    const cite=async()=>{
      await p.click("#top-knowledge");await row.getByRole("button",{name:"Cite",exact:true}).click();
      await p.waitForSelector("#knowledge",{state:"hidden"});
    };
    await p.click("#messages [data-message='78'] .reply-action");
    if(mode!=="photo only")await p.fill("#draft","Here is the original.");
    await pasteMedia(p);await p.waitForSelector("#attachments .thumb img[src]");
    if(cited)await cite();
    const text=await p.inputValue("#draft"),messages=()=>posts.filter(r=>r.op==="message").map(r=>r.body);
    handlers.upload=()=>({ok:true});
    if(retry){
      handlers.message=()=>"drop";await p.press("#draft","Enter");
      await p.waitForSelector("#receipt:has-text('No confirmation')");
    }
    const sent=Promise.withResolvers(),delivery=Promise.withResolvers();
    handlers.message=()=>{sent.resolve();return delivery.promise;};
    await p.press("#draft","Enter");await sent.promise;
    const next="Separate topic, what time works?";
    await p.keyboard.type(next);
    assert.ok(await p.isHidden("#attachments")&&await p.isHidden("#quote"));
    delivery.resolve(rejected?{status:409,code:"citation_changed",error:"Reference changed."}:"drop");
    const restore="#messages .unsent button:text-is('Restore draft')";
    await p.waitForSelector(restore);await p.click(restore);
    assert.equal(await p.inputValue("#draft"),next);
    assert.ok(await p.isHidden("#attachments"));
    handlers.message=()=>({event_id:95});
    await p.press("#draft","Enter");await p.waitForFunction(()=>!document.querySelector("#draft").value);
    const first=messages()[0],later=messages().at(-1);
    if(retry)assert.deepEqual(first,messages()[1]);
    assert.equal(later.body,next);assert.notEqual(later.request_id,first.request_id);
    for(const field of ["media","citations","reply_to","analyze"])assert.ok(!(field in later));
    await p.click(restore);await p.waitForSelector("#attachments .thumb img[src]");
    assert.equal(await p.inputValue("#draft"),text);
    assert.ok(await p.isVisible("#quote")&&await p.isHidden(".unsent"));
    if(rejected){item.status="contested";await cite();}
    await p.press("#draft","Enter");await p.waitForSelector("#attachments",{state:"hidden"});
    const final=messages().at(-1);
    assert.equal(messages().length,retry?4:3);
    assert.equal(final.reply_to,78);assert.equal(final.media.length,1);
    assert.deepEqual(final.media,first.media);
    if(rejected){
      assert.notEqual(final.request_id,first.request_id);
      assert.deepEqual(final.citations,[{key:item.key,status:"contested"}]);
    }else assert.deepEqual(final,first);
    assert.equal(posts.filter(r=>r.op==="upload").length,1);
  });
}

test("Owner composer · typing during upload keeps preview withdrawal effective on the earlier photo",async t=>{
  const {p,page,posts,handlers}=await previewDM(t);
  const sent=Promise.withResolvers(),upload=Promise.withResolvers();
  handlers.upload=body=>{sent.resolve(body);return upload.promise;};
  handlers.message=()=>({event_id:9});
  await p.fill("#draft","Review this");await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.press("#draft","Enter");const file=await sent.promise;
  await p.keyboard.type("Review this");
  page.media_previews=false;await p.clock.fastForward(4100);await p.waitForSelector("#attach",{state:"hidden"});
  upload.resolve({ok:true});await p.waitForSelector("#messages .unsent");
  await p.press("#draft","Enter");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal("media" in posts[1].body,false);
  await p.click("#messages .unsent button:text-is('Restore draft')");
  await p.waitForSelector("#attachments:has-text('unavailable')");
  assert.ok(await p.isDisabled("#post"));
  page.media_previews=true;await p.clock.fastForward(4100);await p.waitForSelector("#post:enabled");
  await p.click("#post");await p.waitForSelector("#attachments",{state:"hidden"});
  assert.deepEqual(posts.map(r=>r.op),["upload","message","message"]);
  assert.deepEqual(posts[2].body.media,[file.id]);
});

for(const saved of [false,true])test("Owner composer · check an earlier channel preview before "+
    (saved?"clearing a delivered draft":"changing its recipients"),async t=>{
  const {p,user,handlers,posts,start,channel}=await chatDesk(t,390);
  user.direct_model="gpt-6.3-astra";user.channel_previews=true;
  let revision=2;
  handlers.conversation=thread=>({thread,group:{id:7,revision,members:revision===2?["eng"]:["eng","dev-1"]},items:[]});
  const reached=Promise.withResolvers(),delivery=Promise.withResolvers();
  handlers.upload=()=>({ok:true});
  handlers["group-message"]=()=>{reached.resolve();return delivery.promise;};
  const messages=()=>posts.filter(r=>r.op==="group-message").map(r=>r.body);
  await start();await p.click(channel);await p.fill("#draft","Listen here.");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.press("#draft","Enter");await reached.promise;
  await p.keyboard.type("Another topic");delivery.resolve("drop");
  const recover="#messages .unsent button:text-is('Restore draft')";
  await p.waitForSelector(recover);
  handlers["group-message"]=()=>({id:20});
  await p.press("#draft","Enter");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  const [first,next]=messages();
  assert.equal(first.share_previews,true);assert.equal(first.analyze,undefined);assert.equal(next.media,undefined);assert.equal(next.analyze,undefined);
  revision=3;await p.clock.fastForward(4100);await p.waitForSelector("#audience");
  p.once("dialog",d=>d.accept());await p.click("#audience");
  await p.click(recover);await p.waitForSelector("#audience:has-text('Check delivery')");
  assert.ok(await p.isDisabled("#post"));assert.equal(await p.locator(".analyze input").count(),0);
  await p.press("#draft","Enter");assert.equal(messages().length,2);
  handlers["group-message"]=()=>saved?{id:19}:{status:409,error:"Membership changed."};
  await p.click("#audience");await p.waitForSelector("#post:enabled");
  assert.deepEqual(messages()[2],first);
  if(saved){
    assert.equal(await p.inputValue("#draft"),"");assert.ok(await p.isHidden("#attachments"));
  }else{
    assert.equal(await p.inputValue("#draft"),"Listen here.");
    handlers["group-message"]=()=>({id:21});
    await p.click("#post");await p.waitForSelector("#attachments",{state:"hidden"});
    const final=messages()[3];
    assert.equal(final.revision,3);assert.notEqual(first.request_id,final.request_id);
    assert.equal(final.analyze,undefined);assert.deepEqual(final.media,first.media);
  }
  assert.equal(posts.filter(r=>r.op==="upload").length,1);
});

test("Owner composer · parking a photo cannot restore a quote that is now on hold",async t=>{
  const {p,handlers,posts}=await libraryDesk(t,390,true);
  const sent=Promise.withResolvers(),delivery=Promise.withResolvers();
  handlers.upload=()=>({ok:true});
  handlers.message=()=>{sent.resolve();return delivery.promise;};
  await p.click("#messages [data-message='78'] .reply-action");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.press("#draft","Enter");await sent.promise;
  await p.keyboard.type("Separate topic");delivery.resolve({status:409,error:"Check recipients."});
  await p.waitForSelector("#messages .unsent");
  handlers.messages=member=>({member,media_previews:member==="coordinator",items:[{member_id:member,id:78,body:"On hold",held:true,created_at:now}]});
  handlers.message=()=>({event_id:89});
  await p.press("#draft","Enter");await p.waitForSelector("#messages :text-is('On hold')");
  await p.click("#messages .unsent button:text-is('Restore draft')");
  await p.waitForSelector(".thumb img[src]");assert.ok(await p.isHidden("#quote"));
  await p.click("#post");await p.waitForSelector("#attachments",{state:"hidden"});
  const [original,,restored]=posts.filter(r=>r.op==="message").map(r=>r.body);
  assert.equal(original.reply_to,78);assert.equal(restored.reply_to,undefined);
  assert.deepEqual(restored.media,original.media);
});

for(const independent of [true])for(const lost of [false,true])for(const photo of [false,true])
test("Owner composer · blocked restore preserves shared pause after "+(lost?"loss":"refusal")+(photo?" with another photo":""),async t=>{
  const {p,handlers,start,aster,posts,config}=await chatDesk(t,390);
  const snapshot=handlers.snapshot,messages=handlers.messages,work={enabled:false};
  snapshot().members[0].independent=independent;
  handlers.snapshot=()=>({...snapshot(),shared_work:work});
  handlers.messages=member=>({...messages(member),media_previews:independent});
  const first=Promise.withResolvers(),second=Promise.withResolvers();
  handlers.upload=()=>({ok:true});
  handlers.message=body=>body.body==="Moss"?second.promise:first.promise;
  await start();await p.click(aster);await p.waitForSelector("#attach");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Sending')");
  await p.keyboard.type("Moss");first.resolve(lost?"drop":{status:400,error:"Rejected."});
  const restore=".unsent button:text-is('Restore draft')";
  await p.waitForSelector(restore);await p.press("#draft","Enter");
  await p.waitForSelector("#receipt:has-text('Sending')");
  await p.keyboard.type("Newer edits");second.resolve({event_id:8});
  const warning=independent?"Shared work is paused. Agents can still exchange messages.":"Hosted work is stopped.";
  await p.waitForSelector("#receipt:text-is('Saved. "+warning+"')");
  if(photo){
    await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
    assert.equal(await p.innerText("#receipt"),"Saved. "+warning);
  }
  await p.click(restore);await p.waitForSelector("#receipt:has-text('Send or clear')");
  assert.equal(await p.inputValue("#draft"),"Newer edits");
  await p.fill("#draft","");
  if(photo)await p.click(".thumb .remove");
  await p.click(restore);await p.waitForSelector(".thumb img[src]");
  const restored=lost?"Draft restored. Delivery unconfirmed.":"Draft restored. Not sent.";
  assert.equal(await p.innerText("#receipt"),restored+" "+warning);
  if(independent)work.enabled=true;else config.enabled=true;
  await p.clock.fastForward(4100);await p.waitForSelector("#receipt:text-is('"+restored+"')");
  assert.deepEqual(posts.map(r=>r.op),["upload","message","message"]);
});

for(const kind of ["independent","people"])
test("Owner composer · restored "+kind+" draft uses its own audience after settings change",async t=>{
  const {p,handlers,start,aster,channel,posts,config,user}=await chatDesk(t,390);
  const independent=kind==="independent",people=kind==="people";
  const snapshot=handlers.snapshot,work={enabled:true},op=people?"group-message":"message";
  config.enabled=true;user.channel_previews=true;
  snapshot().members[0].independent=independent;
  handlers.snapshot=()=>({...snapshot(),shared_work:work});
  const items=()=>[{id:78,member_id:"owner",body:work.enabled?"Before":"After",created_at:now}];
  handlers.messages=member=>({member,media_previews:independent,items:items()});
  handlers.conversation=thread=>({thread,items:items(),group:{id:7,title:"Wallet beta",revision:2,members:[],
    people:[{id:"human-"+"b".repeat(32),name:"Moss Smith"}]}});
  const send=Promise.withResolvers();
  handlers.upload=()=>({ok:true});
  handlers[op]=body=>body.body==="Second"?{event_id:79}:send.promise;
  await start();await p.click(people?channel:aster);await p.waitForSelector("#attach");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Sending')");
  await p.keyboard.type("Second");send.resolve({status:400,error:"Rejected."});
  const restore=".unsent button:text-is('Restore draft')";
  await p.waitForSelector(restore);await p.press("#draft","Enter");
  await p.waitForSelector("#receipt:text-is('Message saved.')");
  await p.fill("#draft","Newer edits");await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.click(restore);assert.equal(await p.inputValue("#draft"),"Newer edits");
  config.enabled=work.enabled=false;
  await p.clock.fastForward(4100);await p.waitForSelector("#messages :text-is('After')");
  await p.fill("#draft","");await p.click(".thumb .remove");await p.click(restore);
  const warning=people?"":independent?" Shared work is paused. Agents can still exchange messages.":" Hosted work is stopped.";
  assert.equal(await p.innerText("#receipt"),"Draft restored. Not sent."+warning);
  await p.reload();await p.waitForSelector("#workspace");await p.click("#show-chats");
  await p.click(people?aster:channel);await p.waitForSelector("#messages :text-is('After')");
  assert.doesNotMatch(await p.innerText("#receipt"),/Draft restored|work is stopped|Shared work is paused/);
  assert.ok(await p.isHidden("#attachments"));assert.deepEqual(posts.map(r=>r.op),["upload",op,op]);
});

for(const outcome of ["drop","refused","paused"])test("Owner composer · restored photo receipt · "+outcome,async t=>{
  const {p,handlers,posts}=await previewDM(t,320);
  if(outcome==="paused"){
    const snapshot=handlers.snapshot;
    handlers.snapshot=()=>({...snapshot(),shared_work:{enabled:false}});
    await p.clock.fastForward(4100);
  }
  const sent=Promise.withResolvers(),delivery=Promise.withResolvers();
  handlers.upload=()=>({ok:true});
  handlers.message=()=>{sent.resolve();return delivery.promise;};
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.press("#draft","Enter");await sent.promise;await p.keyboard.type("Separate topic");
  delivery.resolve(outcome==="drop"?"drop":{status:409,error:"Photo not saved."});
  await p.waitForSelector(".unsent");
  handlers.message=()=>({event_id:5});await p.press("#draft","Enter");
  await p.waitForSelector(outcome==="paused"?"#receipt:has-text('Shared work is paused')":"#receipt:text-is('Message saved.')");
  await p.click(".unsent button:text-is('Restore draft')");await p.waitForSelector(".thumb img[src]");
  assert.match(await p.innerText("#receipt"),outcome==="paused"?/Shared work is paused/:
    outcome==="drop"?/Draft restored.*unconfirmed/:/Draft restored.*not sent/i);
  assert.deepEqual(posts.map(r=>r.op),["upload","message","message"]);
});

for(const [width,mode] of [[320,"Send"],[390,"mid-edit"],[1180,"Enter"],[1180,"Back"]]){
  test("Owner quotes · a late page preserves edits and the reply recipient · "+mode+" at "+width,async t=>{
    const {p,start,aster,handlers,posts}=await chatDesk(t,width);
    const hold=Promise.withResolvers(),reading=Promise.withResolvers();
    const row=id=>({id,member_id:"coordinator",body:"Review "+id,created_at:now-123+id});
    let returning=false;
    handlers.messages=async(member,before)=>{
      if(mode==="Back"?returning:before==="18"){reading.resolve();await hold.promise;}
      return before?{member,items:[row(17)]}:
        {member,items:[row(102),{...row(122),reply:row(17)}],before:102};
    };
    handlers.message=()=>({event_id:123});
    await start();await p.click(aster);
    await p.click("#messages [data-message='102'] .reply-action");
    const mid=mode==="mid-edit";
    await p.fill("#draft",mid?"":"Do deploy.");
    await p.click("#messages [data-message='122'] button.quote");
    if(mode==="Back"){
      await p.waitForSelector("#messages [data-message='17']:focus");
      returning=true;await p.click("#newer");
    }
    await reading.promise;
    await p.click("#draft");
    if(mid)await p.keyboard.type("Limit samples to 15");
    else for(const key of ["Home","ArrowRight","ArrowRight"])await p.keyboard.press(key);
    if(mid)assert.equal(await p.inputValue("#draft"),"Limit samples to 15");
    hold.resolve();
    await p.waitForSelector("#messages .target-message[data-message='"+(returning?122:17)+"']");
    assert.deepEqual(await p.locator("#draft").evaluate(el=>[document.activeElement===el,el.selectionStart,el.selectionEnd]),
      mid?[true,19,19]:[true,2,2]);
    await p.keyboard.type(mid?"00.":" not");
    const expected=mid?"Limit samples to 1500.":"Do not deploy.";
    assert.equal(await p.inputValue("#draft"),expected);
    if(mode==="Send")await p.click("#post");else await p.keyboard.press("Enter");
    await p.waitForFunction(()=>!document.querySelector("#draft").value);
    assert.deepEqual(posts.map(({op,body:b})=>[op,b.member_id,b.reply_to,b.body]),[["message","coordinator",102,expected]]);
  });
}

test("Channel threads · a late inbox reply leaves typing in the channel",async t=>{
  const {p,open,handlers,state}=await channelFixture(t,1180);
  state.start=9;state.limit=2;
  const snapshot=handlers.snapshot,read=handlers.conversation,hold=Promise.withResolvers();
  handlers.snapshot=()=>({...snapshot(),inbox:{unread:1,latest:[{thread:"group:4",id:9,title:"Launch",sender:"dev-1",
    count:1,kind:"mention"}]}});
  handlers.seen=body=>body;
  handlers.conversation=async(...args)=>{
    if(args[3].has("root"))await hold.promise;
    return read(...args);
  };
  await open("/#activity");await p.click("#open-inbox");await p.click("#inbox-items button");
  await p.waitForSelector("#side-discussion .discussion-status:has-text('Loading')");
  await p.click("#draft");await p.keyboard.type("Do ");
  hold.resolve();
  await p.waitForSelector(".discussion-list [data-message='9'].target-message");
  await p.keyboard.type("not deploy.");
  assert.equal(await p.inputValue("#draft"),"Do not deploy.");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
});

for(const [width,height] of [[320,340],[390,370]])test("Knowledge · short viewport keeps the focused Close button visible at "+width,async t=>{
  const {p}=await libraryDesk(t,width);
  await p.fill("#draft","Check first.");await p.keyboard.press("Control+k");
  await p.waitForSelector("#knowledge-search:focus");
  await p.setViewportSize({width,height});await p.keyboard.press("Shift+Tab");
  await p.waitForSelector("#knowledge-close:focus-visible");
  const r=await p.locator("#knowledge-close").boundingBox();
  assert.ok(r.y>=0&&r.y+r.height<=height&&r.height>=44,JSON.stringify(r));
  await p.keyboard.press("Enter");await p.waitForSelector("#knowledge",{state:"hidden"});
  assert.equal(await p.inputValue("#draft"),"Check first.");
});

test("Knowledge · Escape from the composer keeps the edited selection and quoted message",async t=>{
  const {p,posts}=await libraryDesk(t,880);
  await p.click("#messages .reply-action");await p.fill("#draft","Patch");
  await p.press("#draft","Control+k");await p.waitForSelector("#side-knowledge #knowledge-search");
  await p.click("#emoji");await p.waitForSelector("#emoji-tray");await p.focus("#draft");await p.keyboard.press("Escape");
  assert.ok(await p.isHidden("#emoji-tray")&&await p.isVisible("#knowledge"));
  for(const key of ["End","Space","1","5","Shift+ArrowLeft","Shift+ArrowLeft","Escape"])await p.keyboard.press(key);
  await p.waitForSelector("#knowledge",{state:"hidden"});
  assert.deepEqual(await p.locator("#draft").evaluate(d=>[document.activeElement===d,d.value,
    d.selectionStart,d.selectionEnd,d.selectionDirection]),[true,"Patch 15",6,8,"backward"]);
  await p.keyboard.type("42");await p.keyboard.press("Enter");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(x=>[x.op,x.body.body,x.body.reply_to]),[["message","Patch 42",78]]);
});

test("Knowledge · Escape dismisses mentions before closing the dock",async t=>{
  const {p,start,channel,handlers}=await chatDesk(t,1220);
  handlers.knowledge=()=>({items:[],total:0,disputed:0});
  await start();await p.click(channel);await p.waitForSelector("#messages .reply-action");
  await p.click("#top-knowledge");await p.waitForSelector("#side-knowledge #knowledge-search");
  await p.fill("#draft","@");await p.waitForSelector("#mentions");
  await p.keyboard.press("Escape");assert.ok(await p.isHidden("#mentions")&&await p.isVisible("#knowledge"));
  await p.keyboard.press("Escape");await p.waitForSelector("#knowledge",{state:"hidden"});
  assert.equal(await p.inputValue("#draft:focus"),"@");
});

for(const width of [320,390,860,1320]){
  test("Owner return · Chats exits to its launcher and keeps drafts while browsing at "+width,async t=>{
    const {p,open,channel,aster,posts}=await chatDesk(t,width);
    await open();
    for(const [view,label] of [["team","Team"],["activity","Work"],["settings","Settings"]]){
      if(view!=="team")await p.click('[data-view="'+view+'"]');
      const tab=view==="activity"?"#work-back":'[data-view="'+view+'"][aria-current=page]';
      await p.waitForSelector(tab);
      const hash=new URL(p.url()).hash,back="Back to "+label;
      await p.click("#show-chats");await p.waitForSelector(channel);
      await deskActions(p,"#rail-close");
      assert.equal(await p.getAttribute("#rail-close","aria-label"),back);
      assert.equal(await p.innerText("#rail-close span"),back);
      assert.equal(await p.locator("#detail .chat-exit:visible").count(),1);
      if(width<860){
        await p.click("#rail-tasks");await p.waitForSelector("#rail-board .task-card");
        await deskActions(p,"#rail-close","#rail-back");
        await p.click("#rail-back");
      }
      await p.click("#rail-close");await p.waitForSelector("#show-chats:focus");
      assert.ok(await p.isVisible(tab));
      assert.equal(new URL(p.url()).hash,hash);
      await p.click("#show-chats");await p.click(aster);await p.waitForSelector("#messages article");
      assert.equal(await p.getAttribute("#close","aria-label"),back);
      assert.equal(await p.getAttribute("#close","title"),back);
      assert.equal(await p.isVisible("#close span"),width===1320);
      await p.click("#messages .reply-action");await p.fill("#draft","Keep the quoted draft.");
      if(width<860){
        assert.equal(await p.getAttribute("#rail-toggle","aria-label"),"Back to Chats");
        await p.click("#rail-toggle");await p.waitForSelector(channel);
        assert.equal(await p.innerText("#rail-close span"),"Resume chat");
        await p.click("#rail-close");
      }else{
        await p.click("#rail-toggle");await p.waitForSelector("#chat-rail",{state:"hidden"});
        await p.click("#rail-toggle");await p.waitForSelector(channel);
      }
      p.once("dialog",d=>d.dismiss());await p.click("#close");
      assert.ok(await p.isVisible("#quote"));
      assert.equal(await p.inputValue("#draft"),"Keep the quoted draft.");
      p.once("dialog",d=>d.accept());await p.click("#close");
      await p.waitForSelector("#show-chats:focus");
      assert.ok(await p.isVisible(tab));
      assert.equal(new URL(p.url()).hash,hash);
    }
    assert.deepEqual(posts,[]);
  });

  test("Owner return · restore the exact refreshed Team entry after a direct open at "+width,async t=>{
    const {p,open,posts,handlers}=await chatDesk(t,width);
    const updating=handlers.snapshot().members.find(m=>m.id==="dev-1");
    async function unchanged(source){
      const first=await source.elementHandle(),stamp=await p.textContent("#sync");
      await p.clock.fastForward(5200);
      await p.waitForFunction(n=>document.getElementById("sync").textContent.startsWith("Updated")&&document.getElementById("sync").textContent!==n,stamp);
      assert.ok(await first.evaluate(el=>el.isConnected));
      assert.ok(await source.evaluate((el,prior)=>el===prior&&document.activeElement===el,first));
    }
    await open();
    for(const selector of ['#people [data-member="eng"]','#branches [data-member="eng"]','#people .task-jump']){
      await p.click(selector.startsWith("#people")?"#team-people":"#team-hierarchy");
      const source=p.locator(selector);
      await source.scrollIntoViewIfNeeded();await source.focus();
      const top=(await source.boundingBox()).y,old=await source.elementHandle();
      await p.keyboard.press("Enter");
      await p.waitForSelector(selector.endsWith(".task-jump")?"#side-work .task-title":"#messages article");
      // A visible change still rebuilds the Team while the direct chat is open.
      updating.working=!updating.working;
      await p.clock.fastForward(5200);
      await p.waitForFunction(el=>!el.isConnected,old);
      assert.ok(!await old.evaluate(el=>el.isConnected));
      await p.click("#close");await p.waitForSelector(selector+":focus");
      await unchanged(source);
      assert.ok(Math.abs((await source.boundingBox()).y-top)<2);
      const first=await source.elementHandle();
      updating.working=!updating.working;
      await p.clock.fastForward(5200);
      await p.waitForFunction(el=>!el.isConnected,first);
      assert.ok(await p.evaluate(s=>document.activeElement.matches(s),selector),selector);
      assert.ok(Math.abs((await source.boundingBox()).y-top)<2);
    }
    assert.deepEqual(posts,[]);
  });
}

for(const width of [320,1180])test("Independent grants · shared services, pause and revoke at "+width,async t=>{
  const {p,open,handlers,config,posts}=await portal(t,{width});
  await pauseBeforeOpen(p,2);
  const shared={enabled:true,explicit:true},snapshot=handlers.snapshot();
  Object.assign(config,independentConfig,{founder_pending:false,shared_work:shared});
  snapshot.members.forEach(m=>m.independent=true);
  handlers.snapshot=()=>({...snapshot,shared_work:shared});
  const actions=["service_read","service_compute","service_write","social_read"],grants=[];
  const target=action=>({action,label:"Sample "+action,target:"sample:"+action+":"+"a".repeat(64),minimum_micros:0});
  handlers.learning=()=>({now,roster:snapshot.members.map(m=>({...m,rank:m.id==="eng"?"manager":"staff",simulated:false})),
    scope:"v1:"+"b".repeat(64),actions,grants,studies:[],service_members:shared.enabled?["eng","dev-1"]:[],
    targets:[...actions.map(target),{...target("service_read"),label:"Private",operator:"eng"}]});
  handlers.learning_action=b=>{
    if(b.action==="grant")grants.push(grantReceipt(b,[b.actor]));
    else Object.assign(grants[0],{status:"revoked",revision:2});
    return {...handlers.learning(),result:{id:3,revision:grants[0].revision},request_id:b.request_id};
  };
  handlers.resources=()=>({servers:{sequencer:{},explorer:{},faucet:{}},
    providers:{clore:{},runpod:{},agentmail:{},botsinbox:{}},public:{accounts:[],posts:[],questions:[]}});
  await open("/#settings");await p.click("#permissions > summary");
  const inspect=title=>p.locator("#permissions summary").filter({hasText:title}).click();
  await chooseGrant({p,inspect},"eng");
  assert.deepEqual(await p.locator(grantForm+"[name=target] option").allTextContents(),
    ["Choose…","Read from a service · Sample service_read","Run service compute · Sample service_compute"]);
  assert.deepEqual(await p.locator(grantForm+"[name=actor] option").evaluateAll(opts=>opts.map(o=>o.value)),["","dev-1","eng"]);
  assert.doesNotMatch(await p.innerText("#permissions"),/Project accounts|managed tasks|Include all current reports/);
  p.on("dialog",d=>d.accept());
  await deskActions(p,grantForm+"button");
  await p.click(grantForm+"button");await p.getByText(/Permission granted/).waitFor();
  assert.deepEqual([posts[0].body.actor,posts[0].body.operation,posts[0].body.team,posts[0].body.managed],
    ["eng","service_read",false,undefined]);
  await chooseGrant({p,inspect},"eng","1");
  shared.enabled=false;await p.clock.runFor(5100);
  await p.getByText(/Open shared work, then refresh/).waitFor();
  assert.ok(await p.isDisabled(grantForm+"button"));
  await inspect("#3");
  await deskActions(p,"#permissions button:has-text('Pause')","#permissions button:has-text('Revoke')");
  await p.click("#permissions button:has-text('Revoke')");await p.getByText(/Permission revoked/).waitFor();
  assert.deepEqual(posts.map(row=>row.body.action),["grant","revoke"]);
  assert.equal(await p.locator(grantForm).count(),0);
  await p.click("#resources > summary");await p.waitForSelector("#resource-body");
  assert.ok(await p.isHidden("#project-accounts"));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("Independent grants · keep prior Reddit history and disconnect without offering setup",async t=>{
  const {p,open,handlers,config,posts}=await portal(t,{width:320});
  Object.assign(config,independentConfig,{founder_pending:false});
  const account=projectAccount({provider:"reddit",state:"ready",subreddit:"sample"});
  const record={accounts:[account],posts:[],questions:[]};
  handlers.resources=()=>({servers:{sequencer:{},explorer:{},faucet:{}},
    providers:{clore:{},runpod:{},agentmail:{},botsinbox:{}},public:record});
  handlers.public=()=>{Object.assign(account,{state:"disconnected",revision:2});return record;};
  await open("/#settings");await p.click("#resources > summary");await p.click("#project-accounts > summary");
  assert.ok(await p.isHidden("#project-enable"));
  assert.match(await p.innerText("#project-current"),/reddit:42/);
  await deskActions(p,"#project-remove","#project-permissions");
  p.once("dialog",d=>d.accept());
  await p.click("#project-remove");await p.getByText(/Disconnected. Existing public posts/).waitFor();
  assert.deepEqual(posts,[{op:"public",body:{action:"remove",provider:"reddit",revision:1}}]);
  await p.click("#project-totals > summary");
  assert.ok(await p.isVisible("#project-measures")&&await p.isHidden("#project-enable"));
});

function coldWork(page){
  const {user,handlers}=page,team=Promise.withResolvers(),work=Promise.withResolvers();
  Object.assign(user,{briefing:true,conversations:true});
  const initial=handlers.snapshot(),members=initial.members.map(m=>({...m,independent:true,simulated:false}));
  handlers.snapshot=()=>team.promise;
  handlers.briefing=()=>work.promise;
  handlers.worklog=()=>({now,member:"",items:[],before:0,names:{}});
  handlers.learning=()=>({now,roster:members,scope:"v1:"+"a".repeat(64),actions:[],studies:[],grants:[],targets:[],outcomes:[]});
  handlers.peers=()=>({available:false});
  return {team:()=>team.resolve({...initial,members,inbox:{unread:0,latest:[]}}),
    finish:(items=[])=>work.resolve({retired:[],threads:[],items})};
}
for(const width of [320,1180])for(const [id,op,loaded] of [
  ["task-directory","worklog","All tasks"],["experiments","learning","No experiments or outcomes"],
  ["peers","peers","Peer work will appear"]
])test("Work intent · "+op+" waits only for the roster at "+width,async t=>{
  const page=await portal(t,{width}),{p,open,posts,reads}=page,gate=coldWork(page);
  await open("/#activity");
  const summary=p.locator("#"+id+">summary"),before=await summary.elementHandle();
  if(width<500)await summary.tap();else await summary.click();
  await p.waitForSelector("#"+id+"[open][aria-busy=true]");
  const sections=()=>reads.filter(name=>["worklog","learning","peers"].includes(name));
  assert.deepEqual(sections(),[]);
  gate.team();
  await p.locator("#"+id).filter({hasText:loaded}).waitFor();
  assert.deepEqual(sections(),[op]);
  assert.ok(await p.locator("#briefing").evaluate(el=>el.inert));
  gate.finish();
  await p.waitForSelector("#activity:not([aria-busy])");
  assert.ok(await before.evaluate(el=>el.isConnected&&el.parentNode.open&&el===document.activeElement));
  assert.deepEqual(sections(),[op]);
  assert.deepEqual(posts,[]);
});

test("Work intent · closing a disclosure before the roster cancels its read",async t=>{
  const page=await portal(t),{p,open,reads}=page,gate=coldWork(page);
  await open("/#activity");
  const head=p.locator("#task-directory>summary");
  await head.focus();
  await p.keyboard.press("Enter");await p.waitForSelector("#task-directory[aria-busy]");
  await p.keyboard.press("Enter");await p.waitForSelector("#task-directory:not([open])");
  await p.click("#peers>summary");await p.waitForSelector("#peers[aria-busy]");
  gate.team();gate.finish();
  await p.locator("#peers").filter({hasText:"Peer work will appear"}).waitFor();
  assert.deepEqual(reads.filter(n=>["worklog","learning","peers"].includes(n)),["peers"]);
});

test("Work intent · leaving cancels an open request even on a late roster response",async t=>{
  const page=await portal(t),{p,open,reads}=page,gate=coldWork(page);
  await open("/#activity");
  await p.click("#task-directory>summary");await p.waitForSelector("#task-directory[aria-busy]");
  await p.click("[data-view=team]");await p.waitForURL("**/#team");
  gate.team();gate.finish();
  await p.waitForSelector("#branches button");
  await p.click("[data-view=activity]");await p.waitForSelector("#activity:not([aria-busy])");
  await p.waitForSelector("#directory-work .task-page");
  assert.equal(reads.filter(op=>op==="worklog").length,1);
  assert.ok(await p.locator("#task-directory").evaluate(el=>el.open));
});

for(const width of [320,390,1180])test("Work intent · active counts and first decision keep their place at "+width,async t=>{
  const page=await portal(t,{width}),{p,open}=page,gate=coldWork(page);
  await open("/#activity");
  const measure=()=>p.evaluate(()=>["#members","#working","#initiatives-title","#work-tools-heading"].map(q=>{
    const {x,y}=document.querySelector(q).getBoundingClientRect();
    return [Math.round(x),Math.round(y)];
  }));
  const before=await measure();
  gate.team();gate.finish([{category:"Decision",id:11,revision:12,title:"Check the release build",
    question:"Can we release the build?",recommendation:"Wait for review.",lead_id:"eng",updated_at:now,status:"needs_decision"}]);
  await p.waitForSelector("#initiatives .initiative");
  assert.equal(await p.textContent("#working-label"),"Working now");
  assert.deepEqual(await measure(),before);
});

for(const width of [320,390,1180])for(const cold of [false,true])
  test("Work shell · slow "+(cold?"direct visit":"navigation")+" at "+width,async t=>{
    const {p,open,user,handlers,reads,posts}=await portal(t,{width}),base=handlers.snapshot;
    Object.assign(user,{briefing:true,community:true,conversations:true});
    const board={retired:[],items:[{category:"Decision",id:11,revision:12,title:"Check the release build",
      question:"Can we release the build?",recommendation:"Wait for review.",lead_id:"eng",updated_at:now,status:"needs_decision"}],
      threads:[{thread:"dm:eng",title:"Build review",preview:"I tested Android",created_at:now-40}]};
    const snapshot=()=>({...base(),inbox:{unread:0,latest:[]}});
    handlers.snapshot=snapshot;
    if(!cold)await open();
    const team=Promise.withResolvers(),work=Promise.withResolvers(),community=Promise.withResolvers();
    handlers.snapshot=()=>team.promise;
    handlers.briefing=()=>work.promise;
    handlers.community=()=>community.promise;
    if(cold)await open("/#activity");else{await p.click("[data-view=activity]");await p.waitForSelector("#directory-work .task-page");}
    const positions=()=>p.evaluate(()=>["task-directory","experiments","peers","initiatives-title"].map(id=>{
      const {top,height}=document.getElementById(id).getBoundingClientRect();
      return height?top+scrollY:null;
    }));
    const footprint=()=>p.evaluate(()=>({
      left:["[data-view=activity]","#work-tools-heading"].map(q=>Math.round(document.querySelector(q).getBoundingClientRect().left)),
      panels:Array.from(document.querySelectorAll("#briefing > .panel"),el=>Math.round(el.getBoundingClientRect().height))
    }));
    await p.waitForSelector('#activity[aria-busy=true]');
    const pending=await positions(),shape=await footprint();
    assert.ok(pending.every(Number.isFinite));
    for(const id of ["#open-knowledge","#show-chats","#open-inbox"])assert.equal(await p.isVisible(id),!cold);
    if(!cold)await p.focus("#task-directory summary");
    assert.equal(await p.textContent("#sync"),"Loading work…");
    await p.clock.fastForward(1500);
    team.resolve(snapshot());
    await p.clock.fastForward(1500);
    assert.equal(await p.textContent("#sync"),"Still loading…");
    assert.ok(await p.isVisible('#activity[aria-busy=true]'));
    assert.equal(await p.locator("#activity .empty").count(),0);
    assert.deepEqual(await positions(),pending);
    work.resolve(board);await p.waitForSelector("#initiatives article");
    const ready=await positions();
    assert.ok(ready.every((y,i)=>Math.abs(y-pending[i])<3),JSON.stringify({pending,ready}));
    assert.deepEqual((await footprint()).left,shape.left);
    for(const id of ["#open-knowledge","#show-chats","#open-inbox"])assert.ok(await p.isVisible(id));
    assert.ok(!await p.isVisible("#community"));
    community.resolve({owner:true,can_invite:true,projects:[],now});
    await p.waitForSelector("#community");
    assert.deepEqual(await positions(),ready);
    if(!cold)assert.ok(await p.evaluate(()=>document.activeElement.matches("#task-directory summary")));
    assert.equal(reads.filter(op=>op==="briefing").length,1);
    assert.equal(reads.filter(op=>op==="community").length,1);
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth),0);
    assert.ok(await p.isVisible("#initiatives article"));
    assert.equal(await p.locator("#activity #conversations").count(),0);
    await p.click("[data-view=team]");await p.waitForSelector("#team");
    const clear=Promise.withResolvers();
    handlers.briefing=()=>clear.promise;
    await p.click("[data-view=activity]");await p.waitForSelector('#activity[aria-busy=true]');
    await p.waitForSelector("#directory-work .task-page");
    if(cold){await p.click("#task-directory summary");await p.waitForSelector("#task-directory:not([open])");}
    assert.doesNotMatch(await p.textContent("#activity"),/tested Android|Check the release build|Team chats will appear/);
    clear.resolve({retired:[],items:[],threads:[]});
    await p.waitForSelector("#initiatives .empty");
    assert.deepEqual(await positions(),ready);
    assert.deepEqual(await footprint(),shape);
    assert.equal(reads.filter(op=>op==="briefing").length,2);
    assert.deepEqual(posts,[]);
  });

test("Work shell · a delayed viewer snapshot never exposes owner tools",async t=>{
  const {p,open,handlers,user,reads}=await portal(t,{width:390,role:"viewer"});
  const delayed=Promise.withResolvers(),snapshot=handlers.snapshot();
  Object.assign(user,{briefing:true,conversations:true});
  handlers.snapshot=()=>delayed.promise;
  const visible=()=>p.locator("#briefing:visible,#task-directory:visible,#peers:visible,#experiments:visible,#open-knowledge:visible").count();
  await open("/#activity");
  assert.equal(await visible(),0);
  assert.ok(await p.isVisible("#shared-activity"));
  delayed.resolve(snapshot);
  await p.waitForSelector("#timeline > *");
  assert.equal(await visible(),0);
  assert.ok(!reads.includes("briefing"));
});

test("Work shell · polling preserves the focused conversation when the list changes",async t=>{
  const {p,open,user,handlers}=await portal(t,{width:320});
  await p.setViewportSize({width:320,height:480});
  Object.assign(user,{briefing:true,conversations:true});
  const first={thread:"dm:eng",title:"Release notes",preview:"Review",created_at:now-10};
  const next={thread:"dm:dev-1",title:"Design",preview:"Ready",created_at:now};
  const filler=Array.from({length:4},(_,i)=>({thread:"group:"+(i+1),title:"Long conversation "+i,preview:"Review work",created_at:now-3-i}));
  let threads=[...filler.slice(0,3),first,filler[3]];
  handlers.briefing=()=>({items:[],retired:[],threads});
  await open("/#activity");await enterHistory(p);await p.waitForSelector("#conversations button");
  const row=p.locator("#conversations button").filter({hasText:"Release notes"});
  await row.evaluate(el=>{el.scrollIntoView({block:"center"});el.focus({preventScroll:true});});
  const pos=()=>row.evaluate(el=>[document.activeElement===el,Math.round(el.getBoundingClientRect().top)]);
  const before=await pos();
  assert.equal(before[0],true);
  threads=[next,...filler.slice(0,3),first,filler[3]];
  await p.clock.fastForward(5200);
  await p.waitForSelector("#conversations button:nth-child(6)");
  const after=await pos();
  assert.equal(after[0],true);
  // Scroll offsets are quantized to device pixels; preserve the reading
  // position to within one rounded CSS pixel after the row moves.
  assert.ok(Math.abs(after[1]-before[1])<=1,JSON.stringify({before,after}));
  assert.ok(await row.evaluate(el=>{const r=el.getBoundingClientRect(),d=document.getElementById("chat-history").getBoundingClientRect();return r.top>=d.top&&r.bottom<=d.bottom;}));
  assert.ok(!await p.isVisible('#activity[aria-busy=true]'));
});

test("Chats history · first signed list does not move the underlying Work page",async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width:390});
  Object.assign(user,{briefing:true,conversations:true});
  await open();
  const origin=new URL(p.url()).hash;
  const pending=Promise.withResolvers();handlers.briefing=()=>pending.promise;
  await enterHistory(p);
  const top=()=>p.locator("#work-history-title").evaluate(el=>el.getBoundingClientRect().top);
  const before=await top();assert.ok(before>0&&before<760);
  pending.resolve({retired:[],items:[{category:"Decision",id:1,revision:5,
    title:"Check the release build",question:"Can we release the build?",recommendation:"Wait for review.",
    lead_id:"eng",updated_at:now,status:"needs_decision"}],threads:[{thread:"dm:eng",preview:"I tested Android",created_at:now-40}]});
  await p.waitForSelector("#conversations button");
  assert.ok(Math.abs((await top())-before)<2);
  assert.equal(new URL(p.url()).hash,origin);
  assert.ok(await p.isVisible("#team"));
  assert.equal(await p.locator("#activity #conversations").count(),0);
  assert.deepEqual(posts,[]);
});

test("Chat opening · a verified return and warm switch need one session, then polling follows the new DM",async t=>{
  const {p,open,user,handlers,reads,posts,rail}=await chatDesk(t,390);
  user.voice=true;
  const required=()=>reads.filter(op=>["messages","session","snapshot"].includes(op));
  await open("/#member=coordinator");
  await p.waitForSelector("#messages:has-text('Hello from coordinator')");
  await rail();await p.click("#rail-dms [data-thread='dm:eng']");
  await p.waitForSelector("#messages:has-text('Hello from eng')");
  assert.deepEqual(required(),["session","snapshot","messages","messages"]);
  handlers.messages=member=>({member,items:[{id:79,member_id:member,body:"Update from "+member,created_at:now}]});
  await p.fill("#draft","Keep this draft");await p.clock.fastForward(12500);
  await p.waitForSelector("#messages:has-text('Update from eng')");
  assert.equal(await p.inputValue("#draft"),"Keep this draft");
  assert.deepEqual(posts,[]);
});

test("Chat opening · a busy socket leaves HTTP history cancelable on switch",async t=>{
  const {p,open,user,handlers,ready,requests,reads,posts}=await streamPortal(t,{width:390});
  user.conversations=true;
  handlers.conversations=()=>({recent:[],channels:[]});
  const dashboard=Promise.withResolvers(),first=Promise.withResolvers(),snapshot=handlers.snapshot;
  await open();
  handlers.snapshot=()=>dashboard.promise;
  handlers.messages=member=>member==="coordinator"?first.promise:{member,items:[
    {id:43,member_id:member,body:"Current DM",created_at:now}]};
  await ready();
  const started=p.waitForRequest(r=>r.url().includes("op=messages&member=coordinator"));
  await p.click("#ask-aster");const old=await started;
  const aborted=p.waitForEvent("requestfailed",request=>request===old);
  await p.click("#rail-toggle");await p.click("#rail-dms [data-thread='dm:eng']");
  first.resolve({member:"coordinator",items:[]});await aborted;
  await p.waitForSelector("#messages:has-text('Current DM')");
  assert.equal(requests("messages").length,0);
  dashboard.resolve(snapshot());
  assert.equal(reads.filter(op=>op==="messages").length,2);
  assert.equal(await p.textContent("#person"),"Sam");
  assert.deepEqual(posts,[]);
});

for(const expired of [false,true])test("Chat opening · outstanding history respects "+(expired?"expiry":"a new viewer session"),async t=>{
  const {p,open,user,handlers}=await chatDesk(t,1180);
  const first=Promise.withResolvers(),later=Promise.withResolvers(),shown=[];
  if(expired)user.expires_at=now+3;
  handlers.messages=()=>first.promise;
  await open();
  await p.exposeFunction("recordLateChat",()=>shown.push(true));
  await p.evaluate(()=>{
    const log=document.getElementById("messages");
    new MutationObserver(()=>{if(log.querySelector("[data-message='88']"))window.recordLateChat();})
      .observe(log,{subtree:true,childList:true});
  });
  const started=p.waitForRequest(r=>r.url().includes("op=messages"));
  await p.click("#ask-aster");await started;
  handlers.messages=()=>later.promise;
  handlers.session=()=>expired?{status:401,error:"Expired."}:{...user,role:"viewer",conversations:false};
  try{
    await p.clock.fastForward(expired?3200:12500);
    if(!expired)await p.waitForSelector("#account:has-text('viewer')");
    first.resolve({member:"coordinator",items:[{id:88,member_id:"coordinator",body:"Earlier private reply",created_at:now}]});
    if(expired)await p.waitForSelector("#google button");
    assert.ok(await p.isHidden("#detail")&&await p.isHidden("#show-chats"));
    assert.deepEqual(shown,[]);
  }finally{
    first.resolve({member:"coordinator",items:[]});later.resolve({status:403,error:"Not allowed."});
  }
});

for(const width of [320,390,1180])test("Settings · shared permission and resource headings align at "+width,async t=>{
  const {p,open,handlers,config,posts}=await portal(t,{width});
  Object.assign(config,independentConfig,{founder_pending:false});
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>({...snapshot(),members:[{...snapshot().members[0],independent:true}],cases:[],activity:[]});
  await open("/#settings");
  await p.waitForSelector("#permissions>summary");
  const headings=await p.locator("#access-resources>.settings-disclosure:visible").evaluateAll(cards=>cards.map(card=>{
    const summary=card.querySelector("summary"),style=getComputedStyle(summary);
    const {x,y,width,height}=summary.getBoundingClientRect();
    const first=document.createRange();
    first.selectNodeContents(summary.firstChild);
    const label=first.getBoundingClientRect();
    return {x,width,height,inset:y-card.getBoundingClientRect().y,labelX:label.x,
      font:[style.fontFamily,style.fontSize,style.fontWeight,style.lineHeight],space:getComputedStyle(card).marginTop,
      panel:card.getBoundingClientRect().height};
  }));
  assert.equal(headings.length,2);
  assert.ok(headings.every(heading=>heading.height>=44));
  // Optional metadata may wrap on a phone; the two disclosure titles
  // retain the same inset, width, typography and touch target.
  const {height:resourceHeight,panel:resourcePanel,...resource}=headings[0];
  const {height:permissionHeight,panel:permissionPanel,...permission}=headings[1];
  assert.deepEqual(resource,permission);
  assert.equal(resourcePanel-resourceHeight,permissionPanel-permissionHeight);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Slow reads · show progress only on the pending conversation at "+width,async t=>{
  const {p,open,handlers,rail,posts}=await chatDesk(t,width);
  const first=Promise.withResolvers(),second=Promise.withResolvers();
  handlers.messages=member=>member==="coordinator"?first.promise:second.promise;
  await pauseBeforeOpen(p,3);
  await open();await p.click("#ask-aster");await p.waitForSelector("#messages .chat-loading");
  await p.clock.fastForward(1900);
  assert.equal(await p.locator("#messages .still-loading,#messages .empty").count(),0);
  await p.clock.fastForward(101);
  await p.waitForSelector("#messages .still-loading");
  const pos=async()=>p.locator("#draft").boundingBox();
  const start=await pos();
  await rail();await p.click("#rail-dms [data-thread='dm:eng']");
  await p.waitForSelector("#person:has-text('Sam')");
  assert.equal(await p.locator("#messages .still-loading").count(),0);
  first.resolve({member:"coordinator",items:[]});
  await p.fill("#draft","Keep these edits.");
  await p.clock.fastForward(2001);
  await p.waitForSelector("#messages .still-loading");
  second.resolve({member:"eng",items:[]});
  await p.waitForSelector("#messages .empty");
  assert.equal(await p.locator("#messages .still-loading").count(),0);
  assert.equal(await p.inputValue("#draft"),"Keep these edits.");
  assert.ok(Math.abs((await pos()).y-start.y)<2);
  assert.ok(await p.locator("#draft:focus").count());
  assert.deepEqual(posts,[]);
});

test("Slow reads · retry a failed read in place without touching the draft",async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,390);
  const messages=handlers.messages;
  handlers.messages=()=>({status:503,error:"Unavailable"});
  await open();await p.click("#ask-aster");
  await p.waitForSelector("#messages .read-retry button");
  await p.fill("#draft","Keep the amount at 1500.");
  handlers.messages=messages;
  await p.click("#messages .read-retry button");
  await p.waitForSelector("#messages article");
  assert.equal(await p.inputValue("#draft"),"Keep the amount at 1500.");
  assert.equal(await p.locator("#messages .chat-loading").count(),0);
  assert.deepEqual(posts,[]);
});

test("Slow reads · Work draws headings first and changes status at two seconds",async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,320);
  const result=Promise.withResolvers(),briefing=handlers.briefing;
  handlers.briefing=()=>result.promise;
  await pauseBeforeOpen(p,3);
  await open("/#activity");
  await p.waitForSelector("#initiatives-title");
  const top=async()=>(await p.locator("#initiatives-title").boundingBox()).y;
  const initial=await top();
  await p.clock.fastForward(1900);
  assert.equal(await p.locator("#sync .still-loading").count(),0);
  await p.clock.fastForward(101);
  await p.waitForSelector("#sync .still-loading");
  assert.equal(await top(),initial);
  result.resolve(briefing());await p.waitForSelector("#activity:not([aria-busy])");
  assert.equal(await p.locator("#sync .still-loading").count(),0);
  assert.ok(Math.abs((await top())-initial)<3);
  assert.deepEqual(posts,[]);
});

test("Work opening · first view draws while a previous socket refresh is still in flight",async t=>{
  const {p,open,handlers,user,ready,requests,posts}=await streamPortal(t,{width:390});
  user.briefing=user.conversations=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  await open();
  const earlier=Promise.withResolvers(),snapshot=handlers.snapshot;
  try{
    handlers.snapshot=()=>earlier.promise;
    await ready();
    handlers.snapshot=snapshot;
    await p.click("[data-view=activity]");
    await p.waitForSelector("#initiatives .empty");
    assert.equal(requests("snapshot").length,1);
    assert.equal(await p.locator("#activity #conversations").count(),0);
    assert.deepEqual(posts,[]);
  }finally{earlier.resolve(snapshot());}
});

test("Work opening · failed reads replace progress with a retry, returning to current results",async t=>{
  const {p,open,handlers}=await chatDesk(t,390);
  const base=handlers.briefing;
  handlers.briefing=()=>({status:503,error:"Unavailable"});
  await open();
  await p.click("[data-view=activity]");
  await p.waitForSelector("#alert button");
  assert.equal(await p.locator("#sync .still-loading").count(),0);
  handlers.briefing=base;
  await p.click("#alert button");
  await p.waitForSelector("#activity:not([aria-busy])");
  assert.ok(await p.isHidden("#alert"));
  assert.equal(await p.locator("#activity[aria-busy]").count(),0);
});

for(const width of [320,1180])test("Slow operations · a delayed DM receipt belongs only to the first draft at "+width,async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,width);
  const sent=Promise.withResolvers(),delivery=Promise.withResolvers();
  handlers.message=()=>{sent.resolve();return delivery.promise;};
  await pauseBeforeOpen(p,3);
  await open();await p.click("#ask-aster");await p.waitForSelector("#messages article");
  await p.fill("#draft","Check the build.");await p.press("#draft","Enter");await sent.promise;
  await p.fill("#draft","Do not ship it.");
  await p.clock.fastForward(1900);
  assert.equal(await p.locator("#receipt .still-loading").count(),0);
  await p.clock.fastForward(101);
  await p.waitForSelector("#receipt .still-loading:has-text('Still sending')");
  assert.equal(await p.inputValue("#draft"),"Do not ship it.");
  assert.ok(await p.locator("#post").isDisabled());
  delivery.resolve({event_id:79});await p.waitForSelector("#post:enabled");
  await p.clock.fastForward(2100);
  assert.equal(await p.locator("#receipt .still-loading").count(),0);
  assert.equal(await p.inputValue("#draft"),"Do not ship it.");
  assert.deepEqual(posts.filter(r=>r.op==="message").map(r=>r.body.body),["Check the build."]);
});

test("Slow operations · a thread read and its send have independent feedback",async t=>{
  const {p,handlers,posts,enter}=await channelFixture(t,320);
  const read=handlers.conversation,save=handlers["group-message"];
  const loading=Promise.withResolvers(),saving=Promise.withResolvers();
  handlers.conversation=async(...args)=>{
    if(args[3].has("root"))await loading.promise;
    return read(...args);
  };
  handlers["group-message"]=async body=>{await saving.promise;return save(body);};
  await pauseBeforeOpen(p,3);
  await enter();await p.fill("#draft","Separate thought");await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-status:has-text('Loading thread')");
  await p.clock.fastForward(2001);
  await p.waitForSelector(".discussion-status .still-loading:has-text('thread')");
  loading.resolve();await p.waitForSelector(".discussion-root");
  assert.equal(await p.locator(".discussion-status .still-loading").count(),0);
  await p.fill("#discussion-draft","Try both clients");await p.click("#discussion-send");
  await p.waitForSelector(".discussion-status:has-text('Sending')");
  await p.clock.fastForward(2001);
  await p.waitForSelector(".discussion-status .still-loading:has-text('sending')");
  saving.resolve();await p.waitForSelector(".discussion-list [data-message='13']");
  assert.equal(await p.locator(".discussion-status .still-loading").count(),0);
  assert.equal(await p.inputValue("#draft"),"Separate thought");
  assert.deepEqual(posts.filter(r=>r.op==="group-message").map(r=>r.body.reply_to),[4]);
});

test("Slow operations · closing peer work retires its indicator and result",async t=>{
  const {p,open,posts,handlers}=await portal(t,{width:320});
  const load=Promise.withResolvers(),began=Promise.withResolvers();
  handlers.peers=()=>{began.resolve();return load.promise;};
  await pauseBeforeOpen(p,3);
  await open("/#activity");await p.waitForSelector("#activity:not([aria-busy])");
  await p.click("#peers > summary");await began.promise;
  await p.clock.fastForward(2001);await p.waitForSelector("#peer-status .still-loading");
  await p.click("#peers > summary");
  await p.waitForSelector("#peer-status .still-loading",{state:"detached"});
  load.resolve(peerPage());await p.clock.fastForward(2200);
  assert.equal(await p.textContent("#peer-records"),"");
  assert.equal(await p.locator("#peer-status .still-loading").count(),0);
  assert.deepEqual(posts,[]);
});

async function heldRead(p,target){
  await p.waitForSelector(target+":has-text('…')");
  await p.clock.fastForward(1999);
  assert.equal(await p.locator(target+" .still-loading").count(),0);
  await p.clock.fastForward(1);
  const hint=p.locator(target+" .still-loading");
  assert.ok(await hint.evaluate(el=>{
    const {x,y,width,height}=el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(x+width/2,y+height/2));
  }),target);
  assert.equal(await hint.getAttribute("role"),"status");
}

test("Slow reads · Knowledge detail, inline evidence and a cancelled source keep the draft",async t=>{
  const {p,handlers,row,item,posts}=await libraryDesk(t,320);
  await p.setViewportSize({width:320,height:340});
  await pauseAfterSetup(p);
  await p.fill("#draft","Keep this note");await p.click("#top-knowledge");await row.waitFor();
  const evidence=Promise.withResolvers(),source=Promise.withResolvers(),record=Promise.withResolvers();
  handlers.knowledge=()=>evidence.promise;
  await row.getByRole("button",{name:"Evidence",exact:true}).click();
  await heldRead(p,".kb-inline");
  evidence.resolve({item});await row.getByText("Restored the original balance.").waitFor();
  handlers.knowledge=()=>source.promise;
  await row.getByRole("button",{name:"Source",exact:true}).click();
  await heldRead(p,".kb-inline");
  handlers.knowledge=()=>record.promise;
  await row.locator(".kb-card").click();source.resolve({item});
  await heldRead(p,"#knowledge-detail");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"knowledge-detail");
  record.resolve({item});await p.waitForSelector("#knowledge-detail h3");
  assert.equal(await p.locator("#knowledge .still-loading").count(),0);
  await p.click("#knowledge-close");
  assert.equal(await p.inputValue("#draft"),"Keep this note");assert.deepEqual(posts,[]);
});

test("Slow reads · switching away from a held file does not disturb the links tab",async t=>{
  const {p,handlers,kept,posts}=await taskChat(t,320);
  await pauseAfterSetup(p);
  const files=handlers.thread_files,first=Promise.withResolvers(),work=Promise.withResolvers();
  handlers.thread_files=async(...args)=>{
    const page=files(...args);
    if(page.category==="media")await first.promise;
    return page;
  };
  handlers.briefing=()=>work.promise;
  await p.click("#open-shared");await heldRead(p,".shelf-status");
  await p.click(".shelf-tab[data-category=files]");await p.waitForSelector(".shelf-work summary");
  first.resolve();await p.click(".shelf-work summary");await heldRead(p,".shelf-work");
  await p.click(".shelf-tab[data-category=links]");await p.waitForSelector(".shelf-link");
  work.resolve({status:409,error:"Unavailable."});await p.clock.fastForward(2200);
  assert.equal(await p.locator("#side-shared .still-loading,#side-shared .shelf-work").count(),0);
  assert.ok(await p.isVisible(".shelf-link"));await kept();assert.deepEqual(posts,[]);
});

test("Slow reads · a failed recording keeps its retry label",async t=>{
  const {p,handlers,kept}=await taskChat(t,320);
  await pauseAfterSetup(p);
  const audio=Promise.withResolvers();handlers.media=()=>audio.promise;
  await p.click("#open-shared");await p.click(".shelf-list .audio-file");
  await heldRead(p,".shelf-list .audio-file");
  audio.resolve({status:503,error:"Unavailable."});
  await p.waitForSelector(".audio-file:enabled:has-text('Try again')");
  await p.clock.fastForward(2100);
  assert.equal(await p.locator(".audio-file").textContent(),"Try again");await kept();
});

test("Slow reads · an inline file opens immediately after a dismissed request",async t=>{
  const {p,handlers,open,posts}=await portal(t,{width:320});
  const work={id:4,version:2,title:"Test report"},first=Promise.withResolvers();
  handlers.messages=member=>({member,items:[{id:8,member_id:member,body:"Review this.",created_at:now,work}]});
  handlers.briefing=()=>first.promise;
  await pauseBeforeOpen(p,3);
  await open();await p.click("#branches button");
  const toggle=p.locator("#messages summary");
  await toggle.click();await heldRead(p,"#messages .trace");
  await toggle.click();await p.waitForSelector("#messages .trace .still-loading",{state:"detached"});
  handlers.briefing=()=>({message_id:8,work:{...work,body:"Both passed."}});
  await toggle.click();await p.waitForSelector("#messages .trace .answer");
  first.resolve({status:409,error:"Obsolete."});await p.clock.fastForward(2200);
  assert.equal(await p.textContent("#messages .trace .answer"),"Both passed.");
  assert.equal(await p.locator("#messages .still-loading").count(),0);assert.deepEqual(posts,[]);
});

for(const width of [320,390])for(const spot of ["initiative","top"])
  test("Work scroll · keep the "+spot+" position with pending decisions at "+width,async t=>{
    const {p,open,user,handlers}=await portal(t,{width});
    await p.setViewportSize({width,height:width===320?568:844});
    const pending=Promise.withResolvers();
    Object.assign(user,{briefing:true,conversations:true});
    handlers.briefing=()=>pending.promise;
    await open();await p.click("[data-view=activity]");
    await p.waitForSelector('#activity[aria-busy=true]');
    if(spot!=="top")await p.evaluate(offset=>scrollTo(0,document.documentElement.scrollHeight-innerHeight-offset),
      spot==="history"?60:180);
    const anchor=p.locator("#initiatives-title");
    const y=()=>anchor.evaluate(el=>el.getBoundingClientRect().top);
    const before=await y();
    if(spot!=="top")assert.ok(await anchor.evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight));
    pending.resolve({retired:[],items:Array.from({length:6},(_,i)=>({category:"Decision",id:i+1,revision:5,
      title:"Check the release build",question:"Can we release the build?",recommendation:"Wait for review.",
      lead_id:"eng",updated_at:now,status:"needs_decision"})),threads:[{thread:"dm:eng",preview:"Ready",created_at:now}]});
    await p.waitForSelector("#initiatives article");
    assert.ok(Math.abs(await y()-before)<2);
    if(spot==="top")assert.equal(await p.evaluate(()=>scrollY),0);
  });

for(const failure of [false,true])test("Work scroll · initial task index preserves the reader on a short phone "+(failure?"after error":"after success"),async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width:320});
  await p.setViewportSize({width:320,height:568});
  Object.assign(user,{briefing:true,conversations:true});
  const page=Promise.withResolvers();
  handlers.worklog=()=>page.promise;
  handlers.briefing=()=>({items:[],retired:[],threads:[]});
  await open();await p.click("#workspace-work");await p.waitForSelector("#directory-work[aria-busy=true]");
  // A real reader can move before the first asynchronous list completes.
  await p.evaluate(()=>scrollTo(0,100));
  const before=await p.evaluate(()=>({y:scrollY,focus:document.activeElement.id}));
  assert.equal(before.y,100);
  page.resolve(failure?{status:503,error:"Unavailable"}:{now,member:"",items:[],before:0,names:{}});
  await p.waitForSelector("#directory-work:not([aria-busy])");
  assert.deepEqual(await p.evaluate(()=>({y:scrollY,focus:document.activeElement.id})),before);
  assert.equal(await p.locator("#directory-work button").getByText("Retry",{exact:true}).count(),failure?1:0);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Work return · an interrupted briefing resumes on close without a poll at "+width,async t=>{
  const {p,open,handlers,reads,posts}=await chatDesk(t,width);
  const first=Promise.withResolvers(),sent=Promise.withResolvers();
  const board=handlers.briefing;
  handlers.briefing=()=>{sent.resolve();return first.promise;};
  await pauseBeforeOpen(p,3);
  await open("/#activity");await sent.promise;
  await p.waitForSelector("#show-chats");
  assert.ok(await p.isVisible("#open-knowledge"));
  assert.ok(await p.isVisible("#activity[aria-busy]"));
  await p.click("#task-directory summary");await p.click("#directory-work .task-card");
  await p.click("#directory-work .task-conversation");await p.click("#directory-work .task-open");
  await p.waitForSelector("#messages [data-message='44']");
  handlers.briefing=board;
  await p.click("#close");
  await p.waitForSelector("#activity:not([aria-busy])");
  first.resolve({items:[],threads:[],retired:[]});
  await p.clock.fastForward(500);
  assert.equal(reads.filter(op=>op==="briefing").length,2);
  assert.equal(await p.locator("#activity #conversations").count(),0);
  assert.equal(await p.locator("#activity[aria-busy]").count(),0);
  assert.ok(await p.isVisible("#open-knowledge"));
  assert.deepEqual(posts,[]);
});

for(const close of ["button","Escape"])test("Work return · follow the same row after a history refresh and "+close,async t=>{
  const {p,open,handlers,posts,reads}=await chatDesk(t,390);
  const row='#conversations [data-thread="dm:eng"]';
  const board={items:[],retired:[],threads:[{thread:"dm:eng",preview:"Original",created_at:now-1}]};
  handlers.briefing=()=>board;
  await pauseBeforeOpen(p,3);
  await open("/#activity");await enterHistory(p);await p.waitForSelector(row);
  const top=()=>p.locator("#task-directory").evaluate(el=>el.getBoundingClientRect().top+scrollY);
  const before=await top();
  await p.focus(row);await p.keyboard.press("Enter");await p.waitForSelector("#messages article");
  board.threads.unshift({thread:"dm:coordinator",preview:"Just arrived",created_at:now});
  const refreshed=Promise.withResolvers(),stamp=await p.textContent("#sync");
  handlers.briefing=()=>{refreshed.resolve();return board;};
  await p.clock.fastForward(6000);await refreshed.promise;
  await p.waitForFunction(before=>document.getElementById("sync").textContent!==before,stamp);
  const count=reads.filter(op=>op==="briefing").length;
  if(close==="button")await p.click("#close");else await p.keyboard.press("Escape");
  await p.waitForSelector("#chat-history[open] "+row+":focus");
  assert.ok(await p.locator(row).evaluate(el=>document.activeElement===el));
  assert.ok(await p.isVisible("#open-knowledge"));
  assert.equal(await top(),before);
  assert.equal(reads.filter(op=>op==="briefing").length,count+1);
  assert.deepEqual(posts,[]);
});

for(const mode of ["independent","empty","managed"])test("Settings ordering · inventory first, "+mode,async t=>{
  const {p,open,config,handlers,reads,posts}=await portal(t,{width:320});
  const prefs=Promise.withResolvers(),managed=mode==="managed";
  if(!managed)Object.assign(config,independentConfig,{founder_pending:false});
  handlers.settings=()=>prefs.promise;
  handlers.resources=()=>({servers:{sequencer:{},explorer:{},faucet:{}},
    providers:{clore:{},runpod:{},agentmail:{},botsinbox:{}},public:{posts:[],questions:[],
      accounts:mode==="independent"?[projectAccount({provider:"reddit",state:"ready",subreddit:"sample"})]:[]}});
  await open();await p.click("#prefs");await p.click("#resources > summary");
  await p.waitForSelector("#resource-body");
  // The authorized owner inventory can show existing history independently
  // of preferences order. An empty or legacy hosted config adds no forms.
  assert.equal(await p.isVisible("#project-accounts"),mode==="independent");
  assert.equal(await p.locator("#project-enable").count(),0);
  prefs.resolve(config);await p.waitForSelector("#settings[data-ready]");
  if(mode!=="independent")assert.ok(await p.isHidden("#project-accounts"));
  else{
    await p.click("#project-accounts > summary");
    assert.equal(await p.locator("#project-enable").count(),0);
    if(!managed){
      assert.match(await p.innerText("#project-current"),/reddit:42/);
      assert.ok(await p.isVisible("#project-remove"));
      for(const selector of ["#project-accounts > summary","#project-remove","#project-permissions","#project-totals > summary"])
        assert.ok((await p.locator(selector).boundingBox()).height>=44,selector);
    }
  }
  assert.equal(reads.filter(r=>r==="resources").length,1);
  assert.deepEqual(posts,[]);
});

test("Work return · expire an already visible DM while the briefing is still pending",async t=>{
  const {p,open,handlers,user,aster,posts}=await chatDesk(t,390);
  const first=Promise.withResolvers();
  await pauseBeforeOpen(p,2);
  user.expires_at=now+6;
  handlers.briefing=()=>first.promise;
  try{
    await open("/#activity");await p.click("#show-chats");await p.click(aster);
    await p.waitForSelector("#messages article");
    await p.clock.fastForward(4100);
    await p.waitForSelector("#google button");
    assert.equal(await p.locator("#workspace,#messages").count(),0);
    assert.deepEqual(posts,[{op:"nonce",body:{}}]);
  }finally{first.resolve({retired:[],items:[],threads:[]});}
});

for(const renewal of [true,false])test("Work return · accept a "+(renewal?"renewed":"shorter")+" session while loading",async t=>{
  const {p,open,handlers,user,posts}=await chatDesk(t,390);
  const pending=Promise.withResolvers();
  await pauseBeforeOpen(p,2);
  user.expires_at=now+(renewal?6:14);
  await open();
  user.expires_at=now+(renewal?14:6);
  handlers.briefing=()=>pending.promise;
  const auth=p.waitForResponse(r=>r.url().includes("op=session"));
  try{
    await p.click('[data-view="activity"]');await (await auth).finished();
    await p.click("#show-chats");await p.click('#rail-dms [data-thread="dm:eng"]');
    await p.waitForSelector("#messages article");
    await p.clock.fastForward(4100);
    if(renewal){
      assert.ok(await p.isVisible("#messages article"));
      await p.clock.fastForward(8100);
    }
    await p.waitForSelector("#google button");
    assert.deepEqual(posts,[{op:"nonce",body:{}}]);
  }finally{pending.resolve({retired:[],items:[],threads:[]});}
});

test("Work return · keep the fallback filter and its focus outline onscreen after a reorder",async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,320);
  await p.setViewportSize({width:320,height:568});
  await pauseBeforeOpen(p,2);
  const threads=Array.from({length:5},(_,i)=>({thread:"group:"+(i+1),title:"Team "+i,created_at:now-i}));
  threads.push({thread:"dm:eng",preview:"Earlier",created_at:now-6});
  handlers.briefing=()=>({retired:[],items:[],threads});
  await open("/#activity");
  await enterHistory(p);await p.locator('#conversations [data-thread="dm:eng"]').press("Enter");
  await p.waitForSelector("#messages article");
  threads.unshift({thread:"dm:coordinator",preview:"Just in",created_at:now});
  await p.clock.fastForward(5100);
  await p.locator("#close").press("Enter");
  await p.waitForSelector('#conversations [data-thread="dm:coordinator"]',{state:"attached"});
  const filter=p.locator("#chat-filter [aria-pressed=true]");
  await filter.waitFor();
  assert.ok(await filter.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return el===document.activeElement&&r.top>=5&&r.bottom<=innerHeight-5;
  }));
  assert.deepEqual(posts,[]);
});

test("Owner chats · a hidden contact cannot intercept the next Escape",async t=>{
  const {p,start,aster,posts}=await chatDesk(t,390);
  await start();
  const target=await p.locator(aster).evaluate(b=>{
    b.focus();b.dispatchEvent(new MouseEvent("click",{bubbles:true,detail:1}));
    return document.activeElement.id;
  });
  assert.equal(target,"rail-toggle");
  await p.keyboard.press("Escape");
  await p.waitForSelector("#detail",{state:"hidden"});
  assert.deepEqual(posts,[]);
});

test("Owner composer · closing a pending send keeps the warning through a second chat",async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,390);
  const gate=Promise.withResolvers();
  handlers.message=body=>body.member_id==="coordinator"?gate.promise:{event_id:79};
  await open();await p.click("#ask-aster");await p.fill("#draft","First");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Sending')");
  let warning;
  p.once("dialog",d=>{warning=d.message();return d.accept();});
  await p.click("#close");assert.match(warning,/may still be delivered/);
  await p.click("#branches button");await p.waitForSelector("#messages:has-text('Hello from eng')");
  gate.resolve("drop");await p.waitForSelector("#post:enabled");
  await p.fill("#draft","Second");await p.press("#draft","Enter");
  await p.waitForFunction(()=>!document.getElementById("draft").value);
  await p.click("#close");
  await p.waitForSelector("#alert:has-text('Aster')");
  assert.deepEqual(posts.map(r=>[r.body.member_id,r.body.body]),[["coordinator","First"],["eng","Second"]]);
});

test("Live chat · delayed HTTP success cannot retire a renewed session or its draft",async t=>{
  const {p,open,user,handlers,reads,posts,until,ready}=await streamPortal(t,{width:390});
  await pauseBeforeOpen(p,2);
  user.expires_at=now+6;
  const original={...user},gate=Promise.withResolvers();
  await open();const link=await ready();
  await p.click("#branches button");await p.waitForSelector("#messages article");
  await p.fill("#draft","Check the review first.");
  const count=reads.filter(op=>op==="session").length;
  handlers.session=()=>gate.promise;
  await link.close(1011);
  await until(()=>reads.filter(op=>op==="session").length>count);
  handlers.session=()=>({...user,expires_at:now+20});
  handlers.messages=member=>({member,items:[{id:43,member_id:member,body:"Renewed",created_at:now}]});
  await p.clock.fastForward(900);await ready(1);await p.waitForSelector('#messages [data-message="43"]');
  await p.clock.fastForward(3300);
  const delayed=p.waitForResponse(r=>r.url().includes("op=session"));
  gate.resolve(original);await (await delayed).finished();
  await p.clock.fastForward(1200);
  assert.equal(await p.inputValue("#draft"),"Check the review first.");
  assert.ok(await p.isVisible('#messages [data-message="43"]'));
  assert.deepEqual(posts,[]);
  await p.clock.fastForward(13000);
  await p.waitForSelector("#google button");
});

test("Work return · a focused conversation rolling off the page leaves focus on its filter",async t=>{
  const {p,open,handlers}=await chatDesk(t,320);
  await p.setViewportSize({width:320,height:480});
  await pauseBeforeOpen(p,2);
  const threads=Array.from({length:6},(_,i)=>({thread:"group:"+(i+1),title:"Team "+i,created_at:now-i}));
  handlers.briefing=()=>({retired:[],items:[],threads});
  await open("/#activity");
  await enterHistory(p);await p.locator('#conversations [data-thread="group:6"]').focus();
  threads.unshift({thread:"dm:coordinator",preview:"New",created_at:now});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#chat-filter [aria-pressed=true]:focus");
  assert.ok(await p.locator("#chat-filter :focus").evaluate(el=>{
    const r=el.getBoundingClientRect();return r.top>=5&&r.bottom<=innerHeight-5;
  }));
});

for(const closed of [true,false])test("Owner composer · upload loss precedes any delivery with chat "+(closed?"closed":"open"),async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,390);
  handlers.snapshot().members[0].independent=true;
  const read=handlers.messages;
  handlers.messages=member=>({...read(member),media_previews:member==="coordinator"});
  const gate=Promise.withResolvers(),upload=Promise.withResolvers();
  handlers.upload=()=>{upload.resolve();return gate.promise;};
  await open();await p.click("#ask-aster");await p.waitForSelector("#messages article");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.fill("#draft","Check this photo");await p.click("#post");await upload.promise;
  if(closed){
    let prompt;
    p.once("dialog",d=>{prompt=d.message();return d.accept();});
    await p.click("#close");assert.match(prompt,/unsent draft/);
  }
  const failed=p.waitForEvent("requestfailed",{predicate:req=>req.url().endsWith("op=upload")});
  gate.resolve("drop");await failed;
  if(closed){
    // A closed composer correctly has no enabled send button. Reopening must
    // create a clean draft, never resume or publish the earlier upload.
    await p.waitForSelector("#detail",{state:"hidden"});
    assert.doesNotMatch(await p.textContent("#alert"),/confirm|Aster/);
    await p.click("#branches button");await p.waitForSelector("#messages article");
    assert.equal(await p.inputValue("#draft"),"");
    assert.ok(await p.isHidden("#attachments"));
    await p.fill("#draft","For the new recipient");
    assert.ok(await p.isEnabled("#post"));
  }else{
    await p.waitForSelector("#post:enabled",{state:"attached"});
    await p.waitForSelector('#receipt:has-text("Message not sent")');
    assert.equal(await p.inputValue("#draft"),"Check this photo");
    assert.ok(await p.isVisible(".thumb"));
  }
  assert.deepEqual(posts.map(r=>r.op),["upload"]);
});

test("Owner composer · a lost receipt is visible in a long Team directory without losing the current row",async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,390);
  const roster=handlers.snapshot().members,gate=Promise.withResolvers();
  for(let i=0;i<39;i++)roster.push({name:"Builder "+i,id:"staff-"+i,manager_id:"eng",sector:"engineering",role:"Developer"});
  handlers.message=body=>body.member_id==="coordinator"?gate.promise:{event_id:80};
  await open();await p.click("#ask-aster");await p.fill("#draft","First");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Sending')");
  p.once("dialog",d=>d.accept());await p.click("#close");
  await p.click("#team-people");
  const button=p.locator('#people button[data-member="staff-38"]');
  await button.click();await p.waitForSelector("#messages:has-text('Hello from staff-38')");
  gate.resolve("drop");await p.waitForSelector("#post:enabled");
  await p.fill("#draft","Second");await p.press("#draft","Enter");
  await p.waitForFunction(()=>!document.getElementById("draft").value);
  await p.click("#close");await p.waitForSelector("#alert:has-text('Aster')");
  for(const control of [button,p.locator("#alert")])assert.ok(await control.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return r.top>=0&&r.bottom<=innerHeight&&el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
  }));
  await p.click("#alert .dismiss-notice");assert.ok(await p.isHidden("#alert"));
  assert.deepEqual(posts.map(r=>r.body.body),["First","Second"]);
});

for(const changed of [false,true])test("Project accounts · a delayed disconnect "+(changed?"cannot replace a reopened account":"survives an unrelated settings outage"),async t=>{
  const {p,open,handlers,config,posts}=await portal(t,{width:390});
  await pauseBeforeOpen(p,2);
  Object.assign(config,independentConfig,{founder_pending:false});
  const reddit=projectAccount({provider:"reddit",state:"ready",account_id:"r43",subreddit:"sample"});
  const x=projectAccount({state:"ready",account_id:"701",revision:13});
  const data={accounts:[reddit,x],posts:[],questions:[]},receipt=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.resources=()=>({servers:{sequencer:{},explorer:{},faucet:{}},
    providers:{clore:{},runpod:{},agentmail:{},botsinbox:{}},public:data});
  handlers.public=()=>{started.resolve();return receipt.promise;};
  await open("/#settings");await p.click("#resources > summary");await p.click("#project-accounts > summary");
  await p.selectOption("#project-service","x");
  let prompt;
  p.once("dialog",d=>{prompt=d.message();return d.accept();});
  await p.click("#project-remove");await started.promise;
  // General settings are not authority for a pending historical receipt.
  handlers.settings=()=>({status:503,error:"Unavailable."});
  await p.clock.runFor(5150);
  assert.ok(await p.isVisible("#project-accounts"));
  assert.ok(await p.isDisabled("#project-remove"));
  assert.equal(await p.inputValue("#project-service"),"x");
  handlers.settings=()=>config;
  await p.clock.runFor(5150);
  if(changed){
    await p.click("#resources > summary");await p.waitForSelector("#resource-body",{state:"hidden"});
    await p.click("#resources > summary");await p.click("#project-accounts > summary");
    await p.selectOption("#project-service","reddit");
    assert.match(await p.innerText("#project-current"),/ready.*reddit:r43/);
  }
  assert.equal(await p.inputValue("#project-service"),changed?"reddit":"x");
  const reply=p.waitForResponse(r=>r.url().endsWith("op=public"));
  Object.assign(x,{state:"disconnected",revision:14});receipt.resolve(data);await reply;
  await p.waitForSelector("#project-service:enabled");
  assert.match(prompt,/x:701/);
  await p.waitForSelector("#project-current:has-text('"+(changed?"reddit:r43":"disconnected")+"')");
  assert.match(await p.innerText("#project-current"),changed?/ready.*reddit:r43/:/disconnected.*x:701/);
  assert.equal(await p.isVisible("#project-remove"),changed);
  if(!changed)await p.getByText(/Disconnected. Existing public posts/).waitFor();
  else assert.ok(await p.isHidden("#project-result"));
  assert.ok(await p.isHidden("#project-enable"));
  assert.deepEqual(posts,[{op:"public",body:{action:"remove",provider:"x",revision:13}}]);
});

test("Channel threads · switching warns about an unconfirmed reply even after it appears on refresh",async t=>{
  const {p,open,user,handlers,posts,state}=await channelFixture(t,1180);
  const gate=Promise.withResolvers(),started=Promise.withResolvers(),commit=handlers["group-message"];
  const target="#rail-dms [data-thread='dm:coordinator']";
  user.conversations=true;
  handlers.conversations=()=>({recent:["coordinator"],channels:[{id:4,title:state.group.title,updated_at:now}]});
  handlers.worklog=()=>({items:[],names:{},now});
  let saved;
  handlers["group-message"]=async body=>{
    if(saved)return saved;
    saved=commit(body);started.resolve();await gate.promise;return "drop";
  };
  await pauseBeforeOpen(p,7);
  await open();await p.click("#show-chats");await p.click("#rail-channels [data-thread='group:4']");
  await p.fill("#draft","Keep my channel draft");
  await p.click("#messages .thread-summary");await p.waitForSelector(".discussion-list [data-message='12']");
  await p.fill("#discussion-draft","Check the build");await p.click("#discussion-send");await started.promise;
  await p.click(target);assert.match(await p.textContent("#rail-notice"),/Finish the current operation/);
  gate.resolve();await p.waitForSelector("#discussion-send:enabled:has-text('Retry')");
  assert.doesNotMatch(await p.textContent("#rail-notice"),/Finish the current operation/);
  await p.clock.fastForward(8200);await p.waitForSelector(".discussion-list [data-message='13']");
  let warning;
  p.once("dialog",d=>{warning=d.message();return d.dismiss();});
  await p.click(target);
  assert.match(warning,/unconfirmed/i);assert.match(warning,/unsaved|draft/i);
  assert.equal(await p.inputValue("#draft"),"Keep my channel draft");
  assert.equal(await p.inputValue("#discussion-draft"),"Check the build");
  assert.equal(posts.length,1);
  await p.click("#discussion-send");await p.waitForSelector(".discussion-status:has-text('Reply saved')");
  assert.deepEqual(posts,[posts[0],posts[0]]);assert.equal(state.replies.length,4);
  assert.equal(await p.inputValue("#draft"),"Keep my channel draft");
});

test("Channel threads · a refused receipt check keeps the original timed-out reply ID",async t=>{
  const {p,enter,state,handlers,posts}=await channelFixture(t,390);
  const commit=handlers["group-message"];
  let saved;
  handlers["group-message"]=body=>{
    if(!saved){
      saved=commit(body);
      return {status:408,error:"Timed out."};
    }
    if(posts.length===2)return {status:403,error:"Check permissions."};
    return saved;
  };
  await enter();await p.click("#messages .thread-summary");
  await p.waitForSelector(".discussion-list [data-message='12']");
  await p.fill("#discussion-draft","I’ll check it.");await p.click("#discussion-send");
  const retry="#discussion-send:enabled:has-text('Retry')";
  await p.waitForSelector(retry);await p.clock.fastForward(6000);
  await p.waitForSelector(".discussion-list [data-message='13']");
  const denied=p.waitForResponse(r=>r.status()===403);
  await p.click(retry);await (await denied).finished();await p.waitForSelector(retry);
  assert.ok(await p.locator("#discussion-draft").evaluate(el=>el.readOnly));
  await p.click(retry);await p.waitForSelector(".discussion-status:has-text('Reply saved')");
  assert.deepEqual(posts,[posts[0],posts[0],posts[0]]);
  assert.equal(state.replies.length,4);
});

test("Delivery notices · a short outage cannot clear an unresolved send",async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,390);
  await pauseBeforeOpen(p,2);
  const gate=Promise.withResolvers(),snapshot=handlers.snapshot;
  handlers.message=()=>gate.promise;
  await open();await p.click("#ask-aster");await p.fill("#draft","First");
  await p.press("#draft","Enter");await p.waitForSelector("#receipt:has-text('Sending')");
  p.once("dialog",d=>d.accept());await p.click("#close");
  handlers.snapshot=()=>({status:503,error:"Offline"});
  gate.resolve("drop");
  await p.waitForSelector("#alert[data-offline] .dismiss-notice");
  assert.match(await p.innerText("#alert"),/Aster/);
  handlers.snapshot=snapshot;await p.clock.fastForward(5200);
  await p.waitForSelector("#alert:not([data-offline]) .dismiss-notice");
  assert.match(await p.innerText("#alert"),/Aster/);
  await p.click("#alert .dismiss-notice");assert.ok(await p.isHidden("#alert"));
  await p.clock.fastForward(5200);
  assert.ok(await p.isHidden("#alert"));assert.equal(posts.length,1);
});

test("Delivery notices · overlapping late failures keep both names and clear independently",async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,1180);
  await open();await p.click("#ask-aster");
  for(const [sender,next] of [["coordinator","eng"],["eng","dev-1"]]){
    const gate=Promise.withResolvers(),sent=Promise.withResolvers();
    handlers.message=()=>{sent.resolve();return gate.promise;};
    await p.fill("#draft","A question for "+sender);await p.press("#draft","Enter");
    await sent.promise;
    await p.fill("#draft","");await p.click("#profile-toggle");await p.click("#reports button");
    await p.waitForSelector("#messages:has-text('Hello from "+next+"')");
    gate.resolve(sender==="eng"?{status:409,error:"Refused."}:"drop");
    await p.waitForSelector("#post:enabled");
  }
  await p.click("#close");
  const notices=p.locator("#alert .delivery-notice");
  assert.equal(await notices.count(),2);
  assert.match(await notices.nth(0).innerText(),/Could not confirm.*Aster/);
  assert.match(await notices.nth(1).innerText(),/Sam was not sent/);
  await notices.nth(0).getByText("Dismiss").press("Enter");
  assert.equal(await notices.count(),1);
  assert.match(await notices.innerText(),/Sam was not sent/);
  await p.keyboard.press("Enter");assert.ok(await p.isHidden("#alert"));
  assert.deepEqual(posts.map(r=>r.body.member_id),["coordinator","eng"]);
});

test("Delivery notices · keyboard dismissal reveals the next warning on a short phone",async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width:320});
  await pauseBeforeOpen(p,2);
  await p.setViewportSize({width:320,height:432});
  user.conversations=true;
  const roster=handlers.snapshot().members;
  for(const name of ["Alba Chen","Sam Miller","Alexandria Konstantinopoulos","Omar Frost"])
    roster.push({id:name.split(" ")[0].toLowerCase(),name,manager_id:"eng",sector:"engineering",role:"Developer",working:false});
  handlers.conversations=()=>({channels:[],recent:[]});
  const chat=id=>p.tap('#people [data-member="'+id+'"]');
  await open();await p.click("#team-people");await chat("alba");
  for(const next of ["sam","alexandria","omar"]){
    const reply=Promise.withResolvers(),started=Promise.withResolvers();
    handlers.message=()=>{started.resolve();return reply.promise;};
    await p.waitForSelector("#post:enabled");
    await p.fill("#draft","Could you review this?");await p.press("#draft","Enter");await started.promise;
    p.once("dialog",dialog=>dialog.accept());await p.tap("#close");
    await chat(next);await p.waitForSelector("#messages:has-text('Private note for "+next+"')");
    reply.resolve(next==="alexandria"?{status:409,error:"Refused."}:"drop");
    await p.waitForSelector("#post:enabled");
  }
  await p.tap("#close");
  const dismiss=p.locator("#alert .dismiss-notice");
  assert.equal(await dismiss.count(),3);
  await dismiss.first().focus();await p.keyboard.press("Tab");
  assert.ok(await dismiss.nth(1).evaluate(b=>document.activeElement===b));
  await p.keyboard.press("Enter");
  assert.equal(await dismiss.count(),2);
  const visible=()=>p.evaluate(()=>{
    const b=document.activeElement,alert=document.querySelector("#alert").getBoundingClientRect();
    const row=b.closest(".delivery-notice"),r=row.getBoundingClientRect(),rect=b.getBoundingClientRect();
    const x=rect.left+rect.width/2;
    return r.top>=alert.top&&r.bottom<=alert.bottom&&rect.top>=alert.top+5&&rect.bottom<=alert.bottom-5
      &&[rect.top+2,rect.bottom-2].every(y=>document.elementFromPoint(x,y)===b)?row.innerText:null;
  });
  assert.match(await visible(),/Alexandria Konstantinopoulos/);
  // A response changes the DOM before the browser lays out the sticky
  // notices. Observe the next layout even while the page clock is paused.
  const nextLayout=()=>p.evaluate(()=>new Promise(resolve=>{
    const observer=new ResizeObserver(()=>{observer.disconnect();resolve();});
    observer.observe(document.getElementById("alert"));
  }));
  const snapshot=handlers.snapshot;
  handlers.snapshot=()=>({status:503,error:"Offline"});
  await p.clock.fastForward(5200);
  await p.waitForSelector("#alert[data-offline] .dismiss-notice");
  await nextLayout();
  assert.match(await visible(),/Alexandria Konstantinopoulos/);
  handlers.snapshot=snapshot;
  await p.clock.fastForward(5200);
  await p.waitForSelector("#alert:not([data-offline]) .dismiss-notice");
  await nextLayout();
  assert.match(await visible(),/Alexandria Konstantinopoulos/);
  const checkTarget=id=>p.waitForFunction(id=>{
    const b=document.activeElement,rect=b.getBoundingClientRect();
    const panel=document.querySelector("#alert").getBoundingClientRect();
    return b.id===id&&rect.top>=panel.bottom+5&&rect.bottom<=innerHeight-5
      &&document.elementFromPoint(rect.left+rect.width/2,rect.top+2)===b;
  },id,{timeout:1500});
  // The secondary Work action precedes Message coordinator in the
  // workspace. Both must remain visible and reachable in keyboard order.
  await p.keyboard.press("Tab");
  for(const [width,height] of [[320,432],[390,560],[390,740],[740,390]]){
    await p.setViewportSize({width,height});
    await checkTarget("workspace-work");
    await p.keyboard.press("Tab");
    await checkTarget("ask-aster");
    await p.keyboard.press("Shift+Tab");
    await checkTarget("workspace-work");
  }
  await p.keyboard.press("Shift+Tab");
  assert.match(await visible(),/Alexandria Konstantinopoulos/);
  await p.keyboard.press("Enter");
  assert.match(await visible(),/Alba Chen/);
  assert.deepEqual(posts.map(r=>r.body.member_id),["alba","sam","alexandria"]);
});

for(const width of [320,1180])test("Member standing · a tab switch and a failed read keep the exact repair request at "+width,async t=>{
  const {p,posts,handlers,repair,panel,review,fill,submit}=await repairDesk(t,width);
  await fill();await review.getByText("Add a case").click();
  await review.getByLabel("Case 3 input").fill("[3,5,7]");
  await review.getByLabel("Case 3 expected").fill("5");
  const trigger=panel.getByText("Calculation #17 · Needs evidence",{exact:true});
  await p.evaluate(()=>{
    let hidden=false;
    Object.defineProperty(document,"hidden",{get:()=>hidden});
    for(hidden of [true,false])document.dispatchEvent(new Event("visibilitychange"));
  });
  await trigger.click();
  assert.equal(await review.getByLabel("Case 3 input").inputValue(),"[3,5,7]");
  handlers["calculation-check"]=()=>{
    if(posts.length===1)return "drop";
    Object.assign(repair,{revision:1,can_check:false,status:"checked",method:"owner"});
    return {ok:true,work:17,version:7,passed:true};
  };
  await submit.click();await review.getByText("Check receipt").waitFor();
  const read=handlers["member-standing"];
  handlers["member-standing"]=()=>({status:503,error:"Temporary outage"});
  await p.clock.fastForward(13000);
  const retry=panel.getByText("Retry reviews");await retry.waitFor();
  handlers["member-standing"]=read;
  await retry.click();await trigger.click();
  assert.equal(await review.getByLabel("Case 3 expected").inputValue(),"5");
  assert.ok(await review.getByLabel("Case 2 input").isDisabled());
  assert.equal(posts.length,1);
  await review.getByText("Check receipt").click();await review.getByText("All results matched.").waitFor();
  assert.equal(posts.length,2);assert.deepEqual(posts[1],posts[0]);
  assert.equal(await p.inputValue("#draft"),"Keep this draft.");
});

for(const change of ["revision","version","access","owner","member","standing"])
test("Member standing · a suspended repair expires on change to "+change,async t=>{
  const {p,handlers,posts,repair,data,panel,review,fill,submit}=await repairDesk(t,1180);
  const read=handlers["member-standing"],user=handlers.session();
  await fill();handlers["calculation-check"]=()=>"drop";
  await submit.click();await review.getByText("Check receipt").waitFor();
  handlers["member-standing"]=()=>({status:change==="access"?403:503,error:"Unavailable"});
  await p.clock.fastForward(13000);
  const retry=panel.getByText("Retry reviews");await retry.waitFor();
  handlers["member-standing"]=read;
  if(change==="member"){
    await p.fill("#draft","");await p.click("#reports button");await p.click("#profile-toggle");
  }else if(change==="standing"){
    handlers.session=()=>({...user,standing:false});
    await p.clock.fastForward(13000);await panel.waitFor({state:"hidden"});
    handlers.session=()=>user;
    await p.clock.fastForward(13000);
  }else if(change==="owner"){
    handlers.session=()=>({...user,email:"other-owner@example.invalid"});
    const reopened=p.waitForEvent("load");
    await p.clock.fastForward(13000);await reopened;
    await p.click("#show-chats");await p.click("#rail-dms [data-thread='dm:eng']");await p.click("#profile-toggle");
  }else{
    if(change==="revision")repair.revision++;
    if(change==="version")data.version++;
    await retry.click();
  }
  await panel.getByText("Calculation #17 · Needs evidence",{exact:true}).click();
  assert.equal(await review.getByLabel("Case 2 input").inputValue(),"");
  assert.ok(await submit.isEnabled());assert.equal(posts.length,1);
});

for(const width of [320,1180])test("Member standing · older repairs and explicit replacement at "+width,async t=>{
  const {p,handlers,posts,repair,panel,review,fill}=await repairDesk(t,width);
  await fill();
  const newer=Array.from({length:6},(_,i)=>({...repair,work:29-i*2,status:"checked",can_check:false}));
  const cursors=[];
  handlers["member-standing"]=(member,before)=>{
    cursors.push(before);
    return {member,as_of:now,version:7,...(before?{calculation_repairs:[repair]}:
      {calculation_repairs:newer,repair_before:19})};
  };
  await p.clock.fastForward(13000);
  await panel.getByText("Latest calculations").waitFor();
  assert.equal(await review.getByLabel("Case 2 input").inputValue(),"[2,4,6]");
  await p.keyboard.press("Escape");await panel.getByText("Latest calculations").click();
  Object.assign(repair,{status:"checked",can_check:false,can_recheck:true,method:"arithmetic",revision:4,
    requirement:"The description mentions returning 0. Confirm the intended zero result with owner examples."});
  await panel.getByText("Older calculations").click();
  await panel.getByText("Calculation #17 · Checked").click();
  assert.deepEqual(cursors,[null,"18",null,"19"]);
  assert.match(await review.innerText(),/mentions returning 0/);
  assert.doesNotMatch(await review.innerText(),/expects null/);
  assert.equal(await review.locator("input").count(),0);
  const revise=review.getByRole("button",{name:"Revise examples"});
  assert.equal(await revise.getAttribute("type"),"button");
  assert.equal(await review.getByRole("button",{name:"Close"}).getAttribute("type"),"button");
  await revise.press("Enter");
  await review.getByText(/mismatch removes repair credit/).waitFor();
  assert.ok(await review.getByLabel("Expected result for work #8").evaluate(el=>el===document.activeElement));
  await fill();assert.equal(posts.length,0);
  handlers["calculation-check"]=()=>{
    Object.assign(repair,{status:"mismatch",can_check:true,can_recheck:false,revision:5,method:"owner"});
    return {ok:true,work:17,version:7,passed:false};
  };
  await review.getByText("Replace check").click();
  await review.getByText(/Repair credit remains on hold/).waitFor();
  assert.deepEqual(posts.map(({body:b})=>[b.work,b.revision,b.version]),[[17,4,7]]);
  assert.equal(await p.inputValue("#draft"),"Keep this draft.");
});

async function callShot(p,label){
  if(process.env.STUDIO_TEST_SHOTS)await p.locator("#detail").screenshot({
    path:path.join(process.env.STUDIO_TEST_SHOTS,label+".png"),animations:"disabled"});
}

// Do not let Playwright scroll a covered control into view before measuring.
async function checkCallBar(p){
  const bar=await p.locator("#call-tools").evaluate(el=>{
    const buttons=[...el.querySelectorAll("button")].filter(b=>b.getClientRects().length);
    const status=[...document.querySelectorAll("#call-status,#screen-status:not(:empty)")];
    const targets=[...buttons,...status,document.getElementById("draft"),document.getElementById("post")];
    return {
      blocked:targets.filter(b=>{
        const r=b.getBoundingClientRect();
        return !b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      }).map(b=>b.id),
      small:buttons.filter(b=>b.offsetWidth<44||b.offsetHeight<44).map(b=>b.id),
      names:buttons.map(b=>b.getAttribute("aria-label")),
      tooltips:buttons.map(b=>b.title),
      icons:buttons.filter(b=>b.querySelector('svg[aria-hidden="true"]')).length
    };
  });
  assert.deepEqual(bar.blocked,[]);
  assert.deepEqual(bar.small,[]);
  assert.deepEqual(bar.tooltips,bar.names);
  assert.equal(bar.icons,bar.names.length);
  assert.doesNotMatch(await p.innerText("#call-bar"),/paid|price|cost|[$¢]/i);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  return bar.names;
}

// Wait through dispatch and rendering even for receipts expected to be ignored.
async function callUpdate(p,display){
  if(display){
    const frames=[];
    if(Object.hasOwn(display,"agent_camera"))frames.push({type:"studio.display",agent_camera:display.agent_camera,agent_camera_id:display.agent_camera_id});
    if(Object.hasOwn(display,"presentation"))frames.push({type:"studio.display",presentation:display.presentation,presentation_id:display.presentation_id});
    await p.evaluate(frames=>frames.forEach(e=>probe.channel.onmessage({data:JSON.stringify(e)})),frames);
  }else{
    const reply=p.waitForResponse(r=>r.url().endsWith("op=voice")&&r.request().postDataJSON().action==="update");
    await p.clock.fastForward(12500);
    await (await reply).finished();
  }
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
}

for(const width of [320,1180])test("Private video · human camera and screen share a single sender at "+width,async t=>{
  const {p,share,posts}=await screenCall(t,{width,mode:"camera"});
  const camera=p.locator("#share-camera");
  await camera.waitFor();
  assert.equal(await p.textContent("#screen-status"),"");
  assert.equal(posts.find(post=>post.body.action==="start").body.demos,true);
  assert.deepEqual(await p.evaluate(()=>[probe.video(),probe.requests.length,probe.picks.length]),[null,1,0]);
  await callShot(p,"audio-"+width);
  await p.fill("#draft","Message for later");
  await camera.press("Enter");
  await p.waitForFunction(()=>probe.video()===probe.cameras[0]&&document.querySelector(".call-preview video")?.videoWidth);
  assert.deepEqual(await p.evaluate(()=>[probe.requests[1].audio,!!probe.requests[1].video,probe.audio().enabled]),[false,true,true]);
  await share.click();
  await p.waitForFunction(()=>{
    const mixed=probe.video()?.canvas;
    if(mixed?.width!==1280)return false;
    const ctx=mixed.getContext("2d");
    // Full display in the left column, changing synthetic camera on the right.
    const [r,g,b]=ctx.getImageData(460,355,1,1).data;
    return r>230&&g<30&&b>230&&ctx.getImageData(1040,300,165,120).data
      .some((c,i)=>i%4!==3&&c>100);
  });
  assert.deepEqual(await p.evaluate(()=>[probe.picks.length,probe.requests.length,probe.offers.length]),[1,2,1]);
  await p.click("#mute");
  assert.deepEqual(await p.evaluate(()=>[probe.audio().enabled,probe.video().enabled]),[false,true]);
  await callShot(p,"sharing-"+width);
  assert.deepEqual(await checkCallBar(p),["Unmute","Stop camera","Stop sharing","End call"]);
  await p.evaluate(()=>{probe.oldMix=probe.video();});
  await camera.click();
  await p.waitForFunction(()=>probe.video()===probe.tracks[0]&&probe.cameras[0].readyState==="ended"&&probe.oldMix.readyState==="ended");
  assert.ok(await p.isHidden(".call-preview"));
  await camera.click();
  await p.waitForFunction(()=>probe.cameras.length===2&&probe.video()?.canvas?.width===1280);
  await share.click();
  await p.waitForFunction(()=>probe.video()===probe.cameras[1]&&probe.tracks[0].readyState==="ended");
  await p.evaluate(()=>probe.connection("disconnected"));
  assert.equal(await p.evaluate(()=>probe.cameras[1].readyState),"ended");
  await p.evaluate(()=>probe.connection("connected"));
  await p.clock.fastForward(13000);
  assert.deepEqual(await p.evaluate(()=>[probe.video(),probe.requests.length,probe.picks.length]),[null,3,1]);
  assert.equal(await p.inputValue("#draft"),"Message for later");
  assert.equal(posts.filter(item=>item.body.action==="start").length,1);
  for(const {op,body} of posts.filter(r=>r.body.action==="update")){
    assert.equal(op,"voice");
    assert.doesNotMatch(body.payload,/screen|camera|video|image|base64/i);
  }
});

test("Private video · camera without display picker, denial, manual retry and browser stop",async t=>{
  const {p,share,posts}=await screenCall(t,{mode:"camera only"});
  const camera=p.locator("#share-camera");
  await camera.waitFor();
  assert.ok(await share.isHidden());
  await p.evaluate(()=>probe.mode="deny camera");
  await camera.click();
  await p.locator("#screen-status").filter({hasText:/Camera not shared/}).waitFor();
  assert.deepEqual(await p.evaluate(()=>[probe.cameras.length,probe.requests.length,probe.video(),probe.audio().readyState]),[0,2,null,"live"]);
  await p.evaluate(()=>probe.mode="");
  await camera.click();
  await p.waitForFunction(()=>probe.video()===probe.cameras[0]);
  await p.evaluate(()=>{const t=probe.video();t.stop();t.dispatchEvent(new Event("ended"));});
  await p.waitForFunction(()=>probe.video()===null);
  assert.equal(await camera.getAttribute("aria-pressed"),"false");
  assert.ok(await camera.isEnabled());
  assert.equal(posts.filter(r=>r.body.action==="start").length,1);
});

test("Private video · a late camera permission cannot cross hangup into a new call",async t=>{
  const {p}=await screenCall(t,{mode:"camera"});
  await p.evaluate(()=>probe.mode="wait camera");
  await p.click("#share-camera");
  await p.waitForFunction(()=>!!probe.allowCamera);
  await p.click("#hangup");
  await p.evaluate(()=>{probe.emit("session.closed");probe.ready=false;});
  await p.click("#call:enabled");
  await p.waitForFunction(()=>probe.ready);
  await p.evaluate(()=>{probe.emit("session.started");probe.allowCamera();});
  await p.waitForFunction(()=>probe.cameras[0]?.readyState==="ended");
  assert.deepEqual(await p.evaluate(()=>[probe.video(),probe.audio().readyState,probe.replaced.filter(Boolean)]),[null,"live",[]]);
  assert.equal(await p.locator("#call-controls").count(),1);
  assert.equal(await p.getAttribute("#share-camera","aria-pressed"),"false");
});

for(const width of [320,1180])test("Private video · follow once, stop and reopen without taking over the caller’s devices at "+width,async t=>{
  const {p,handlers,posts}=await screenCall(t,{width,mode:"camera"});
  const more=p.locator("#call-more"),stage=p.locator(".stage-toggle");
  const activate=button=>width===320?button.tap():button.press("Enter");
  assert.deepEqual(await checkCallBar(p),["Mute","Share camera","Share screen","End call"]);
  assert.ok(await more.isHidden()&&await p.isHidden("#call-presentation"));
  assert.deepEqual(await p.evaluate(()=>[probe.video(),probe.requests.length,probe.picks.length]),[null,1,0]);
  const deck={title:"Planting herbs",steps:[{title:"Prepare the pot",text:"Leave space for drainage.",items:["Soil","Basil"]},
    {title:"Water",text:"Water the soil lightly."}]};
  let offer={presentation:deck,presentation_id:"deck-1"};

  await p.fill("#draft","Still writing.");
  await p.keyboard.press("ArrowLeft");
  await callUpdate(p,offer);
  await p.waitForSelector(".stage-player");
  assert.deepEqual(await p.evaluate(()=>[document.activeElement.id,document.activeElement.selectionStart]),["draft",13]);
  await p.keyboard.type(" here");
  await callShot(p,"stage-"+width);
  assert.deepEqual(await checkCallBar(p),["Mute","Share camera","Share screen","More call options","End call"]);
  assert.equal(await p.locator("#call-presentation button, #call-tools input[type=file]").count(),0);
  assert.match(await p.getAttribute(".stage-player canvas","aria-label"),/Prepare the pot/);
  await activate(more);
  assert.equal(await more.getAttribute("aria-expanded"),"true");
  assert.ok(await p.isHidden("#agent-camera")&&await p.isHidden(".call-room"));
  assert.ok(await stage.evaluate(e=>e===document.activeElement));
  await p.keyboard.press("Escape");
  assert.equal(await more.getAttribute("aria-expanded"),"false");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"call-more");
  await activate(more);
  await activate(p.getByRole("button",{name:/Hide Aster.s screen/}));
  assert.ok(await p.isHidden("#call-presentation"));
  assert.equal(await p.evaluate(()=>document.activeElement.id),"call-more");
  await callUpdate(p,offer);
  assert.ok(await p.isHidden("#call-presentation"));
  offer={presentation:{...deck,title:"More herbs"},presentation_id:"deck-2"};
  await callUpdate(p,offer);
  assert.ok(await p.isHidden("#call-presentation"));
  await activate(more);
  await callShot(p,"reopen-"+width);
  await activate(p.getByRole("button",{name:/Show Aster.s screen/}));
  assert.ok(await p.isVisible(".stage-player")&&await p.isHidden("#call-controls"));
  assert.match(await p.getAttribute(".stage-player canvas","aria-label"),/More herbs/);
  assert.equal(await p.inputValue("#draft"),"Still writing here.");
  assert.deepEqual(await p.evaluate(()=>[probe.video(),probe.requests.length,probe.picks.length,probe.sent.filter(raw=>JSON.parse(raw).type!=="studio.display.ack").length]),[null,1,0,0]);
  assert.equal(posts.filter(item=>item.body.action==="start").length,1);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.click("#hangup");
  assert.equal(await p.locator("#call-media").count(),0);
});

for(const [width,height] of [[320,568],[390,844],[568,320],[740,360],[844,390],[1180,740]])
test("Private video · a changing screen fits without taking the draft or hiding a camera at "+width,async t=>{
  const motion={portrait:"p01"};
  const {p,handlers}=await screenCall(t,{width,mode:"camera",motion});

  await p.setViewportSize({width,height});
  const show=async(target,label)=>{
    const state=await p.locator(target).evaluate(el=>{
      const {x,y,width,height}=el.getBoundingClientRect();
      // The local preview's own “You” caption overlays the video in the bottom corner.
      const owner=el.closest(".call-preview")||el;
      const visible=[.08,.5,.92].every(f=>owner.contains(document.elementFromPoint(x+width/2,y+height*f)));
      return {x,y,width,height,visible};
    });
    assert.ok(state.height>=20&&state.visible,label+" "+target+" "+JSON.stringify(state));
  };
  let offer,version=0;

  const update=async data=>{
    offer=data;
    await callUpdate(p,offer);
  };
  await update({agent_camera_id:"camera1",agent_camera:true});
  await p.locator(".call-room canvas").waitFor();
  await p.locator("#share-camera").click();
  await p.waitForFunction(()=>probe.video()===probe.cameras[0]&&document.querySelector(".call-preview video")?.videoWidth);
  await p.locator("#call-more").click();
  await callShot(p,"room-both-"+width);
  for(const item of [".call-room canvas",".call-preview video","#hangup"])await show(item,"options");
  await p.keyboard.press("Escape");
  await p.fill("#draft","Still typing");
  const revise=async amount=>update({presentation_id:"sheet"+amount,presentation:{
    title:"Two years of growth",steps:[
    {title:"After one year",text:"Add 10% to the starting balance.",items:["$"+amount+" × 1.10 = $"+amount*11/10,"The interest also earns interest."]},
    {title:"After year two",text:"Apply the same rate to the updated balance.",items:["$"+amount*11/10+" × 1.10 = $"+amount*121/100]}]}});
  await revise(100);
  await p.locator(".stage-player canvas").waitFor({state:"attached"});
  await p.locator("#call-presentation").evaluate(el=>el.scrollTop=el.scrollHeight);
  await revise(200);
  const read=async (n,tag)=>{
    await callShot(p,"sheet-"+width+"-"+tag);
    assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
    const painted=await p.isVisible(".stage-player canvas");
    const el=painted?".stage-player canvas":".stage-text li:first-child";
    assert.match(painted?await p.getAttribute(el,"aria-label"):await p.innerText(el),new RegExp(n));
    await show(el,tag);
    await show("#hangup",tag);
    for(const item of [".call-room canvas",".call-preview video"])await show(item,tag);
  };
  await read(220,"revised");
  // Let the decoder run alongside the presentation clock. A simulated
  // eight-second jump also simulates a camera with no incoming frames.
  await p.waitForFunction(()=>document.querySelector(".stage-player canvas")
    ?.getAttribute("aria-label").includes("242"),null,{timeout:12000});
  await read(242,"later");
  assert.equal(await p.inputValue("#draft"),"Still typing");
  await update({presentation_id:"stop",presentation:null});
  assert.ok(await p.isHidden("#call-presentation"));
  assert.deepEqual(await p.evaluate(()=>[probe.video()?.readyState,probe.requests.length,probe.picks.length]),["live",2,0]);
  await p.click("#hangup");
});

test("Private video · a rejected second source leaves the original display live",async t=>{
  const {p,share,posts}=await screenCall(t,{mode:"camera"});
  await share.click();
  await p.waitForFunction(()=>probe.video()===probe.tracks[0]);
  await p.evaluate(()=>probe.mode="lost sender");
  await p.click("#share-camera");
  await p.waitForFunction(()=>probe.cameras[0]?.readyState==="ended");
  assert.match(await p.innerText("#screen-status"),/combine views/);
  assert.deepEqual(await p.evaluate(()=>[probe.video()===probe.tracks[0],probe.video().readyState,probe.sent.length]),[true,"live",1]);
  await p.evaluate(()=>probe.mode="camera");
  await p.click("#share-camera");
  await p.waitForFunction(()=>probe.video()?.canvas?.width===1280);
  await p.evaluate(()=>{probe.mix=probe.video();probe.mix.stop();probe.mix.dispatchEvent(new Event("ended"));});
  await p.waitForFunction(()=>probe.video()===null);
  assert.ok(await p.evaluate(()=>[...probe.cameras,...probe.tracks].every(t=>t.readyState==="ended")));
  assert.equal(await p.evaluate(()=>probe.audio().readyState),"live");
  assert.equal(posts.filter(item=>item.body.action==="start").length,1);
});

for(const [width,height] of [[320,760],[390,844],[844,390],[1180,760]]){
  test("Private video · retry the teacher view alongside a lesson at "+width,async t=>{
    const motion={portrait:"p01"};
    const {p,handlers,posts}=await screenCall(t,{width,mode:"camera",motion});
    await p.setViewportSize({width,height});
    // The familiar portrait may already be decoded from a CSS background.
    // Inject one error at the explicit image loader, not the shared URL,
    // so the simulated failure reaches the retry control on every browser.
    await p.evaluate(()=>{
      window.portraitReads=0;
      const src=Object.getOwnPropertyDescriptor(HTMLImageElement.prototype,"src");
      Object.defineProperty(HTMLImageElement.prototype,"src",{...src,set(value){
        if(new URL(value,location.href).pathname==="/p01.png"&&++window.portraitReads===1){
          queueMicrotask(()=>this.dispatchEvent(new Event("error")));return;
        }
        src.set.call(this,value);
      }});
    });
    const deck={title:"Studio",steps:[{title:"Camera",text:"Look at the preview."}]};
    const signal={agent_camera_id:"start",agent_camera:true,presentation_id:"lesson",presentation:deck};

    await p.fill("#draft","Keep this question");
    await callUpdate(p,signal);
    await p.waitForSelector("#retry-video");
    assert.equal(await p.evaluate(()=>portraitReads),1);
    assert.ok(await p.isHidden(".call-room"));
    assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
    assert.match(await p.innerText(".call-feedback"),/portrait is unavailable/);
    await callUpdate(p,signal);
    assert.equal(await p.evaluate(()=>portraitReads),1);
    await p.click("#retry-video");
    await p.waitForSelector(".call-room canvas");
    assert.equal(await p.evaluate(()=>portraitReads),2);
    assert.ok(await p.isHidden(".call-feedback"));
    assert.deepEqual(await p.evaluate(()=>[probe.video(),probe.requests.length,probe.audio().readyState]),[null,1,"live"]);
    await p.click("#share-camera");
    await p.waitForFunction(()=>document.querySelector(".call-preview video")?.videoWidth);
    for(const item of [".call-room canvas",".call-preview video",".stage-player .stage-text,.stage-player canvas","#hangup"]){
      const visible=await p.locator(item).evaluateAll(nodes=>nodes.some(node=>{
        const r=node.getBoundingClientRect();
        return r.height>0&&node.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      }));
      assert.ok(visible,item);
    }
    assert.equal(await p.inputValue("#draft"),"Keep this question");
    assert.equal(posts.filter(r=>r.body.action==="start").length,1);
    await p.click("#hangup");
    assert.equal(await p.locator("#retry-video").count(),0);
  });
}

test("Private video · static portrait is audio-only and cannot be reopened by stale receipts",async t=>{
  const motion={portrait:"p01"};
  const {p,handlers,posts}=await screenCall(t,{width:390,mode:"camera",motion});
  const view=p.locator(".call-room canvas");
  assert.equal(await view.count(),0);
  const oldRequests=[];
  await p.route(origin+"/motion/*",route=>{oldRequests.push(route.request().url());return route.abort();});
  let signal;

  async function camera(id,on){
    signal={agent_camera_id:id,agent_camera:on};
    await callUpdate(p,signal);
  }
  await p.fill("#draft","One more question");
  await camera("cam1",true);
  await view.waitFor();
  assert.match(await view.getAttribute("aria-label"),/portrait.*audio only/);
  assert.equal(await p.innerText(".portrait-audio"),"Portrait · audio only");
  const pixels=()=>view.evaluate(e=>e.toDataURL());
  const first=await pixels();
  await p.clock.fastForward(3500);
  assert.equal(await pixels(),first);
  assert.equal(await p.locator(".call-room video").count(),0);
  assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
  await p.tap("#call-more");
  await p.getByRole("button",{name:/Hide Aster.s portrait/}).tap();
  assert.ok(await view.isHidden());
  await camera("cam1",true);
  assert.ok(await view.isHidden());
  await p.tap("#call-more");
  await p.getByRole("button",{name:/Show Aster.s portrait/}).tap();
  assert.ok(await view.isVisible());
  await p.locator("#call-more").press("Enter");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"agent-camera");
  await camera("off1",false);
  assert.ok(await p.isHidden("#call-more")&&await p.isHidden("#call-controls"));
  assert.equal(await p.evaluate(()=>document.activeElement.id),"mute");
  assert.equal(await p.evaluate(()=>probe.audio().readyState),"live");
  await camera("cam1",true);
  assert.equal(await view.count(),0);
  assert.deepEqual(oldRequests,[]);
  assert.equal(await p.inputValue("#draft"),"One more question");
  assert.deepEqual(await p.evaluate(()=>[probe.requests.length,probe.picks.length,probe.video(),probe.sent.filter(raw=>JSON.parse(raw).type!=="studio.display.ack").length]),[1,0,null,0]);
});

for(const [width,height] of [[320,432],[390,844],[1180,540]])test("Private video · call controls while sharing and typing at "+width+"×"+height,async t=>{
  const {p,share,handlers,posts}=await screenCall(t,{width,mode:"camera"});
  await p.setViewportSize({width,height});
  await p.evaluate(()=>probe.mode="wait");
  if(width<500)await share.tap();else await share.press("Space");
  await p.waitForFunction(()=>!!probe.allow);
  await p.clock.fastForward(2300);
  assert.ok(await share.isDisabled());
  await checkCallBar(p);
  await p.evaluate(()=>{probe.mode="";probe.allow();});
  await p.waitForFunction(()=>probe.video()===probe.tracks[0]);
  await p.fill("#draft","I have another question");
  const deck={title:"Fundamentals",steps:[{title:"Get started",text:"Pick a topic.",items:["Open the first chapter."]}]};
  let attempts=0;
  const originalVoice=handlers.voice;
  handlers.voice=body=>body.action!=="update"?originalVoice(body):
    ++attempts===1?"drop":{events:[]};
  await callUpdate(p);
  await p.waitForFunction(()=>probe.ready);
  await callUpdate(p,{presentation:deck,presentation_id:"intro"});
  await p.waitForSelector(".stage-player");
  assert.equal(attempts,2);
  const updates=posts.filter(r=>r.body.action==="update");
  assert.deepEqual(updates[1],updates[0]);
  await callShot(p,"typing-"+width+"x"+height);
  assert.deepEqual(await checkCallBar(p),["Mute","Share camera","Stop sharing","More call options","End call"]);
  if(width<=390){
    await p.evaluate(height=>{
      Object.defineProperties(visualViewport,{height:{configurable:true,value:height},offsetTop:{configurable:true,value:36}});
      visualViewport.dispatchEvent(new Event("resize"));
    },width===320?328:384);
    await p.waitForSelector("#detail.keyboard");
    await p.waitForFunction(()=>{
      const line=document.querySelector(".stage-text li.current")?.getBoundingClientRect();
      const box=document.querySelector("#call-presentation").getBoundingClientRect();
      return line?.height>0 && line.top>=Math.floor(box.top) && line.bottom<=Math.ceil(box.bottom);
    });
    await callShot(p,"typing-keyboard-"+width);
    await checkCallBar(p);
    await p.evaluate(()=>{
      delete visualViewport.height;delete visualViewport.offsetTop;
      visualViewport.dispatchEvent(new Event("resize"));
    });
  }
  assert.match(await p.innerText("#screen-status"),/Sharing with Aster/);
  assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
  await p.keyboard.press("?");
  await p.press("#call-more","Enter");
  await callShot(p,"sharing-more-"+width);
  await checkCallBar(p);
  await p.keyboard.press("Escape");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"call-more");
  await p.evaluate(()=>probe.connection("disconnected"));
  assert.equal(await p.evaluate(()=>probe.tracks[0].readyState),"ended");
  await p.clock.fastForward(8100);
  await p.waitForSelector("#call-status:has-text('disconnected')");
  assert.ok(await p.isHidden("#call-tools")&&await p.isHidden("#call-presentation"));
  assert.equal(await p.inputValue("#draft"),"I have another question?");
  assert.deepEqual(await p.evaluate(()=>[probe.requests.length,probe.picks.length,probe.audio().readyState]),[1,1,"ended"]);
  assert.equal(posts.filter(row=>row.body.action==="start").length,1);
});

test("Private video · presentation receipts do not replay a stopped demonstration",async t=>{
  const {p,handlers,posts}=await screenCall(t,{width:320,mode:"camera"});
  const deck={title:"Shelving",steps:[{title:"Books",text:"Arrange alphabetically."}]};
  let response;

  async function receipt(id,value){
    response={presentation_id:id,presentation:value};
    await callUpdate(p,response);
  }
  await receipt("deck-1",deck);
  await p.waitForSelector(".stage-player");
  await receipt("stop-1",null);
  await p.waitForSelector("#call-presentation",{state:"hidden"});
  await receipt("deck-1",deck);
  assert.ok(await p.isHidden("#call-presentation"));
  await receipt("deck-2",{...deck,title:"New shelf"});
  await p.waitForSelector(".stage-player");
  assert.match(await p.getAttribute(".stage-player canvas","aria-label"),/New shelf/);
  await receipt("stop-1",null);
  await receipt("deck-1",deck);
  await receipt("stop-1",null);
  assert.ok(await p.isVisible(".stage-player"));
  assert.equal(await p.locator("#call-presentation button").count(),0);
  await p.setViewportSize({width:320,height:432});
  await callShot(p,"stage-short");
  await checkCallBar(p);
  await p.tap("#call-more");
  await p.getByRole("button",{name:/Hide Aster.s screen/}).tap();
  assert.equal(await p.evaluate(()=>document.activeElement.id),"call-more");
  assert.equal(await p.evaluate(()=>probe.video()),null);
  assert.ok(posts.filter(r=>r.body.action==="update").every(({op,body})=>op==="voice"&&body.action==="update"&&!JSON.parse(body.payload).tools.length));
});

async function meetProfile(t,{width=390,independent=true,meetVoice=true}={}){
  const page=await portal(t,{width}),{p,user,handlers,open}=page;
  user.voice=true;
  const lead=handlers.snapshot().members.find(m=>m.id==="eng");
  Object.assign(lead,{portrait:"p02",independent});
  handlers.snapshot().members.find(m=>m.id==="dev-1").independent=independent;
  handlers.messages=member=>({member,items:[],...(independent?{voice:true,voice_transport:"worker_relay",meet_voice:meetVoice}:{preferences:memberChoices(member)})});
  const settings={revision:0,binding:"a".repeat(64),portrait:"p02",camera:false,present:false};
  handlers.voice=data=>{
    assert.equal(data.action,"visuals");
    if("revision" in data){
      assert.equal(data.revision,settings.revision);
      assert.equal(data.binding,settings.binding);
      settings.revision++;settings.camera=data.camera;settings.present=data.present;
    }
    return settings;
  };
  await open();await p.click("#branches button");await p.click("#profile-toggle");
  await p.waitForSelector("#meet-video summary");
  return {...page,lead,settings};
}

for(const width of [320,1180])test("Meet video · only deliberate saves change the two outputs at "+width,async t=>{
  const {p,posts}=await meetProfile(t,{width,independent:true});
  await p.fill("#draft","Keep my DM");await p.clock.fastForward(4100);
  assert.deepEqual(posts,[]);
  if(width===320)await p.tap("#meet-video summary");
  else await p.locator("#meet-video summary").press("Enter");
  const camera=p.getByRole("checkbox",{name:"Live camera or static portrait",exact:true});
  const present=p.getByRole("checkbox",{name:"Share screen",exact:true});
  await camera.waitFor();
  await callShot(p,"meet-settings-open-"+width);
  assert.ok(await p.locator("#meet-video").evaluate(el=>{
    const panel=el.parentElement.getBoundingClientRect(),box=el.getBoundingClientRect();
    return box.top>=panel.top&&box.bottom<=panel.bottom;
  }));
  assert.ok(!await camera.isChecked()&&!await present.isChecked()&&await p.isDisabled("#meet-video-save"));
  await camera.press("Space");
  await p.clock.fastForward(4100);
  const read={action:"visuals",member:"eng"};
  assert.deepEqual(posts,[{op:"voice",body:read}]);
  await p.locator("#meet-video-save").press("Enter");
  await p.waitForSelector("#meet-video-status:text-is('Saved.')");
  await callShot(p,"meet-video-"+width);
  await present.check();await camera.uncheck();await p.click("#meet-video-save");
  await p.waitForSelector("#meet-video-status:text-is('Saved.')");
  assert.deepEqual(posts,[{op:"voice",body:read},
    {op:"voice",body:{...read,binding:"a".repeat(64),revision:0,camera:true,present:false}},
    {op:"voice",body:{...read,binding:"a".repeat(64),revision:1,camera:false,present:true}}]);
  assert.equal(await p.inputValue("#draft"),"Keep my DM");
  assert.ok(await p.locator("#person-more").evaluate(el=>el.scrollWidth<=el.clientWidth));
});

for(const committed of [false,true])test("Meet video · lost save reply, committed="+committed,async t=>{
  const {p,handlers,posts}=await meetProfile(t);
  const apply=handlers.voice;
  await p.click("#meet-video summary");
  await p.check("#meet-present");
  handlers.voice=body=>{
    if("revision" in body){
      if(committed)apply(body);
      return "drop";
    }
    return committed?apply(body):{error:"Unavailable",status:503};
  };
  await p.click("#meet-video-save");
  if(committed)await p.waitForSelector("#meet-video-status:text-is('Confirmed.')");
  else{
    await p.waitForSelector("#meet-video-retry");
    assert.ok(await p.isHidden("#meet-video-options"));
    handlers.voice=apply;
    await p.click("#meet-video-retry");
  }
  await p.waitForSelector("#meet-present");
  assert.equal(await p.isChecked("#meet-present"),committed);
  assert.ok(await p.isDisabled("#meet-video-save"));
  assert.deepEqual(posts.map(x=>x.body.revision),committed?[undefined,0,undefined]:[undefined,0,undefined,undefined]);
});

test("Meet video · a late read for another member cannot grant either output",async t=>{
  const {p,handlers,posts,settings}=await meetProfile(t);
  const old=Promise.withResolvers(),began=Promise.withResolvers();
  handlers.voice=data=>{
    if(data.member==="eng"){began.resolve();return old.promise;}
    return {...settings,revision:3,binding:"b".repeat(64),present:true};
  };
  await p.click("#meet-video summary");await began.promise;
  await p.click("#reports button");await p.click("#profile-toggle");
  await p.click("#meet-video summary");await p.waitForSelector("#meet-present:checked");
  const late=p.waitForResponse(r=>r.url().endsWith("op=voice"));
  old.resolve({...settings,camera:true});await late;
  await p.clock.fastForward(4100);
  assert.equal(await p.textContent("#person"),"Alex Reed");
  assert.ok(await p.isChecked("#meet-present")&&!await p.isChecked("#meet-camera"));
  assert.deepEqual(posts.map(({body})=>body),["eng","dev-1"].map(member=>({action:"visuals",member})));
});

test("Meet video · opening a waiting save again reads only after settlement",async t=>{
  const {p,handlers,posts}=await meetProfile(t);
  const release=Promise.withResolvers(),began=Promise.withResolvers(),apply=handlers.voice;
  handlers.voice=async data=>{
    if("revision" in data){began.resolve();await release.promise;}
    return apply(data);
  };
  await p.click("#meet-video summary");await p.check("#meet-camera");
  await p.click("#meet-video-save");await began.promise;
  assert.ok(await p.isDisabled("#meet-video-save"));
  await p.click("#side-close");await p.click("#profile-toggle");
  await p.click("#meet-video summary");await p.waitForSelector("#meet-video-status:has-text('Loading')");
  assert.ok(await p.isHidden("#meet-video-options"));
  await p.fill("#draft","Writing");release.resolve();
  await p.waitForSelector("#meet-camera:checked");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
  assert.deepEqual(posts.map(x=>x.body.revision),[undefined,0,undefined]);
});

test("Meet video · a conflict replaces a stale choice and refusal never grants",async t=>{
  const {p,settings,handlers,posts}=await meetProfile(t,{independent:true});
  const apply=handlers.voice;
  await p.click("#meet-video summary");await p.check("#meet-present");
  Object.assign(settings,{camera:true,binding:"b".repeat(64),revision:2});
  let status=409;
  handlers.voice=data=>"revision" in data?{error:"Denied",status}:apply(data);
  await p.click("#meet-video-save");await p.waitForSelector("#meet-video-status:has-text('changed')");
  await callShot(p,"meet-video-conflict");
  assert.ok(await p.isChecked("#meet-camera")&&!await p.isChecked("#meet-present"));
  assert.ok(await p.isDisabled("#meet-video-save"));
  status=400;
  await p.check("#meet-present");await p.click("#meet-video-save");
  await p.waitForSelector("#meet-video-status:has-text('permission')");
  assert.ok(!await p.isChecked("#meet-present"));
  status=428;
  await p.check("#meet-present");await p.click("#meet-video-save");
  await p.waitForSelector("#meet-video-confirm");
  await callShot(p,"meet-video-confirm");
  handlers.voice=apply;
  await p.uncheck("#meet-camera");await p.click("#meet-video-save");
  await p.waitForSelector("#meet-video-status:text-is('Saved.')");
  assert.ok(!settings.camera&&!settings.present&&await p.isHidden("#meet-video-confirm"));
  assert.deepEqual(posts.map(x=>x.body.revision),[undefined,0,undefined,2,2,2]);
});

test("Meet video · changed portrait or voice permission closes edits, both can still turn off",async t=>{
  const {p,lead,handlers,posts,settings}=await meetProfile(t,{independent:true});
  await p.click("#meet-video summary");await p.check("#meet-present");
  lead.portrait=settings.portrait="p03";
  await p.clock.fastForward(4100);await p.waitForSelector("#meet-video:not([open])");
  await p.click("#meet-video summary");await p.waitForSelector("#meet-present");
  assert.ok(!await p.isChecked("#meet-present"));
  settings.camera=settings.present=true;
  handlers.messages=member=>({member,voice:false,items:[]});
  await p.clock.fastForward(4100);await p.waitForSelector("#meet-video:not([open])");
  await p.click("#meet-video summary");await p.waitForSelector("#meet-camera:checked");
  await p.uncheck("#meet-camera");assert.ok(await p.isDisabled("#meet-video-save"));
  await p.uncheck("#meet-present");await p.click("#meet-video-save");
  await p.waitForSelector("#meet-video-status:text-is('Saved.')");
  assert.ok(await p.isDisabled("#meet-camera")&&await p.isDisabled("#meet-present"));
  assert.deepEqual(posts.map(x=>x.body.revision),[undefined,undefined,undefined,0]);
});

test("Meet video · private call approval alone cannot enable either Meet output",async t=>{
  const {p,posts}=await meetProfile(t,{meetVoice:false});
  assert.ok(await p.isEnabled("#call"));
  await p.click("#meet-video summary");await p.waitForSelector("#meet-video-options");
  assert.ok(await p.isDisabled("#meet-camera")&&await p.isDisabled("#meet-present")&&await p.isDisabled("#meet-video-save"));
  assert.match(await p.innerText("#meet-video-status"),/Meet voice is unavailable/);
  assert.deepEqual(posts.map(x=>x.body),[{action:"visuals",member:"eng"}]);
});

test("Meet video · viewers cannot open or load an agent’s settings",async t=>{
  const {p,open,user,posts}=await portal(t,{role:"viewer",width:320});
  user.voice=true;
  await open();await p.click("#branches button");await p.waitForSelector("#person-more");
  assert.ok(await p.isHidden("#meet-video"));
  assert.deepEqual(posts,[]);
});

test("Retired central mailbox · no new provider configuration and only exact saved cleanup",async t=>{
  const {p,inventory,handlers,posts}=await resourcesPage(t,{width:320});
  inventory.providers["agentmail:eng"]={configured:true,revision:4,retired:true,hint:""};
  handlers.resource=data=>{
    assert.deepEqual(data,{action:"remove",slot:"agentmail:eng",revision:4});
    delete inventory.providers["agentmail:eng"];
    return inventory;
  };
  await p.click("#resource-refresh");
  await p.waitForSelector("#retired-mail");
  assert.deepEqual(await p.locator("#provider option").evaluateAll(nodes=>nodes.map(n=>n.value)),["runpod","clore"]);
  assert.equal(await p.locator("#mail-member,#inbox-file,#mail-signup").count(),0);
  await p.click("#retired-mail summary");
  p.once("dialog",d=>d.accept());
  await p.getByRole("button",{name:"Remove saved key",exact:true}).click();
  await p.waitForSelector("#resource-status:has-text('Retired permission removed.')");
  assert.ok(await p.isHidden("#retired-mail"));
  assert.deepEqual(posts,[{op:"resource",body:{action:"remove",slot:"agentmail:eng",revision:4}}]);
});

test("Retired registration · old approval can be withdrawn without any provider",async t=>{
  const {p,inventory,handlers,posts}=await resourcesPage(t,{width:320});
  inventory.registration={"former":{actor:"former",name:"Former member",status:"allowed",revision:4,scope:"a".repeat(64)}};
  handlers.resource=data=>{
    assert.deepEqual(data,{action:"revoke_registration",actor:"former",revision:4,scope:"a".repeat(64),confirm:true});
    inventory.registration.former.status="revoked";
    return inventory;
  };
  await p.click("#resource-refresh");await p.waitForSelector("#retired-mail");
  await p.click("#retired-mail summary");p.once("dialog",d=>d.accept());
  await p.getByRole("button",{name:"Withdraw permission",exact:true}).click();
  await p.waitForSelector("#resource-status:has-text('Retired permission removed.')");
  assert.ok(await p.isHidden("#retired-mail"));
  assert.equal(posts.length,1);
});

test("Live chat · Correct explicitly amends own message while Reply remains a quote",async t=>{
  const {p,handlers,open,ready,requests,until}=await streamPortal(t);
  const items=[{id:9,member_id:"owner",body:"Prior statement",created_at:now},
    {id:10,member_id:"eng",body:"A colleague's reply",created_at:now+1}];
  handlers.messages=member=>({member,items});
  handlers.message=()=>({event_id:11});
  await open();await ready();await p.click("#branches button");
  await p.waitForSelector("#messages [data-message='9'] .correction-action");
  assert.equal(await p.locator("#messages [data-message='10'] .correction-action").count(),0);
  await p.click("#messages [data-message='9'] .reply-action");
  await p.fill("#draft","A normal followup");await p.click("#post");
  await until(()=>requests("message").length===1);
  assert.equal(requests("message")[0].body.reply_to,9);
  assert.equal(requests("message")[0].body.supersedes,undefined);
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  await p.click("#messages [data-message='9'] .correction-action");
  await p.waitForSelector("#quote:has-text('Correcting your message')");
  await p.fill("#draft","New statement");await p.click("#post");
  await until(()=>requests("message").length===2);
  assert.equal(requests("message")[1].body.supersedes,9);
  assert.equal(requests("message")[1].body.reply_to,9);
});

for(const width of [320,390,1180])test("Correction qualification · visible text, keyboard and immutable audit at "+width,async t=>{
  const {p,handlers,open,ready,requests,until}=await streamPortal(t,{width});
  const items=[{id:9,member_id:"owner",body:"Prior statement",created_at:now},
    {id:10,member_id:"eng",body:"A colleague's reply",created_at:now+1}];
  handlers.messages=member=>({member,items});
  handlers.message=body=>{
    if(body.supersedes===9){
      items[0].superseded_by=11;
      items.push({id:11,member_id:"owner",body:body.body,created_at:now+2,
        supersedes:9,reply:{id:9,member_id:"owner",body:"Prior statement"}});
    }
    return {event_id:11};
  };
  await open();const link=await ready();await p.click("#branches button");
  const correct=p.locator("#messages [data-message='9'] .correction-action");
  await correct.waitFor();
  const fits=await correct.evaluate(el=>{
    const text=document.createRange();text.selectNodeContents(el);
    const b=el.getBoundingClientRect(),r=text.getBoundingClientRect();
    return {fits:r.left>=b.left-1&&r.right<=b.right+1,b:b.width,r:r.width};
  });
  assert.ok(fits.fits,JSON.stringify(fits));
  assert.equal(await p.locator("#messages [data-message='10'] .correction-action").count(),0);
  await correct.focus();await p.keyboard.press("Enter");
  await p.waitForSelector("#quote:has-text('Correcting your message')");
  assert.equal(await p.evaluate(()=>document.activeElement.id),"draft");
  await p.fill("#draft","New statement");
  await p.click("#post");
  await until(()=>requests("message").length===1);
  assert.equal(requests("message")[0].body.supersedes,9);
  link.changed();
  await p.waitForSelector("#messages [data-message='11']");
  assert.match(await p.locator("#messages [data-message='9']").innerText(),/Amended/);
  assert.match(await p.locator("#messages [data-message='9']").innerText(),/Prior statement/);
  assert.match(await p.locator("#messages [data-message='11']").innerText(),/Correction/);
  assert.equal(await p.locator("#messages [data-message='9'] .correction-action").count(),0);
  assert.equal(await p.locator("#messages [data-message='11'] .correction-action").count(),1);
  assert.ok(await p.locator("#messages").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await p.locator("#messages [data-message='9']").getByRole("button",{name:"Open correction"}).press("Enter");
  await p.waitForSelector("#messages [data-message='11'].target-message:focus");
  await p.locator("#messages [data-message='11']").getByRole("button",{name:"Open original message"}).press("Enter");
  await p.waitForSelector("#messages [data-message='9'].target-message:focus");
});

for(const withdrawn of [false,true])test("Correction qualification · exact off-page marker and withdrawn source "+withdrawn,async t=>{
  const {p,start,aster,handlers,posts}=await chatDesk(t,390);
  const rows=Array.from({length:122},(_,i)=>({id:i+1,member_id:"coordinator",
    body:"Release review "+(i+1),created_at:now+i})),reads=[];
  rows[16].superseded_by=122;rows[121].supersedes=17;
  handlers.messages=(member,before)=>{
    reads.push([member,before]);
    const page=rows.filter(item=>(!before||item.id<Number(before))&&(!withdrawn||item.id!==17));
    return {member,items:page.slice(-40),before:page.length>40?page.at(-40).id:null};
  };
  await start();await p.click(aster);await p.fill("#draft","Keep my draft");
  assert.equal(await p.locator("#messages [data-message='122'] button.quote").count(),0);
  await p.locator("#messages [data-message='122']").getByRole("button",{name:"Open original message"}).press("Enter");
  if(withdrawn){
    await p.waitForSelector("#receipt:has-text('no longer available')");
    assert.equal(await p.locator("#messages .target-message").count(),0);
  }else{
    await p.waitForSelector("#messages [data-message='17'].target-message:focus");
    await p.locator("#messages [data-message='17']").getByRole("button",{name:"Open correction"}).press("Enter");
    await p.waitForSelector("#messages [data-message='122'].target-message:focus");
    assert.deepEqual(reads.at(-1),["coordinator","123"]);
  }
  assert.ok(reads.some(r=>r[1]==="18"));
  assert.equal(await p.inputValue("#draft"),"Keep my draft");assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Correction ACL · hidden forward amendment never links to visible predecessor at "+width,async t=>{
  const {p,handlers,open,ready,requests}=await streamPortal(t,{width});
  handlers.messages=member=>({member,items:[
    {id:9,member_id:"owner",body:"First statement",created_at:now,superseded_by:10},
    {id:10,member_id:"owner",body:"Intermediate statement",created_at:now+1,supersedes:9,superseded:true},
    {id:11,member_id:"eng",body:"Separate statement",created_at:now+2}]});
  await open();await ready();await p.click("#branches button");
  const original=p.locator("#messages [data-message='9']"),intermediate=p.locator("#messages [data-message='10']");
  await intermediate.waitFor();await original.getByRole("button",{name:"Open correction"}).press("Enter");
  await p.waitForSelector("#messages [data-message='10'].target-message:focus");
  assert.match(await intermediate.innerText(),/Intermediate statement/);
  assert.match(await intermediate.innerText(),/Amended/);
  assert.equal(await intermediate.locator(".correction-reference,.correction-action").count(),0);
  assert.equal(await p.locator("#messages .correction-reference").count(),1);
  assert.ok(await p.locator("#messages").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  assert.deepEqual(requests("message"),[]);
});

for(const width of [320,1180])test("Correction ACL · retained task discussion stays historical and source-only at "+width,async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,width);
  const worklog=handlers.worklog;
  handlers.worklog=(...args)=>{
    const data=worklog(...args);
    if(data.card)data.links={items:data.links.items.map(m=>({...m,superseded:true,body:"Retained source only"}))};
    return data;
  };
  await open();await p.click("#workspace-work");await p.waitForSelector("#directory-work .task-card");
  await p.locator("#directory-work .task-card").press("Enter");
  const row=p.locator("#directory-work .task-conversation");
  await row.waitFor();
  assert.match(await row.innerText(),/Amended · historical discussion/);
  assert.match(await row.innerText(),/Retained source only/);
  assert.equal(await row.locator(".correction-reference").count(),0);
  assert.equal(await p.locator("#directory-work .task-conversation").count(),1);
  assert.ok(await row.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  assert.deepEqual(posts,[]);
});

for(const mode of ["audio","screen","display","display mismatch","bad pair","prepare mismatch","answer mismatch","forbidden control","status leak"])test("Actor-local audio · "+mode+" uses only qualified media and safe control",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:390});
  user.voice=true;
  handlers.snapshot().members[0].independent=true;
  const messages=[];
  handlers.messages=member=>({member,voice:true,voice_transport:"worker_relay",voice_provider:"openai",items:messages});
  handlers.message=body=>{
    messages.push({id:9,member_id:"owner",body:body.body,created_at:now});
    return {event_id:9};
  };
  const relay={ip:"8.8.8.8",first:50000,last:50015,urls:["turn:8.8.8.8:3478?transport=udp","turn:8.8.8.8:3478?transport=tcp"]};
  const screen=mode==="screen";
  const sdp=["v=0","o=- 123 1 IN IP4 0.0.0.0","s=-","t=0 0","a=group:BUNDLE 0 1"+(screen?" 2":""),
    "m=audio 9 UDP/TLS/RTP/SAVPF 111","c=IN IP4 0.0.0.0","a=candidate:1 1 udp 100 8.8.8.8 50000 typ relay",
    "a=mid:0","a=end-of-candidates",...(screen?["m=video 9 UDP/TLS/RTP/SAVPF 96","c=IN IP4 0.0.0.0","a=mid:1",
    "a=sendonly","a=rtpmap:96 H264/90000","a=end-of-candidates"]:[]),"m=application 9 UDP/DTLS/SCTP webrtc-datachannel",
    "c=IN IP4 0.0.0.0","a=mid:"+(screen?2:1),"a=end-of-candidates", ""].join("\r\n");
  await p.addInitScript(({mode,sdp,relay,screen})=>{
    const probe=window.audioLocal={reads:0,state:"in-progress",stops:0,peers:0,sent:[],plays:0};
    HTMLMediaElement.prototype.play=function(){probe.plays++;return Promise.resolve();};
    const track=probe.track={enabled:true,stop(){probe.stops++;}};
    const mic={getTracks:()=>[track],getAudioTracks:()=>[track]};
    const devices={getUserMedia:async()=>mic};
    if(screen){
      devices.getDisplayMedia=async()=>{const canvas=document.createElement("canvas");const stream=canvas.captureStream(1);
        probe.share=stream.getVideoTracks()[0];return stream;};
      Object.defineProperty(window,"RTCRtpSender",{value:{getCapabilities:()=>({codecs:[{mimeType:"video/H264"}]})}});
    }
    Object.defineProperty(navigator,"mediaDevices",{value:devices});
    const channel={readyState:"open",send(raw){probe.sent.push(JSON.parse(raw));}};
    probe.emit=event=>channel.onmessage({data:JSON.stringify(event)});
    window.RTCPeerConnection=class{
      constructor(config){probe.peer=this;probe.peers++;probe.config=config;
        this.connectionState=this.iceConnectionState="new";this.iceGatheringState="complete";}
      addTrack(){}
      addTransceiver(kind,opts){
        probe.video=opts.direction;
        return {sender:probe.sender={track:null,async replaceTrack(track){this.track=track;}},setCodecPreferences(){}};
      }
      createDataChannel(){return channel;}
      async createOffer(){return {type:"offer",sdp};}
      async setLocalDescription(value){this.localDescription=value;}
      async setRemoteDescription(){
        const audioContext=new AudioContext(),incoming=audioContext.createMediaStreamDestination();
        probe.incoming=incoming.stream.getAudioTracks()[0];
        this.ontrack({track:probe.incoming,streams:[incoming.stream]});
        probe.emit({type:"session.started"});
        this.connectionState=this.iceConnectionState="connected";
        this.oniceconnectionstatechange();this.onconnectionstatechange();probe.ready=true;
      }
      async getStats(){
        probe.reads++;
        return new Map([
          ["t",{type:"transport",selectedCandidatePairId:"p"}],
          ["p",{state:probe.state,localCandidateId:"l",remoteCandidateId:"r"}],
          ["l",{candidateType:"relay",address:relay.ip,port:50000}],
          ["r",{candidateType:"relay",address:mode==="bad pair"?"1.1.1.1":relay.ip,port:50001}]
        ]);
      }
      close(){this.connectionState=this.iceConnectionState="closed";probe.closed=true;probe.incoming?.stop();}
    };
  },{mode,sdp,relay,screen});
  handlers.voice=body=>{
    if(body.action==="prepare")return {relay,ice:{urls:relay.urls,username:"synthetic",credential:"synthetic"},proof:"a".repeat(64),expires:now+60,
      voice_transport:mode==="prepare mismatch"?"other":"worker_relay"};
    if(body.action==="start")return {sdp:sdp.replaceAll("50000","50001").replace("a=sendonly","a=recvonly"),expires:now+1800,
      voice_transport:mode==="answer mismatch"?"other":"worker_relay",private_transcript:true};
    if(body.action==="end")return {ended:true};
    assert.equal(body.action,"update");
    const payload=JSON.parse(body.payload);
    assert.deepEqual(payload.tools,[]);assert.deepEqual(payload.responses,[]);
    assert.ok(!("seconds" in payload)&&!("through" in payload));
    return mode==="status leak"?{events:[{type:"session.thinking.append",content:"Forbidden payload"}]}:{events:[]};
  };
  await open();await p.click('[data-member="coordinator"]');
  await p.waitForSelector("#call:visible");await p.click("#call");
  const calls=action=>posts.filter(x=>x.op==="voice"&&x.body.action===action);
  if(mode==="prepare mismatch"||mode==="answer mismatch"){
    await p.waitForFunction(()=>audioLocal.stops===1);
    assert.equal(calls("prepare").length,1);
    assert.equal(calls("start").length,mode==="prepare mismatch"?0:1);
    assert.equal(await p.evaluate(()=>audioLocal.peers),mode==="prepare mismatch"?0:1);
    return;
  }
  await p.waitForFunction(()=>audioLocal.ready&&audioLocal.reads>0);
  assert.equal(await p.evaluate(()=>audioLocal.config.iceTransportPolicy),"relay");
  assert.equal(calls("prepare").length,1);
  assert.equal(calls("start").length,1);assert.equal(calls("start")[0].body.relay,"a".repeat(64));
  assert.equal(await p.evaluate(()=>audioLocal.video),screen?"sendonly":undefined);
  if(mode==="bad pair"){
    await p.waitForFunction(()=>audioLocal.stops===1);
    assert.ok(await p.isHidden("#mute"));return;
  }
  assert.deepEqual(await p.evaluate(()=>[audioLocal.track.enabled,audioLocal.incoming.enabled,audioLocal.plays]),[false,false,0]);
  assert.ok(await p.isHidden("#mute"));
  await p.evaluate(()=>{audioLocal.state="succeeded";});
  await p.clock.runFor(110);await p.waitForSelector("#mute");
  assert.deepEqual(await p.evaluate(()=>[audioLocal.track.enabled,audioLocal.incoming.enabled]),[true,true]);
  await p.click("#mute");assert.equal(await p.evaluate(()=>audioLocal.track.enabled),false);
  await p.click("#mute");assert.equal(await p.evaluate(()=>audioLocal.track.enabled),true);
  if(screen){
    await p.click("#share-screen");await p.waitForFunction(()=>audioLocal.sender.track===audioLocal.share);
    assert.deepEqual(await p.evaluate(()=>audioLocal.sent),[{type:"session.input_video",active:true}]);
    await p.click("#share-screen");await p.waitForFunction(()=>audioLocal.sender.track===null);
    assert.deepEqual(await p.evaluate(()=>audioLocal.sent),[{type:"session.input_video",active:true},{type:"session.input_video",active:false}]);
  }else assert.ok(await p.isHidden("#share-screen"));
  if(mode==="audio"){
    await p.fill("#draft","Private DM to the agent");
    await p.click("#post");await p.waitForSelector("#messages:has-text('Private DM to the agent')");
    assert.equal(posts.filter(x=>x.op==="message").length,1);
    assert.deepEqual(await p.evaluate(()=>audioLocal.sent),[]);
  }
  if(["display","display mismatch"].includes(mode)){
    const deck={type:"studio.display",presentation_id:"one",presentation:{title:"Exact display",steps:[{title:"Example",text:"Deliberately selected content"}]}};
    await p.evaluate(deck=>audioLocal.emit(deck),deck);
    await p.waitForSelector("#call-presentation:visible");
    assert.match(await p.locator("#call-presentation").innerText(),/Deliberately selected content/);
    assert.deepEqual(await p.evaluate(()=>audioLocal.sent),[{type:"studio.display.ack",id:"one"}]);
    await p.evaluate(deck=>audioLocal.emit(deck),deck);
    assert.deepEqual(await p.evaluate(()=>audioLocal.sent),[{type:"studio.display.ack",id:"one"},{type:"studio.display.ack",id:"one"}]);
    if(mode==="display mismatch"){
      deck.presentation.steps[0].text="Unexpected replacement";
      await p.evaluate(deck=>audioLocal.emit(deck),deck);
      await p.waitForFunction(()=>audioLocal.stops===1);
    }else{
      await p.evaluate(()=>audioLocal.emit({type:"studio.display",presentation_id:"stop",presentation:null}));
      assert.ok(await p.isHidden("#call-presentation"));
      assert.deepEqual(await p.evaluate(()=>audioLocal.sent.at(-1)),{type:"studio.display.ack",id:"stop"});
    }
  }
  if(mode==="display mismatch"){
    // The conflicting ID already closed the call.
  }else if(mode==="forbidden control"){
    await p.evaluate(()=>audioLocal.emit({type:"response.event",event:{type:"response.output_item.done",item:{type:"function_call",arguments:"secret"}}}));
    await p.waitForFunction(()=>audioLocal.stops===1);
  }else if(mode==="status leak"){
    await p.clock.runFor(12500);await p.waitForFunction(()=>audioLocal.stops===1);
  }else{
    await p.clock.runFor(12500);
    await p.click("#hangup");await p.evaluate(()=>audioLocal.emit({type:"session.closed",usage:{seconds:15}}));
  }
  await p.clock.runFor(1700);await p.waitForFunction(()=>audioLocal.closed);
  await p.waitForSelector("#call:visible");
  assert.equal(calls("start").length,1);
  assert.ok(await p.evaluate(()=>audioLocal.sent.every(e=>["session.close","session.input_video","studio.display.ack"].includes(e.type))));
  assert.equal(calls("end").length,1);
});
for(const size of [100,301])for(const width of [320,1180])test("Team projection · unchanged "+size+"-member roster retains nodes and focus at "+width,async t=>{
  const {p,open,handlers,reads}=await portal(t,{width});
  const roster=handlers.snapshot().members;roster.splice(1);
  for(let i=0;i<(size-1)/10&&roster.length<size;i++){
    const id="lead-"+i;
    roster.push({id,name:"Lead "+i,sector:"engineering",manager_id:"coordinator",role:"Lead",independent:true});
    for(let j=0;j<9&&roster.length<size;j++)roster.push({id:id+"-"+j,name:"Member "+i+" "+j,sector:"engineering",manager_id:id,role:"Contributor",independent:true});
  }
  const child=roster.find(p=>p.id==="lead-0-0");
  child.activity_status={source:"reported",state:"working",at:now,expires:now+20};
  const started=performance.now();
  await open();await p.click("#team-people");await p.waitForSelector("#people [data-member="+roster.at(-1).id+"]");
  const openMs=performance.now()-started;
  await p.locator('#filters [data-group=""]').focus();
  await p.evaluate(()=>{
    const roots=["people","branches","root","filters"];
    window.probe={added:0,removed:0};window.firstCard=document.querySelector("#people button:last-child");
    window.observer=new MutationObserver(list=>list.forEach(r=>{probe.added+=r.addedNodes.length;probe.removed+=r.removedNodes.length;}));
    for(const id of roots)observer.observe(document.getElementById(id),{subtree:true,childList:true});
  });
  const prior=reads.length,refresh=performance.now(),stamp=await p.textContent("#sync");
  await p.clock.fastForward(5200);
  await p.waitForFunction(n=>document.getElementById("sync").textContent.startsWith("Updated")&&document.getElementById("sync").textContent!==n,stamp);
  const stats=await p.evaluate(()=>({...probe,same:document.querySelector("#people button:last-child")===firstCard,
    filterFocus:document.activeElement?.matches('#filters [data-group=""]')}));
  console.log(JSON.stringify({size,width,openMs:Math.round(openMs),refreshDriveMs:Math.round(performance.now()-refresh),
    reads:reads.slice(prior),...stats}));
  assert.deepEqual(stats,{added:0,removed:0,same:true,filterFocus:true});
  assert.deepEqual(reads.slice(prior),["session","snapshot"]);
  // An actual status change must still paint, preserving filter selection/focus.
  roster[1].activity_status={source:"reported",state:"working",at:now,expires:now+120};
  await p.clock.fastForward(5200);
  await p.waitForSelector("#people [data-member=lead-0] .time:text-is('Working (reported)')");
  assert.ok(await p.locator('#filters [data-group=""]').evaluate(el=>document.activeElement===el));
  assert.ok(await p.locator('#filters [data-group=""]').evaluate(el=>el.getAttribute("aria-pressed")==="true"));
  // Unchanged status despite a fresh heartbeat must remain cheap.
  await p.evaluate(()=>{probe.added=probe.removed=0;});
  const previous=await p.textContent("#sync");
  roster[1].activity_status={...roster[1].activity_status,at:now+15,expires:now+135};
  child.activity_status={...child.activity_status,at:now+15,expires:now+135};
  await p.clock.fastForward(5200);
  await p.waitForFunction(n=>document.getElementById("sync").textContent.startsWith("Updated")&&document.getElementById("sync").textContent!==n,previous);
  assert.deepEqual(await p.evaluate(()=>probe),{added:0,removed:0});
  // The closed branch was retained. Expanding it must use the newest member
  // snapshot even after the original heartbeat's expiry.
  const current=handlers.snapshot;
  handlers.snapshot=()=>({...current(),now:now+30});
  const nextStamp=await p.textContent("#sync");
  await p.clock.fastForward(5200);
  await p.waitForFunction(n=>document.getElementById("sync").textContent.startsWith("Updated")&&document.getElementById("sync").textContent!==n,nextStamp);
  assert.deepEqual(await p.evaluate(()=>probe),{added:0,removed:0});
  await p.click("#team-hierarchy");
  await p.click('#branches [data-report-branch="lead-0"]');
  await p.waitForSelector("#branches [data-member=lead-0-0] .time:text-is('Working (reported)')");
  await p.locator('#filters [data-group=""]').focus();
  // The timer expiry is part of visible state; it cannot silently retain working.
  handlers.snapshot=()=>({now:now+140,enabled:false,version:7,usage:{calls:2,budget:0},members:roster,activity:[],cases:[],projects:[]});
  await p.clock.fastForward(5200);
  await p.waitForSelector("#branches [data-member=lead-0] .time:text-is('Activity unknown')");
  assert.ok(await p.locator('#filters [data-group=""]').evaluate(el=>document.activeElement===el));
});

for(const width of [320,1180])test("Email invitation · delivery pulse retains only the same authorized focused action at "+width,async t=>{
  const f=await emailPage(t,{width,invites:[{...pendingEmail,delivery:"queued"}]}),{p,email,posts}=f;
  const revoke=p.locator("#email-invitations").getByRole("button",{name:"Revoke"});
  await revoke.focus();
  assert.ok(await revoke.evaluate(el=>document.activeElement===el));
  email.invites[0].delivery="sent";await p.clock.fastForward(15100);
  await p.locator("#email-invitations").filter({hasText:"Invitation sent"}).waitFor();
  await revoke.filter({visible:true}).waitFor();
  assert.ok(await revoke.evaluate(el=>document.activeElement===el));
  assert.deepEqual(posts,[]);
  f.submit=()=>{email.invites[0].state="revoked";return f.submitReceipt();};
  p.once("dialog",d=>d.accept());await p.keyboard.press("Enter");
  await p.locator("#email-invitations").filter({hasText:"Revoked"}).waitFor();
  assert.deepEqual(emailWrites(posts),[{action:"email_revoke",ref:inviteRef,revision:1}]);
});

for(const changed of ["revision","revoked","moved"])test("Email invitation · background pulse does not focus after "+changed,async t=>{
  const f=await emailPage(t,{width:320,invites:[{...pendingEmail,delivery:"queued"}]}),{p,email,posts,handlers}=f;
  const revoke=p.locator("#email-invitations").getByRole("button",{name:"Revoke"});
  await revoke.focus();
  if(changed==="revision")email.invites[0].revision++;
  if(changed==="revoked")email.invites[0].state="revoked";
  email.invites[0].delivery="sent";
  if(changed==="moved"){
    const read=handlers.assembly,hold=Promise.withResolvers(),started=Promise.withResolvers();
    handlers.assembly=body=>{if(body)return read(body);started.resolve();return hold.promise;};
    const timing=p.clock.fastForward(15100);await started.promise;
    await p.focus("#sharing-title");
    hold.resolve(f.team);await timing;
  }else await p.clock.fastForward(15100);
  await p.locator("#email-invitations").filter({hasText:changed==="revoked"?"Revoked":"Invitation sent"}).waitFor();
  if(changed==="moved")assert.ok(await p.isVisible("#sharing-title:focus"));
  else assert.equal(await p.locator("#email-invitations button:focus").count(),0);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Work controls · current authorized conversation action retains focus after refresh at "+width,async t=>{
  const {p,start,handlers,posts,reads}=await chatDesk(t,width);
  const entry={id:44,member_id:"eng",title:"Sam",thread:"dm:eng",body:"Test on Android",created_at:now-60};
  const base=handlers.worklog;
  handlers.worklog=(...args)=>({...base(...args),links:{items:[entry]}});
  handlers.conversation=thread=>({thread,items:[entry]});
  handlers.messages=(member,b)=>({member,items:b?[entry]:[],before:b?null:60});
  await start();await p.click("#rail-tasks");
  await p.click("#rail-board .task-card");await p.click("#rail-board .task-conversation");
  const action=p.locator("#rail-board .task-open");
  await action.focus();
  const old=await action.elementHandle(), priorReads=reads.filter(op=>op==="messages").length;
  const top=(await action.boundingBox()).y;
  entry.body="Test on Android and iOS";
  await p.clock.fastForward(18000);
  await p.waitForSelector("#rail-board:has-text('Test on Android and iOS')");
  assert.ok(!await old.evaluate(el=>el.isConnected));
  assert.ok(await action.evaluate(el=>document.activeElement===el));
  assert.ok(Math.abs((await action.boundingBox()).y-top)<2);
  assert.equal(reads.filter(op=>op==="messages").length,priorReads);
  assert.deepEqual(posts,[]);
  await p.keyboard.press("Enter");await p.waitForSelector("#messages [data-message='44']:focus");
  assert.deepEqual(posts,[]);
});

for(const mode of ["held","moved"])test("Work controls · no stale conversation action focus after "+mode,async t=>{
  const {p,start,handlers,posts,reads}=await chatDesk(t,320);
  const entry={id:44,member_id:"eng",title:"Sam",thread:"dm:eng",body:"Test on Android",created_at:now-60};
  const base=handlers.worklog;
  handlers.worklog=(...args)=>({...base(...args),links:{items:[entry]}});
  handlers.conversation=thread=>({thread,items:[entry]});
  await start();await p.click("#rail-tasks");
  await p.click("#rail-board .task-card");await p.click("#rail-board .task-conversation");
  await p.focus("#rail-board .task-open");
  const before=reads.filter(op=>op==="messages").length;
  if(mode==="held"){
    entry.held=true;
    await p.clock.fastForward(18000);
    await p.waitForSelector("#rail-board:has-text('This message is no longer available')");
    assert.equal(await p.locator("#rail-board .task-open").count(),0);
    assert.ok(await p.isVisible("#rail-board .task-refresh:focus"));
  }else{
    const hold=Promise.withResolvers(),started=Promise.withResolvers();
    handlers.conversation=thread=>{started.resolve();return hold.promise;};
    const delayed=p.clock.fastForward(18000);await started.promise;
    await p.focus("#rail-close");
    entry.body="New source";
    hold.resolve({thread:"dm:eng",items:[entry]});await delayed;
    await p.waitForSelector("#rail-board:has-text('New source')");
    assert.ok(await p.isVisible("#rail-close:focus"));
  }
  assert.equal(reads.filter(op=>op==="messages").length,before);
  assert.deepEqual(posts,[]);
});

test("Work controls · same Back and replaced pagination cursor retain safe navigation",async t=>{
  const {p,start,handlers,posts,reads}=await chatDesk(t,390);
  const base=handlers.worklog;let before=42,summary="Original";
  handlers.worklog=(member,b,job,q)=>q.has("item")?{...base(member,b,job,q),summary}:
    {...base(member,b,job,q),before};
  await start();await p.click("#rail-tasks");
  const older=p.locator("#rail-board").getByRole("button",{name:"Earlier tasks"});
  await older.focus();
  const old=await older.elementHandle();
  before=43;await p.clock.fastForward(18000);
  await p.waitForFunction(el=>!el.isConnected,old);
  assert.ok(await p.isVisible("#rail-board .task-refresh:focus"));
  await p.click("#rail-board .task-card");
  await p.focus("#rail-board .task-back");
  summary="Updated";await p.clock.fastForward(18000);
  await p.waitForSelector("#rail-board:has-text('Updated')");
  assert.ok(await p.isVisible("#rail-board .task-back:focus"));
  await p.keyboard.press("Enter");await p.waitForSelector("#rail-board .task-card:focus");
  assert.deepEqual(posts,[]);
});

// A tablet keyboard can shrink only the visual viewport, even when its
// landscape width still uses the desktop-sized chat and Knowledge dock.
for(const width of [390,1024])test("Chat keyboard · visual viewport keeps draft actions visible at "+width,async t=>{
  const {p,posts}=await libraryDesk(t,390);
  await p.setViewportSize({width,height:768});
  await p.fill("#draft","Keep this draft while typing");
  await p.evaluate(()=>{
    Object.defineProperties(visualViewport,{height:{configurable:true,value:340},offsetTop:{configurable:true,value:36}});
    visualViewport.dispatchEvent(new Event("resize"));
  });
  await p.waitForSelector("#detail.keyboard");
  const fits=selector=>p.locator(selector).evaluate(el=>{
    const r=el.getBoundingClientRect(),view=visualViewport;
    return r.height>0&&r.top>=view.offsetTop-.5&&r.bottom<=view.offsetTop+view.height+.5;
  });
  assert.ok(await fits("#post"),"Send is inside the visible viewport");
  assert.ok(await fits("#detail"),"Chat is inside the visible viewport");
  await p.click("#top-knowledge");
  await p.click("#knowledge-search");
  await p.waitForSelector("#knowledge-search:focus");
  assert.ok(await fits("#knowledge"),"Knowledge is inside the visible viewport");
  assert.ok(await fits("#knowledge-close"),"Knowledge Close stays inside the visible viewport");
  await p.click("#knowledge-close");
  await p.evaluate(()=>{
    delete visualViewport.height;delete visualViewport.offsetTop;
    visualViewport.dispatchEvent(new Event("resize"));
  });
  assert.ok(await p.locator("#detail").evaluate(el=>el.clientHeight>340));
  assert.equal(await p.inputValue("#draft"),"Keep this draft while typing");
  assert.deepEqual(posts,[]);
});

for(const activation of ["tap","keyboard"])test("Chat launcher · mobile "+activation+" enters an appropriate visible rail control",async t=>{
  const {p,open,channel,posts}=await chatDesk(t,390);
  await open();
  if(activation==="tap")await p.tap("#show-chats");
  else await p.locator("#show-chats").press("Enter");
  await p.waitForSelector(channel);
  const focused=await p.evaluate(()=>document.activeElement.id);
  assert.equal(focused,activation==="tap"?"rail-close":"rail-search");
  await p.keyboard.press("Escape");
  await p.waitForSelector("#show-chats:focus");
  assert.deepEqual(posts,[]);
});

for(const [width,height] of [[320,340],[568,320],[1048,420],[1180,340]])for(const role of ["owner","viewer"])test("Workspace shell · long signed-in address and role remain visible "+role+" at "+width+"x"+height,async t=>{
  const {p,open,user,posts}=await portal(t,{role,width});
  await p.setViewportSize({width,height});
  user.email="long-studio-review-address.for.education.team@secondary.department.example.invalid";
  await open();
  const account=p.locator("#account"),label=user.email+" · "+role;
  assert.equal(await account.textContent(),label);
  const layout=await account.evaluate(el=>{
    const box=el.getBoundingClientRect(),range=document.createRange(),text=el.firstChild;
    range.setStart(text,text.length-el.textContent.split(" · ").at(-1).length);
    range.setEnd(text,text.length);
    const roleBounds=range.getBoundingClientRect();
    return {client:el.clientWidth,scroll:el.scrollWidth,roleLeft:roleBounds.left,roleRight:roleBounds.right,left:box.left,right:box.right,top:box.top,bottom:box.bottom};
  });
  assert.ok(layout.scroll<=layout.client+1&&layout.roleLeft>=layout.left-1&&layout.roleRight<=layout.right+1&&layout.roleRight<=width+1,JSON.stringify(layout));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  const signout=p.locator("#logout");
  await signout.focus();assert.ok(await signout.evaluate(el=>{
    const r=el.getBoundingClientRect();return el===document.activeElement&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight;
  }));
  const team=p.locator('#nav [data-view="team"]');await team.focus();
  assert.ok(await team.evaluate(el=>{const r=el.getBoundingClientRect();return el===document.activeElement&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight;}));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Historical recording receipt · invalid timing remains readable without media reads at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Lesson",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","dev-1"]},
    items:[{id:9,body:"Recorded lesson metadata.",member_id:"owner",created_at:now,
      media:[{id:"clip",mime:"audio/wav",size:100,analysis:[
        {actor:"eng",state:"sampled",duration:"unknown",samples:[{frames:null,count:1,audio_start:"missing"},{frames:[.125,.25],count:2,audio_start:"missing"}],cleanup:"unknown"},
        {actor:"dev-1",state:"audio_sent"}]}]}]});
  await open("/#activity");await enterHistory(p);await p.click("#conversations button");
  const analysis=p.locator(".analysis");await analysis.waitFor();await analysis.locator("summary").click();
  const copy=await analysis.innerText();assert.match(copy,/Sam.*Samples returned/);assert.match(copy,/Recorded timing details unavailable/);assert.match(copy,/Frames at 0.125s, 0.25s/);
  assert.match(copy,/Deletion status unknown/);assert.match(copy,/Alex Reed.*Audio sent inline/);
  assert.doesNotMatch(copy,/NaN|missing s|Deletion unconfirmed · 1-hour file expiry requested/);
  assert.ok(await p.getByText("Recorded lesson metadata.",{exact:true}).isVisible());
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});
for(const width of [320,1180])test("Inbox · capped window explains unread count at "+width,async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,width);
  const latest=Array.from({length:64},(_,i)=>({thread:"group:"+(i+1),id:100-i,title:"Group "+(i+1),sender:"eng",count:1,kind:"mention"}));
  let unread=67;
  handlers.inbox=()=>({unread,latest});
  await open("/#activity");await p.click("#open-inbox");
  assert.equal(await p.locator("#inbox-items button").count(),64);
  const dialog=p.locator("#chat-inbox"),hint=dialog.getByText("3 unread messages in other conversations are not shown in this list.",{exact:true});
  assert.equal(await p.getAttribute("#open-inbox","aria-label"),"Inbox, 67 unread");
  await hint.waitFor({timeout:2000});
  const first=p.locator("#inbox-items button").first();await first.focus();const original=await first.elementHandle();
  unread=65;await p.clock.fastForward(5500);
  await dialog.getByText("1 unread message in another conversation is not shown in this list.",{exact:true}).waitFor();
  assert.ok(await original.evaluate(el=>el.isConnected&&document.activeElement===el));
  unread=64;await p.clock.fastForward(5500);await p.waitForSelector("#inbox-window",{state:"hidden"});
  assert.ok(await original.evaluate(el=>el.isConnected&&document.activeElement===el));
  // A genuinely empty, fully read projection still says caught up.
  unread=0;latest.length=0;await p.clock.fastForward(5500);
  await dialog.getByText("You’re caught up.",{exact:true}).waitFor();
  assert.equal(await p.locator("#inbox-items button").count(),0);
  assert.ok(await p.isVisible("#inbox-close:focus"));
  assert.ok(await dialog.evaluate(e=>e.scrollWidth<=e.clientWidth));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Historical recording receipt · mixed timestamps retain valid evidence and truthful counts at "+width,async t=>{
  const {p,user,open,handlers,reads,posts}=await portal(t,{width});
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Lesson",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","dev-1"]},
    items:[{id:9,body:"Retained recording metadata.",member_id:"owner",created_at:now,
      media:[{id:"clip",mime:"audio/wav",size:100,analysis:[
        {actor:"eng",state:"sampled",duration:1.5,samples:[{frames:[.125,null,.25],count:3,audio_start:.5},
          {frames:[.75,-1],audio_start:null},{frames:[.9],count:0},{frames:[]},{frames:null,count:2}],cleanup:"unknown"},
        {actor:"dev-1",state:"sampled",duration:0,has_audio:false,samples:[{frames:[0,.1],count:2},
          {frames:[],count:0}],cleanup:"removed"}]}]}]});
  await open("/#activity");await enterHistory(p);await p.click("#conversations button");
  const analysis=p.locator(".analysis");await analysis.waitFor();await analysis.locator("summary").click();
  const rows=analysis.locator("p");assert.equal(await rows.count(),2);
  const mixed=await rows.first().innerText(),valid=await rows.nth(1).innerText();
  assert.match(mixed,/Sam.*Samples returned/);assert.match(mixed,/1.5s · audio track unknown/);
  assert.match(mixed,/Frames at 0.125s, 0.25s/);assert.match(mixed,/1 more frame · timestamp not shown/);
  assert.match(mixed,/Audio starts at 0.5s/);assert.match(mixed,/Frames at 0.75s/);assert.match(mixed,/Frames at 0.9s/);
  assert.equal((mixed.match(/Frame count unknown\./g)||[]).length,3);assert.match(mixed,/2 frames · timestamps not shown/);
  assert.match(mixed,/Recorded timing details unavailable/);assert.match(mixed,/Deletion status unknown/);
  assert.doesNotMatch(mixed,/-1s|NaN|No observed frames|Temporary file deleted|1-hour file expiry requested/);
  assert.match(valid,/Alex Reed.*Samples returned/);assert.match(valid,/0s · no audio track/);
  assert.match(valid,/Frames at 0s, 0.1s/);assert.match(valid,/No observed frames/);assert.match(valid,/Temporary file deleted/);
  assert.doesNotMatch(valid,/Frame count unknown|Recorded timing details unavailable|Audio starts/);
  assert.ok(await p.getByText("Retained recording metadata.",{exact:true}).isVisible());
  assert.equal(await p.locator("audio,video").count(),0);assert.ok(!reads.includes("media"));assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Storyboard keyboard preview, retry and moved focus at "+width,async t=>{
  const {p,open,posts,handlers,media}=await storyboardPage(t,width);
  let complete,ready;
  handlers.storyboard=body=>{
    assert.equal(body.action,"export");
    return new Promise(resolve=>{complete=resolve;ready();});
  };
  const packet={language:"en",pin:media.pin,duration_ms:8000,svg:'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"/>'};
  await open("/#activity");await p.click(".initiative summary");
  const preview=p.locator(".storyboard").getByRole("button",{name:"Preview",exact:true});
  const activate=async result=>{
    await preview.focus();
    const request=new Promise(resolve=>{ready=resolve;});
    await p.keyboard.press("Enter");await request;
    complete(result);
  };
  await activate({status:503,error:"Temporarily unavailable"});
  await p.getByText("Temporarily unavailable",{exact:true}).waitFor();
  await p.waitForSelector(".storyboard button:enabled");
  assert.ok(await preview.evaluate(el=>document.activeElement===el));
  const retried=new Promise(resolve=>{ready=resolve;});
  await p.keyboard.press("Enter");await retried;
  complete(packet);
  const stop=p.locator(".storyboard").getByRole("button",{name:"Stop preview",exact:true});
  await stop.waitFor();await p.waitForSelector(".storyboard button:enabled");
  assert.ok(await stop.evaluate(el=>document.activeElement===el));
  await p.keyboard.press("Enter");await preview.waitFor();
  assert.ok(await preview.evaluate(el=>document.activeElement===el));

  // A new explicit preview request may finish after the reader moves on.
  const request=new Promise(resolve=>{ready=resolve;});
  await p.keyboard.press("Enter");await request;
  await p.focus("#work-back");
  complete({status:503,error:"Temporarily unavailable"});
  await p.getByText("Temporarily unavailable",{exact:true}).waitFor();
  await p.waitForSelector(".storyboard button:enabled");
  assert.ok(await p.locator("#work-back").evaluate(el=>document.activeElement===el));
  assert.deepEqual(posts.map(r=>r.body.action),["export","export","export"]);
});

for(const width of [320,1180])test("Storyboard keyboard review and expiry return to safe text at "+width,async t=>{
  const {p,open,posts,handlers,media}=await storyboardPage(t,width);
  handlers.storyboard=body=>body.action==="approve"?{...media,review:"owner",review_id:1}:{status:409,error:"Expired"};
  await open("/#activity");await p.click(".initiative summary");
  const review=p.locator(".storyboard").getByRole("button",{name:"Review rights and claims",exact:true});
  await review.focus();
  p.once("dialog",d=>d.accept());await p.keyboard.press("Enter");
  await p.getByText(/Owner reviewed/).waitFor();
  assert.ok(await p.locator(".storyboard > strong").evaluate(el=>document.activeElement===el));
  const preview=p.locator(".storyboard").getByRole("button",{name:"Preview",exact:true});
  await preview.focus();await p.keyboard.press("Enter");
  const expired=p.getByText("This preview expired. Refresh Work.",{exact:true});
  await expired.waitFor();
  assert.ok(await expired.evaluate(el=>document.activeElement===el));
  assert.deepEqual(posts.map(r=>r.body.action),["approve","export"]);
});
for(const width of [320,1320])for(const move of ["Close","Back"])test("Knowledge · resolved dispute delayed "+move+" at "+width,async t=>{
  const {p,item,row,handlers,posts}=await libraryDesk(t,width);
  item.status="contested";
  const original=handlers.knowledge,pending=Promise.withResolvers(),started=Promise.withResolvers();
  handlers.knowledge=(...args)=>{
    if(args[3].has("item")){started.resolve();return pending.promise;}
    return original(...args);
  };
  await p.fill("#draft","Wait for confirmation.");await p.click("#top-knowledge");
  await p.click("#knowledge-issues");await row.waitFor();
  const trigger=move==="Close"?row.getByRole("button",{name:"Evidence",exact:true}):row.locator(".kb-card");
  await trigger.focus();await p.keyboard.press("Enter");await started.promise;
  const focus=p.locator(move==="Close"?"#knowledge-close":"#knowledge-back");
  await focus.focus();assert.ok(await focus.evaluate(el=>el===document.activeElement));
  pending.resolve({item:{...item,status:"proven"}});
  await p.waitForSelector("#knowledge-status:has-text('No disputed')");
  assert.equal(await row.count(),0);
  assert.equal(await p.evaluate(()=>document.activeElement.id),move==="Close"?"knowledge-close":"knowledge-issues");
  if(move==="Close"){await p.keyboard.press("Enter");await p.waitForSelector("#knowledge",{state:"hidden"});}
  else {
    assert.equal(await p.locator("#knowledge-back").isVisible(),false);
    const b=await p.locator("#knowledge-issues").boundingBox();
    assert.ok(b.y>=0&&b.y+b.height<=p.viewportSize().height,JSON.stringify(b));
  }
  assert.equal(await p.inputValue("#draft"),"Wait for confirmation.");assert.deepEqual(posts,[]);
});
for(const width of [320,1320])for(const focus of ["detail","back","close"])test("Knowledge · resolved dispute task return "+focus+" at "+width,async t=>{
  const {p,item,row,handlers,posts}=await libraryDesk(t,width);
  item.status="contested";
  await p.fill("#draft","Keep this draft.");await p.click("#top-knowledge");
  await p.click("#knowledge-issues");await row.waitFor();
  await row.getByRole("button",{name:"Source",exact:true}).click();
  await p.waitForSelector(".task-title:visible:has-text('Check the wallet upgrade')");
  item.status="proven";
  const previous=handlers.knowledge,pending=Promise.withResolvers(),started=Promise.withResolvers();
  const reload=Promise.withResolvers(),reloading=Promise.withResolvers();
  let detailRead=false;
  handlers.knowledge=(...args)=>{
    if(args[3].has("item")){detailRead=true;started.resolve();return pending.promise;}
    if(detailRead){reloading.resolve();return reload.promise;}
    return previous(...args);
  };
  await p.click(".task-back:visible:has-text('Knowledge')");await started.promise;
  await p.waitForSelector("#knowledge-detail:has-text('Opening')");
  assert.equal(await row.count(),0);
  const target=p.locator("#knowledge-"+focus);await target.focus();
  assert.ok(await target.evaluate(el=>el===document.activeElement));
  pending.resolve({item});await reloading.promise;
  const expected=focus==="close"?"knowledge-close":"knowledge-refresh";
  assert.equal(await p.evaluate(()=>document.activeElement.id),expected);
  assert.equal(await p.locator("#knowledge-issues").isVisible(),false);
  reload.resolve({items:[],before:"",total:0,disputed:0});
  await p.waitForSelector("#knowledge-status:has-text('No disputed')");
  assert.equal(await p.evaluate(()=>document.activeElement.id),expected);
  if(focus==="close"){await p.keyboard.press("Enter");await p.waitForSelector("#knowledge",{state:"hidden"});}
  else {
    const r=await p.locator("#knowledge-refresh").boundingBox();assert.ok(r.y>=0&&r.y+r.height<=p.viewportSize().height);
    await p.click("#knowledge-close");
  }
  assert.equal(await p.inputValue("#draft"),"Keep this draft.");assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Shared goal · current saved goal visible in Team and Work without another read at "+width,async t=>{
  const {p,open,handlers,config,user,posts,reads}=await portal(t,{width});
  const goal="Coordinate a release and publish reproducible test evidence. ".repeat(4).trim();
  Object.assign(config,independentConfig,{founder_pending:false,goal,shared_work:{enabled:true,goal}});
  user.briefing=true;user.conversations=true;
  const snap=handlers.snapshot();snap.members.forEach(m=>m.independent=true);
  handlers.snapshot=()=>({...snap,shared_work:{enabled:true,goal,revision:3},founder_pending:false});
  hostingFixture(handlers);
  handlers.assembly=()=>({...activeAssembly,independent:true,founder_pending:false,placed:3,invite:true,
    access:{...accessView,explicit:true,enabled:true,goal}});
  handlers.briefing=()=>({retired:[],items:[],threads:[]});
  await open();await p.waitForSelector("#workspace-goal:visible");
  const summary=p.locator("#workspace-goal"),text=p.locator("#workspace-goal-text");
  assert.equal(await text.textContent(),goal);
  assert.ok(await summary.evaluate(el=>{const line=el.querySelector("p");return line.clientHeight<=2*parseFloat(getComputedStyle(line).lineHeight)+1&&document.documentElement.scrollWidth<=innerWidth;}));
  await p.click("#workspace-work");await p.waitForSelector("#activity:visible");
  assert.ok(await summary.isVisible());assert.equal(await text.textContent(),goal);
  assert.ok(!reads.includes("settings")&&!reads.includes("assembly"));
  await p.click("#workspace-goal-link");await p.waitForSelector("#shared-goal:visible");
  assert.equal(await p.inputValue("#shared-goal"),goal);
  assert.ok(await summary.isHidden());
  await p.goBack();await p.waitForSelector("#activity:visible");await summary.waitFor();
  await p.click("#work-back");await p.waitForSelector("#team-sharing:visible");
  const nextGoal="Review the next release.";
  handlers.snapshot=()=>({...snap,shared_work:{enabled:false,goal:nextGoal,revision:4},founder_pending:false});
  await p.clock.fastForward(16000);await p.waitForSelector("#work-paused:visible");
  assert.equal(await text.textContent(),nextGoal);
  assert.match(await p.locator("#work-paused").innerText(),/Agents can still exchange messages/);
  assert.ok(await p.isHidden("#workspace-goal-link"));
  assert.ok(await summary.evaluate(el=>{const a=el.getBoundingClientRect(),b=document.querySelector("#work-paused").getBoundingClientRect();return a.top>=b.bottom||b.top>=a.bottom;}));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Shared goal · role guard does not display or retain owner goal at "+width,async t=>{
  const {p,open,handlers,posts}=await portal(t,{role:"viewer",width});
  const next=handlers.snapshot();next.members.forEach(m=>m.independent=true);
  handlers.snapshot=()=>({...next,shared_work:{enabled:true,goal:"Owner-only saved direction",revision:4}});
  await open();await p.waitForSelector("#team:visible");
  assert.ok(await p.isHidden("#workspace-goal"));
  assert.equal(await p.textContent("#workspace-goal-text"),"");assert.ok(await p.isHidden("#work-paused"));
  assert.deepEqual(posts,[]);
});

for(const width of [320,390,1180])test("Workspace hierarchy · Team and Work share the compact header and reachable controls at "+width,async t=>{
  const {p,open,handlers,config,user,posts}=await portal(t,{width});
  const goal="Coordinate release evidence and improve developer onboarding.";
  Object.assign(config,independentConfig,{founder_pending:false,shared_work:{enabled:true,goal}});
  user.briefing=true;user.conversations=true;
  const snap=handlers.snapshot();snap.members.forEach(m=>m.independent=true);
  handlers.snapshot=()=>({...snap,shared_work:{enabled:true,goal,revision:3},founder_pending:false});
  hostingFixture(handlers);handlers.briefing=()=>({retired:[],items:[],threads:[]});
  const geometry=()=>p.evaluate(()=>{
    const rect=s=>document.querySelector(s).getBoundingClientRect();
    return {heading:getComputedStyle(document.querySelector("#heading")).fontSize,
      intro:rect(".intro").height,stats:rect(".stats").top,goal:rect("#workspace-goal").top,
      width:innerWidth,documentWidth:document.documentElement.scrollWidth,
      work:rect("#workspace-work").height,back:rect("#work-back").height,link:rect("#workspace-goal-link").height,
      ask:rect("#ask-aster").height,settings:rect("#team-sharing").height,
      knowledge:rect("#open-knowledge").top,team:rect("#team").top};
  });
  await open();await p.waitForSelector("#workspace-goal:visible");
  const team=await geometry();await p.click("#workspace-work");await p.waitForSelector("#task-directory:visible");
  const work=await geometry();
  assert.equal(work.heading,team.heading);assert.ok(Math.abs(work.intro-team.intro)<1);
  assert.ok(Math.abs(work.stats-team.stats)<1&&Math.abs(work.goal-team.goal)<1);
  assert.ok(Math.abs(work.knowledge-team.team)<1);
  assert.equal(team.documentWidth,width);assert.equal(work.documentWidth,width);
  if(width<500)for(const n of [team.work,team.link,team.ask,team.settings,work.back,work.link])assert.ok(n>=44,n);
  await p.click("#work-back");await p.waitForSelector("#team:visible");assert.equal(await p.innerText("#heading"),"The team");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("History modal · failed read retry and keyboard pager preserve focus at "+width,async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width});
  user.briefing=true;
  let fail=true,gate;
  handlers.briefing=(_,before,job,q)=>fail?{status:503,error:"Temporarily unavailable"}:gate?.promise||({
    retired:[],items:[],more_threads:!q.has("page"),
    threads:[{thread:"dm:eng",preview:"Page "+(q.get("page")||1),created_at:now}]});
  await open();await enterHistory(p);
  await p.waitForSelector("#history-retry");
  assert.match(await p.innerText("#conversations"),/couldn’t be loaded/);
  fail=false;
  await p.locator("#history-retry").press("Enter");
  await p.waitForSelector("#conversations [data-thread='dm:eng']:focus");
  gate=Promise.withResolvers();
  await p.locator("#chat-more").press("Enter");
  try{
    await p.waitForSelector("#work-history-title:focus");
    assert.ok(await p.locator("#work-history-title").evaluate(e=>e.getBoundingClientRect().top>=0));
    gate.resolve({retired:[],items:[],more_threads:false,threads:[{thread:"dm:eng",preview:"Page 2",created_at:now}]});
    await p.waitForSelector("#conversations [data-thread='dm:eng']:focus");
    assert.match(await p.innerText("#conversations"),/Page 2/);
  }finally{gate.resolve({retired:[],items:[],threads:[]});}
  gate=null;
  await p.locator("#chat-back").press("Enter");
  await p.waitForSelector("#conversations [data-thread='dm:eng']:focus");
  assert.match(await p.innerText("#conversations"),/Page 1/);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("History modal · delayed return respects deliberate newer filter focus at "+width,async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,width);
  await pauseBeforeOpen(p,2);
  const rows={retired:[],items:[],threads:[{thread:"dm:eng",preview:"Earlier",created_at:now}]};
  handlers.briefing=()=>rows;
  await open();await enterHistory(p);
  await p.locator('#conversations [data-thread="dm:eng"]').press("Enter");
  await p.waitForSelector("#messages article");
  const gate=Promise.withResolvers();handlers.briefing=()=>gate.promise;
  try{
    await p.locator("#close").press("Enter");
    await p.waitForSelector("#history-close:focus");
    await p.locator('#chat-filter [data-kind="dm"]').focus();
    gate.resolve(rows);
    await p.waitForSelector("#conversations [data-thread='dm:eng']");
    assert.ok(await p.locator('#chat-filter [data-kind="dm"]').evaluate(e=>document.activeElement===e));
    assert.deepEqual(posts,[]);
  }finally{gate.resolve(rows);}
});

for(const width of [320,1180])test("History modal · disappearing filter returns focus to selected filter at "+width,async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,width);
  await pauseBeforeOpen(p,2);
  const rows={retired:[],items:[],stale_groups:1,more_threads:true,
    threads:[{thread:"dm:eng",preview:"Earlier",created_at:now}]};
  handlers.briefing=()=>rows;
  await open();await enterHistory(p);
  await p.waitForSelector("#stale-filter:visible");
  const direct=p.locator('#chat-filter [data-kind="dm"]');
  const all=p.locator('#chat-filter [data-kind=""]');
  const stale=p.locator("#stale-filter");
  // Each remote filter change has a current response pending. A reader may
  // focus a still-visible filter while waiting, without selecting it.
  for(const preserve of [false,true]){
    const gate=Promise.withResolvers();handlers.briefing=()=>gate.promise;
    try{
      await direct.press("Enter");
      await p.waitForSelector('#chat-filter [data-kind="dm"][aria-pressed="true"]');
      await (preserve?all:stale).focus();
      gate.resolve({...rows,stale_groups:0});
      await p.waitForSelector("#stale-filter",{state:"hidden"});
      assert.ok(await (preserve?all:direct).evaluate(e=>document.activeElement===e));
      handlers.briefing=()=>rows;
      await all.press("Enter");
      await p.waitForSelector("#stale-filter:visible");
    }finally{gate.resolve(rows);}
  }
  assert.deepEqual(posts,[]);
});

for(const [width,height] of [[320,240],[568,300],[320,760],[1180,760]])test("History modal · failed page reveals only the owned retry at "+width+"x"+height,async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width});
  await p.setViewportSize({width,height});user.briefing=true;
  const response=(page=1)=>({retired:[],items:[],more_threads:page===1,
    threads:[{thread:"dm:eng",preview:"Page "+page,created_at:now}]});
  let gate;
  handlers.briefing=(_,before,job,q)=>gate?.promise||response(Number(q.get("page")||1));
  await open();await enterHistory(p);
  for(const moved of [false,true]){
    await p.waitForSelector("#chat-more:visible");
    gate=Promise.withResolvers();
    try{
      await p.locator("#chat-more").press("Enter");
      await p.waitForSelector("#work-history-title:focus");
      if(moved){
        await p.locator("#history-close").focus();
        await p.locator("#chat-history").evaluate(el=>el.scrollTop=0);
      }
      gate.resolve({status:503,error:"Temporarily unavailable"});
      const retry=p.locator("#history-retry");
      await retry.waitFor();
      if(moved){
        assert.ok(await p.locator("#history-close").evaluate(el=>document.activeElement===el));
        assert.equal(await p.locator("#chat-history").evaluate(el=>el.scrollTop),0);
      }else{
        assert.ok(await retry.evaluate(el=>{
          const d=document.querySelector("#chat-history").getBoundingClientRect(),r=el.getBoundingClientRect();
          return document.activeElement===el&&r.top>=d.top&&r.bottom<=d.bottom&&
            el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }),JSON.stringify({retry:await retry.boundingBox(),dialog:await p.locator("#chat-history").boundingBox()}));
      }
    }finally{gate.resolve(response(2));}
    gate=null;
    await p.locator("#history-retry").press("Enter");
    await p.waitForSelector("#conversations:has-text('Page 2')");
    await p.locator("#chat-back").press("Enter");
    await p.waitForSelector("#conversations:has-text('Page 1')");
  }
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("History return · moving away and back releases the pending focus at "+width,async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,width);
  await pauseBeforeOpen(p,2);
  const rows={retired:[],items:[],threads:[{thread:"dm:eng",preview:"Earlier",created_at:now}]};
  handlers.briefing=()=>rows;
  await open();await enterHistory(p);
  await p.locator('#conversations [data-thread="dm:eng"]').press("Enter");
  await p.waitForSelector("#messages article");
  const gate=Promise.withResolvers();handlers.briefing=()=>gate.promise;
  try{
    await p.locator("#close").press("Enter");
    await p.waitForSelector("#history-close:focus");
    await p.locator('#chat-filter [data-kind=""]').focus();
    await p.locator("#history-close").focus();
    gate.resolve(rows);
    await p.waitForSelector("#conversations [data-thread='dm:eng']");
    assert.ok(await p.locator("#history-close").evaluate(el=>document.activeElement===el));
    assert.deepEqual(posts,[]);
  }finally{gate.resolve(rows);}
});

for(const width of [320,1180])for(const clipped of [true,false])test("History passive filter removal · preserves "+(clipped?"clipped":"offscreen")+" focus viewport at "+width,async t=>{
  const {p,open,handlers,posts}=await chatDesk(t,width);
  await p.setViewportSize({width,height:480});await pauseBeforeOpen(p,2);
  const data={retired:[],items:[],stale_groups:1,threads:Array.from({length:6},(_,i)=>({
    thread:"group:"+(i+1),title:"Discussion "+i,preview:"Long current conversation ".repeat(12),created_at:now-i}))};
  handlers.briefing=()=>data;
  await open();await enterHistory(p);
  const stale=p.locator("#stale-filter");await stale.waitFor();
  await stale.focus();
  const before=await stale.evaluate((el,clipped)=>{
    const box=document.querySelector("#chat-history");
    box.scrollTop+=el.getBoundingClientRect().top-box.getBoundingClientRect().top+(clipped?8:el.offsetHeight+12);
    const r=el.getBoundingClientRect(),d=box.getBoundingClientRect();
    return {scroll:box.scrollTop,top:r.top,bottom:r.bottom,dialogTop:d.top};
  },clipped);
  assert.ok(before.top<before.dialogTop&&(clipped?before.bottom>before.dialogTop:before.bottom<before.dialogTop),JSON.stringify(before));
  data.stale_groups=0;
  await p.clock.fastForward(15100);
  await stale.waitFor({state:"hidden"});
  const all=p.locator('#chat-filter [data-kind=""]');
  assert.ok(await all.evaluate(el=>document.activeElement===el));
  const after=await p.locator("#chat-history").evaluate(el=>el.scrollTop);
  assert.ok(Math.abs(after-before.scroll)<=1,JSON.stringify({before,after}));
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Workspace history · Back and Forward retain a safe visible Team or Work launcher at "+width,async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width});
  user.briefing=true;handlers.briefing=()=>({retired:[],items:[],threads:[]});
  await open("/#team");
  await p.locator("#workspace-work").press("Enter");
  await p.waitForSelector("#work-back:focus");
  await p.goBack();await p.waitForSelector("#team:visible");
  assert.ok(await p.locator("#workspace-work").evaluate(el=>document.activeElement===el&&el.getBoundingClientRect().top>=0&&el.getBoundingClientRect().bottom<=innerHeight));
  await p.goForward();await p.waitForSelector("#activity:visible");
  assert.ok(await p.locator("#work-back").evaluate(el=>document.activeElement===el&&el.getBoundingClientRect().top>=0&&el.getBoundingClientRect().bottom<=innerHeight));
  assert.deepEqual(posts,[]);
});
