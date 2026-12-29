// Inert native composer focus styling only. No app, submissions, network,
// media, messages or other operations. The neighboring controls do nothing.
const {before,after,test}=require("node:test");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {chromium}=require("playwright-core");
const css=["style","participants"].map(f=>fs.readFileSync(path.resolve(__dirname,"../portal",f+".css"),"utf8")).join("\n");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const fixture=kind=>kind==="owner"?
  '<section id="detail"><form id="send"><div class="composer-bar"><textarea id="draft" aria-label="Message" rows="1" placeholder="Message"></textarea><button type="button" id="neighbor">Other</button></div></form></section>':
  '<section id="participant-home"><div class="ph-box"><textarea aria-label="Message" rows="1" placeholder="Message"></textarea><button type="button" class="ph-control" id="neighbor">Other</button></div></section>';
// Compare only the field's perimeter, not its native insertion caret or
// the neighboring button's own focus ring, which can change separately.
async function edgeChanges(page,a,b){
  return page.evaluate(async([a,b])=>{
    const decode=async bytes=>{
      const image=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
      const canvas=new OffscreenCanvas(image.width,image.height),ctx=canvas.getContext("2d");
      ctx.drawImage(image,0,0);image.close();
      return {w:canvas.width,h:canvas.height,data:ctx.getImageData(0,0,canvas.width,canvas.height).data};
    };
    const x=await decode(a),y=await decode(b);
    if(x.w!==y.w||x.h!==y.h)return {sameSize:false};
    let changed=0,contrasting=0;
    // Decode sRGB to relative luminance; comparing the same edge pixel
    // prevents an almost imperceptible color change from passing as a ring.
    const linear=v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4;};
    const luminance=(data,i)=>.2126*linear(data[i])+.7152*linear(data[i+1])+.0722*linear(data[i+2]);
    // Top edge excludes the caret and other native controls below it.
    for(let i=0;i<x.w*4*4;i+=4){
      if(Math.max(...[0,1,2].map(j=>Math.abs(x.data[i+j]-y.data[i+j])))>2)changed++;
      const a=luminance(x.data,i),b=luminance(y.data,i);
      if((Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=3)contrasting++;
    }
    return {sameSize:true,changed,contrasting};
  },[[...a],[...b]]);
}
for(const width of [320,1180])for(const kind of ["owner","participant"])
for(const forcedColors of ["none","active"])for(const colorScheme of ["light","dark"])
  test(`Composer field focus ${width} ${kind} ${forcedColors} ${colorScheme}`,async t=>{
    const page=await browser.newPage({viewport:{width,height:420},offline:true,serviceWorkers:"block",forcedColors,colorScheme});
    t.after(()=>page.close());const requests=[];
    await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
    await page.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' body>button{display:block;margin:20px}</style><body><button type="button" id="before">Before</button>'+fixture(kind)+'<button type="button" id="after">After</button><span id="system-color" style="color:CanvasText">Reference</span></body></html>');
    const box=page.locator(kind==="owner"?"#send":".ph-box"),area=box.locator("textarea"),neighbor=box.locator("#neighbor");
    const measure=()=>box.evaluate(e=>{
      const field=e.querySelector("textarea"),s=getComputedStyle(e),r=e.getBoundingClientRect();
      return {outline:s.outlineStyle,width:s.outlineWidth,offset:s.outlineOffset,color:s.outlineColor,border:s.borderColor,
        box:[r.x,r.y,r.width,r.height],fieldFocus:field.matches(":focus-visible"),fieldOutline:getComputedStyle(field).outlineStyle};
    });
    const image=()=>box.screenshot({caret:"hide",animations:"disabled",scale:"css"});
    await page.keyboard.press("Tab");assert.ok(await page.locator("#before").evaluate(e=>e===document.activeElement));
    const initial=await measure(),beforeImage=await image();assert.equal(initial.outline,"none");
    await page.keyboard.press("Tab");assert.ok(await area.evaluate(e=>e===document.activeElement));
    const focused=await measure(),focusImage=await image();assert.ok(focused.fieldFocus);assert.deepEqual(focused.box,initial.box);
    assert.equal(focused.fieldOutline,"none");
    if(forcedColors==="active"){
      assert.equal(focused.outline,"solid");assert.equal(focused.width,"2px");assert.equal(focused.offset,"-3px");
      assert.equal(focused.color,await page.locator("#system-color").evaluate(e=>getComputedStyle(e).color));
      assert.equal(focused.border,initial.border);
    }else{
      assert.equal(focused.outline,"none");assert.notEqual(focused.border,initial.border);
    }
    const edge=await edgeChanges(page,beforeImage,focusImage);assert.ok(edge.sameSize&&edge.changed>width/4&&edge.contrasting>width/4,JSON.stringify(edge));
    await page.keyboard.press("Tab");assert.ok(await neighbor.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"));
    const other=await measure();assert.equal(other.outline,"none");assert.deepEqual(other.box,initial.box);
    await page.keyboard.press("Shift+Tab");assert.deepEqual(await measure(),focused);
    await page.keyboard.press("Shift+Tab");assert.deepEqual(await measure(),initial);
    const restored=await edgeChanges(page,beforeImage,await image());assert.ok(restored.sameSize&&restored.changed===0,JSON.stringify(restored));
    assert.equal(await area.inputValue(),"");assert.deepEqual(requests,[]);
  });
