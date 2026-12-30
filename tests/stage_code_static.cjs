// Detached native compact Stage captions; no media, playback, or application data.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css")+"\n"+read("stage.css"),source=read("stage.js");
const element=source.match(/function element\(tag,cls="",text=""\)\{[\s\S]*?\n  }/)?.[0];
const caption=source.match(/caption\.replaceChildren\(element\("small"[\s\S]*?caption\.append\(list\);\s*}/)?.[0];
assert.ok(element&&caption,"exact neutral caption constructors");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser,page;const requests=[];
before(async()=>{
  browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH});
  page=await browser.newPage({offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
  await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
});
after(()=>browser?.close());
const items=["مثال قصير!","// مثال قصير!","const sample = 1;","  value = example();","print('مثال قصير!')"];
async function mount(dir,width,scale,wide=false,oldWhitespace=false){
  await page.setViewportSize({width:wide?width+320:width,height:640});
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+
    ' .hide-marker::marker{color:transparent!important}'+(wide?'.studio-stage{width:'+width+'px;margin-inline-start:100px}':'')+
    (oldWhitespace?'.stage-text .code li{white-space:pre-wrap}':'')+'</style><div class="studio-stage"><div class="stage-player"><article class="stage-text"></article></div></div></html>');
  await page.addScriptTag({content:'(()=>{'+element+'\nconst caption=document.querySelector(".stage-text"),source={title:"Fictional sample"},step='+JSON.stringify({title:"Code example",text:"",visual:"code",items})+';'+caption+'})();'});
  await page.evaluate(scale=>{const es=[...document.querySelectorAll(".studio-stage,.studio-stage *")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px")},scale);
}
async function paint(index){
  const row=page.locator(".stage-text li").nth(index);await row.scrollIntoViewIfNeeded();
  const geometry=await row.evaluate(e=>{
    const rect=x=>[x.x,x.y,x.width,x.height],b=e.getBoundingClientRect(),p=e.closest(".stage-text").getBoundingClientRect();
    return {box:rect(b),parent:rect(p),text:e.textContent,scrollWidth:document.documentElement.scrollWidth,viewportWidth:innerWidth};
  });
  const shot=()=>page.screenshot({scale:"css",animations:"disabled"}),shown=await shot();
  let noMarker,blank;
  try{
    await row.evaluate(e=>e.classList.add("hide-marker"));noMarker=await shot();
    await row.evaluate(e=>e.style.color="transparent");blank=await shot();
  }finally{await row.evaluate(e=>{e.style.removeProperty("color");e.classList.remove("hide-marker")})}
  const masks=await page.evaluate(async({urls,box,parent})=>{
    const dec=async u=>{const im=new Image();im.src=u;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,d:ctx.getImageData(0,0,c.width,c.height).data}};
    const [a,b,c]=await Promise.all(urls.map(dec)),ink=[],marker=[];let outside=0,markerOutside=0,overlap=0;
    const inside=(r,x,y)=>x+.5>=r[0]&&x+.5<r[0]+r[2]&&y+.5>=r[1]&&y+.5<r[1]+r[3];
    for(let k=0;k<a.d.length;k+=4){
      const delta=(x,y)=>Math.max(...[0,1,2].map(j=>Math.abs(x.d[k+j]-y.d[k+j]))),m=delta(a,b)>=32,t=delta(b,c)>=32;
      const x=k/4%a.w,y=Math.floor(k/4/a.w),point=[x-Math.floor(box[0]),y-Math.floor(box[1])];
      if(m){marker.push(point);if(!inside(parent,x,y))markerOutside++}
      if(t){ink.push(point);if(!inside(box,x,y))outside++}
      if(m&&t)overlap++;
    }
    return {ink,marker,outside,markerOutside,overlap};
  },{urls:[shown,noMarker,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),box:geometry.box,parent:geometry.parent});
  assert.equal(geometry.text,items[index]);
  assert.ok(masks.ink.length>0&&masks.marker.length>0,"positive code and ordered marker ink");
  return {geometry,...masks};
}
function contained(result){
  const {geometry,ink,marker,outside,markerOutside,overlap}=result;
  assert.equal(geometry.scrollWidth,geometry.viewportWidth);
  assert.equal(outside,0,JSON.stringify({text:geometry.text,box:geometry.box,ink:ink.length,outside}));
  assert.equal(markerOutside,0);assert.equal(overlap,0);
}
for(const dir of ["ltr","rtl"])test("Stage enlarged code has all ink inside compact caption "+dir,async()=>{
  requests.length=0;await mount(dir,320,3);
  const narrow=[];for(let i=0;i<items.length;i++)narrow.push(await paint(i));
  // Same exact 320px caption in extra surrounding viewport space. Matching
  // normalized masks catch lost glyphs that containment alone could miss.
  await mount(dir,320,3,true);
  for(let i=0;i<items.length;i++){
    const ref=await paint(i);contained(narrow[i]);contained(ref);
    assert.deepEqual(narrow[i].geometry.box.slice(2),ref.geometry.box.slice(2));
    assert.deepEqual(narrow[i].ink,ref.ink,"identical full code glyph ink");
    assert.deepEqual(narrow[i].marker,ref.marker,"identical ordered marker ink");
  }
  assert.deepEqual(requests,[]);
});
for(const dir of ["ltr","rtl"])for(const scale of [1,2])test("Stage ordinary code unchanged "+dir+" "+scale,async()=>{
  requests.length=0;await mount(dir,500,scale);
  const corrected=[];for(let i=0;i<items.length;i++)corrected.push(await paint(i));
  await mount(dir,500,scale,false,true);
  for(let i=0;i<items.length;i++){
    const prior=await paint(i);contained(corrected[i]);contained(prior);
    assert.deepEqual(corrected[i],prior,"ordinary code and marker geometry/paint unchanged");
  }
  assert.deepEqual(requests,[]);
});
