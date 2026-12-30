// Source-shaped passive owner rail, exact label and icon, no app or activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style.css","apps.css","apps-shell.css"].map(f=>fs.readFileSync(path.join(portal,f),"utf8")).join("\n");
const markup=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const rail=markup.slice(markup.indexOf('<aside id="chat-rail"'),markup.indexOf('<section id="rail-start"'))
  .replace('aria-label="Chats" hidden','aria-label="Chats"').replace('src="/syscoin.svg" ','')
  .replace('<div class="rail-scroll" id="rail-scroll">','<div class="rail-scroll" id="rail-scroll"><div class="apps-nav"><button class="apps-directory" type="button" title="Find people, shared knowledge, services and apps"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"/></svg>Find &amp; apps</button></div>');
const nextAction=(p,reverse=false)=>p.keyboard.press((process.platform==="darwin"&&p.context().browser().browserType().name()==="webkit"?"Alt+":"")+(reverse?"Shift+":"")+"Tab");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,860,960,961,1180])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])test("Owner rail Find & apps "+[width,scale,dir].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="'+(width<860?"rail-only":"with-rail")+'">'+rail+'<div class="chat-head"></div><section id="chat-body"></section></dialog></html>');
  const launcher=p.locator("#rail-scroll .apps-directory");
  await launcher.evaluate((el,scale)=>el.style.setProperty("font-size",parseFloat(getComputedStyle(el).fontSize)*scale+"px","important"),scale);
  await p.locator("#detail").evaluate(el=>el.showModal());
  await p.locator("#rail-search").focus();
  await nextAction(p);
  const geometry=el=>{
    const box=el.getBoundingClientRect(),rail=el.closest("#chat-rail").getBoundingClientRect(),port=el.closest("#rail-scroll"),pr=port.getBoundingClientRect(),svg=el.querySelector("svg").getBoundingClientRect();
    const rect=r=>[r.left,r.top,r.width,r.height];
    const full=r=>r.width>0&&r.height>0&&r.left>=box.left-.5&&r.right<=box.right+.5&&r.top>=box.top-.5&&r.bottom<=box.bottom+.5&&r.left>=rail.left-.5&&r.right<=rail.right+.5&&r.top>=pr.top-.5&&r.bottom<=pr.bottom+.5&&r.left>=0&&r.right<=innerWidth+.5&&r.top>=0&&r.bottom<=innerHeight+.5;
    const hit=r=>el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    const text=el.lastChild,range=new Range(),glyphs=[];
    for(let i=0;i<text.length;i++)if(!/\s/.test(text.data[i])){
      range.setStart(text,i);range.setEnd(text,i+1);
      const rs=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
      glyphs.push({glyph:text.data[i],rect:rs.map(rect),full:rs.length===1&&full(rs[0]),hit:rs.length===1&&hit(rs[0])});
    }
    return {label:text.data,box:rect(box),rail:rect(rail),port:rect(pr),svg:rect(svg),icon:full(svg)&&hit(svg),
      glyphs,overflow:port.scrollWidth-port.clientWidth,buttonOverflow:el.scrollWidth-el.clientWidth,focus:el===document.activeElement&&el.matches(":focus-visible")};
  };
  const g=await launcher.evaluate(geometry);
  console.log("RAIL_APP_LABEL",JSON.stringify({width,scale,dir,box:g.box,rail:g.rail,overflow:g.overflow,buttonOverflow:g.buttonOverflow,full:g.glyphs.filter(x=>x.full&&x.hit).length,total:g.glyphs.length,focus:g.focus}));
  assert.equal(g.label,"Find & apps");assert.equal(g.glyphs.length,9);
  assert.ok(g.focus&&g.icon&&g.glyphs.every(x=>x.full&&x.hit)&&g.overflow<=1&&g.buttonOverflow<=1,JSON.stringify(g));
  if(scale===1){
    const ordinary=await launcher.evaluate((el)=>{el.style.setProperty("white-space","nowrap","important");return el.getBoundingClientRect().toJSON()});
    assert.deepEqual([ordinary.left,ordinary.top,ordinary.width,ordinary.height],g.box);
    await launcher.evaluate(el=>el.style.removeProperty("white-space"));
  }
  await nextAction(p);assert.ok(await p.locator(".rail-label button").first().evaluate(el=>el===document.activeElement));
  await nextAction(p,true);assert.ok(await launcher.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
  assert.deepEqual(requests,[]);
});
