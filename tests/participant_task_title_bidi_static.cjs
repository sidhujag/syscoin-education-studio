// Inert public task-title markup only. No application, records or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=["style","participants"].map(n=>fs.readFileSync(path.resolve(__dirname,"../portal/"+n+".css"),"utf8")).join("\n");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});

const card='<section class="ph-panel"><div class="ph-content"><button type="button" class="ph-task"><span class="ph-label">In review</span><strong></strong><small>No listed members</small></button></div></section>';
const detail='<section class="ph-panel"><div class="ph-content"><h3 class="ph-title"></h3><h3 class="ph-label">Task members</h3><p class="ph-empty">No listed members</p></div></section>';
const samples=[
  ["ltr",true,"Arabic",["مرحبا 12.5!","دليل تعليمي يشرح الملاحظات ومقارنة النتائج 12.5!"]],
  ["ltr",true,"Hebrew",["שלום 10.2!","מדריך לימודי מסביר תצפיות והשוואת תוצאות 10.2!"]],
  ["rtl",false,"English",["English 78.9?","A clear educational title with observations 78.9?"]]
];
for(const [width,scale] of [[320,2],[1180,1]])for(const [dir,rtl,language,titles] of samples)
test(`Participant public task title · ${language} ${width}px ${scale}x`,async t=>{
  const p=await browser.newPage({viewport:{width,height:540},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  let contrasted=0;
  for(const shape of ["card","detail"]){
    // Match the two presentation surfaces, including the compact single
    // pane and the wide task detail's narrower sidebar.
    await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><div id="participant-home"><div class="ph-space"><div class="ph-main" '+(shape==="detail"&&width<500?"hidden":"")+'>'+card+'</div><aside class="ph-side" '+(shape==="card"?"hidden":"")+'>'+detail+'</aside></div></div></main></html>');
    const title=p.locator(shape==="card"?".ph-task>strong":".ph-title");
    await title.evaluate((el,scale)=>el.style.fontSize=parseFloat(getComputedStyle(el).fontSize)*scale+"px",scale);
    for(const [i,authored] of titles.entries()){
      // Compare the native terminal edge to an explicit authored-direction
      // reference; only glyphs on the punctuation's own line count.
      const measured=await title.evaluate((el,{authored,rtl,shape})=>{
        el.textContent=authored;
        function geometry(){
          const n=el.firstChild,r=document.createRange(),box=el.getBoundingClientRect(),glyphs=[];
          for(let i=0;i<n.length;i++)if(/\S/u.test(n.data[i])){
            r.setStart(n,i);r.setEnd(n,i+1);
            const b=r.getBoundingClientRect();glyphs.push({left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height});
          }
          const end=glyphs.at(-1),overlap=(a,b)=>a.top<b.bottom-.5&&a.bottom>b.top+.5;
          const same=glyphs.slice(0,-1).filter(g=>overlap(g,end)),bands=[];
          for(const g of glyphs){
            const band=bands.find(b=>overlap(b,g));
            if(band){band.top=Math.min(band.top,g.top);band.bottom=Math.max(band.bottom,g.bottom);band.left=Math.min(band.left,g.left);band.right=Math.max(band.right,g.right);}
            else bands.push({top:g.top,bottom:g.bottom,left:g.left,right:g.right});
          }
          const selection=getSelection();selection.setBaseAndExtent(n,n.length,n,0);
          const selected=selection.toString(),backward=selection.anchorNode===n&&selection.anchorOffset===n.length&&selection.focusNode===n&&selection.focusOffset===0;
          selection.removeAllRanges();
          return {text:n.data,selected,backward,count:glyphs.length,lastLine:same.length,lines:bands.length,
            positive:glyphs.every(g=>g.width>0&&g.height>0),
            contained:glyphs.every(g=>g.left>=box.left-.5&&g.right<=box.right+.5&&g.top>=0&&g.bottom<=innerHeight+.5),
            edge:same.length>0&&(rtl?end.right<=Math.min(...same.map(g=>g.left))+1:end.left>=Math.max(...same.map(g=>g.right))-1),
            box:[box.width,box.height],gaps:bands.map(b=>({left:b.left-box.left,right:box.right-b.right}))};
        }
        const actual=geometry(),physical=rtl?"right":"left";
        el.dir=rtl?"rtl":"ltr";el.style.unicodeBidi="normal";el.style.textAlign=physical;const reference=geometry();
        el.removeAttribute("dir");el.style.removeProperty("unicode-bidi");el.style.removeProperty("text-align");
        // The old shell-aligned rendering is a separate reference from
        // authored direction. Check each wrapped line's physical anchor.
        el.style.unicodeBidi="normal";el.style.textAlign=shape==="card"?"left":"start";const shell=geometry();
        el.style.removeProperty("unicode-bidi");el.style.removeProperty("text-align");
        const label=el.parentElement.querySelector(".ph-label");
        return {actual,reference,shell,label:label?.textContent,labelBidi:label&&getComputedStyle(label).unicodeBidi};
      },{authored,rtl,shape});
      for(const observed of [measured.actual,measured.reference]){
        assert.equal(observed.text,authored);assert.equal(observed.selected,authored);
        assert.ok(observed.backward&&observed.positive&&observed.contained&&observed.lastLine>0,JSON.stringify({width,language,shape,authored,observed}));
        assert.ok(observed.edge,JSON.stringify({width,language,shape,authored,observed}));
        if(width===320&&i===1)assert.ok(observed.lines>1,JSON.stringify({width,language,shape,authored,observed}));
      }
      assert.equal(measured.actual.lines,measured.reference.lines);
      if(shape==="card"){assert.equal(measured.label,"In review");assert.notEqual(measured.labelBidi,"plaintext");}
      console.log("PARTICIPANT_TASK_TITLE",JSON.stringify({width,language,shape,authored,measured}));
      const anchor=rtl?"right":"left",shellAnchor=shape==="card"||dir==="ltr"?"left":"right",baseline=measured.shell.gaps[0][shellAnchor];
      assert.ok(measured.shell.positive&&measured.shell.contained&&measured.shell.count===measured.actual.count);
      // Intrinsic glyph runs can round their CSSOM width by 1/64px.
      // That is not a shift of the physical line anchor.
      assert.ok(measured.actual.box.every((size,i)=>Math.abs(size-measured.shell.box[i])<=.5),JSON.stringify({actual:measured.actual.box,shell:measured.shell.box}));
      assert.ok(Math.abs(baseline)<=1&&measured.shell.gaps.every(g=>Math.abs(g[shellAnchor]-baseline)<=1)&&
        [measured.actual,measured.reference].every(item=>item.gaps.every(g=>Math.abs(g[anchor])<=1)),
        JSON.stringify({width,language,dir,shape,authored,anchor,shellAnchor,actual:measured.actual.gaps,reference:measured.reference.gaps,shell:measured.shell.gaps}));
      // The opposite-shell control must really distinguish both anchors,
      // rather than passing because the title filled its entire line.
      if(shellAnchor!==anchor&&measured.shell.gaps.some(g=>g[anchor]>10)){
        assert.ok(measured.actual.gaps.some(g=>g[shellAnchor]>10));contrasted++;
      }
    }
  }
  assert.ok(contrasted>0,"At least one title must distinguish authored from shell alignment");
  assert.deepEqual(requests,[]);
});
