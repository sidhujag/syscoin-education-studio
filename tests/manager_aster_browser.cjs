// Isolated local fixtures for the public shortcut and private Manager links.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="http://localhost:39881", studio="/organization/?view=studio", run="b".repeat(32);
const room="/organization/?view=room&member=coordinator";
const files={"/":"index.html","/dashboard.css":"dashboard.css","/dashboard.js":"dashboard.js",
  "/manager/":"manager.html","/manager.js":"manager.js","/manager.css":"manager.css","/syscoin-mark.svg":"syscoin-mark.svg"};
let browser;
before(async()=>{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

for (const width of [320,461,621,1280]) test("Dashboard and Manager open only Aster’s private view at "+width+"px",async t=>{
  const context=await browser.newContext({viewport:{width,height:800},isMobile:width<600,serviceWorkers:"block"});
  const privateRequests=[],unexpected=[],destinations=[];
  let signed=false;
  const common={request_id:"owner-navigation-1",created_at:"2026-12-15T01:00:00Z",status:"done"};
  const target={kind:"organization",id:"studio"};
  const data={conversation:[
    {...common,role:"owner",text:"Give Aster the checked research. Owner-only marker."},
    {...common,role:"manager",source:"local",text:"Choose a team in Aster’s private view.",links:[
      target,{...target,label:"Brief Aster",run_id:run},{...target,id:"room"},
      {...target,id:"room",run_id:run},{...target,id:"room&join=true"},{...target,id:["room"]},
      {...target,id:"studio&start=true"},{...target,run_id:""},{...target,run_id:run+"&go=1"},
      {...target,run_id:[run]},{...target,id:"",run_id:run},{...target,id:"other"}
    ]}],commissions:[],desks:[],standup:{counts:{open_attention:160},active:[]},preview_reviews:[]};
  context.setDefaultTimeout(4000);
  context.on("weberror",error=>unexpected.push(error.error().message));
  t.after(async()=>{await context.close();assert.deepEqual(unexpected,[]);});
  await context.route("**/*",route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==="GET"&&url.origin===origin){
      if(files[url.pathname])return route.fulfill({path:path.join(__dirname,"../web",files[url.pathname])});
      if(url.pathname==="/api/state")return route.fulfill({json:{
        runs:[],tasks:[],events:[],sources:[],config:{model_provider:"codex"},health:{ready:true,active_runs:0}}});
      if(url.pathname.startsWith("/api/private/"))privateRequests.push(url.pathname);
      if(url.pathname==="/api/private/manager/session")return route.fulfill({json:{authenticated:signed}});
      if(signed&&url.pathname==="/api/private/manager")return route.fulfill({json:data});
      if([studio,studio+"&source="+run,room].includes(url.pathname+url.search)){
        destinations.push(req.url());
        return route.fulfill({contentType:"text/html",body:"<title>Owner-only fixture</title>"});
      }
    }
    unexpected.push(req.method()+" "+req.url());
    return route.abort();
  });
  const page=await context.newPage();
  const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  const shot=async name=>{
    if(process.env.MANAGER_ASTER_SHOTS)await page.screenshot({
      path:path.join(process.env.MANAGER_ASTER_SHOTS,name+"-"+width+".png")});
  };
  await page.goto(origin);
  await page.locator('#connection[data-state="ready"]').waitFor();
  const overview=page.getByRole("link",{name:/Aster’s overview/});
  assert.equal(await overview.getAttribute("href"),studio);
  assert.match(await overview.innerText(),/Owner only/);
  assert.deepEqual(privateRequests,[]);
  await fits();
  await shot("home");
  await overview.click();
  await page.waitForURL(origin+studio);
  await page.goto(origin+"/manager/");
  await page.locator("#gate:visible").waitFor();
  assert.ok(await page.locator("#owner-nav").isHidden());
  assert.equal(await page.locator("#thread a").count(),0);
  signed=true;
  await page.reload();
  const anchor=page.getByRole("link",{name:"Brief Aster",exact:true});
  await anchor.waitFor();
  await fits();
  await shot("manager");
  assert.deepEqual(await page.locator("#thread a").evaluateAll(nodes=>nodes.map(a=>a.getAttribute("href"))),
    [studio,studio+"&source="+run,room]);
  assert.equal(await anchor.getAttribute("rel"),"noopener noreferrer");
  const [popup]=await Promise.all([context.waitForEvent("page"),anchor.click()]);
  await popup.waitForLoadState();
  assert.ok(await popup.evaluate(()=>opener===null));
  const standup=page.getByRole("link",{name:"Open Standup",exact:true});
  assert.equal(await standup.getAttribute("rel"),"noopener noreferrer");
  const [standupTab]=await Promise.all([context.waitForEvent("page"),standup.click()]);
  await standupTab.waitForLoadState();
  assert.ok(await standupTab.evaluate(()=>opener===null));
  assert.deepEqual(destinations,[origin+studio,origin+studio+"&source="+run,origin+room]);
  assert.equal(await page.locator("#thread").getByText(/Owner-only marker/).count(),1);
});
