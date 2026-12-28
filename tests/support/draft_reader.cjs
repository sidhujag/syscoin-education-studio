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
module.exports={rememberPassage,readMiddle,visibleMention};
