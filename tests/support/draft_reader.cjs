const assert=require("node:assert/strict");

// On macOS, Option-Tab includes buttons in WebKit's keyboard traversal.
const nextAction=(p,reverse=false)=>p.keyboard.press(
  (process.platform==="darwin"&&p.context().browser().browserType().name()==="webkit"?"Alt+":"")+(reverse?"Shift+":"")+"Tab");

// Some platforms leave Ctrl+Up in place. Verify the actual key event
// reached the textarea with its browser editing behavior still enabled.
async function pressEditingArrow(field,key){
  await field.evaluate(el=>{
    el.addEventListener("keydown",function capture(event){
      if(event.key!=="ArrowUp"&&event.key!=="ArrowDown")return;
      el.removeEventListener("keydown",capture,true);
      el.editingArrow=event;
    },true);
  });
  await field.press(key);
  assert.ok(await field.evaluate(el=>{
    const event=el.editingArrow;
    delete el.editingArrow;
    return event?.isTrusted&&!event.defaultPrevented;
  }),key);
}

// A zero-duration arrow press can cancel the browser's native scroll
// before its first frame. Each caller also verifies real displacement.
const scrollUp=p=>p.keyboard.press("ArrowUp",{delay:100});

// A paused WebKit clock can produce frames in the new viewport before
// delivering resize. Wait for that event at the requested dimensions.
async function resizeViewport(p,width,height){
  await p.evaluate(({width,height})=>{
    window.viewportChanged=false;
    addEventListener("resize",function resized(){
      if(innerWidth!==width||innerHeight!==height)return;
      removeEventListener("resize",resized);
      window.viewportChanged=true;
    });
  },{width,height});
  await p.setViewportSize({width,height});
  await p.waitForFunction(()=>window.viewportChanged);
}

// A fixed scrollTop can show a different passage after wrapping. Compare
// word offsets, including repeated words. Use native textarea wrapping
// independently of the composer's measurement and verify the copy fits.
async function visibleWords(draft){
  const {total,copyHeight,words}=await draft.evaluate(el=>{
    const copy=document.createElement("textarea"),style=getComputedStyle(el);
    Object.assign(copy.style,{position:"fixed",visibility:"hidden",height:"1px",minHeight:"0",border:"0",
      width:el.offsetWidth===el.clientWidth?style.width:el.clientWidth+"px",overflow:"hidden"});
    for(const key of ["font","lineHeight","letterSpacing","wordSpacing","padding","whiteSpace","overflowWrap",
      "wordBreak","tabSize","direction"])copy.style[key]=style[key];
    document.body.append(copy);
    try{
      const line=parseFloat(style.lineHeight),pad=parseFloat(style.paddingBottom),words=[];
      copy.value=el.value;
      const copyHeight=copy.scrollHeight;
      for(const word of el.value.matchAll(/\S+/gu)){
        copy.value=el.value.slice(0,word.index+word[0].length);
        const center=copy.scrollHeight-pad-line/2-el.scrollTop;
        if(center>el.clientHeight)break;
        if(center>=0)words.push(word.index);
      }
      return {total:el.scrollHeight,copyHeight,words};
    }finally{copy.remove();}
  });
  assert.ok(Math.abs(total-copyHeight)<=1,JSON.stringify({total,copyHeight}));
  assert.ok(words.length);
  return words;
}

async function rememberPassage(draft){
  const before=await visibleWords(draft);
  return async()=>{
    const after=await visibleWords(draft);
    assert.ok(after.some(pos=>before.includes(pos)),JSON.stringify({before,after}));
  };
}
async function readMiddle(draft){
  await draft.evaluate(el=>new Promise(resolve=>{
    el.addEventListener("scroll",()=>resolve(),{once:true});
    el.scrollTop=(el.scrollHeight-el.clientHeight)/2;
  }));
  return rememberPassage(draft);
}
// Compare the text a reader can see with the full accessible name.
// A scrollable label may have several complete lines outside the menu.
async function visibleMention(option){
  return option.evaluate(el=>{
    const menu=el.parentElement,rect=menu.getBoundingClientRect();
    const left=rect.left+menu.clientLeft,top=rect.top+menu.clientTop;
    const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT),range=new Range();
    let shown="";
    for(let n;n=walk.nextNode();){
      for(let i=0;i<n.length;i++){
        range.setStart(n,i);range.setEnd(n,i+1);
        const r=range.getBoundingClientRect();
        if(r.width&&r.height&&r.top>=top-.5&&r.bottom<=top+menu.clientHeight+.5&&
           r.left>=left-.5&&r.right<=left+menu.clientWidth+.5&&
           el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))shown+=n.data[i];
      }
    }
    return shown;
  });
}
// Identical names and repeated digits can require the location of a difference.
// In the other roster each surname is shared except one per variant.
function crowdedMentions(same){
  const words="Costa Silva Ramos Gomes Cruz Dias Oliveira".split(" ");
  const variants="Castro Sousa Reyes Gomez Pena Diaz Rios".split(" ");
  return [13,14,0,4,10,18,24,30].map((at,i)=>({
    id:"human-"+("1".repeat(at)+"2").padEnd(32,"1"),role:"Writer",
    name:same?"Leandro Alberto Ferreira de Almeida Carvalho":
      "Leo Ferreira "+words.map((w,j)=>i===j+1?variants[j]:w).join(" ")
  }));
}
async function chooseCrowdedMention(draft,list,people,role){
  const same=people[0].name===people[1].name;
  await draft.fill("@Fer");
  const rows=list.locator("button");
  await rows.last().evaluate(el=>{
    const size=parseFloat(getComputedStyle(el).fontSize)*2;
    document.styleSheets[0].insertRule(".ph-pick,#mentions button{font-size:"+size+"px!important;font-family:monospace!important;letter-spacing:.03em!important}");
  });
  const settled=()=>list.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>requestAnimationFrame(done)))));
  await settled();
  const labels=new Set();
  for(const [i,person] of people.entries()){
    if(i)await draft.press("ArrowDown");
    const name="@"+person.name+(same?" · "+person.id:"");
    const choice=list.getByRole(role,{name,exact:true});
    assert.ok(await choice.evaluate(el=>el.matches(".ph-selected,[aria-selected=true]")));
    const visible=await visibleMention(choice),key=visible.replace(/[^a-z0-9]/gi,"");
    assert.ok(key.includes("Fer")&&!labels.has(key),visible);
    if(same)assert.ok(/\d/.test(key),visible);
    else assert.ok(person.name.split(" ").slice(2).some(word=>visible.includes(word)),visible);
    if(i===3){
      // Wrapping earlier options on rotation must not hide the current one.
      const page=draft.page();
      await page.setViewportSize({width:390,height:640});await settled();
      const wide=await visibleMention(choice);
      assert.ok(wide.includes("Fer")&&(same?/\d/.test(wide):wide.includes("Reyes")),wide);
      await page.setViewportSize({width:320,height:180});await settled();
      assert.equal(await visibleMention(choice),visible);
      if(role==="button"){
        // Browsing another row is deliberate. Reveal before accepting.
        await list.evaluate(el=>el.scrollTop=el.scrollHeight);await settled();
        await page.setViewportSize({width:414,height:820});await settled();
        assert.equal(await visibleMention(choice),"");
        await draft.press("Enter");await settled();
        assert.ok((await visibleMention(choice)).includes("Fer"));
        await page.setViewportSize({width:320,height:180});await settled();
      }
    }
    assert.equal(await draft.inputValue(),"@Fer");labels.add(key);
  }
  await draft.press("ArrowDown");await draft.press("ArrowDown");await draft.press("Enter");
  assert.equal(await draft.inputValue(),"@"+people[1].name+" ");
}
// The word identifying a choice can precede a shared suffix, or
// appear in different positions when the names must be abbreviated.
function movedSurnames(variant){
  let names=["Jara Maya Duarte Gomes Este Haro","Jara Maya Cruz Este Haro Duarte","Belen Duarte Maya Jara Haro Farias"];
  if(variant==="abbreviated")names=["Ana Maya AlbuquerqueMontenegroSilva Ruiz","Ana Maya Ruiz AlbuquerqueMontenegroCosta"];
  if(variant==="overlapping")names.push("Jara Maya Gomes Cruz Haro Duarte");
  if(variant==="joined")names=["Almeida Santos","Almeida e Santos","Almeida-Santos"].map(
    surname=>"Maria Emilia Maya "+surname+" Vieira Souza Silva");
  if(variant==="repeated"){
    const base="Lina Maya Albuquerque Costa Silva Ramos Dias Oliveira";
    names=[base,base.replace("Costa","Castro"),base.replace("Silva","Sousa"),base.replace("Ramos","Reyes"),
      base.replace("Dias","Diaz"),base.replace("Oliveira","Rios")];
    names.push(...names.slice(0,2).map(name=>name.replace("Maya","Mayra")));
  }
  return names.map((name,i)=>({id:"human-"+(i+3).toString(16).repeat(32),name,role:"Writer"}));
}
async function chooseMovedSurname(draft,list,people,role,rtl){
  await list.evaluate((el,rtl)=>{
    if(rtl)document.documentElement.dir="rtl";
    document.styleSheets[0].insertRule(".ph-pick,#mentions button{font-size:28px!important;font-family:monospace!important}");
  },rtl);
  await draft.fill("@May");
  const seen=new Set(),normalize=s=>s.normalize("NFKC").replace(/[^\p{L}\p{N}\p{Pd}]/gu,"").toLowerCase();
  for(const [i,person] of people.entries()){
    if(i)await draft.press("ArrowDown");
    const option=list.getByRole(role,{name:"@"+person.name,exact:true});
    assert.ok(await option.evaluate(el=>el.matches(".ph-selected,[aria-selected=true]")));
    const shown=await visibleMention(option),key=normalize(shown);
    const preview=await option.evaluate(el=>{
      const p=el.querySelector(".mention-preview");
      return p&&{text:p.textContent,hidden:p.getAttribute("aria-hidden")};
    });
    const label=preview?normalize(preview.text):key;
    if(preview)assert.equal(preview.hidden,"true");
    const match=person.name.split(" ").find(word=>word.startsWith("May")).toLowerCase();
    assert.ok(key.includes(label)&&label.includes(match)&&label.length>match.length&&!seen.has(key)&&!seen.has(label),shown);
    seen.add(key);seen.add(label);assert.equal(await draft.inputValue(),"@May");
  }
  await draft.press("Enter");assert.equal(await draft.inputValue(),"@"+people.at(-1).name+" ");
}
// Shift can come up before Tab. The next character should replace the
// original selection even when native traversal has reset the textarea.
async function reverseTabEdit(p,draft){
  await draft.fill("Road 26");
  await p.keyboard.press("Shift+ArrowLeft");await p.keyboard.press("Shift+ArrowLeft");
  const selection=()=>draft.evaluate(el=>[el===document.activeElement,el.selectionStart,el.selectionEnd,el.selectionDirection]);
  assert.deepEqual(await selection(),[true,5,7,"backward"]);
  await nextAction(p);
  assert.equal((await selection())[0],false);
  await p.keyboard.down("Shift");await p.keyboard.down("Tab");
  await p.keyboard.up("Shift");await p.keyboard.up("Tab");
  assert.deepEqual(await selection(),[true,5,7,"backward"]);
  await p.keyboard.type("53");
  assert.equal(await draft.inputValue(),"Road 53");
}

async function heldMentionTab(p,draft,label){
  await p.keyboard.down("Tab");await p.keyboard.down("Tab");await p.keyboard.up("Tab");
  assert.equal(await draft.inputValue(),label+" ");
  // If the repeat moved to Send, even a leading space could post the mention.
  await p.keyboard.type(" Check");
  assert.equal(await draft.inputValue(),label+"  Check");
  assert.ok(await draft.evaluate(el=>el===document.activeElement));
  await nextAction(p);
  assert.ok(await draft.evaluate(el=>el!==document.activeElement));
}
// The first offset change can precede the end of a single wheel gesture.
// Wait for that reader's scrollend after the actual wheel before measuring.
async function wheelReader(p,reader,delta){
  const point=await reader.evaluate(async port=>{
    const {rect,clip}=(await import("/ui.js")).elementPlacement(port);
    return [(Math.max(rect.left,clip.left)+Math.min(rect.right,clip.right))/2,
            (Math.max(rect.top,clip.top)+Math.min(rect.bottom,clip.bottom))/2];
  });
  await p.mouse.move(...point);
  await reader.evaluate(port=>{
    window.readerWheel=new Promise(resolve=>port.addEventListener("wheel",event=>{
      if(event.isTrusted)port.addEventListener("scrollend",()=>resolve(true),{once:true});
    },{once:true,passive:true}));
  });
  await p.mouse.wheel(0,delta);
  await p.waitForFunction(()=>window.readerWheel);
}

module.exports={wheelReader,nextAction,resizeViewport,scrollUp,pressEditingArrow,heldMentionTab,reverseTabEdit,movedSurnames,chooseMovedSurname,rememberPassage,readMiddle,visibleMention,crowdedMentions,chooseCrowdedMention};
