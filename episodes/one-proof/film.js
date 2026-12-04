"use strict";
(() => {
  const duration=78, sceneData=[
    [0,"Bitcoin merge mining","Did Bitcoin","mine this block?","You have a Syscoin block and its mining proof. How can you tell whether its parent made it into Bitcoin’s history?","One Bitcoin-compatible parent header","Opening","#cef08b"],
    [8,"The mining job","One header","to hash","A pool prepares a Bitcoin-compatible block. It puts a commitment to its Syscoin candidate inside the parent’s first transaction, the coinbase.","The mining pool hashes the complete parent header.","Mining job","#c4bbff"],
    [18,"AuxPoW / first Merkle path","Trace the","Syscoin block","Start with the Syscoin candidate’s header hash. Core combines it with the supplied sibling hashes to rebuild the auxiliary root, then finds that root in the parent coinbase.","Syscoin header hash to auxiliary root inside the coinbase","Syscoin path","#cef08b"],
    [28,"AuxPoW / second Merkle path","Trace the","coinbase","Core hashes the parent coinbase and follows a second Merkle path. The result must equal the transaction root recorded in the parent header.","Parent coinbase hash to the parent header’s transaction root","Coinbase path","#c4bbff"],
    [39,"Proof of work","One hash,","two targets","Syscoin checks the parent hash against its own limit. Bitcoin has its own limit. Here, 14 is small enough for both work checks.","Illustration with small numbers. Real targets are 256-bit values.","Work targets","#cef08b"],
    [50,"Bitcoin’s chain view","Where did the","parent land?","Look up the parent hash on a synced Bitcoin node. A known header on a side branch returns −1 confirmations. A header on the active chain has at least one.","Illustrative fork in a Bitcoin node’s chain view","Bitcoin lookup","#ffa678"],
    [62,"Separate research / regtest","What changes","with PQ?","Syscoin’s post-quantum ChainLock proposal changes how Sentries sign finality votes. Mainnet uses BLS ChainLocks. The post-quantum design is on regtest.","Finality signatures authenticate votes about Syscoin history.","PQ research","#c4bbff"],
    [71,"Reading a real proof","Check the","parent hash","Trace Syscoin’s commitment and work in Core. To report Bitcoin inclusion, match that same parent hash to Bitcoin’s active chain.","Read the source notes for both verification paths.","Closing","#cef08b"],
  ];
  const $=id=>document.getElementById(id),reduce=matchMedia("(prefers-reduced-motion: reduce)");
  const capture=new URLSearchParams(location.search).has("render")||new URLSearchParams(location.search).has("capture");
  if(capture)document.documentElement.classList.add("capture");
  const chapterButtons=[], timecode=t=>Math.floor(t/60)+":"+String(Math.floor(t)%60).padStart(2,"0");
  let seconds=0,scene=-1,playing=false,origin=0,raf=0,branch=null,restorePlay=false;
  function paint(t){
    seconds=Math.max(0,Math.min(duration,Number(t)||0));
    const index=sceneData.findLastIndex(s=>seconds>=s[0]),data=sceneData[index],elapsed=seconds-data[0];
    if(index!==scene){
      scene=index;branch=null;
      $("subject").textContent=data[1];$("headline").replaceChildren(document.createTextNode(data[2]),document.createElement("br"));
      const emph=document.createElement("em");emph.textContent=data[3];$("headline").append(emph);
      $("body").textContent=data[4];$("caption").textContent=data[5];document.documentElement.style.setProperty("--accent",data[7]);
      $("branches").hidden=index!==5;$("prev").disabled=index===0;$("next").disabled=index===sceneData.length-1;
      chapterButtons.forEach((b,i)=>i===scene?b.setAttribute("aria-current","step"):b.removeAttribute("aria-current"));
    }
    const active=branch===null?elapsed>=6:branch;
    $("active").setAttribute("aria-pressed",String(active));$("side").setAttribute("aria-pressed",String(!active));
    const moving=!reduce.matches||capture;
    const local=moving?elapsed:3,fade=moving&&index>0?Math.min(1,.56+elapsed*.8):1;
    document.querySelector(".copy").style.opacity=String(fade);
    document.querySelector(".copy").style.transform=moving?"translateY("+((1-fade)*13)+"px)":"none";
    drawProofPlate($("art"),index,moving?seconds:data[0]+3,local,active);
    $("clock").textContent=timecode(seconds)+" / 1:18";
    chapterButtons.forEach((button,i)=>{
      const start=sceneData[i][0],end=sceneData[i+1]?.[0]??duration;
      button.style.setProperty("--fill",Math.max(0,Math.min(1,(seconds-start)/(end-start))));
    });
    return {seconds,chapter:index+1,activeChain:active};
  }
  function stop(){playing=false;cancelAnimationFrame(raf);$("play").textContent=seconds>=duration?"Replay":"Play film";}
  function frame(now){if(!playing)return;paint((now-origin)/1000);if(seconds>=duration)stop();else raf=requestAnimationFrame(frame);}
  function play(){if(playing){stop();return;}if(seconds>=duration)paint(0);playing=true;origin=performance.now()-seconds*1000;$("play").textContent="Pause";raf=requestAnimationFrame(frame);}
  function go(i){stop();paint(sceneData[Math.max(0,Math.min(sceneData.length-1,i))][0]);$("announcement").textContent=sceneData[scene][2]+" "+sceneData[scene][3];}
  sceneData.forEach((data,i)=>{const button=document.createElement("button");button.type="button";button.title=data[6];button.setAttribute("aria-label","Go to "+data[6]);button.onclick=()=>go(i);$("chapters").append(button);chapterButtons.push(button);});
  $("play").onclick=play;$("prev").onclick=()=>go(scene-1);$("next").onclick=()=>go(scene+1);
  function selectBranch(active){stop();branch=active;paint(seconds);$("announcement").textContent=active?"The example parent has two confirmations on the active chain.":"The example parent has minus one confirmations on the side branch.";}
  $("side").onclick=()=>selectBranch(false);$("active").onclick=()=>selectBranch(true);
  $("sources").onclick=()=>{restorePlay=playing;stop();$("notes").showModal();};$("close").onclick=()=>$("notes").close();
  $("notes").addEventListener("close",()=>{if(restorePlay&&!document.hidden)play();restorePlay=false;});
  document.addEventListener("keydown",e=>{
    if(e.altKey||e.ctrlKey||e.metaKey||$("notes").open)return;
    if(e.code==="Space"&&!e.target.closest("button,a,input")){e.preventDefault();play();}
    if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();go(scene+(e.key==="ArrowRight"?1:-1));}
    if(e.key==="Home"||e.key==="End"){e.preventDefault();go(e.key==="Home"?0:sceneData.length-1);}
  });
  window.addEventListener("resize",()=>paint(seconds));reduce.addEventListener("change",()=>paint(seconds));
  document.addEventListener("visibilitychange",()=>{if(document.hidden&&playing)stop();});
  const seek=t=>{stop();branch=null;const result=paint(t);$("play").textContent=seconds>=duration?"Replay":"Play film";return result;};
  window.episode=Object.freeze({duration,seek});window.readerDuration=duration;window.readerSeek=seek;
  seek(0);
})();
