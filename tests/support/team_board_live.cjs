// Child of tests.test_team_board_live. The only network transport is the
// parent's in-process HTTP client. No fixtures replace Studio responses.
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {createInterface}=require("node:readline");
const {chromium}=require("playwright-core");
const {headers}=require("../../vercel.json");

const input=createInterface({input:process.stdin});
const pending=[];
input.on("line",line=>pending.shift()(JSON.parse(line)));
function exchange(request){
  return new Promise(resolve=>{
    pending.push(resolve);
    if(request)process.stdout.write(JSON.stringify(request)+"\n");
  });
}

async function run(){
  const data=await exchange();
  const browser=await chromium.launch({executablePath:process.env.CHROME_PATH});
  const p=await browser.newPage({viewport:{width:1180,height:800},offline:true,
    reducedMotion:"reduce",hasTouch:true,serviceWorkers:"block"});
  p.setDefaultTimeout(10000);
  const reads=[],posts=[],observed=[],errors=[];
  const evidence=process.env.STUDIO_TEAM_BOARD_EVIDENCE;
  if(evidence)fs.mkdirSync(evidence,{recursive:true});
  async function capture(label){
    if(evidence)await p.screenshot({path:path.join(evidence,label+".png")});
  }
  let loseBoard=true;
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",m=>{if(m.text().includes("Content Security Policy"))errors.push(m.text());});
  await p.context().addCookies([{...data.cookie,url:data.origin,secure:true,httpOnly:true,sameSite:"Strict"}]);
  // Exercise Studio's ordinary HTTP fallback without connecting a live stream.
  await p.routeWebSocket("**/*",ws=>ws.close());
  await p.route("**/*",async route=>{
    const req=route.request(),url=new URL(req.url());
    try{
      assert.equal(url.origin,data.origin);
      if(url.pathname!=="/api/studio"){
        const file=url.pathname.slice(1)||"index.html";
        assert.ok(data.assets.includes(file),"Not a shipped asset: "+file);
        const rules=headers.filter(rule=>new RegExp("^"+rule.source+"$").test(url.pathname));
        return await route.fulfill({path:path.join(__dirname,"../../portal",file),
          headers:Object.fromEntries(rules.flatMap(rule=>rule.headers.map(h=>[h.key,h.value])))});
      }
      const fields=Object.fromEntries(url.searchParams),op=fields.op;
      if(req.method()==="GET")reads.push(fields);
      else if(op==="apps"&&req.postDataJSON().action==="catalog")reads.push({op,action:"catalog"});
      else posts.push({op,body:req.postDataJSON()});
      const reply=await exchange({method:req.method(),url:url.pathname+url.search,
        headers:await req.allHeaders(),content:req.postData()});
      reply.body=Buffer.from(reply.body,"base64");
      assert.equal(reply.status,200,op+" failed: "+reply.body.subarray(0,150));
      if(op==="team-board"&&!fields.lane){
        const {lanes,decisions}=JSON.parse(reply.body);
        observed.push({decisions:decisions.count,lanes:Object.fromEntries(lanes.map(l=>[l.id,l.count]))});
      }
      if(op==="team-board"&&loseBoard){
        loseBoard=false;
        return await route.abort("failed");
      }
      await route.fulfill(reply);
    }catch(e){
      errors.push(e.message);
      await route.abort().catch(()=>{});
    }
  });

  const board=p.locator("#team-board");
  const card=board.locator('.team-card[data-task-key="'+data.key+'"]');
  const task=p.locator("#team-task");
  const request=board.locator('.board-decision[data-decision-id="'+data.decision+'"]');
  const visible=(root,text)=>root.getByText(text,{exact:false}).first().waitFor();
  const thread="group:"+data.room;
  try{
    await p.goto(data.origin);
    const retry=board.locator(".board-retry");
    await retry.waitFor();
    await capture("01-read-failure");
    await retry.press("Enter");
    await card.waitFor();
    assert.equal(await p.getAttribute("#team-work","aria-pressed"),"true");
    await visible(card,data.title);
    await visible(card,data.blocker);
    await visible(request,data.question);
    await visible(request,data.name);
    await card.locator('[data-portrait="a'+data.asset+'"]').waitFor();
    await p.locator("#nav .apps-directory").waitFor();
    const count=p.locator("#team-work #work-count");
    assert.equal(await count.textContent(),"1");
    assert.equal(await board.locator(".board-decision").count(),1);
    assert.equal(observed.at(-1).decisions,1);
    assert.equal(observed.at(-1).lanes.attention,1);
    assert.equal(observed.at(-1).lanes.ready,data.ready.length);
    assert.equal(await board.locator('[data-lane="attention"] .team-card').count(),1);
    assert.ok(observed.length>=2);
    assert.deepEqual(posts,[]);
    await capture("02-recovered-1180");
    for(const [width,height] of [[1180,360],[390,844],[568,300],[320,640]]){
      await p.setViewportSize({width,height});
      await card.waitFor();
      assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),width+"px overflow");
      const overlap=await p.evaluate(()=>{
        const brand=document.querySelector(".mast .brand").getBoundingClientRect();
        const team=document.querySelector("#nav [data-view=team]").getBoundingClientRect();
        return brand.bottom>team.top&&team.bottom>brand.top?brand.right-team.left:0;
      });
      if(overlap>1)errors.push(width+"px brand overlaps Team by "+overlap);
      // A rendered but offscreen prompt or blocker fails the first look.
      for(const [root,selector] of [[request,".decision-prompt"],[request,".decision-review"],
        [card,".team-objective"],[card,".team-progress"],[card,".team-owner"]]){
        const clear=await root.locator(selector).evaluate(el=>{
          const r=el.getBoundingClientRect(),x=r.left+r.width/2;
          return r.width>0&&r.height>0&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight&&
            el.closest("button").contains(document.elementFromPoint(x,r.top+r.height/2));
        });
        assert.ok(clear,width+"px "+selector+" should be visible without scrolling");
      }
      await capture("03-board-"+width);
    }
    const ready=board.locator('[data-lane="ready"] .team-card');
    await board.locator(".ready-jump").tap();
    assert.equal(await ready.count(),3);
    assert.ok(await ready.first().evaluate(el=>el===document.activeElement));
    const startPage=reads.length;
    await board.locator('[data-board-action="ready-next"]').press("Enter");
    await ready.nth(3).waitFor();
    assert.deepEqual(await ready.evaluateAll(items=>items.map(el=>el.dataset.taskKey).sort()),data.ready.slice().sort());
    const pageReads=reads.slice(startPage).filter(r=>r.op==="team-board");
    assert.equal(pageReads.length,1);
    assert.ok(pageReads[0].ready&&!pageReads[0].lane&&!pageReads[0].before);
    assert.ok(await ready.nth(3).evaluate(el=>el===document.activeElement));
    await capture("03-expanded-320");
    await board.locator('[data-board-action="ready-previous"]').press("Enter");
    await ready.nth(3).waitFor({state:"detached"});
    assert.ok(await ready.first().evaluate(el=>el===document.activeElement));
    await card.press("Enter");
    await visible(task,data.update);
    await visible(task,data.blocker);
    await visible(task,data.action);
    assert.equal(await task.locator(".task-state").innerText(),"Blocked");
    await capture("04-task-320");
    assert.ok(await task.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await p.keyboard.press("Escape");
    await task.waitFor({state:"hidden"});
    assert.ok(await card.evaluate(el=>el===document.activeElement));
    await p.setViewportSize({width:1180,height:800});
    await card.click();
    const work=task.locator("#team-task-work");
    const source=work.locator('[data-source="'+thread+':'+data.event+'"]');
    await visible(work,data.title);
    await source.waitFor();
    assert.deepEqual(reads.filter(r=>["messages","conversation"].includes(r.op)),[]);
    await capture("05-worklog");
    await source.press("Enter");
    await work.locator(".task-open").click();
    await visible(p.locator("#messages"),data.message);
    await capture("05-source");
    await p.locator("#close").click();
    // Back to task restores the exact authorized source, skipping the preview.
    await source.waitFor();
    assert.ok(await source.evaluate(el=>el===document.activeElement));
    await p.locator("#team-task-close").click();
    await card.waitFor();
    await p.locator("#workspace-work").click();
    await visible(p.locator("#task-directory"),data.title);
    await p.locator("#work-back").click();
    await card.waitFor();
    await p.locator("#team-people").click();
    await visible(p.locator("#people"),data.name);
    await count.waitFor();
    assert.equal(await count.innerText(),"1");
    await capture("05-people");
    await p.locator("#team-hierarchy").click();
    await visible(p.locator("#team-map"),"Coordinator Lead");
    await capture("05-hierarchy");
    await p.locator("#team-work").click();
    await visible(board,data.question);
    assert.ok(reads.some(r=>r.op==="worklog"&&r.item===data.key));
    assert.ok(reads.filter(r=>r.op==="conversation").every(r=>r.member===thread&&r.before===String(data.event+1)));
    assert.deepEqual(posts,[]);

    await request.click();
    const decision=p.getByRole("dialog",{name:"Owner decision"});
    await visible(decision,data.question);
    await decision.getByRole("textbox").fill(data.answer);
    await capture("06-decision");
    await p.setViewportSize({width:320,height:640});
    assert.equal(await decision.getByRole("textbox").inputValue(),data.answer);
    assert.ok(await decision.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await capture("06-decision-320");
    await decision.getByRole("button",{name:"Send decision"}).tap();
    await decision.waitFor({state:"hidden"});
    await request.waitFor({state:"hidden"});
    await p.locator("#team-work #work-count[hidden]").waitFor({state:"attached"});
    assert.equal(await count.textContent(),"");
    await card.waitFor();
    assert.equal(posts.length,1);
    const answer=posts[0];
    assert.equal(answer.op,"decision");
    assert.equal(answer.body.event_id,data.decision);
    assert.equal(answer.body.member_id,data.member);
    assert.equal(answer.body.body,data.answer);

    // A separate signed actor clears the blocker. Wait for a real poll.
    await exchange({action:"resume"});
    await board.locator('[data-lane="working"] .team-card').getByText("Received the transcript.").waitFor({timeout:30000});
    assert.equal(observed.at(-1).decisions,0);
    assert.equal(observed.at(-1).lanes.working,1);
    assert.equal(observed.at(-1).lanes.attention,0);
    assert.ok(!(await card.innerText()).includes(data.blocker));
    await visible(p.locator("#team-working"),/1 (?:member )?reported working/);
    await capture("07-resumed-320");
    await p.locator("#team-working").tap();
    await visible(p.locator("#people"),data.name);
    assert.equal(await p.locator("#people .person").count(),1);
    for(const [area,width,height] of [["people",320,640],["team-map",568,300]]){
      await p.setViewportSize({width,height});
      if(area==="team-map")await p.locator("#team-hierarchy").tap();
      const assignment=p.locator("#"+area+' .task-jump[data-task-key="'+data.key+'"]');
      await assignment.scrollIntoViewIfNeeded();
      assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await capture("07-"+area+"-"+width);
      await assignment.tap();
      await visible(work,data.title);
      await visible(work,"Received the transcript.");
      assert.equal(await work.locator(".task-state").innerText(),"In progress");
      assert.ok(!(await work.locator(".task-next").innerText()).includes(data.blocker));
      await capture("07-task-"+width);
      await p.locator("#team-task-close").tap();
      assert.ok(await assignment.evaluate(el=>el===document.activeElement));
    }
    await p.setViewportSize({width:1180,height:800});
    await p.locator("#team-work").tap();
    await board.locator('#board-lanes > [data-lane="ready"]:first-child').waitFor();
    await card.waitFor();
    await capture("07-resumed");
    const beforeChats=reads.filter(r=>["messages","conversation"].includes(r.op));
    await p.locator("#show-chats").click();
    const room=p.locator('#rail-channels [data-thread="'+thread+'"]');
    await room.waitFor();
    assert.deepEqual(reads.filter(r=>["messages","conversation"].includes(r.op)),beforeChats);
    await room.click();
    await visible(p.locator("#messages"),data.message);
    const draft=p.locator("#draft");
    await draft.fill(data.post);
    const linked=p.locator('#messages [data-message="'+data.event+'"] .linked-task');
    await linked.press("Enter");
    await p.locator("#side-work .task-title:focus").waitFor();
    await visible(p.locator("#side-work"),data.title);
    await capture("08-linked-task");
    await p.keyboard.press("Escape");
    assert.ok(await linked.evaluate(el=>el===document.activeElement));
    assert.equal(await draft.inputValue(),data.post);
    await p.locator("#post").click();
    await visible(p.locator("#messages"),data.post);
    await capture("09-channel");
    assert.ok(posts.filter(r=>r.op==="seen").every(r=>r.body.thread===thread));
    const sent=posts.find(r=>r.op==="group-message").body;
    assert.equal(sent.group_id,data.room);
    assert.equal(sent.revision,1);
    assert.equal(sent.body,data.post);
    assert.ok(reads.some(r=>r.op==="conversation"&&r.member===thread));
    assert.deepEqual(reads.filter(r=>r.op==="messages"||r.op==="conversation"&&r.member!==thread),[]);
    // Only an explicit choice may load the recipient's private conversation.
    const dm="dm:"+data.member;
    await p.locator('#rail-dms [data-thread="'+dm+'"]').click();
    await visible(p.locator("#messages"),data.answer);
    await visible(p.locator("#messages"),data.question);
    assert.equal(await draft.inputValue(),"");
    assert.ok(!(await p.locator("#messages").innerText()).includes(data.post));
    await capture("10-private-direction");
    await p.locator("#close").click();
    await card.waitFor();
    assert.ok(reads.some(r=>r.op==="messages"&&r.member===data.member));
    assert.deepEqual(reads.filter(r=>r.op==="messages"&&r.member!==data.member),[]);
    assert.deepEqual(posts.filter(r=>r.op!=="seen").map(r=>r.op),["decision","group-message"]);
    assert.ok(posts.filter(r=>r.op==="seen").every(r=>[thread,dm].includes(r.body.thread)));

    const native="group:"+data.native, start=posts.length, previous=reads.length;
    const actions=()=>posts.slice(start).filter(r=>r.op!=="seen");
    await p.locator("#show-chats").click();
    await p.locator('#rail-channels [data-thread="'+native+'"]').click();
    const discussion=p.locator('#messages .thread-summary[data-root="'+data.root+'"]');
    await discussion.waitFor();
    if(!await p.isVisible("#group-status"))await p.locator("#profile-toggle").click();
    await p.getByRole("button",{name:"Archive channel",exact:true}).click();
    await p.getByRole("button",{name:"Restore channel",exact:true}).waitFor();
    await p.locator("#side-close").click();
    await discussion.press("Enter");
    await visible(p.locator(".discussion-list"),"Ran normally.");
    const reply=p.locator("#discussion-draft"),submit=p.locator("#discussion-send");
    await reply.fill(data.reply);
    await capture("11-archived");
    assert.ok(await p.isDisabled("#post")&&await submit.isDisabled());
    await reply.press("Enter");
    assert.equal(await reply.inputValue(),data.reply);
    assert.equal(actions().length,1);
    const restore=p.locator("#side-discussion").getByRole("button",{name:"Restore to reply"});
    await restore.press("Enter");
    await p.locator("#discussion-send:enabled").waitFor();
    assert.equal(await reply.inputValue(),data.reply);
    assert.ok(await restore.isHidden());
    assert.deepEqual(actions().map(({op,body})=>[op,body.action,body.group_id]),
      [["group","archive_group",data.native],["group","restore_group",data.native]]);
    await capture("12-restored");
    await submit.click();
    await visible(p.locator(".discussion-list"),data.reply);
    await capture("13-replied");
    await p.unrouteAll({behavior:"wait"});
    assert.equal(await reply.inputValue(),"");
    assert.deepEqual(actions().map(r=>r.op),["group","group","group-message"]);
    const saved=actions()[2].body;
    assert.deepEqual([saved.group_id,saved.revision,saved.reply_to,saved.body],
      [data.native,data.revision,data.root,data.reply]);
    assert.ok(posts.slice(start).filter(r=>r.op==="seen").every(r=>r.body.thread===native));
    assert.ok(reads.slice(previous).every(r=>r.op!=="messages"&&(r.op!=="conversation"||
      r.member===native&&(!r.root||r.root===String(data.root)))));
    assert.ok(reads.some(r=>r.op==="appearance-image"&&r.asset===data.asset));
    assert.deepEqual(errors,[]);
    console.error("Verified signed progress, board retry, exact task, decision, channel post and return.");
  }catch(e){
    await p.unrouteAll({behavior:"wait"});
    await capture("failure");
    console.error({reads,posts:posts.map(r=>r.op),errors});
    throw e;
  }finally{
    if(evidence)fs.writeFileSync(path.join(evidence,"requests.json"),
      JSON.stringify({reads,posts,observed,errors},null,2)+"\n");
    await browser.close();
  }
}

run().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>input.close());
