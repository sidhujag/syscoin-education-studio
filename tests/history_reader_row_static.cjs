// Exact neutral History row construction, native text and layout only.
const {test,before,after}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core"),portal=path.join(__dirname,"../portal");
const read=name=>fs.readFileSync(path.join(portal,name),"utf8"),css=process.env.STUDIO_HISTORY_PARENT_CSS?fs.readFileSync(process.env.STUDIO_HISTORY_PARENT_CSS,"utf8"):read("style.css"),app=read("app.js"),html=read("index.html");
const markup=html.match(/<dialog id="chat-history"[\s\S]*?<\/dialog>/)[0],start=app.indexOf('    const btn=node("div","lineitem"),copy=node("span","copy");',app.indexOf("const rows=presented.map")),end=app.indexOf("    return btn;",start);assert.ok(start>=0&&end>start);
const ui="data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64");
const construction=app.slice(start,end),W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
const overlaps=(a,b)=>Math.min(a.right,b.right)>Math.max(a.left,b.left)+.5&&Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+.5;
const sameLine=(a,b)=>Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top);
for(const [width,height,scale] of [[320,180,1],[320,180,3],[568,118,3],[1180,640,1],[1180,640,3]])for(const dir of ["ltr","rtl"])
test(`History row reading aperture · ${width}×${height} ${scale}× ${dir}`,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block"});t.after(()=>p.close());let attempted=0;
  await p.route("**/*",r=>{attempted++;return r.abort();});
  await p.setContent(`<!doctype html><html dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style>${markup}`);
  await p.evaluate(async({construction,scale,ui})=>{
    const d=document.querySelector("#chat-history"),list=document.querySelector("#conversations");
    const {node,authoredDisplayName,channelTitle,selectableButton}=await import(ui);
    const privateRows=new Map(),historyRowMarks=new WeakMap(),make=new Function("privateRows","node","row","title","elapsed","historyRowMarks","identity","authoredDisplayName","channelTitle","selectableButton",construction+"return btn;");
    const rows=[["Release review","Example!"],["Release review","اختبار!"],["مراجعة النتيجة","Example!"],["مراجعة النتيجة","اختبار!"]];
    for(const [index,[title,preview]] of rows.entries()){
      const row={thread:"group:"+(index+1),title,preview,created_at:1,archived:true},identity=undefined,caption="# "+title;
      const btn=make(privateRows,node,row,caption,()=>"Just now",historyRowMarks,identity,authoredDisplayName,channelTitle,selectableButton);
      if(historyRowMarks.get(btn)!==JSON.stringify([row,identity,caption]))throw Error("Missing exact History row projection mark");
      list.append(btn);
    }
    d.showModal();
    const all=[d,...d.querySelectorAll("*")].filter(el=>el instanceof HTMLElement),sizes=all.map(e=>parseFloat(getComputedStyle(e).fontSize));
    all.forEach((el,i)=>el.style.fontSize=sizes[i]*scale+"px");
  },{construction,scale,ui});
  const rows=p.locator("#conversations > [role=button].lineitem");assert.equal(await rows.count(),4);
  const measure=row=>row.evaluate(el=>{
    const d=el.closest("dialog"),copy=el.querySelector(".copy"),title=copy.querySelector("strong"),preview=copy.querySelector("small"),state=copy.querySelector(".chat-state"),stamp=el.lastElementChild;
    function* textNodes(field){
      const nodes=document.createTreeWalker(field,NodeFilter.SHOW_TEXT);
      while(nodes.nextNode())yield nodes.currentNode;
    }
    const r=new Range(),rect=e=>e.getBoundingClientRect().toJSON(),glyphs=e=>{
      const out=[];
      for(const n of textNodes(e))for(const m of n.data.matchAll(/\S/gu)){r.setStart(n,m.index);r.setEnd(n,m.index+m[0].length);const q=r.getBoundingClientRect();
        out.push({...q.toJSON(),hit:e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2))});}
      return out;
    };
    const clip=()=>({left:Math.max(0,d.getBoundingClientRect().left+d.clientLeft),right:Math.min(innerWidth,d.getBoundingClientRect().left+d.clientLeft+d.clientWidth),top:Math.max(0,d.getBoundingClientRect().top+d.clientTop),bottom:Math.min(innerHeight,d.getBoundingClientRect().top+d.clientTop+d.clientHeight)});
    const actual={id:el.dataset.thread,title:title.textContent,preview:preview.textContent,state:state.textContent,stamp:stamp.textContent,
      row:rect(el),copy:rect(copy),previewBox:rect(preview),stampBox:rect(stamp),stateBox:rect(state),titleBox:rect(title),clip:clip(),
      display:getComputedStyle(el).display,align:getComputedStyle(copy).textAlign,focus:document.activeElement===el,keyboard:el.matches(":focus-visible"),overflow:d.scrollWidth-d.clientWidth,
      titleGlyphs:glyphs(title),previewGlyphs:glyphs(preview),stampGlyphs:glyphs(stamp),stateGlyphs:glyphs(state)};
    actual.reachable=[title,preview,state,stamp].map(field=>{
      field.scrollIntoView({block:"start",behavior:"instant"});
      const first=glyphs(field)[0],bounds=clip();
      // The native line box can expose its font ascent just outside the
      // element's start edge. This is an explicit reachability traversal,
      // so align that measured residual too, before the same strict oracle.
      if(first.height<=bounds.bottom-bounds.top){
        const delta=first.top<bounds.top-.5?Math.floor(first.top-bounds.top):first.bottom>bounds.bottom+.5?Math.ceil(first.bottom-bounds.bottom):0;
        if(delta)d.scrollTop+=delta;
      }
      const initial={field:field.textContent,focus:document.activeElement===el,first:glyphs(field)[0],clip:clip()},all=[];
      // The first glyph can remain readable while a later line is clipped.
      for(const text of textNodes(field))for(const m of text.data.matchAll(/\S/gu)){
        r.setStart(text,m.index);r.setEnd(text,m.index+m[0].length);
        let g=r.getBoundingClientRect();const bounds=clip();
        if(g.height<=bounds.bottom-bounds.top){
          const delta=g.top<bounds.top-.5?Math.floor(g.top-bounds.top):g.bottom>bounds.bottom+.5?Math.ceil(g.bottom-bounds.bottom):0;
          if(delta)d.scrollTop+=delta;
        }
        g=r.getBoundingClientRect();
        all.push({glyph:{...g.toJSON(),hit:field.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))},clip:clip(),focus:document.activeElement===el});
      }
      return {...initial,all};
    });
    return actual;
  });
  for(let i=0;i<4;i++){
    const row=rows.nth(i);
    await row.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
    const actual=await measure(row),stacked=scale===3&&width<600;
    assert.ok(actual.focus&&actual.keyboard&&actual.overflow<=1,JSON.stringify(actual));
    assert.equal(actual.id,"group:"+(i+1));assert.equal(actual.title,i<2?"# Release review":"# مراجعة النتيجة");
    assert.equal(actual.preview,i%2?"اختبار!":"Example!");assert.equal(actual.state,"Archived");assert.equal(actual.stamp,"Just now");
    assert.ok(!overlaps(actual.copy,actual.stampBox),JSON.stringify(actual));
    if(stacked){
      assert.ok(actual.copy.width>=actual.row.width-5&&actual.stampBox.top>=actual.copy.bottom-.5,JSON.stringify(actual));
    }else{
      assert.ok(actual.copy.width>0&&actual.stampBox.width>0&&sameLine(actual.copy,actual.stampBox),JSON.stringify(actual));
    }
    for(const [box,glyphs] of [[actual.copy,actual.titleGlyphs],[actual.copy,actual.previewGlyphs],[actual.stateBox,actual.stateGlyphs],[actual.stampBox,actual.stampGlyphs]])
      assert.ok(glyphs.length&&glyphs.every(g=>g.width>0&&g.height>0&&g.left>=box.left-.5&&g.right<=box.right+.5),JSON.stringify({box,glyphs,actual}));
    const firstTitleLine=actual.titleGlyphs.filter(g=>sameLine(g,actual.titleGlyphs[0]));
    const titleStart=dir==="rtl"?Math.max(...firstTitleLine.map(g=>g.right)):Math.min(...firstTitleLine.map(g=>g.left));
    assert.ok(Math.abs(titleStart-(dir==="rtl"?actual.titleBox.right:actual.titleBox.left))<=1,JSON.stringify(actual));
    const last=actual.previewGlyphs.at(-2),punct=actual.previewGlyphs.at(-1);
    assert.ok(sameLine(last,punct)&&(i%2?punct.x<last.x:punct.x>last.x),JSON.stringify(actual));
    const glyphStart=i%2?Math.max(...actual.previewGlyphs.map(g=>g.right)):Math.min(...actual.previewGlyphs.map(g=>g.left)),
      boxStart=i%2?actual.previewBox.right:actual.previewBox.left;
    assert.ok(Math.abs(glyphStart-boxStart)<=1,JSON.stringify(actual));
    // The entire row may exceed the short landscape reader height. The
    // title, preview, state and age must each remain independently
    // reachable while the exact native keyboard focus stays on the row.
    for(const {field,focus,first,clip,all} of actual.reachable){
      assert.ok(focus&&first.hit&&first.top>=clip.top-.5&&first.bottom<=clip.bottom+.5,JSON.stringify({field,first,clip}));
      assert.ok(all.length>0);
      for(const measured of all){
        const {glyph,clip}=measured;
        assert.ok(measured.focus&&glyph.width>0&&glyph.height>0&&glyph.hit&&glyph.left>=clip.left-.5&&glyph.right<=clip.right+.5&&glyph.top>=clip.top-.5&&glyph.bottom<=clip.bottom+.5,JSON.stringify({field,measured}));
      }
    }
  }
  assert.equal(attempted,0);
});
