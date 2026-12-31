// Detached fictional member-button artwork. Exact current display helper,
// stylesheet and row shape; no participant data, routes or activations.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const {assertWrappedSuffixInk}=require("./support/static_text_ink.cjs");
const source=name=>fs.readFileSync(path.join(__dirname,"../portal",name), "utf8");
const css=["style.css","participants.css","portraits.css"].map(source).join("\n");
const ui=source("ui.js");
const helper=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarHue(")).replaceAll("export ","")+"\n"+
  ui.match(/export const visibleName=[\s\S]*?;\n/)[0].replace("export ","")+"\n"+
  ui.match(/export const memberDisplayName=.*?;\n/)[0].replace("export ","");
const initials=new Function(helper+"\nreturn avatarInitials;")();
const name=Array(15).fill("😀").join("\u200d")+" Name";
const ordinary=["A","WW","Wم","漢字","👨‍👩‍👧‍👦 Name","👩‍💻 Name","🇨🇦 Name","🤝🏻 Name","Portrait"];
function row(label,portrait=false){
  return '<button type="button" class="ph-member"><span class="post-face ph-face" aria-hidden="true"'+
    (portrait?' data-portrait="fiction" style="--portrait:linear-gradient(30deg,#acd6ba,#375f4a)"':'')+'>'+initials(label)+
    '</span><span class="ph-text"><strong>'+label+'</strong><small>Example role</small></span></button>';
}
const markup=(dir,rows,overrides="")=>'<html dir="'+dir+'"><style>'+css+overrides+'</style><main id="participant-home"><div class="ph-space"><aside class="ph-sidebar"><div class="ph-list">'+rows+'</div></aside></div></main></html>';
const enlarge=(p,scale)=>p.evaluate(scale=>{
  const nodes=[...document.querySelectorAll(".ph-member,.ph-member *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
  nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
},scale);
const geometry=p=>p.evaluate(()=>{
  const list=document.querySelector(".ph-list"),rect=e=>e.getBoundingClientRect();
  return {list:[list.clientWidth,list.scrollWidth],rows:[...list.querySelectorAll("button")].map(a=>{
    const f=a.firstElementChild,c=a.lastElementChild,strong=c.firstElementChild,role=c.lastElementChild,R=rect(c);
    const tail=document.createRange(),facts=document.createRange();tail.selectNodeContents(strong);facts.selectNodeContents(role);
    if(strong.textContent.endsWith(" Name"))tail.setStart(strong.firstChild,strong.textContent.length-4);
    const positive=range=>[...range.getClientRects()].filter(g=>g.width&&g.height);
    const nameGlyphs=positive(tail),roleGlyphs=positive(facts),glyphs=[...nameGlyphs,...roleGlyphs];
    return {row:rect(a).toJSON(),face:rect(f).toJSON(),copy:R.toJSON(),nameBox:rect(strong).toJSON(),name:strong.textContent,mark:f.textContent,
      nameCount:nameGlyphs.length,roleCount:roleGlyphs.length,
      contained:glyphs.every(g=>g.left>=R.left-1&&g.right<=R.right+1),
      hit:glyphs.every(g=>a.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)))};
  })};
});
// A horizontal clip can remove a faint subpixel at the name's box edge.
// Prove actual foreground ink (and every avatar/portrait pixel) is retained;
// only a few pixels close to the unchanged panel background may differ.
async function ordinaryInk(p,painted,prior,crop,rows){
  const change=await rasterChange(p,painted,prior);
  if(change.sameSize&&!change.alphaChanged&&change.changed<=3&&change.maxRGB<=2)return;
  const edge=await p.evaluate(async ([a,b,crop,boxes])=>{
    const decode=async bytes=>{
      let image,canvas;
      try{image=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));canvas=new OffscreenCanvas(image.width,image.height);}
      catch{image?.close?.();image=new Image();image.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await image.decode();canvas=document.createElement("canvas");canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;}
      const ctx=canvas.getContext("2d");ctx.drawImage(image,0,0);image.close?.();return {width:canvas.width,height:canvas.height,data:ctx.getImageData(0,0,canvas.width,canvas.height).data};
    };
    const x=await decode(a),y=await decode(b),bg=getComputedStyle(document.querySelector(".ph-sidebar")).backgroundColor.match(/\d+/g).slice(0,3).map(Number);
    if(x.width!==y.width||x.height!==y.height)return {sameSize:false};
    const faint=(v,i)=>bg.every((c,j)=>Math.abs(v[i+j]-c)<=16);
    let edgeOnly=0,other=0;
    for(let i=0;i<x.data.length;i+=4){
      const delta=Math.max(...[0,1,2].map(j=>Math.abs(x.data[i+j]-y.data[i+j])));
      if(x.data[i+3]!==y.data[i+3]){other++;continue;}
      if(!delta)continue;
      const xx=crop.x+i/4%x.width+.5,yy=crop.y+Math.floor(i/4/x.width)+.5;
      const nameEdge=boxes.some(r=>yy>=r.top&&yy<=r.bottom&&(Math.abs(xx-r.left)<=1||Math.abs(xx-r.right)<=1));
      if(delta<=2||nameEdge&&delta<=16&&faint(x.data,i)&&faint(y.data,i))edgeOnly++;
      else other++;
    }
    return {sameSize:true,edgeOnly,other};
  },[[...painted],[...prior],crop,rows.map(r=>r.nameBox)]);
  assert.ok(edge.sameSize&&edge.other===0&&edge.edgeOnly<=3,JSON.stringify({change,edge}));
}
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
assert.equal(name.length,49);assert.equal(initials(name),name.slice(0,-5)+"N");
for(const width of [320,1180])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test("Participant mark bounds and ordinary artwork "+[width,scale,dir].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:3200},hasTouch:true,offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),true);
  // Render each variant before the rows first paint. Toggling clipping
  // on an already painted row can change rasterization outside the glyph.
  const rows=ordinary.map((label,i)=>row(label,i===ordinary.length-1)).join("");
  const render=async overrides=>{
    await p.setContent(markup(dir,rows,overrides));
    await enlarge(p,scale);
  };
  await render();
  const base=await geometry(p);
  assert.ok(base.rows.every(r=>r.row.bottom<=3200&&r.copy.width>0),JSON.stringify(base));
  const crop=await p.locator(".ph-list").evaluate(e=>{const r=e.getBoundingClientRect(),last=e.lastElementChild.getBoundingClientRect();return {x:Math.ceil(r.left),y:Math.floor(r.top),width:Math.floor(r.width),height:Math.ceil(last.bottom-r.top)}});
  const shot=()=>p.screenshot({clip:crop,scale:"css",animations:"disabled"}),painted=await shot();
  // Reverse only the two aperture declarations. Ordinary glyphs, portrait
  // paint and actual layout must remain pixel-identical to prior behavior.
  await render("#participant-home .ph-list .ph-face:not([data-portrait]){max-width:none} #participant-home .ph-list button.ph-member .ph-text>strong{overflow:visible;text-overflow:clip}");
  assert.deepEqual(await geometry(p),base);
  await ordinaryInk(p,painted,await shot(),crop,base.rows);
  await render();
  assert.deepEqual(await geometry(p),base);
  restoredRaster(await rasterChange(p,painted,await shot()));
  // The valid oversized grapheme must not push the name/role beyond the
  // actual narrow rail, even at triple text size on a coarse device.
  await p.setViewportSize({width,height:640});
  await p.setContent(markup(dir,row(name)));await enlarge(p,scale);
  const giant=await geometry(p),g=giant.rows[0];
  assert.equal(g.name,name);assert.equal(g.mark,initials(name));
  assert.equal(giant.list[0],giant.list[1],JSON.stringify(giant));
  const readable=g=>g.nameCount>0&&g.roleCount>0&&g.contained&&g.hit;
  assert.ok(g.copy.width>=80&&readable(g)&&g.face.width<g.row.width/2,JSON.stringify(giant));
  if(width===320&&scale===3)await assertWrappedSuffixInk(p,p.locator(".ph-text>strong"),"Name");
  // A visible role alone (or name alone) is not proof that both are readable.
  if(width===320&&scale===3)for(const [selector,missing,surviving] of [["strong","nameCount","roleCount"],["small","roleCount","nameCount"]]){
    const label=p.locator(".ph-text>"+selector),prior=await label.evaluate(e=>{const old=e.style.cssText;e.style.setProperty("display","none","important");return old;});
    try{const absent=(await geometry(p)).rows[0];assert.equal(absent.name,name);assert.equal(absent[missing],0);assert.ok(absent[surviving]>0&&!readable(absent),JSON.stringify(absent));}
    finally{await label.evaluate((e,style)=>e.style.cssText=style,prior);}
    assert.deepEqual(await geometry(p),giant);
  }
  assert.deepEqual(requests,[]);
});
