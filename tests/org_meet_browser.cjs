// Isolated Chromium fixture. All room updates and connector replies are synthetic.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

let browser;
before(async()=>{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

const idle={configured:true,active:false,state:"idle",detail:"",session:"",approved_ids:[7,19],
  invitation:"",suggested:false,rejoin_until:0,
  ready:true,checked_at:1798000000,now:1798000000,revision:"9",epoch:4,enabled:false};
const live={...idle,active:true,state:"joined",session:"first-call",revision:"10"};
const code="abc-defg-hij";

async function fixture(t,{width=1080,state=idle}={}) {
  const context=await browser.newContext({viewport:{width,height:780},isMobile:width<600,serviceWorkers:"block"});
  const errors=[];
  context.on("weberror",event=>errors.push(event.error().message));
  t.after(async()=>{await context.close();assert.deepEqual(errors,[]);});
  const origin="http://localhost:39531";
  const files=["/organization.css","/org-room.css","/org-meet.css","/org-meet.js"];
  await context.route("**/*",route=>{
    const url=new URL(route.request().url());
    if (url.href===origin+"/organization/") return route.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'+
      '<link rel="stylesheet" href="/organization.css"><link rel="stylesheet" href="/org-room.css">'+
      '<link rel="stylesheet" href="/org-meet.css"><script src="/org-meet.js"></script>'+
      '<main class="or-room" style="margin:12px"></main>'});
    if (url.origin===origin && files.includes(url.pathname)) {
      return route.fulfill({path:path.join(__dirname,"../web",url.pathname)});
    }
    errors.push("Unexpected request "+url.href);
    return route.abort();
  });
  const page=await context.newPage();
  page.setDefaultTimeout(3500);
  await page.goto(origin+"/organization/");
  await page.evaluate(state=>{
    const f=window.fixture={requests:[],reply:state};
    f.control=StudioMeet.mount({request:async(route,data)=>{
      f.requests.push([route,structuredClone(data)]);
      const result=structuredClone(f.reply);
      if (f.delay) {
        f.delay=false;
        await new Promise(resolve=>{f.release=resolve;});
      }
      if (f.drop) throw Error("Lost response");
      return result;
    }});
    document.querySelector("main").append(f.control.root);
    f.control.update(state);
  },state);
  const button=name=>page.getByRole("button",{name,exact:true});
  const checkbox=name=>page.getByRole("checkbox",{name});
  const toggle=button("Google Meet");
  return {
    page,toggle,join:button("Join Meet"),check:button("Check setup"),leave:button("Leave"),
    invite:button("Use recent invitation"),revoke:button("Revoke rejoin"),rejoin:checkbox(/let Aster choose to rejoin/i),
    input:page.getByRole("textbox",{name:/meeting link or code/i}),follow:checkbox("Follow the conversation"),
    consent:checkbox(/everyone/i),chat:checkbox(/shared chat/i),notes:checkbox(/approved notes/i),
    search:checkbox("Allow public web searches"),guests:checkbox("Allow Studio guest speakers"),
    update:value=>page.evaluate(s=>fixture.control.update(s),value),
    set:values=>page.evaluate(v=>{Object.assign(fixture,v);},values),
    requests:()=>page.evaluate(()=>fixture.requests),
    async fits() {
      assert.ok(await page.evaluate(()=>{
        const main=document.querySelector("main");
        return main.scrollWidth<=main.clientWidth && document.documentElement.scrollWidth<=innerWidth;
      }));
    }
  };
}

test("Expired setup and exhausted allowance never offer admission",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.input.fill(code);
  await app.consent.check();
  await app.update({...idle,now:idle.checked_at+600,ready:false,detail:"Ready to request admission."});
  assert.equal(await app.consent.isChecked(),false);
  assert.ok(await app.join.isDisabled());
  const panel=app.page.locator(".om-meet");
  assert.doesNotMatch(await panel.innerText(),/Ready to request admission/);
  await app.update({...idle,revision:"10",remaining:0,rejoin_until:idle.now+300});
  assert.ok(await app.join.isDisabled());
  assert.equal(await app.revoke.isEnabled(),true);
  assert.doesNotMatch(await panel.innerText(),/Aster can rejoin/);
  assert.match(await panel.innerText(),/No Studio turns left/);
  assert.deepEqual(await app.requests(),[]);
});

test("Offline check sends only its action and never joins",async t=>{
  const app=await fixture(t,{state:{...idle,ready:false,checked_at:0}});
  assert.equal(await app.toggle.getAttribute("aria-expanded"),"false");
  await app.toggle.click();
  assert.ok(await app.join.isDisabled());
  await app.set({reply:{...idle,revision:"10"}});
  await app.check.click();
  assert.deepEqual(await app.requests(),[["/organization/meet",{action:"check"}]]);
  assert.ok(await app.join.isDisabled());
});

test("Verified setup explains what still blocks Join and updates after consent resets",async t=>{
  const app=await fixture(t,{width:320});
  await app.toggle.click();
  const hint=app.page.locator("#"+await app.join.getAttribute("aria-describedby"));
  await app.input.fill("   ");
  assert.ok(await app.consent.isDisabled());
  assert.match(await hint.innerText(),/Enter the meeting link or code/);
  await app.fits();
  await app.input.fill(code);
  assert.ok(await app.consent.isEnabled());
  assert.ok(await app.join.isDisabled());
  assert.match(await hint.innerText(),/Once everyone agrees/);
  await app.consent.check();
  assert.ok(await app.join.isEnabled());
  assert.ok(await hint.isHidden());
  await app.chat.check();
  assert.ok(await app.join.isDisabled());
  assert.ok(await hint.isVisible());
  assert.match(await hint.innerText(),/Once everyone agrees/);
  await app.update({...idle,ready:false});
  assert.ok(await hint.isHidden());
  assert.deepEqual(await app.requests(),[]);
});

test("Only a fresh joined session shows the voice status alongside Meet details",async t=>{
  const voice_hint="Aster is preparing a spoken reply.";
  const joined={...live,voice_hint,follow_discussion:true,detail:"Choose Leave to end the call."};
  const app=await fixture(t,{state:joined,width:320});
  const hint=app.page.getByText(voice_hint,{exact:true});
  const status=app.page.locator(".om-status");
  assert.match(await status.innerText(),/Following the conversation/);
  await app.toggle.click();
  assert.ok(await hint.isVisible());
  assert.ok(await app.page.getByText(joined.detail,{exact:true}).isVisible());
  await app.fits();
  await app.update(null);
  assert.equal(await hint.count(),0);
  assert.doesNotMatch(await status.innerText(),/conversation/);
  await app.update(joined);
  assert.ok(await hint.isVisible());
  await app.update({...joined,follow_discussion:false,revision:"11",session:"second-call"});
  assert.match(await status.innerText(),/“Follow the conversation” is off/);
  assert.ok(await hint.isVisible());
  await app.update({...joined,state:"leaving",revision:"11"});
  assert.equal(await hint.count(),0);
  assert.doesNotMatch(await status.innerText(),/conversation/);
  await app.update({...idle,voice_hint,state:"ended",revision:"12"});
  await app.update(joined);
  assert.equal(await hint.count(),0);
  assert.deepEqual(await app.requests(),[]);
});

test("Meet shows the active call’s memory permission, including older calls without it",async t=>{
  const app=await fixture(t,{state:live,width:320});
  const status=app.page.locator(".om-status");
  const help=app.page.getByText(/To let Aster recall Studio messages/);
  assert.equal(await app.toggle.getAttribute("aria-expanded"),"false");
  assert.match(await status.innerText(),/Studio memory off/);
  assert.ok(await help.isHidden());
  await app.fits();
  await app.toggle.click();
  assert.match(await help.innerText(),/Leave, reload Studio and rejoin with everyone’s consent/);
  const off={...live,supports_room_recall:true,use_memory:false,follow_discussion:true,revision:"11"};
  await app.update(off);
  assert.match(await status.innerText(),/Following the conversation.*Studio memory off/);
  assert.ok(await help.isVisible());
  assert.ok(await app.leave.isEnabled());
  await app.fits();
  await app.update(null);
  assert.doesNotMatch(await status.innerText(),/Studio memory/);
  assert.ok(await help.isHidden());
  const on={...off,session:"next",revision:"12",use_memory:true};
  await app.update(on);
  await app.update(off);
  assert.match(await status.innerText(),/Studio memory on/);
  assert.ok(await help.isHidden());
  await app.fits();
  await app.update({...on,state:"leaving",revision:"13"});
  assert.doesNotMatch(await status.innerText(),/Studio memory/);
  await app.update({...idle,state:"ended",revision:"14"});
  assert.doesNotMatch(await status.innerText(),/Studio memory/);
  assert.equal(await app.consent.isChecked(),false);
  assert.deepEqual(await app.requests(),[]);
});

test("Queue timing replaces the receipt only in its current session",async t=>{
  const voice_hint="The connector accepted Aster’s last spoken reply.";
  const voice_timing="Audio queued in 4.0s · Reply 3.2s · Voice and handoff 0.8s";
  const app=await fixture(t,{state:{...live,voice_hint,voice_timing},width:320});
  await app.toggle.click();
  const timing=app.page.getByText(voice_timing,{exact:true});
  assert.ok(await timing.isVisible());
  assert.equal(await app.page.getByText(voice_hint,{exact:true}).count(),0);
  await app.fits();
  await app.update({...live,session:"next",revision:"11",voice_hint});
  assert.equal(await timing.count(),0);
  assert.ok(await app.page.getByText(voice_hint,{exact:true}).isVisible());
  assert.deepEqual(await app.requests(),[]);
});

test("A stopped organization can join by deliberate click with exactly the approved options",async t=>{
  const app=await fixture(t);
  const url="https://meet.google.com/"+code;
  await app.toggle.click();
  await app.input.fill(url);
  assert.ok(await app.follow.isChecked());
  assert.equal(await app.chat.isChecked(),false);
  assert.equal(await app.notes.isChecked(),false);
  assert.equal(await app.rejoin.isChecked(),false);
  await app.chat.check();
  await app.notes.check();
  assert.ok(await app.join.isDisabled());
  await app.consent.check();
  assert.ok(await app.join.isEnabled());
  for (const field of [app.input,app.follow,app.chat,app.notes,app.rejoin,app.consent]) await field.press("Enter");
  assert.deepEqual(await app.requests(),[]);
  await app.set({reply:live});
  await app.join.click();
  const requests=await app.requests();
  const id=requests[0][1].request_id;
  assert.match(id,/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i);
  assert.deepEqual(requests,[["/organization/meet",{action:"join",code:url,consent:true,shared_chat:true,
    follow_discussion:true,allow_rejoin:false,include_notes:true,approved_ids:[7,19],request_id:id,revision:"9",epoch:4,enabled:false}]]);
  assert.ok(await app.leave.isVisible());
});

test("Shared memory is authorized by the existing consent only when the notice is shown",async t=>{
  const app=await fixture(t,{width:320,state:{...idle,supports_room_recall:true}});
  await app.toggle.click();
  const hint=app.page.getByText(/Aster remembers useful takeaways across Studio and Meet calls/);
  assert.match(await hint.innerText(),/judgment about what to share/);
  assert.equal(await app.page.getByRole("checkbox").count(),5);
  assert.equal(await app.chat.isChecked(),false);
  assert.equal(await app.notes.isChecked(),false);
  await app.input.fill(code);
  const agreement=app.page.getByRole("checkbox",{name:/Everyone agrees.*relevant memories from Studio and earlier Meet calls/});
  assert.ok(await agreement.isVisible());
  assert.ok(await app.join.isDisabled());
  await app.fits();
  await agreement.check();
  await app.set({reply:{...live,supports_room_recall:true,use_memory:true,follow_discussion:true}});
  await app.join.click();
  assert.match(await app.page.locator(".om-status").innerText(),/Studio memory on/);
  const requests=await app.requests();
  assert.deepEqual(requests,[["/organization/meet",{action:"join",code,consent:true,shared_chat:false,
    follow_discussion:true,use_memory:true,allow_rejoin:false,include_notes:false,approved_ids:[],
    request_id:requests[0][1].request_id,revision:"9",epoch:4,enabled:false}]]);
});

test("A change in memory support requires fresh consent even at the same revision",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.input.fill(code);
  const hint=app.page.getByText(/Aster remembers useful takeaways/);
  const agreement=app.page.getByRole("checkbox",{name:/Everyone agrees.*earlier Meet calls/});
  assert.ok(await hint.isHidden());
  assert.ok(await agreement.isHidden());
  await app.consent.check();
  await app.update({...idle,supports_room_recall:true});
  assert.ok(await hint.isVisible());
  assert.ok(await app.join.isDisabled());
  await agreement.check();
  await app.update({...idle,supports_room_recall:true,now:idle.now+1});
  assert.ok(await app.join.isEnabled());
  await app.update({...idle,supports_room_recall:"true",now:idle.now+2});
  assert.ok(await hint.isHidden());
  assert.ok(await agreement.isHidden());
  assert.equal(await app.consent.isChecked(),false);
  assert.deepEqual(await app.requests(),[]);
  await app.consent.check();
  await app.join.click();
  const requests=await app.requests();
  assert.equal(requests.length,1);
  assert.equal(Object.hasOwn(requests[0][1],"use_memory"),false);
});

test("Web search needs explicit permission and fresh consent, including on a phone",async t=>{
  const ready={...idle,supports_room_recall:true,supports_public_lookup:true};
  const app=await fixture(t,{state:ready,width:320});
  await app.toggle.click();
  assert.equal(await app.search.isChecked(),false);
  const hint=app.page.locator("#"+await app.search.getAttribute("aria-describedby"));
  assert.match(await hint.innerText(),/only the public question and any clarifying words volunteered to complete it.*Private history stays out/);
  await app.input.fill(code);
  const consent=app.page.locator(".om-consent");
  for (const checked of [true,false,true]) {
    await app.consent.check();
    await app.search.setChecked(checked);
    assert.equal(await app.consent.isChecked(),false);
    assert.ok(await app.join.isDisabled());
    assert.equal((await consent.innerText()).includes("public web searches"),checked);
    assert.equal((await consent.innerText()).includes("only the public question and words volunteered to clarify it"),checked);
    assert.match(await consent.innerText(),/local storage of captions and aggregate counts of voice outcomes, handoff times and feedback cues/);
  }
  await app.fits();
  assert.deepEqual(await app.requests(),[]);
  await app.consent.check();
  await app.update({...ready,now:ready.now+1});
  const joined={...live,supports_room_recall:true,use_memory:true,supports_public_lookup:true,allow_search:true};
  await app.set({reply:joined});
  await app.join.click();
  const requests=await app.requests();
  assert.deepEqual(requests,[["/organization/meet",{action:"join",code,consent:true,shared_chat:false,
    follow_discussion:true,use_memory:true,allow_search:true,allow_rejoin:false,include_notes:false,approved_ids:[],
    request_id:requests[0][1].request_id,revision:"9",epoch:4,enabled:false}]]);
  const status=app.page.locator(".om-status");
  assert.match(await status.innerText(),/Studio memory on.*Web search on/);
  await app.toggle.click();
  assert.ok(await status.isVisible());
  await app.fits();
  await app.update(null);
  assert.doesNotMatch(await status.innerText(),/Web search/);
  await app.update({...joined,session:"other",revision:"11",allow_search:false});
  assert.doesNotMatch(await status.innerText(),/Web search/);
});

test("Web search permission never carries over to a new setup or returns with support",async t=>{
  const app=await fixture(t);
  const ready={...idle,supports_public_lookup:true};
  await app.toggle.click();
  assert.ok(await app.search.isHidden());
  await app.input.fill(code);
  await app.consent.check();
  await app.update(ready);
  assert.ok(await app.join.isDisabled());
  assert.equal(await app.search.isChecked(),false);
  await app.search.check();
  await app.consent.check();
  await app.update({...idle,supports_public_lookup:"true"});
  assert.ok(await app.search.isHidden());
  assert.ok(await app.page.getByText(/Private history stays out/).isHidden());
  assert.ok(await app.join.isDisabled());
  await app.update(ready);
  assert.equal(await app.search.isChecked(),false);
  await app.search.check();
  await app.input.fill("xyz-wxyz-xyz");
  assert.equal(await app.search.isChecked(),false);
  await app.search.check();
  await app.toggle.click();
  await app.toggle.click();
  assert.equal(await app.search.isChecked(),false);
  await app.input.fill(code);
  await app.consent.check();
  await app.set({reply:{...live,supports_public_lookup:true}});
  await app.join.click();
  const requests=await app.requests();
  assert.equal(requests.length,1);
  assert.equal(Object.hasOwn(requests[0][1],"allow_search"),false);
  assert.doesNotMatch(await app.page.locator(".om-status").innerText(),/Web search/);
});

test("Guest speakers require an explicit session choice and fresh consent on a phone",async t=>{
  const ready={...idle,supports_room_recall:true,supports_public_lookup:true,supports_guests:true};
  const app=await fixture(t,{state:ready,width:320});
  await app.toggle.click();
  assert.ok(await app.guests.isDisabled());
  await app.input.fill(code);
  assert.equal(await app.guests.isChecked(),false);
  const hint=app.page.locator("#"+await app.guests.getAttribute("aria-describedby"));
  assert.match(await hint.innerText(),/Any participant.*named Studio members.*requests admission.*separately under their own name.*Once admitted.*own tile.*distinct AI voice.*rejoins/);
  await app.rejoin.check();
  for (const checked of [true,false,true]) {
    await app.consent.check();
    await app.guests.setChecked(checked);
    assert.equal(await app.consent.isChecked(),false);
    assert.ok(await app.join.isDisabled());
    const consent=await app.page.locator(".om-consent").innerText();
    assert.equal(consent.includes("separate admission requests from named Studio guests"),checked);
    assert.equal(consent.includes("AI voices on individual Meet tiles"),checked);
  }
  await app.consent.check();
  await app.guests.press("Enter");
  await app.update({...ready,now:idle.now+1});
  assert.deepEqual(await app.requests(),[]);
  await app.fits();
  const joined={...ready,...live,use_memory:true,allow_guests:true};
  await app.set({reply:joined});
  await app.join.click();
  const requests=await app.requests();
  assert.deepEqual(requests,[["/organization/meet",{action:"join",code,consent:true,shared_chat:false,
    follow_discussion:true,use_memory:true,allow_guests:true,participant_mode:"separate",
    allow_rejoin:true,include_notes:false,approved_ids:[],
    request_id:requests[0][1].request_id,revision:"9",epoch:4,enabled:false}]]);
  const status=app.page.locator(".om-status");
  assert.match(await status.innerText(),/Guest invitations allowed/);
  assert.ok(await app.page.locator(".om-roster").isHidden());
  await app.fits();
  await app.update({...joined,revision:"11",session:"return",allow_guests:false});
  assert.doesNotMatch(await status.innerText(),/Guest invitations allowed/);
  await app.update({...ready,revision:"12",state:"ended"});
  assert.equal(await app.guests.isChecked(),false);
  assert.equal(await app.consent.isChecked(),false);
  await app.input.fill("xyz-wxyz-xyz");
  await app.consent.check();
  await app.set({reply:{...joined,session:"different",revision:"13",allow_guests:false}});
  await app.join.click();
  const next=await app.requests();
  assert.equal(next.length,2);
  assert.equal(Object.hasOwn(next[1][1],"allow_guests"),false);
  assert.equal(Object.hasOwn(next[1][1],"participant_mode"),false);
  assert.equal(next[1][1].allow_rejoin,false);
});

for (const width of [320,1080]) test("Each guest shows their own admission or exit status at "+width,async t=>{
  const guests=[{id:"keiko",name:"Keiko Tann",state:"joining"},{id:"romi",name:"Romi Tejada",state:"waiting"}];
  const state={...live,supports_guests:true,allow_guests:true,participants:guests,other_count:2};
  const app=await fixture(t,{width,state});
  const list=app.page.getByRole("list",{name:"Studio guests"});
  const rows=list.locator("li");
  const count=app.page.locator(".om-others");
  assert.equal(await app.toggle.getAttribute("aria-expanded"),"false");
  assert.deepEqual(await list.locator(".om-name").allTextContents(),["Keiko Tann","Romi Tejada"]);
  assert.deepEqual(await list.locator(".om-state").allTextContents(),["Requesting admission","Waiting for admission"]);
  assert.equal(await count.innerText(),"2 attendees outside Studio.");
  await app.fits();
  const next={...state,revision:"11",participants:guests.map((g,i)=>({...g,state:i?"error":"joined"})),other_count:1};
  await app.update(next);
  await app.update(state);
  assert.match(await rows.nth(0).innerText(),/Keiko Tann\s*In Meet/);
  assert.match(await rows.nth(1).innerText(),/Romi Tejada\s*Failed/);
  assert.equal(await count.innerText(),"1 attendee outside Studio.");
  await app.toggle.click();
  await app.fits();
  await app.update({...state,revision:"12",participants:[{...guests[0],state:"ended"},
    {...guests[1],name:"<i>Romi</i>"+"x".repeat(110),state:"uncertain"}],other_count:0});
  assert.equal(await count.innerText(),"0 attendees outside Studio.");
  assert.equal(await list.locator("i").count(),0);
  assert.deepEqual(await list.locator(".om-state").allTextContents(),["Ended","Exit unconfirmed · Check Meet"]);
  await app.fits();
  await app.update({...state,revision:"13",participants:[],other_count:null});
  assert.ok(await list.isHidden());
  assert.match(await count.innerText(),/outside Studio unavailable/);
  assert.deepEqual(await app.requests(),[]);
});

test("Voice and guest updates stay visible when collapsed and never imply admission from a waiting room",async t=>{
  const state={...live,follow_discussion:true,other_count:2,participants:[{id:"romi",name:"Romi Tejada",state:"joined"}]};
  const app=await fixture(t,{state:{...state,state:"waiting",voice_hint:"Aster is considering a reply."},width:320});
  const roster=app.page.locator(".om-roster");
  assert.ok(await roster.isHidden());
  assert.doesNotMatch(await app.page.locator(".om-status").innerText(),/Following the conversation/);
  let revision=11;
  for (const voice_hint of ["Aster is considering a reply.","Aster is following the discussion and chose to listen.",
    "Aster couldn’t generate a spoken reply. Try asking again."]) {
    await app.update({...state,revision:String(revision++),voice_hint});
    assert.ok(await roster.getByText(voice_hint,{exact:true}).isVisible());
    await app.fits();
  }
  await app.update(null);
  assert.equal(await roster.textContent(),"");
  assert.ok(await app.leave.isEnabled());
  await app.update({...state,revision:"15",participants:[{id:"new",name:"New guest",state:"unknown"}],other_count:"4"});
  assert.match(await roster.innerText(),/Status unavailable/);
  assert.doesNotMatch(await roster.innerText(),/In Meet|4 attendees|Romi/);
  await app.update({...live,session:"other-room",revision:"16"});
  assert.equal(await roster.textContent(),"");
  assert.deepEqual(await app.requests(),[]);
});

test("The last guest’s uncertain exit stays visible after Leave until a fresh result replaces it",async t=>{
  const guest={id:"keiko",name:"Keiko Tann",state:"joined"};
  const state={...live,participants:[guest],other_count:2,voice_hint:"Aster is considering a reply."};
  const app=await fixture(t,{state,width:320});
  const roster=app.page.locator(".om-roster");
  await app.set({delay:true,reply:{...idle,state:"ended",revision:"11",
    participants:[{...guest,state:"uncertain"}],other_count:2}});
  await app.leave.click();
  assert.doesNotMatch(await roster.textContent(),/In Meet|2 attendees|considering/);
  await app.page.evaluate(()=>fixture.release());
  await app.update(state);
  assert.match(await roster.innerText(),/Keiko Tann\s*Exit unconfirmed · Check Meet/);
  assert.doesNotMatch(await roster.innerText(),/In Meet|2 attendees|considering/);
  assert.ok(await app.leave.isHidden());
  await app.fits();
  await app.update({...idle,revision:"12"});
  assert.equal(await roster.textContent(),"");
  assert.deepEqual(await app.requests(),[["/organization/meet",{action:"leave",session:"first-call"}]]);
});

test("Guest permission cannot survive changed setup, a new invitation or a lost poll",async t=>{
  const app=await fixture(t);
  const ready={...idle,supports_guests:true,invitation:"xyz-wxyz-xyz"};
  await app.toggle.click();
  assert.ok(await app.guests.isHidden());
  await app.input.fill(code);
  await app.consent.check();
  await app.update(ready);
  assert.equal(await app.consent.isChecked(),false);
  for (const reset of [
    ()=>app.invite.click(),
    ()=>app.input.fill(code),
    ()=>app.update({...ready,supports_guests:"true"}),
    ()=>app.update({...ready,ready:false}),
    ()=>app.update(null),
    ()=>app.toggle.click()
  ]) {
    await app.guests.check();
    await app.consent.check();
    await reset();
    await app.update(ready);
    if (await app.toggle.getAttribute("aria-expanded")==="false") await app.toggle.click();
    assert.equal(await app.guests.isChecked(),false);
    assert.equal(await app.consent.isChecked(),false);
    if (!await app.input.inputValue()) await app.input.fill(code);
  }
  await app.guests.check();
  await app.consent.check();
  await app.update({...ready,revision:"10",epoch:5});
  assert.equal(await app.guests.isChecked(),false);
  assert.ok(await app.join.isDisabled());
  assert.deepEqual(await app.requests(),[]);
});

test("Changing conversation mode requires fresh consent and leaves shared chat independent",async t=>{
  const app=await fixture(t,{width:320});
  await app.toggle.click();
  const hint=app.page.locator("#"+await app.follow.getAttribute("aria-describedby"));
  assert.match(await hint.innerText(),/without anyone saying her name/);
  assert.match(await hint.innerText(),/Studio turn, even if she stays quiet/);
  assert.ok(await app.page.getByText(/Only messages sent to everyone/).isVisible());
  await app.input.fill(code);
  await app.chat.check();
  for (const checked of [false,true,false]) {
    await app.consent.check();
    await app.follow.setChecked(checked);
    assert.equal(await app.consent.isChecked(),false);
    assert.ok(await app.join.isDisabled());
    assert.ok(await app.chat.isChecked());
  }
  assert.deepEqual(await app.requests(),[]);
  await app.consent.check();
  await app.set({reply:{...live,follow_discussion:false}});
  await app.join.click();
  const requests=await app.requests();
  assert.deepEqual(requests,[["/organization/meet",{action:"join",code,consent:true,shared_chat:true,
    follow_discussion:false,allow_rejoin:false,include_notes:false,approved_ids:[],request_id:requests[0][1].request_id,
    revision:"9",epoch:4,enabled:false}]]);
  await app.fits();
});

test("A conversation opt-out survives interrupted polls and a failed Join without keeping consent",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.follow.uncheck();
  await app.input.fill(code);
  await app.consent.check();
  await app.update(null);
  assert.ok(await app.follow.isDisabled());
  await app.update({...idle,revision:"10"});
  assert.equal(await app.follow.isChecked(),false);
  assert.equal(await app.consent.isChecked(),false);
  await app.input.fill(code);
  await app.consent.check();
  await app.set({drop:true});
  await app.join.click();
  await app.update({...idle,revision:"11"});
  assert.equal(await app.follow.isChecked(),false);
  assert.equal(await app.consent.isChecked(),false);
  assert.ok(await app.join.isDisabled());
  const requests=await app.requests();
  assert.equal(requests.length,1);
  assert.equal(requests[0][1].follow_discussion,false);
  assert.equal(requests[0][1].shared_chat,false);
});

test("A recent invitation fills the meeting only when chosen and needs fresh consent",async t=>{
  const app=await fixture(t,{state:{...idle,invitation:code}});
  await app.toggle.click();
  assert.equal(await app.input.inputValue(),"");
  await app.input.fill("xyz-wxyz-xyz");
  await app.rejoin.check();
  await app.consent.check();
  await app.invite.click();
  assert.equal(await app.input.inputValue(),code);
  assert.equal(await app.rejoin.isChecked(),false);
  assert.equal(await app.consent.isChecked(),false);
  assert.ok(await app.join.isDisabled());
  assert.deepEqual(await app.requests(),[]);
});

test("Aster’s suggestions open Meet once per new suggestion and never submit a request",async t=>{
  const app=await fixture(t,{width:320});
  const suggested={...idle,suggested:true,invitation:code,ready:false,checked_at:0};
  await app.update(suggested);
  assert.equal(await app.toggle.getAttribute("aria-expanded"),"true");
  assert.ok(await app.page.getByRole("status").filter({hasText:/Aster.*Check setup/i}).isVisible());
  await app.fits();
  await app.toggle.click();
  await app.update({...suggested,now:idle.now+1});
  assert.equal(await app.toggle.getAttribute("aria-expanded"),"false");
  await app.update({...idle,now:idle.now+2});
  await app.update({...idle,suggested:true,invitation:code,now:idle.now+3});
  assert.equal(await app.toggle.getAttribute("aria-expanded"),"true");
  assert.ok(await app.page.getByRole("status").filter({hasText:/Aster.*Join Meet/i}).isVisible());
  assert.equal(await app.input.inputValue(),"");
  assert.deepEqual(await app.requests(),[]);
});

test("Rejoining requires explicit opt-in and renewed consent for that call",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.input.fill(code);
  await app.consent.check();
  await app.rejoin.check();
  assert.equal(await app.consent.isChecked(),false);
  assert.ok(await app.join.isDisabled());
  assert.deepEqual(await app.requests(),[]);
  await app.consent.check();
  await app.set({reply:live});
  await app.join.click();
  const requests=await app.requests();
  assert.deepEqual(requests,[["/organization/meet",{action:"join",code,consent:true,shared_chat:false,
    follow_discussion:true,allow_rejoin:true,include_notes:false,approved_ids:[],request_id:requests[0][1].request_id,
    revision:"9",epoch:4,enabled:false}]]);
});

test("Only an unexpired inactive permission can be revoked, using its current revision",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.update({...idle,rejoin_until:idle.now});
  assert.equal(await app.revoke.isVisible(),false);
  await app.update({...idle,state:"ended",revision:"10",rejoin_until:idle.now+300});
  assert.ok(await app.revoke.isVisible());
  assert.equal(await app.leave.isVisible(),false);
  await app.set({reply:{...idle,revision:"11"}});
  await app.revoke.click();
  assert.deepEqual(await app.requests(),[["/organization/meet",{action:"forget",revision:"10"}]]);
  assert.equal(await app.revoke.isVisible(),false);
});

test("Rejoin permission expires even if polling stops and the editor stays open",async t=>{
  const app=await fixture(t);
  await app.page.clock.install();
  await app.update({...live,rejoin_until:idle.now+10});
  assert.ok(await app.leave.isVisible());
  assert.equal(await app.revoke.isVisible(),false);
  const ended={...idle,state:"ended",revision:"11",rejoin_until:idle.now+10};
  await app.update(ended);
  assert.ok(await app.revoke.isVisible());
  await app.page.clock.fastForward(11000);
  assert.equal(await app.revoke.isVisible(),false);
  await app.toggle.click();
  await app.input.fill(code);
  await app.update(ended);
  assert.equal(await app.revoke.isVisible(),false);
  assert.deepEqual(await app.requests(),[]);
});

test("Consent is bound to the meeting, shared chat and exact set of approved notes",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.input.fill(code);
  await app.consent.check();
  await app.input.fill("xyz-wxyz-xyz");
  assert.equal(await app.consent.isChecked(),false);
  await app.consent.check();
  await app.chat.check();
  assert.equal(await app.consent.isChecked(),false);
  await app.notes.check();
  await app.consent.check();
  await app.update({...idle,approved_ids:[7,20]});
  assert.equal(await app.consent.isChecked(),false);
  assert.ok(await app.join.isDisabled());
  assert.deepEqual(await app.requests(),[]);
});

test("A lost Join response recovers through polls without another submission",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.input.fill(code);
  await app.consent.check();
  await app.set({drop:true});
  await app.join.click();
  await app.update(live);
  await app.update(live);
  assert.ok(await app.leave.isEnabled());
  const requests=await app.requests();
  assert.equal(requests.length,1);
  assert.deepEqual(requests,[["/organization/meet",{action:"join",code,consent:true,shared_chat:false,
    follow_discussion:true,allow_rejoin:false,include_notes:false,approved_ids:[],request_id:requests[0][1].request_id,revision:"9",epoch:4,enabled:false}]]);
});

test("A live poll restores Leave even before the Join reply arrives",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.input.fill(code);
  await app.consent.check();
  await app.set({delay:true,reply:live});
  await app.join.click();
  await app.update(live);
  await app.set({reply:{...idle,state:"ended",revision:"11"}});
  await app.leave.click();
  await app.page.evaluate(()=>fixture.release());
  assert.equal(await app.leave.isVisible(),false);
  assert.deepEqual((await app.requests()).map(([,payload])=>payload.action),["join","leave"]);
});

test("Holding Space on Leave cannot end a replacement call",async t=>{
  const app=await fixture(t,{state:{...live,revision:"9007199254740992"}});
  await app.leave.focus();
  await app.page.keyboard.down("Space");
  await app.update({...live,revision:"9007199254740993",session:"second-call"});
  await app.page.keyboard.up("Space");
  assert.deepEqual(await app.requests(),[]);
  await app.update({...live,revision:"9007199254740992"});
  await app.set({reply:{...idle,state:"ended",revision:"9007199254740994"}});
  await app.leave.click();
  assert.deepEqual(await app.requests(),[["/organization/meet",{action:"leave",session:"second-call"}]]);
});

test("No connector hides the control, and a failed read clears presence without losing Leave",async t=>{
  const app=await fixture(t,{state:live});
  const present=app.page.getByText("Aster is in Meet.",{exact:true});
  assert.ok(await present.isVisible());
  await app.update(null);
  assert.equal(await present.isVisible(),false);
  assert.ok(await app.leave.isEnabled());
  await app.update(undefined);
  assert.equal(await app.toggle.isVisible(),false);
  assert.equal(await app.leave.isVisible(),false);
  assert.deepEqual(await app.requests(),[]);
});

test("Collapsed Leave targets the active session despite a stale poll and delayed response",async t=>{
  const app=await fixture(t);
  await app.update(live);
  await app.update(idle);
  assert.equal(await app.toggle.getAttribute("aria-expanded"),"false");
  await app.set({delay:true,reply:{...idle,state:"ended",revision:"11"}});
  await app.leave.click();
  await app.update({...live,session:"second-call",revision:"12"});
  await app.page.evaluate(()=>fixture.release());
  await app.set({reply:{...idle,state:"ended",revision:"13"}});
  await app.leave.click();
  assert.deepEqual(await app.requests(),[
    ["/organization/meet",{action:"leave",session:"first-call"}],
    ["/organization/meet",{action:"leave",session:"second-call"}]
  ]);
  assert.equal(await app.leave.isVisible(),false);
});

test("Hiding the room clears the link and consent, and destroy prevents later updates",async t=>{
  const app=await fixture(t);
  await app.toggle.click();
  await app.input.fill(code);
  await app.consent.check();
  await app.page.evaluate(()=>fixture.control.hide());
  await app.update(idle);
  if (await app.toggle.getAttribute("aria-expanded")==="false") await app.toggle.click();
  assert.equal(await app.input.inputValue(),"");
  assert.equal(await app.consent.isChecked(),false);
  assert.ok(await app.join.isDisabled());
  await app.page.evaluate(()=>fixture.control.destroy());
  await app.update(live);
  assert.equal(await app.leave.isVisible(),false);
  assert.deepEqual(await app.requests(),[]);
});

test("Meet controls fit a 320px phone expanded, collapsed and during a call",async t=>{
  const app=await fixture(t,{width:320});
  await app.fits();
  await app.toggle.click();
  await app.input.fill("https://meet.google.com/"+code);
  await app.fits();
  await app.toggle.click();
  await app.update(live);
  assert.ok(await app.leave.isVisible());
  await app.fits();
});

test("Standup keeps team controls, separate participant reports and Meet sessions distinct",async t=>{
  const app=await fixture(t);
  const {page}=app;
  for (const script of ["org-portraits.js","org-room.js","org-huddle.js"]) {
    await page.addScriptTag({path:path.join(__dirname,"../web",script)});
  }
  await page.evaluate(async idle=>{
    const f=window.fixture;
    f.control.destroy();
    f.room={enabled:false,items:[],meet:{participant:"joined"}};
    f.control=StudioRoom.mount(document.querySelector("main"),{
      request:async route=>{
        if (route!=="/organization/room" || f.fail) throw Error("Room unavailable");
        return structuredClone(f.room);
      }
    });
    f.refresh=()=>f.control.update({members:[{id:"coordinator",name:"Aster Venn",rank:"coordinator",
      role:"Coordinator",sector:"studio"}],config:{enabled:false}},"coordinator");
    await f.refresh();
  });
  assert.equal(await app.toggle.isVisible(),false);
  assert.equal(await page.getByText("Aster is in Meet.",{exact:true}).count(),1);
  await page.evaluate(s=>{fixture.room.connector=s;return fixture.refresh();},idle);
  assert.ok(await app.toggle.isVisible());
  assert.equal(await page.getByText("Aster is in Meet.",{exact:true}).count(),1);
  for (const width of [1080,320]) {
    await page.setViewportSize({width,height:780});
    await app.toggle.click();
    assert.ok(await page.getByRole("button",{name:"Open team room"}).isVisible());
    await app.fits();
    await app.toggle.click();
  }
  await page.evaluate(s=>{fixture.room.connector=s;return fixture.refresh();},{...live,state:"waiting"});
  assert.equal(await page.getByText("Aster is in Meet.",{exact:true}).count(),0);
  assert.ok(await app.leave.isVisible());
  const update=s=>page.evaluate(snapshot=>{fixture.room.connector=snapshot;return fixture.refresh();},s);
  const call={...live,revision:"11",allow_guests:true,supports_guests:true,use_memory:true,other_count:3,
    participants:[{id:"romi",name:"Romi Tejada",state:"waiting"}],voice_hint:"Aster is considering a reply."};
  await update(call);
  const roster=page.locator(".om-roster");
  assert.match(await roster.innerText(),/3 attendees outside Studio/);
  assert.match(await roster.innerText(),/Romi Tejada\s*Waiting for admission/);
  assert.ok(await app.leave.isEnabled());
  await app.fits();
  await update({...call,now:live.now+1,participants:[{...call.participants[0],state:"joined"}],other_count:1});
  assert.match(await roster.innerText(),/Romi Tejada\s*In Meet/);
  assert.match(await roster.innerText(),/1 attendee outside Studio/);
  await app.fits();
  await page.evaluate(()=>{fixture.fail=true;return fixture.refresh();});
  assert.ok(await page.getByText("Meet status unavailable.",{exact:true}).isVisible());
  assert.equal(await roster.textContent(),"");
  assert.ok(await app.leave.isEnabled());
  await page.evaluate(()=>fixture.control.hide());
  assert.equal(await app.toggle.isVisible(),false);
});
