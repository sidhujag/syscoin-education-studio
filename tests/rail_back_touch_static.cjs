// Literal Chats back header; synthetic empty/reading board only.
// No app, conversation, navigation or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal");
const css=["style","participants","knowledge","portraits","call-media","stage","team-board"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
const pane=fs.readFileSync(path.join(portal,"index.html"),"utf8").match(/<section id="rail-start"[\s\S]*?<\/section>/)[0].replace('id="rail-start" hidden','id="rail-start"');
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const [width,height] of [[320,180],[390,240],[568,300],[1180,760]])
for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const empty of [true,false])for(const hasTouch of [false,true])
test("Chats back · "+width+"x"+height+" text="+scale+" "+dir+" "+(empty?"empty":"reader")+" "+(hasTouch?"coarse":"fine"),async t=>{
  const p=await browser.newPage({viewport:{width,height},hasTouch,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  const markup=empty?pane:pane.replace('<div id="rail-board"></div>','<div id="rail-board"><p>Fictional reading panel.</p></div>');
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="board-only">'+markup+'</dialog></html>');
  await p.evaluate(scale=>{
    document.querySelector("dialog").showModal();document.activeElement?.blur();
    const es=[...document.querySelectorAll("#rail-start,#rail-start *")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
    es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  assert.equal(await p.getByRole("heading",{name:"Inbox",exact:true}).count(),1);
  const button=p.locator("#rail-back");assert.equal(await button.innerText(),"‹ Chats");
  const result=await button.evaluate(b=>{
    const row=b.parentElement,h=row.querySelector("h3"),pane=b.closest("#rail-start"),d=b.closest("dialog");
    const box=e=>e.getBoundingClientRect(),br=box(b),hr=box(h),rr=box(row),dr=box(d),vp={left:0,right:innerWidth,top:0,bottom:innerHeight};
    const inside=(a,z)=>a.left>=z.left-.6&&a.right<=z.right+.6&&a.top>=z.top-.6&&a.bottom<=z.bottom+.6;
    const x=br.x+br.width/2,y=br.y+br.height/2,hit=(xx,yy)=>b.contains(document.elementFromPoint(xx,yy));
    const axes=[[0,0],[-1,0],[1,0],[0,-1],[0,1]].every(([dx,dy])=>hit(x+dx*(br.width/2-1),y+dy*(br.height/2-1)));
    const glyphs=e=>{const n=e.firstChild,gs=[];for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);gs.push(q.getBoundingClientRect());}return gs;};
    const good=(gs,er)=>gs.length>0&&gs.every(g=>g.width>0&&g.height>0&&inside(g,rr)&&inside(g,dr)&&inside(g,vp)&&g.left>=er.left-.6&&g.right<=er.right+.6);
    return {br:br.toJSON(),hr:hr.toJSON(),rr:rr.toJSON(),axes,edge44:hit(x,y-21)&&hit(x,y+21),inside:inside(br,rr)&&inside(br,dr)&&inside(br,vp),
      glyphs:good(glyphs(b),br)&&good(glyphs(h),hr),overlap:Math.min(br.right,hr.right)>Math.max(br.left,hr.left)+.6&&Math.min(br.bottom,hr.bottom)>Math.max(br.top,hr.top)+.6,
      coarse:matchMedia("(any-pointer:coarse)").matches,doc:document.documentElement.scrollWidth,paneOverflow:pane.scrollWidth-pane.clientWidth};
  });
  assert.equal(result.coarse,hasTouch);
  assert.ok(result.axes&&result.inside&&result.glyphs&&!result.overlap&&result.doc<=width&&result.paneOverflow<=1,JSON.stringify(result));
  if(hasTouch)assert.ok(result.br.width>=44&&result.br.height>=44&&result.edge44,JSON.stringify(result));
  assert.deepEqual(requests,[]);
});
