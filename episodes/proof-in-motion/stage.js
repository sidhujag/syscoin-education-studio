"use strict";
(() => {
  const fixture={"child":"4621192680af18b047ae648223d7c5f4231eb0786dd46dd4142c539fb2492509","auxSibling":"dcc1cf4e027a1a2ba306a69fbf1b187cc6eab3141bb072143d90b493da4e3ee3","auxRoot":"78ae8718d44b338f0fc1fa73a354e113cc15c495b66bac9ac8a3e73aec2361f2","coin":"021be52172f4dda889e7e3e591d103d3a0720d425952c12b60924ea0a389dd7f","txSibling":"b6200ff5e3aac9ff0de8f63d61b4225af5d67446b105eed6028801d4f4d37202","txRoot":"e9454ed083dd40f0c0af29591d01eb4acf8eb2a15e096d179fc8f00e9e18e597","parent":"001f9a94ba7c4899e4309f3c8b5033af37d0a4cc38694ad70d4071d9c9150fb9","childHex":"01000000afdf91bcaaf240759bc2cd7da456a73ac3b386e35705cf4dbb5305900fadceb595d97779ef9bb09a13b3df2a25474655620b499c9aef9f6b3ce4cbaf7fea4b0a00f15365ffff002007000000","coinHex":"01000000010000000000000000000000000000000000000000000000000000000000000000ffffffff2d2cfabe6d6d78ae8718d44b338f0fc1fa73a354e113cc15c495b66bac9ac8a3e73aec2361f20200000000000000ffffffff010000000000000000016a00000000","parentHex":"01000000918ead1ba2f8986b774fd610c74dc6c8e1fa130900bc6c3c64acfaf66b43a04797e5189e0ef0c89f176d095ea1b28ecf4aeb011d5929afc0f040dd83d04e45e900f15365ffff3f1f40010000","nonce":320,"prefix":31,"prior":["d31b973f4be26b841a13","9e9121f3903871d95353","e4b1cf3ee5837e50f170","601505a37e94f02ce338","e7301ec25d11fe3f8e68","f6c29d15dfca50a170c1","2f169396cbed93a5f1cd","6fc325825fc381566fb0","a32f533674f3dd30d178","e425b8fa758181764bfb","73a66b014d1389b3ba69","0e1025d39799ccb5abe4","03736b7987ada0051118","c7cb8e718053ce9d4433","927bd0bd7f582d25d8f4","613b8dbb79c58ca45d79","c25d844412d827b2e745","84ab111d2c2eb3ace737","6ab0d5782a21a9d82992","48e69af17a400f7dfe4d","ec2af7f931e36238f6b6","4b6ada44ffe65eae26bb","6bbf381ae831cf5bffd5","083e98fc6f01e189b107","d903ecc9660510d69766","5754f054d3fd118066bc","bf63e9b3cbe9976a1a68","78865460af45d1a76389","5ef8b3d8c43adde140af","b4992d23347cc3c88c6a","96dbb11fc3a2429fa546","3cdcbd44b27dd4ad4c0c","59467e17c2a10b469e0b","23b60f1d2fd495841b48","9e7f36aaab5f6c73676c","6f5d67d894f278ccd6c8","e9fe655706cbfa962ea1","0da1f24c3de4a736c340","b9b32bc2c3e40d85b6ba","049a06b9c9db96c8006e"]};
  const $=id=>document.getElementById(id), duration=83;
  const acts=["The printing press","Inside the mining job","The auxiliary path","The transaction path","Two work limits","The Bitcoin lookup","The second receipt"];
  const start=[0,10,21,32,44,57,71];
  const cues=[
    [0,0,"Bitcoin merge mining","The second","receipt","A miner hands you a Syscoin proof. What would it take to say Bitcoin included its parent?"],
    [6,0,"The specimen","Keep the","parent header","Our illustrated mining job produces one particular header. Its hash starts with 001f9a94. We’ll follow that same hash."],
    [10,1,"Inside the mining job","Turn the","nonce","Changing the nonce gives the miner another header hash. These are hashes computed from the specimen’s actual bytes."],
    [16,1,"The selected candidate","Nonce","320","The pool finds a parent hash beginning 001f9a94. You can recompute it from the complete 80-byte header in the sourcebook."],
    [21,2,"Syscoin Core / auxiliary path","Start with the","Syscoin header","Core combines the candidate’s header hash with the supplied auxiliary Merkle siblings."],
    [26,2,"Syscoin Core / auxiliary path","Find the root","in the coinbase","The reconstructed root begins 78ae8718. Core checks for that commitment in the parent coinbase input."],
    [32,3,"Syscoin Core / transaction path","Now hash","the coinbase","The first path led to a transaction. The second starts with that transaction’s hash and follows the parent’s transaction tree."],
    [38,3,"Syscoin Core / transaction path","Meet the","parent header","The coinbase branch rebuilds e9454ed0… . Core checks that it matches the transaction root recorded in the parent header."],
    [44,4,"Illustrative work targets","Two limits,","one hash","Syscoin checks the parent hash against the Syscoin target. Bitcoin has its own target. Here the leading hexadecimal digits settle both comparisons."],
    [50,4,"Illustrative work targets","Both work","checks pass","001f… falls below 003f… for Bitcoin and 00ff… for Syscoin. We still need evidence that Bitcoin included the parent."],
    [57,5,"Illustrative Bitcoin chain view","Bitcoin knows","the header","A synced Bitcoin node recognizes our example header on a side branch. Bitcoin Core reports −1 confirmations."],
    [64,5,"Illustrative Bitcoin chain view","Now it’s","on the chain","In this alternative view, one block follows our parent on Bitcoin’s active chain. Bitcoin Core reports two confirmations."],
    [71,6,"What Syscoin verified","The mining","receipt","Syscoin’s proof binds the child to the parent header and checks the parent’s work. The Syscoin block body still has its own validation."],
    [77,6,"What Bitcoin included","The second","receipt","To report Bitcoin inclusion, find the same parent hash on Bitcoin’s active chain. Start with the merge-mining guide at docs.syscoin.org."],
  ];
  const figure=["A physical press prints an illustrated work receipt from the parent header.","A field of candidate hashes reveals the hash for nonce 320.","The printed receipt unfolds from child hash to auxiliary root inside the parent coinbase.","The parent coinbase hash connects to the parent header’s Merkle root.","The same hash crosses both illustrative work limits.","The highlighted parent is on the side branch or active chain, depending on the selected view.","Two receipts carry the same parent hash and describe different checks."];
  const canvas=$("world"), reduce=matchMedia("(prefers-reduced-motion: reduce)");
  const capture=new URLSearchParams(location.search).has("render")||new URLSearchParams(location.search).has("capture");
  if(capture)document.documentElement.classList.add("capture");
  let t=0,cue=-1,scene=0,mode=capture?"fixed":"manual", origin=performance.now(),frame=0,activeOverride=null,resume=null;
  let audio=null,sound=false,frameAt=0;
  function audioCue(index){
    if(!sound||!audio||audio.state!=="running")return;
    const now=audio.currentTime,base=[121,154,213,252,310,376,158][cues[index][1]];
    for(const [delay,freq,len,amplitude,wave] of [[0,base*.56,.095,.075,"triangle"],[.07,base,.21,.04,"sine"],[.18,base*1.5,.30,.022,"sine"]]){
      const osc=audio.createOscillator(),gain=audio.createGain(),at=now+delay;
      osc.type=wave;osc.frequency.setValueAtTime(freq*1.12,at);osc.frequency.exponentialRampToValueAtTime(freq,at+.073);
      gain.gain.setValueAtTime(.0001,at);gain.gain.exponentialRampToValueAtTime(amplitude,at+.009);gain.gain.exponentialRampToValueAtTime(.0001,at+len);
      osc.connect(gain);gain.connect(audio.destination);osc.start(at);osc.stop(at+len+.02);
    }
    const len=Math.floor(audio.sampleRate*.065),buffer=audio.createBuffer(1,len,audio.sampleRate),samples=buffer.getChannelData(0);
    for(let n=0;n<len;n++)samples[n]=Math.sin(n*14.71+index)*Math.sin(n*2.223)*Math.pow(1-n/len,3);
    const tick=audio.createBufferSource(),gain=audio.createGain();tick.buffer=buffer;gain.gain.value=.044;tick.connect(gain);gain.connect(audio.destination);tick.start(now);
  }
  async function toggleSound(){
    if(sound){sound=false;}else{
      try{if(!audio)audio=new (window.AudioContext||window.webkitAudioContext)();await audio.resume();sound=true;audioCue(Math.max(cue,0));}
      catch{sound=false;$("announce").textContent="Sound is unavailable in this browser.";}
    }
    $("sound").setAttribute("aria-pressed",String(sound));$("sound").textContent=sound?"Sound on":"Sound off";
  }
  const buttons=acts.map((label,i)=>{const b=document.createElement("button");b.type="button";b.title=label;b.setAttribute("aria-label","Go to "+label);b.onclick=()=>manual(cues.findIndex(r=>r[1]===i));$("rail").append(b);return b;});
  function updateCopy(row){
    $("kicker").textContent=row[2];$("title").replaceChildren(document.createTextNode(row[3]),document.createElement("br"));
    const italic=document.createElement("i");italic.textContent=row[4];$("title").append(italic);$("copy").textContent=row[5];
  }
  function paint(seconds,ambient=0,announce=false){
    t=Math.max(0,Math.min(duration,Number(seconds)||0));
    const ix=cues.findLastIndex(row=>row[0]<=t),row=cues[ix],changed=ix!==cue;
    if(changed){cue=ix;scene=row[1];activeOverride=null;
      $("stage").dataset.scene=String(scene);$("figure-caption").textContent=figure[scene];updateCopy(row);
      $("scene-action").hidden=scene!==5;$("back").disabled=ix===0;
      $("advance").replaceChildren(document.createTextNode(ix===0?"Begin":ix===cues.length-1?"Replay":"Next cue"));
      const arrow=document.createElement("span");arrow.textContent=ix===cues.length-1?"↺":"↗";arrow.setAttribute("aria-hidden","true");$("advance").append(arrow);
      buttons.forEach((b,i)=>i===scene?b.setAttribute("aria-current","step"):b.removeAttribute("aria-current"));
      if(announce){$("announce").textContent=row[3]+" "+row[4];audioCue(ix);}
    }
    const isActive=activeOverride??(ix===11);
    if(scene===5){
      const view=isActive?cues[11]:cues[10];
      if($("copy").textContent!==view[5])updateCopy(view);
      $("inspect").textContent=isActive?"Inspect the side branch":"Inspect the active chain";
    }
    const sec=t-start[scene],motion=reduce.matches&&!capture?Math.min(6,Math.max(3.5,sec)):sec+ambient;
    receiptArt(canvas,scene,motion,isActive,fixture);
    const reveal=(reduce.matches||ix===0)?1:Math.min(1,.82+(t-row[0]+ambient)*.87);
    $("words").style.opacity=String(reveal);$("words").style.transform="translateY("+((1-reveal)*14)+"px)";
    $("time").textContent=Math.floor(t/60)+":"+String(Math.floor(t)%60).padStart(2,"0");
    buttons.forEach((b,i)=>b.style.setProperty("--progress",Math.max(0,Math.min(1,(t-start[i])/((start[i+1]??duration)-start[i])))));
    $("auto").textContent=mode==="auto"?"Pause film":t>=duration?"Replay film":"Play film";
    return {seconds:t,scene:scene+1,cue:ix+1,activeChain:isActive};
  }
  function tick(now){
    frame=0;if(document.hidden||mode==="fixed")return;
    if(now-frameAt>=32){
      frameAt=now;
      if(mode==="auto"){paint((now-origin)/1000,0,true);if(t>=duration){mode="fixed";paint(duration);return;}}
      else {const age=(now-origin)/1000;paint(t,reduce.matches?0:age);if(reduce.matches)return;}
    }
    frame=requestAnimationFrame(tick);
  }
  function restart(){cancelAnimationFrame(frame);frame=0;if(!capture&&mode!=="fixed"&&!document.hidden)frame=requestAnimationFrame(tick);}
  function manual(i){i=(i+cues.length)%cues.length;mode="manual";origin=performance.now();paint(cues[i][0],0,true);restart();}
  function play(){
    if(mode==="auto"){mode="fixed";paint(t);restart();return;}
    if(t>=duration)paint(0);mode="auto";origin=performance.now()-t*1000;paint(t);restart();
  }
  $("advance").onclick=()=>manual(cue+1);$("back").onclick=()=>manual(Math.max(0,cue-1));$("auto").onclick=play;$("sound").onclick=toggleSound;
  $("inspect").onclick=()=>{mode="fixed";activeOverride=!(activeOverride??(cue===11));paint(t);audioCue(cue);$("announce").textContent=$("copy").textContent;restart();};
  $("source").onclick=()=>{resume=mode;mode="fixed";restart();$("sources").showModal();};
  $("close").onclick=()=>$("sources").close();$("sources").onclose=()=>{if(resume==="auto"){mode="fixed";play();}else if(resume==="manual"){mode="manual";origin=performance.now();restart();}resume=null;};
  const bytes=hex=>Uint8Array.from(hex.match(/../g),v=>parseInt(v,16)),hex=bytes=>Array.from(bytes,b=>b.toString(16).padStart(2,"0")).join("");
  async function doubleHash(value){return new Uint8Array(await crypto.subtle.digest("SHA-256",await crypto.subtle.digest("SHA-256",value)));}
  async function branchHash(first,neighbor){return doubleHash(Uint8Array.from([...first,...bytes(neighbor).reverse()]));}
  $("verify").onclick=async()=>{
    const out=$("verification");out.textContent="Checking the embedded bytes…";
    try{
      const ch=await doubleHash(bytes(fixture.childHex)),co=await doubleHash(bytes(fixture.coinHex));
      const aux=await branchHash(ch,fixture.auxSibling),root=await branchHash(co,fixture.txSibling);
      const parent=await doubleHash(bytes(fixture.parentHex));
      const display=arr=>hex(arr.slice().reverse());
      const outputs=[["Child header",display(ch),fixture.child],["Auxiliary root",display(aux),fixture.auxRoot],["Coinbase transaction",display(co),fixture.coin],["Parent transaction root",display(root),fixture.txRoot],["Parent header",display(parent),fixture.parent]];
      const target=bits=>BigInt(bits&0x7fffff)<<BigInt(8*((bits>>>24)-3)), value=BigInt("0x"+display(parent));
      const constraints=outputs.every(([,got,want])=>got===want)&&fixture.coinHex.includes("fabe6d6d"+display(aux))&&fixture.parentHex.slice(72,136)===hex(root)&&value<=target(0x1f3fffff)&&value<=target(0x2000ffff);
      $("hashes").replaceChildren();
      for(const [label,value] of outputs){const k=document.createElement("dt"),v=document.createElement("dd");k.textContent=label;v.textContent=value;$("hashes").append(k,v);}
      out.textContent=constraints?"Verified five hashes, both commitment links, and both example targets.":"The specimen failed verification.";
    }catch{out.textContent="This browser could not run its local SHA-256 verifier.";}
  };
  document.addEventListener("keydown",e=>{
    if(e.metaKey||e.ctrlKey||e.altKey||$("sources").open)return;
    if(["ArrowRight","PageDown","Enter"," "].includes(e.key)&&!(["Enter"," "].includes(e.key)&&e.target.closest("button,a"))){e.preventDefault();if(!e.repeat)manual(cue+1);}
    else if(["ArrowLeft","PageUp"].includes(e.key)){e.preventDefault();manual(Math.max(0,cue-1));}
    else if(e.key==="Home"){e.preventDefault();manual(0);}else if(e.key==="End"){e.preventDefault();manual(cues.length-1);}
    else if(e.key.toLowerCase()==="m")toggleSound();else if(e.key.toLowerCase()==="p")play();
    else if(e.key.toLowerCase()==="f"){if(document.fullscreenElement)document.exitFullscreen().catch(()=>{});else $("stage").requestFullscreen?.().catch(()=>{});}
  });
  window.addEventListener("resize",()=>paint(t));reduce.addEventListener("change",()=>{origin=performance.now()-(mode==="auto"?t*1000:0);paint(t);restart();});
  document.addEventListener("visibilitychange",()=>{if(document.hidden){cancelAnimationFrame(frame);if(mode==="auto")mode="fixed";}else {origin=performance.now();paint(t);restart();}});
  function seek(n){mode="fixed";cancelAnimationFrame(frame);activeOverride=null;return paint(n);}
  window.readerDuration=duration;window.readerSeek=seek;window.episode=Object.freeze({duration,seek});
  paint(0);restart();
})();
