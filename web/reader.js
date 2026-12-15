"use strict";
(() => {
  const byId = id => document.getElementById(id);
  const offline = document.getElementById("episode-data");
  let packet, slides = [], current = 0;
  const references = new Map();
  const choices = new Map();
  function node(tag, text, className) {
    const result = document.createElement(tag);
    if (typeof text === "string") result.textContent = text;
    if (className) result.className = className;
    return result;
  }
  function action(text, fn) {
    const result = node("button", text);
    result.type = "button";
    result.addEventListener("click", fn);
    return result;
  }
  function safeLink(raw) {
    try {
      const url = new URL(raw);
      return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.href : "";
    } catch { return ""; }
  }
  function sourceRow(ref) {
    const wrap = node("div", null, "reference");
    const href = safeLink(ref.url);
    if (href) {
      const a = node("a", ref.title || ref.id || "Source");
      a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer";wrap.append(a);
    } else {wrap.append(node("span", ref.title || ref.id || "Source"));}
    if (ref.status) wrap.append(node("span", " · " + ref.status));
    return wrap;
  }
  function showNotes() {
    const content = byId("notes-content");content.replaceChildren();
    const caveats = Array.isArray(packet.result.caveats) ? packet.result.caveats : [];
    if (caveats.length) {
      const section = node("section");section.append(node("h3","Scope and caveats","notes-label"));
      const list = node("ul",null,"notes-list");
      caveats.forEach(c => {if(typeof c==="string")list.append(node("li",c));});
      section.append(list);content.append(section);
    }
    if (references.size) {
      const section=node("section");section.append(node("h3","Episode sources","notes-label"));
      references.forEach(ref=>section.append(sourceRow(ref)));content.append(section);
    }
    if (!content.childElementCount) content.append(node("p","No additional study notes are available."));
    byId("notes").showModal();
  }
  function sequence(container, states, saved) {
    let selected = saved.step ?? 0;
    const trace=node("ol",null,"trace"), detail=node("p",null,"state-text");
    detail.setAttribute("aria-live","polite");
    function choose(i) {
      selected=i;saved.step=i;
      Array.from(trace.children).forEach((li,index)=>{
        li.classList.toggle("active",index===i);
        li.firstChild.setAttribute("aria-pressed",String(index===i));
      });
      detail.textContent=states[i].detail;
    }
    states.forEach((state,i)=>{
      const li=node("li");const b=action(state.label,()=>choose(i));
      li.append(b);trace.append(li);
    });
    container.append(trace,detail);choose(selected);
  }
  function compare(container,states,saved) {
    if(states.length<2){sequence(container,states,saved);return;}
    const pair=node("div",null,"paired");
    const indexes = saved.pair || [0,1]; saved.pair=indexes;
    const fields=[];
    function show() {
      fields.forEach(({select,title,detail},i)=>{
        if(select){select.value=String(indexes[i]);}
        title.textContent=states[indexes[i]].label;detail.textContent=states[indexes[i]].detail;
      });
    }
    for(let i=0;i<2;i++){
      const side=node("div"), title=node("h4"), detail=node("p");
      let select=null;
      if(states.length>2){
        select=node("select");
        const id="compare-"+i;select.id=id;
        const label=node("label",i===0?"First state":"Compare with","side-label");
        label.htmlFor=id;side.append(label);
        states.forEach((s,j)=>{const o=node("option",s.label);o.value=String(j);select.append(o);});
        select.addEventListener("change",()=>{
          const choice=Number(select.value),previous=indexes[i];
          if(choice===indexes[1-i])indexes[1-i]=previous;
          indexes[i]=choice;show();
        });side.append(select);title.className="sr";
      }
      detail.setAttribute("aria-live","polite");side.append(title,detail);
      fields.push({select,title,detail});pair.append(side);
    }
    container.append(pair);show();
  }
  function checkpoint(container,states,saved) {
    const open = saved.open || new Set();saved.open=open;
    states.forEach((state,i)=>{
      const section=node("div",null,"reveal"), detail=node("p",state.detail), marker=node("span");
      detail.id="checkpoint-"+i;marker.setAttribute("aria-hidden","true");
      const b=action("",()=>{if(open.has(i))open.delete(i);else open.add(i);update();});
      b.append(node("span",state.label),marker);b.setAttribute("aria-controls",detail.id);
      function update(){detail.hidden=!open.has(i);b.setAttribute("aria-expanded",String(open.has(i)));marker.textContent=open.has(i)?"−":"+";}
      section.append(b,detail);container.append(section);update();
    });
  }
  const types={
    sequence:["Trace the sequence",sequence],
    compare:["Compare the states",compare],
    checkpoint:["Inspect the evidence",checkpoint]
  };
  function render(i,focus=false) {
    current = Math.max(0,Math.min(i,slides.length-1));const slide=slides[current];
    byId("headline").textContent=slide.headline;
    byId("explanation").textContent=slide.explanation;
    byId("counter").textContent="Chapter "+String(current+1).padStart(2,"0")+" / "+String(slides.length).padStart(2,"0");
    const refs=byId("sources");refs.replaceChildren();
    const sources=(Array.isArray(slide.source_ids)?slide.source_ids:[]).map(id=>references.get(id)).filter(Boolean);
    if(sources.length){refs.append(node("p",sources.length===1?"Chapter source":"Chapter sources","sources-label"));sources.forEach(ref=>refs.append(sourceRow(ref)));}
    const interaction=slide.interaction || {}, states=(Array.isArray(interaction.states)?interaction.states:[]).filter(s=>typeof s?.label==="string"&&typeof s?.detail==="string");
    const presentation=Object.hasOwn(types,interaction.kind)?types[interaction.kind]:null;
    const hasInteraction=Boolean(presentation&&states.length);
    const panel=byId("instrument");panel.hidden=!hasInteraction;
    byId("chapter").classList.toggle("single",!hasInteraction);byId("controls").replaceChildren();
    if(hasInteraction){
      byId("instrument-type").textContent=presentation[0];byId("prompt").textContent=interaction.prompt || presentation[0];
      if(!choices.has(current))choices.set(current,{});
      presentation[1](byId("controls"),states,choices.get(current));
    }
    [...byId("chapters").children].forEach((b,j)=>j===current?b.setAttribute("aria-current","step"):b.removeAttribute("aria-current"));
    byId("previous").disabled=current===0;byId("next").textContent=current===slides.length-1?"Study notes ↗":"Next chapter →";
    byId("progress").textContent="Chapter "+(current+1)+" of "+slides.length;
    if(focus){byId("status").textContent=byId("progress").textContent+". "+slide.headline;byId("chapter").focus({preventScroll:true});byId("chapter").scrollIntoView({block:"start"});}
  }
  async function getText(url) {
    const r=await fetch(url);
    if(!r.ok)throw new Error("Could not load the reader.");
    return r.text();
  }
  async function saveCopy() {
    const save=byId("save");save.disabled=true;
    try {
      const [css,js]=await Promise.all([getText("/reader.css"),getText("/reader.js")]);
      const page=document.documentElement.cloneNode(true);
      page.querySelector("link[rel=stylesheet]").remove();page.querySelector("script[src]").remove();
      const style=node("style",css);page.querySelector("head").append(style);
      const bytes=new TextEncoder().encode(JSON.stringify(packet));
      let binary="";for(const b of bytes)binary+=String.fromCharCode(b);
      const data=node("script",btoa(binary));data.type="application/octet-stream";data.id="episode-data";
      page.querySelector("body").append(data,node("script",js));
      page.querySelector("#save").hidden=true;page.querySelector("#studio-home").removeAttribute("href");
      page.querySelector("#notes").removeAttribute("open");
      const url=URL.createObjectURL(new Blob(["<!doctype html>\n",page.outerHTML],{type:"text/html;charset=utf-8"}));
      const a=node("a");a.href=url;a.download="syscoin-field-study-"+packet.id+".html";
      document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
      byId("status").textContent="Offline copy saved.";
    } catch {byId("status").textContent="Could not save the offline copy. Reopen the episode from the studio and try again.";}
    finally {save.disabled=false;}
  }
  // Each frame uses actual reviewed text. Split long paragraphs so no claim or caveat is clipped.
  function chunks(value, max=210) {
    const input=String(value||"").trim();
    if(input.length<=max)return input?[input]:[];
    const sentences=typeof Intl.Segmenter==="function"?[...new Intl.Segmenter("en",{granularity:"sentence"}).segment(input)].map(piece=>piece.segment.trim()).filter(Boolean):[];
    if(sentences.length>1){
      const lines=[];let current="";
      for(const sentence of sentences){
        if(current&&current.length+1+sentence.length>max){lines.push(current);current="";}
        if(sentence.length>max){lines.push(...chunks(sentence,max));continue;}
        current=current?current+" "+sentence:sentence;
      }
      if(current)lines.push(current);
      return lines;
    }
    const words=input.split(/\s+/).filter(Boolean), lines=[];
    let chunk="";
    for(const word of words){
      if(chunk&&chunk.length+word.length+1>max){lines.push(chunk);chunk="";}
      if(word.length>max){
        if(chunk)lines.push(chunk);
        chunk="";
        const chars=Array.from(word);
        for(let i=0;i<chars.length;i+=max)lines.push(chars.slice(i,i+max).join(""));
      }
      else chunk=chunk?chunk+" "+word:word;
    }
    if(chunk)lines.push(chunk);return lines;
  }
  // Keep an entire reviewed example together with every study-wide caveat.
  // Scope is prose, so a keyword list cannot tell us which sentences to drop.
  function socialBeats() {
    const words = text => new Set(String(text || "").toLowerCase().match(/[a-z0-9]{3,}/g) || []);
    const title = packet.result.title || packet.topic || "Syscoin field study";
    const topic = words(title);
    const caveats = [...new Set((Array.isArray(packet.result.caveats) ? packet.result.caveats : [])
      .filter(value => typeof value === "string" && value.trim()).map(value => value.trim()))];
    const examples = slides.map((slide,chapter) => {
      const {kind, prompt, states: choices} = slide.interaction || {};
      const states = (Array.isArray(choices) ? choices : []).filter(entry =>
        typeof entry?.label === "string" && typeof entry.detail === "string");
      const sources = (Array.isArray(slide.source_ids) ? slide.source_ids : []).map(id => references.get(id)).filter(Boolean);
      const overlap = [...words(slide.headline+" "+slide.explanation)].filter(word => topic.has(word)).length;
      const rank = overlap * 4 + Math.min(states.length,3) + (sources.length ? 8 : 0);
      return {slide,chapter,kind,prompt,states,sources,rank};
    }).sort((a,b) => b.rank - a.rank || a.chapter - b.chapter);

    const beats = [];
    function beat(head, text, kind, example, state = -1) {
      const {chapter = -1, sources = [], states = []} = example || {};
      for (const body of chunks(text)) {
        const seconds = Math.max(4, Array.from(body).length / 18, 1 + body.split(/\s+/).length * .32);
        beats.push({head,body,kind,chapter,state,states:state < 0 ? [] : states,sources,seconds});
      }
    }
    function duration() { return beats.reduce((sum,b) => sum + b.seconds, 0); }
    const closing = "Open the interactive episode to check the source links and caveats.";
    for (const example of examples) {
      const {slide,kind,prompt,states} = example;
      beats.length = 0;
      if (title.length > 85) beat("Field study", title, "Introduction");
      const opener = title.length > 85 ? "What to check" : title;
      beat(opener, prompt || "Follow one claim from its mechanism to its evidence.", "Field question", example);
      // A repeated qualification inside the chosen explanation already appears
      // verbatim on its own timeline. Deduplicate complete passages only.
      for (const caveat of caveats) {
        if (!slide.explanation.includes(caveat)) beat("Where the claim holds", caveat, "Scope", example);
      }
      const longHeadline = slide.headline.length > 85;
      if (longHeadline) beat("The mechanism", slide.headline, "Chapter", example);
      beat(longHeadline ? "How it works" : slide.headline, slide.explanation, "The mechanism", example);
      const action = kind === "compare" ? "Compare the cases" : kind === "checkpoint" ? "Check the evidence" : "Trace the mechanism";
      states.forEach((entry,i) => beat(entry.label, entry.detail, action, example, i));
      beat("Read the full study", closing, "Continue reading");
      if (duration() <= 90) break;
    }
    if (duration() > 90) {
      // A full example plus its qualifications can exceed the render ceiling.
      // Give readers a way to check the study without making a partial claim.
      beats.length = 0;
      beat("Which network?", "Open the interactive study and find the network and version used in the example.", "Reading guide");
      beat("What is active?", "Compare the example with the linked references. Check the deployment status before applying it to a live network.", "Sources");
      beat("What are the limits?", "Read the study notes for assumptions and exceptions. Check each step against those limits.", "Scope");
      beat("Read the full study", closing, "Continue reading");
    }
    const seconds = duration();
    const scale = Math.max(43,seconds) / seconds;
    let elapsed = 0;
    return beats.map(b => {
      const start = elapsed;
      elapsed += b.seconds * scale;
      return {...b,start,end:elapsed};
    });
  }
  function prepareFilm() {
    const edition=new URLSearchParams(location.search).get("render");
    const social=edition==="social";
    let frames=[];
    function add(head,body,chapter,state,states,kind,sources){
      const segments=chunks(body);
      for(const segment of segments.length?segments:[""]){
        const duration=Math.max(3.5,Math.min(12,2+segment.split(/\s+/).length*.30));
        const start=frames.length?frames[frames.length-1].end:0;
        frames.push({head,body:segment,chapter,state,states,kind,sources,start,end:start+duration});
      }
    }
    if(social){frames=socialBeats();}else{
    add(packet.result.title||packet.topic||"Field study",packet.result.audience||"", -1,-1,[],"Opening",[]);
    slides.forEach((slide,index)=>{
      const refs=(slide.source_ids||[]).map(id=>references.get(id)).filter(Boolean);
      // Every chapter carries the actual source status into the video.
      const inter=slide.interaction;
      const states=inter&&Object.hasOwn(types,inter.kind)&&Array.isArray(inter.states)?inter.states.filter(v=>typeof v?.label==="string"&&typeof v?.detail==="string"):[];
      add(slide.headline,slide.explanation,index,-1,states,"Chapter",refs);
      if(!states.length)return;
      states.forEach((v,i)=>add(v.label,v.detail,index,i,states,types[inter.kind][0],refs));
    });
    (Array.isArray(packet.result.caveats)?packet.result.caveats:[]).forEach(c=>{if(typeof c==="string")add("Scope of this study",c,slides.length,-1,[],"Study notes",[]);});
    }
    const duration=Math.ceil(frames[frames.length-1].end);
    let stage, bar,body,head,sub,kind,caption,traces,foot,counter,progress,last=-1;
    function makeStage(){
      document.body.classList.add("film");
      stage=node("section",null,"film-stage");stage.id="film-stage";if(social)stage.classList.add("social-cut");
      bar=node("div",null,"film-top");bar.append(node("strong","Proof Studies"),node("span","Syscoin education"));
      body=node("div",null,"film-body");kind=node("p",null,"film-code");head=node("h1",null,"film-title");
      sub=node("p",null,"film-text");traces=node("ol",null,"film-trace");progress=node("div",null,"film-line");body.append(kind,head,sub,traces,progress);
      foot=node("div",null,"film-foot");caption=node("span",null,"film-source");counter=node("span");foot.append(caption,counter);stage.append(bar,body,foot);document.body.append(stage);
      window.addEventListener("resize", fitShot);
    }
    // Reflow unusual combinations of long labels, titles and source status.
    // Leave the full copy intact and reserve the gap for the arrival motion.
    function fitShot() {
      const height = stage.getBoundingClientRect().height;
      if (!height) return;
      const space = foot.getBoundingClientRect().top - bar.getBoundingClientRect().bottom - height * .05;
      for (const scale of [1,.94,.88,.82,.76,.7,.64,.58,.52]) {
        body.style.zoom = String(scale);
        if (body.getBoundingClientRect().height <= space) break;
      }
    }
    // Use the very same clock for preflight, rendering and the editor's shot list.
    const directions = ["route", "contrast", "checkpoint"];
    let direction = "route";
    window.readerStoryboard = {
      directions,
      shots: frames.map((f,i) => ({
        start: f.start, end: i===frames.length-1 ? duration : f.end,
        headline: f.head, text: f.body, kind: f.kind,
        labels: f.states.map(s=>s.label), active: f.state,
        sourceStatus: [...new Set(f.sources.map(s=>s.status).filter(Boolean))],
        goal: f.state < 0 ? "Keep the full claim and source status readable." :
          "Highlight “"+f.states[f.state].label+"” while keeping the other outcomes visible.",
      })),
    };
    window.readerDirection = name => {
      if (!directions.includes(name)) throw new Error("Unknown film direction.");
      direction=name;last=-1;
    };
    window.readerDuration=duration;
    window.readerSeek=secs=>{
      if(!stage)makeStage();
      const t=Math.max(0,Math.min(duration,Number(secs)||0));
      const idx=frames.findIndex(f=>t<f.end), i=idx<0?frames.length-1:idx,f=frames[i];
      if(last!==i){
        stage.dataset.direction=direction;
        last=i;kind.textContent=f.kind+(f.chapter>=0&&f.chapter<slides.length?" · "+String(f.chapter+1).padStart(2,"0"):"");
        head.textContent=f.head;head.classList.toggle("long",f.head.length>74);sub.textContent=f.body;sub.classList.toggle("long",f.body.length>170);
        traces.replaceChildren();traces.hidden=f.states.length===0;
        const mode=slides[f.chapter]?.interaction?.kind;
        traces.dataset.kind=Object.hasOwn(types,mode)?mode:"sequence";
        traces.style.setProperty("--n",String(Math.max(1,f.states.length)));
        f.states.forEach((s,j)=>traces.append(node("li",s.label,j===f.state?"active":"")));
        // A compact source-status label fits small screens; full per-claim references remain in the reader.
        const statuses=[...new Set(f.sources.map(source=>source.status).filter(Boolean))];
        caption.textContent=statuses.length?statuses.join(" · "):(packet.mode==="demo"?"Local demo":"Reviewed episode");
        foot.classList.toggle("dense",caption.textContent.length>110);
        counter.textContent=social?"Field study · "+(i+1)+" / "+frames.length:f.chapter>=0&&f.chapter<slides.length?"Chapter "+(f.chapter+1)+" / "+slides.length:f.kind;
        fitShot();
      }
      // No CSS transition timers. A cut can be sought in either direction.
      const ease=x=>1-Math.pow(1-Math.max(0,Math.min(1,x)),3);
      const arrival=ease((t-f.start)/.52);
      const shift=(1-arrival)*1.6;
      head.style.transform=direction==="contrast" ? "translateX("+shift+"vw)" : "translateY("+shift+"vh)";
      traces.style.setProperty("--reveal",String(arrival));
      progress.style.setProperty("--through",100*t/duration+"%");
      return {seconds:t,chapter:f.chapter,state:f.state};
    };
    if(edition==="vertical"||social)window.readerSeek(0);
  }
  async function init() {
    if(offline){
      const binary=atob(offline.textContent);
      packet=JSON.parse(new TextDecoder().decode(Uint8Array.from(binary,s=>s.charCodeAt(0))));
      byId("studio-home").hidden=true;
    } else {
      const match=/^\/runs\/([a-f0-9]{32})\/episode\/?$/.exec(location.pathname);
      if(!match)throw new Error("Open a presentation from its run in the studio.");
      const r=await fetch("/api/runs/"+match[1]+"/packet");
      if(!r.ok)throw new Error("The presentation is unavailable for this run.");
      packet=await r.json();if(!packet.id)packet.id=match[1];
      byId("studio-home").href="/?run="+match[1]+"#runs";
    }
    if(!Array.isArray(packet?.result?.slides))throw new Error("This episode has no readable chapters.");
    slides=packet.result.slides.filter(s=>typeof s?.headline==="string"&&typeof s?.explanation==="string");
    if(!slides.length)throw new Error("This episode has no readable chapters.");
    (Array.isArray(packet.result.sources)?packet.result.sources:[]).forEach(ref=>{if(typeof ref?.id==="string")references.set(ref.id,ref);});
    byId("title").textContent=packet.result.title || packet.topic || "Field study";document.title=byId("title").textContent+" · Proof Studies";
    const decision=packet.editorial?.decision;
    if(packet.mode==="demo")byId("mode").textContent="Local demo";
    else if(decision==="release")byId("mode").textContent="Editorially reviewed";
    else if(decision==="discard")byId("mode").textContent="Draft declined by editorial";
    else byId("mode").textContent="Draft presentation";
    byId("audience").textContent=packet.result.audience || "";byId("audience").hidden=!byId("audience").textContent;
    byId("chapters").replaceChildren();
    slides.forEach((slide,i)=>{const b=action(String(i+1).padStart(2,"0"),()=>render(i,true));b.setAttribute("aria-label","Chapter "+(i+1)+". "+slide.headline);b.title=slide.headline;byId("chapters").append(b);});
    byId("previous").addEventListener("click",()=>render(current-1,true));
    byId("next").addEventListener("click",()=>current<slides.length-1?render(current+1,true):showNotes());
    byId("notes-open").addEventListener("click",showNotes);byId("close").addEventListener("click",()=>byId("notes").close());
    document.addEventListener("keydown",e=>{
      if(e.altKey||e.ctrlKey||e.metaKey||byId("notes").open||e.target.matches("select,input,textarea,[contenteditable]"))return;
      if(e.key==="ArrowLeft"&&current>0){e.preventDefault();render(current-1,true);}
      if(e.key==="ArrowRight"&&current<slides.length-1){e.preventDefault();render(current+1,true);}
    });
    byId("save").hidden=Boolean(offline);if(!offline)byId("save").addEventListener("click",saveCopy);
    byId("notice").hidden=true;byId("reader").hidden=false;render(0);prepareFilm();
  }
  init().catch(error=>{byId("reader").hidden=true;byId("notice").hidden=false;byId("notice").textContent=error.message || "Could not open this episode.";});
})();
