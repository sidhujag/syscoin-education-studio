// Detached fictional row presentation only; no app initialization or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal");
const css=["style.css","apps.css"].map(f=>fs.readFileSync(path.join(portal,f),"utf8")).join("\n");
const source=fs.readFileSync(path.join(portal,"apps.js"),"utf8");
const rowSource=source.slice(source.indexOf("function row("),source.indexOf("// The array supplies order only"));
const next=source.match(/next:"([^"]+)"/)[1],back=source.match(/back:"([^"]+)"/)[1];
function element(tag,cls="",text=""){
  const classes=cls.split(/\s+/).filter(Boolean),children=[];
  return {tag,classes,children,text,classList:{add:cls=>classes.push(cls)},append:(...items)=>children.push(...items)};
}
// Evaluate only the row's presentation constructor against inert descriptor
// nodes. The callback is never held or invoked, no real App is imported.
const row=new Function("button","node","labelPair","icon","logo",rowSource+"\nreturn row('Fictional guide','Example subtitle',()=>{throw Error('activation')});")(
  (_text,_callback,cls)=>element("button","ap-btn "+cls),element,
  (title,subtitle)=>[element("strong","",title),element("small","",subtitle)],
  name=>{assert.equal(name,"next");return element("svg");},()=>assert.fail("Unexpected logo"));
assert.deepEqual(row.children.map(e=>e.tag),["span","svg"]);
const serialize=e=>e.tag==="svg"?`<svg aria-hidden="true" viewBox="0 0 24 24" class="${e.classes.join(" ")}"><path d="${next}"></path></svg>`:
  `<${e.tag} ${e.tag==="button"?'type="button"':''} class="${e.classes.join(" ")}">${e.text}${e.children.map(serialize).join("")}</${e.tag}>`;
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test(`App row direction ${width} ${scale}x ${dir} ${forcedColors}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",reducedMotion:"reduce",forcedColors});t.after(()=>p.close());
  const traffic=[];await p.route("**/*",r=>{traffic.push(r.request().url());return r.abort()});
  const reference=`.ap-row[data-reference=ltr]{text-align:left!important}.ap-row[data-reference=rtl]{text-align:right!important}.ap-row[data-reference] svg{transform:none!important}.ap-row[data-no-arrow] svg{visibility:hidden!important}`;
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+reference+'</style><section id="participant-home"><div class="ap-panel"><div class="ap-list">'+serialize(row)+'</div></div></section></html>');
  const b=p.locator(".ap-row");
  await b.evaluate((e,scale)=>{const nodes=[e,...e.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
  const geometry=()=>b.evaluate(e=>{const box=e.getBoundingClientRect(),copy=e.querySelector(".ap-copy").getBoundingClientRect(),svg=e.querySelector("svg").getBoundingClientRect(),s=getComputedStyle(e);
    const r=q=>[q.x-box.x,q.y-box.y,q.width,q.height];
    return {row:r(box),copy:r(copy),svg:r(svg),dir:s.direction,forced:matchMedia("(forced-colors:active)").matches,labels:[...e.querySelectorAll(".ap-copy>*")].map(n=>{const q=new Range();q.selectNodeContents(n);const nb=n.getBoundingClientRect(),rs=[...q.getClientRects()].filter(v=>v.width&&v.height);return {text:n.textContent,rects:rs.map(r),start:rs.map(v=>s.direction==="rtl"?nb.right-v.right:v.left-nb.left),hit:rs.every(v=>e.contains(document.elementFromPoint(v.x+v.width/2,v.y+v.height/2)))};}),focus:document.activeElement===e&&e.matches(":focus-visible")};});
  await p.mouse.move(width-1,479);
  const initial=await geometry();assert.equal(initial.dir,dir);assert.equal(initial.forced,forcedColors==="active");
  assert.deepEqual(initial.labels.map(l=>l.text),["Fictional guide","Example subtitle"]);
  assert.ok(initial.labels.every(l=>l.rects.length&&l.hit&&l.start.every(v=>Math.abs(v)<=1)),JSON.stringify(initial));
  assert.ok(dir==="rtl"?initial.svg[0]+initial.svg[2]<=initial.copy[0]+1:initial.svg[0]>=initial.copy[0]+initial.copy[2]-1,JSON.stringify(initial));
  const shot=()=>b.screenshot({animations:"disabled",caret:"hide",scale:"css"}),first=await shot();
  // Native SVG reference uses the physically mirrored path, not a CSS transform.
  await b.evaluate((e,{dir,path})=>{e.dataset.reference=dir;e.querySelector("path").setAttribute("d",path)},{dir,path:dir==="rtl"?back:next});
  const expected=await shot();
  await b.evaluate((e,path)=>{delete e.dataset.reference;e.querySelector("path").setAttribute("d",path)},next);
  restoredRaster(await rasterChange(p,first,expected));
  // The arrow must actually paint independently of the title or any fill.
  await b.evaluate(e=>e.dataset.noArrow="");const blank=await shot();await b.evaluate(e=>delete e.dataset.noArrow);
  const ink=await rasterChange(p,first,blank);assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.changed>=8&&ink.maxRGB>=32,JSON.stringify(ink));
  restoredRaster(await rasterChange(p,first,await shot()));assert.deepEqual(await geometry(),initial);
  await p.keyboard.press("Tab");assert.ok((await geometry()).focus);assert.deepEqual(traffic,[]);
});
