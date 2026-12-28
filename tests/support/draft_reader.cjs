const assert=require("node:assert/strict");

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
function collisionMentions(variant){
  const names=['Jara Maya Duarte Gomes Este Haro','Jara Maya Cruz Este Haro Duarte',
    'Belen Duarte Maya Jara Haro Farias','Jara Maya Gomes Cruz Haro Duarte'];
  const people=names.slice(0,variant==='shared'?4:3).map((name,i)=>({id:'human-'+String(i+6).repeat(32),name,role:'Writer'}));
  return variant==='reverse'?people.reverse():people;
}
async function chooseCollisionMention(draft,list,people,role,dir){
  await draft.page().evaluate(dir=>{
    document.documentElement.dir=dir;
    document.styleSheets[0].insertRule('.ph-pick,#mentions button{font:28px monospace!important;letter-spacing:.03em!important}');
  },dir);
  await draft.fill('@May');
  await list.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>requestAnimationFrame(done)))));
  const labels=new Set(),normalize=s=>s.normalize('NFKC').replace(/[^\p{L}\p{N}]/gu,'').toLowerCase();
  for(const [i,person] of people.entries()){
    if(i)await draft.press('ArrowDown');
    const choice=list.getByRole(role,{name:'@'+person.name,exact:true});
    assert.ok(await choice.evaluate(el=>el.matches('.ph-selected,[aria-selected=true]')));
    const shown=await visibleMention(choice),key=normalize(shown);
    const preview=await choice.evaluate(el=>{const p=el.querySelector('.mention-preview');return p&&{text:p.textContent,hidden:p.getAttribute('aria-hidden')}});
    if(preview){assert.equal(preview.hidden,'true');assert.ok(key.includes(normalize(preview.text)),shown);}
    const distinct=preview?normalize(preview.text):key;
    assert.ok(key.includes('maya')&&!labels.has(distinct),JSON.stringify({dir,person:person.name,shown,preview}));
    labels.add(distinct);assert.equal(await draft.inputValue(),'@May');
  }
  const target=people.at(-1);
  await draft.press('Enter');assert.equal(await draft.inputValue(),'@'+target.name+' ');
  return target;
}
module.exports={rememberPassage,readMiddle,visibleMention,crowdedMentions,chooseCrowdedMention,collisionMentions,chooseCollisionMention};
