"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const chapters = [
    { nav:"The work", eyebrow:"Field study 01 · Merge-mining", title:"One hash,<br><em>two networks.</em>", desc:"A pool can use the work of hashing one Bitcoin-compatible header to propose a block to Syscoin. Follow the commitment, then try the two targets yourself.", plate:"The parent header", legend:'<span class="key gold"></span>Bitcoin parent <span class="key aqua"></span>Syscoin candidate' },
    { nav:"Commitment", eyebrow:"The commitment · AuxPoW", title:"A proof with<br><em>two branches.</em>", desc:"How does Syscoin know the miner worked on this candidate? Start at the child header and trace the commitment into the parent.", plate:"Commitment path", legend:"Dots along each branch represent sibling hashes used by the verifier." },
    { nav:"Target lab", eyebrow:"The experiment · Proof of work", title:"How low<br><em>is enough?</em>", desc:"Each network sets a target. A header hash passes its work check when its numerical value is at or below that target. Move the same hash across both scales.", plate:"Two target comparisons", legend:"Eight-bit teaching scale. The protocol compares 256-bit hash values." },
    { nav:"Evidence", eyebrow:"The observation · Chain evidence", title:"Did Bitcoin<br><em>include it?</em>", desc:"You found a Syscoin block with a valid auxiliary proof of work. Which observation establishes that its parent was on Bitcoin’s active chain at the time you checked?", plate:"Check the parent", legend:'<span class="key gold"></span>Bitcoin blocks <span class="key aqua"></span>Syscoin blocks' }
  ];
  const proofSteps=[
    ["Child hash","The pool hashes the candidate Syscoin block header. This hash is a leaf in the auxiliary-chain Merkle tree."],
    ["Aux root","Syscoin Core combines that leaf with the supplied sibling hashes and branch index to reconstruct the auxiliary root."],
    ["Coinbase","The miner places the auxiliary root in the parent coinbase input script. Core checks the commitment and its required structure."],
    ["Header","A second Merkle branch links the coinbase transaction hash to the transaction root in the parent header. Core also checks that header’s hash against the Syscoin target."]
  ];
  const feedback=["That verifies the Syscoin work threshold. A header can pass it while missing Bitcoin’s target.", "Yes. Match the AuxPoW parent header hash to a block in a validating Bitcoin node’s active chain. That check establishes inclusion at the observed tip.", "A ChainLock certifies a Syscoin block and its ancestry. The parent’s inclusion on Bitcoin requires Bitcoin chain evidence."];
  const params=new URLSearchParams(location.search);
  let chapter=0, step=0, hash=72, answer=-1, artifactTime=0, fixedTime=false, pendingFrame=0, lastDraw=-Infinity;
  const reduced=matchMedia("(prefers-reduced-motion: reduce)");
  const capture=params.get("capture")==="1";
  if(capture)document.body.classList.add("capture");
  function draw(t=artifactTime){window.proofArt.draw(chapter,step,hash,answer,t);}
  function paint(ts){
    pendingFrame=0;
    if(fixedTime||document.hidden)return;
    if(ts-lastDraw>=42||reduced.matches){artifactTime=reduced.matches?0:ts/1000;draw();lastDraw=ts;}
    if(!reduced.matches&&!capture&&chapter!==2)pendingFrame=requestAnimationFrame(paint);
  }
  function restart(){
    cancelAnimationFrame(pendingFrame);pendingFrame=0;draw();
    if(!fixedTime&&!capture&&!document.hidden&&!reduced.matches&&chapter!==2)pendingFrame=requestAnimationFrame(paint);
  }
  function button(label,action,parent,extra={}){
    const b=document.createElement("button");b.type="button";b.textContent=label;
    Object.entries(extra).forEach(([key,v])=>b.setAttribute(key,v));b.addEventListener("click",action);parent.append(b);return b;
  }
  function setStep(n){
    step=n;$("proof-copy").textContent=proofSteps[step][1];
    document.querySelectorAll(".proof-tabs button").forEach((b,i)=>b.setAttribute("aria-pressed",String(i===step)));draw();
  }
  function setHash(n){
    hash=Math.max(0,Math.min(255,Math.round(Number(n))));$("hash-input").value=String(hash);$("hash-value").value=String(hash);
    $("verdict").textContent="Bitcoin "+(hash<=24?"passes":"misses")+" at 24. Syscoin "+(hash<=112?"passes":"misses")+" at 112.";draw();
  }
  function setAnswer(n){
    answer=n;$("answer-copy").textContent=n<0?"Choose the evidence you would look up.":feedback[n];
    document.querySelectorAll(".answers button").forEach((b,i)=>b.setAttribute("aria-pressed",String(i===answer)));draw();
  }
  chapters.forEach((c,i)=>{
    const b=button("",()=>go(i,true),$("chapters"),{"aria-label":"Chapter "+(i+1)+", "+c.nav});
    b.innerHTML="<b>"+String(i+1).padStart(2,"0")+"</b><span>"+c.nav+"</span>";
  });
  function go(n,notify=false){
    chapter=Math.max(0,Math.min(chapters.length-1,n));const c=chapters[chapter];
    $("eyebrow").textContent=c.eyebrow;$("headline").innerHTML=c.title;$("summary").textContent=c.desc;
    $("plate-label").textContent=c.plate;$("plate-count").textContent="Fig. "+String(chapter+1).padStart(2,"0");$("caption").innerHTML=c.legend;
    $("back").disabled=chapter===0;
    $("next").textContent=["Begin study →","Try the target lab →","Check the evidence →","Replay study ↺"][chapter];
    [...$("chapters").children].forEach((b,i)=>i===chapter?b.setAttribute("aria-current","step"):b.removeAttribute("aria-current"));
    const box=$("interact");box.replaceChildren();
    if(chapter===1){
      box.innerHTML='<div class="proof-tabs" role="group" aria-label="Trace the commitment"></div><p id="proof-copy" class="proof-copy" aria-live="polite"></p>';
      proofSteps.forEach(([label],i)=>button(label,()=>setStep(i),box.firstChild));setStep(step);
    }else if(chapter===2){
      box.innerHTML='<div class="lab"><label for="hash-input">Candidate hash H <output id="hash-value" for="hash-input"></output></label><input type="range" min="0" max="255" id="hash-input"><div class="presets" aria-label="Example hash values"></div><p id="verdict" class="verdicts" aria-live="polite"></p></div>';
      $("hash-input").addEventListener("input",e=>setHash(e.target.value));
      [12,72,180].forEach(v=>button("H = "+v,()=>setHash(v),box.querySelector(".presets")));setHash(hash);
    }else if(chapter===3){
      box.innerHTML='<div class="answers" role="group" aria-label="Choose evidence"></div><p id="answer-copy" class="answer-copy" aria-live="polite"></p><a class="source-link" href="https://docs.syscoin.org/docs/architecture/core" target="_blank" rel="noopener">Read the verification guide ↗</a>';
      ["A passing Syscoin target","A Bitcoin active-chain match","A Syscoin ChainLock"].forEach((s,i)=>button(s,()=>setAnswer(i),box.firstChild));setAnswer(answer);
    }
    if(notify){$("announce").textContent="Chapter "+(chapter+1)+" of 4. "+c.nav;window.scrollTo(0,0);}
    restart();
  }
  function advance(){if(chapter===3){step=0;hash=72;answer=-1;go(0,true);}else go(chapter+1,true);}
  $("back").addEventListener("click",()=>go(chapter-1,true));$("next").addEventListener("click",advance);
  $("sources").addEventListener("click",()=>$("references").showModal());
  $("close").addEventListener("click",()=>$("references").close());
  $("references").addEventListener("click",e=>{if(e.target===$("references")){const r=$("references").getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)$("references").close();}});
  document.addEventListener("keydown",e=>{
    if($("references").open||e.altKey||e.ctrlKey||e.metaKey||e.target.matches("input,textarea,select,[contenteditable]"))return;
    if(e.key==="ArrowRight"||e.key==="ArrowLeft"){e.preventDefault();if(e.key==="ArrowRight")advance();else go(chapter-1,true);}
    else if(["1","2","3","4"].includes(e.key)){e.preventDefault();go(Number(e.key)-1,true);}
  });
  window.addEventListener("resize",restart);document.addEventListener("visibilitychange",restart);reduced.addEventListener("change",restart);
  const duration=48;
  // Deterministic timeline for a renderer. Seek in fractional seconds, then take a screenshot.
  function seek(seconds){
    fixedTime=true;cancelAnimationFrame(pendingFrame);
    const t=Math.max(0,Math.min(duration,Number(seconds)||0));artifactTime=t;
    const scene=t<7?0:t<23?1:t<36?2:3;
    if(scene!==chapter)go(scene);
    if(scene===1)setStep(Math.min(3,Math.floor((t-7)/4)));
    if(scene===2)setHash(t<27?180:t<32?72:12);
    if(scene===3)setAnswer(t<40?-1:1);
    if(capture){
      if(scene===0)$("summary").textContent="A mining pool can use the work of hashing one Bitcoin-compatible header to propose a block to Syscoin.";
      if(scene===1)$("summary").textContent="A Syscoin node traces the commitment into the parent.";
      if(scene===2)$("summary").textContent="Compare the same number to two targets. A hash at or below a target passes its work check.";
      if(scene===3)$("summary").textContent="A Syscoin block contains a valid mining proof. How can you tell whether Bitcoin included its parent?";
      if(scene===3&&t<40)$("answer-copy").textContent="";
    }
    draw(t);return {seconds:t,chapter:scene+1,step:step+1,hash,answer};
  }
  window.episode=Object.freeze({duration,seek});
  go(0);if(capture)seek(0);
})();
