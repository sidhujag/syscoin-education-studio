// Inert native portrait heading. No actual profile, picker action or asset request.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=["style","portraits"].map(n=>fs.readFileSync(path.join(__dirname,"../portal",n+".css"),"utf8")).join("\n");
const markup=dir=>`<!doctype html><html lang="en" dir="${dir}"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style>
<dialog class="portrait-picker" aria-labelledby="portrait-heading"><div class="portrait-heading"><span class="portrait-preview" aria-hidden="true">WW</span><div><small class="eyebrow">Profile picture</small><h2 id="portrait-heading">Your portrait</h2></div></div>
<div class="portrait-options"><small class="portrait-help">Fictional portrait choices.</small><div class="portrait-grid">${Array.from({length:8},(_,i)=>`<label class="portrait-option"><input type="radio" tabindex="-1" aria-label="Fictional portrait ${i+1}"><span>${i+1}</span></label>`).join("")}</div></div><small class="portrait-note">Use initials</small><div class="buttons"><button type="button">Close</button></div></dialog></html>`;
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});});
after(()=>browser?.close());
for(const [width,height] of [[320,180],[320,480],[320,760],[390,760],[1180,480],[1180,760]])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test(`Portrait initials fit · ${width}x${height} ${scale}x ${dir}`,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  for(const [forcedColors,colorScheme] of [["none","dark"],["active","light"],["active","dark"]]){
    await p.emulateMedia({forcedColors,colorScheme});await p.setContent(markup(dir));
    await p.evaluate(scale=>{
      const dialog=document.querySelector("dialog");dialog.showModal();
      const els=[dialog,...dialog.querySelectorAll("*")].filter(el=>el instanceof HTMLElement),sizes=els.map(el=>parseFloat(getComputedStyle(el).fontSize));
      els.forEach((el,i)=>el.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    },scale);
    for(const initials of ["WW","文山","مم"]){
      const m=await p.evaluate(initials=>{
        const d=document.querySelector("dialog"),head=d.querySelector(".portrait-heading"),preview=head.firstElementChild,label=head.lastElementChild;
        preview.textContent=initials;preview.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
        const rect=preview.getBoundingClientRect(),copy=label.getBoundingClientRect(),range=new Range();range.selectNodeContents(preview);
        const runs=[...range.getClientRects()].filter(r=>r.width&&r.height);
        const bounds=r=>[r.x,r.y,r.width,r.height];
        const glyphs=[];for(const {index,segment} of new Intl.Segmenter(undefined,{granularity:"grapheme"}).segment(initials)){
          range.setStart(preview.firstChild,index);range.setEnd(preview.firstChild,index+segment.length);glyphs.push(...range.getClientRects());
        }
        const own=r=>r.left>=rect.left-.5&&r.right<=rect.right+.5&&r.top>=rect.top-.5&&r.bottom<=rect.bottom+.5;
        const separate=r=>r.right<=copy.left+.5||r.left>=copy.right-.5||r.bottom<=copy.top+.5||r.top>=copy.bottom-.5;
        const hit=r=>preview.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        return {text:preview.textContent,ariaHidden:preview.ariaHidden,face:bounds(rect),copy:bounds(copy),runs:runs.map(bounds),glyphs:glyphs.map(bounds),
          single:runs.length>0&&runs.every(r=>Math.abs(r.top-runs[0].top)<.5),own:glyphs.length>=2&&glyphs.every(own),separate:glyphs.every(separate),hit:glyphs.every(hit),
          square:Math.abs(rect.width-rect.height)<.5,scroll:d.scrollWidth,client:d.clientWidth,font:parseFloat(getComputedStyle(preview).fontSize),
          forced:matchMedia("(forced-colors:active)").matches,dark:matchMedia("(prefers-color-scheme:dark)").matches};
      },initials);
      assert.equal(m.text,initials);assert.equal(m.ariaHidden,"true");assert.equal(m.forced,forcedColors==="active");
      assert.equal(m.dark,colorScheme==="dark");
      assert.ok(m.single&&m.own&&m.separate&&m.hit&&m.square&&m.scroll<=m.client+1,JSON.stringify({width,height,scale,dir,forcedColors,colorScheme,initials,...m}));
      assert.ok(m.font>=22*scale,JSON.stringify(m));
    }
    const photo=await p.evaluate(()=>{
      const d=document.querySelector("dialog"),head=d.querySelector(".portrait-heading"),preview=head.firstElementChild,label=head.lastElementChild;
      preview.textContent="WW";preview.dataset.portrait="fictional";preview.style.setProperty("--portrait","linear-gradient(#396956,#396956)");
      const capture=()=>{const h=head.getBoundingClientRect(),box=el=>{const r=el.getBoundingClientRect();return [r.x-h.x,r.y-h.y,r.width,r.height];};return {face:box(preview),label:box(label),head:[h.width,h.height],wrap:getComputedStyle(head).flexWrap,padding:getComputedStyle(preview).paddingInline,scroll:d.scrollWidth,client:d.clientWidth};};
      const actual=capture(),base=innerHeight<=500?52:Math.max(66,Math.min(94,innerWidth*.19));
      // Explicit native reference for the unchanged selected-photo rule.
      preview.style.width=base+"px";preview.style.minWidth="0";preview.style.maxWidth="none";preview.style.paddingInline="0";head.style.flexWrap="nowrap";
      const reference=capture();return {actual,reference,base};
    });
    assert.deepEqual(photo.actual,photo.reference,JSON.stringify({width,height,scale,dir,forcedColors,colorScheme,photo}));
    assert.ok(Math.abs(photo.actual.face[2]-photo.base)<.5);
  }
  assert.deepEqual(requests,[]);
});
