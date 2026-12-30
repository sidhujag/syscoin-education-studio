// Generated scenes are passive images. Never insert a member's text as markup.
import {node,citation,elementPlacement} from "./ui.js";

function image(svg){
  const el=new Image();
  const src=URL.createObjectURL(new Blob([svg],{type:"image/svg+xml"}));
  el.onload=el.onerror=()=>URL.revokeObjectURL(src);
  el.src=src;
  return el;
}

// A small WebM muxer for one VP8 video track. A scene always begins with a keyframe.
// Segment timecodes are milliseconds and blocks are relative to their scene (<20 s).
function number(n){
  const bytes=[];
  do{bytes.unshift(n%256);n=Math.floor(n/256);}while(n);
  return Uint8Array.from(bytes);
}
function element(id,...body){
  const data=new Blob(body);
  let sizeBit=128;
  while(data.size>=sizeBit-1)sizeBit*=128;
  return new Blob([number(id),number(sizeBit+data.size),data]);
}
function mux(chunks,duration){
  const uint=(id,n)=>element(id,number(n));
  const header=element(0x1a45dfa3,uint(0x4286,1),uint(0x42f7,1),uint(0x42f2,4),
    uint(0x42f3,8),element(0x4282,"webm"),uint(0x4287,2),uint(0x4285,2));
  const ms=new DataView(new ArrayBuffer(8));
  ms.setFloat64(0,duration);
  const info=element(0x1549a966,uint(0x2ad7b1,1000000),element(0x4d80,"Studio"),
    element(0x5741,"Studio"),element(0x4489,ms));
  const tracks=element(0x1654ae6b,element(0xae,uint(0xd7,1),uint(0x73c5,1),uint(0x83,1),
    element(0x86,"V_VP8"),uint(0x23e383,100000000),element(0xe0,uint(0xb0,1280),uint(0xba,720))));
  const clusters=[];
  let blocks=[],start=0;
  for(const item of chunks){
    if(item.key){
      if(blocks.length)clusters.push(element(0x1f43b675,...blocks));
      start=item.ms;
      blocks=[uint(0xe7,start)];
    }
    const offset=item.ms-start;
    blocks.push(element(0xa3,Uint8Array.of(0x81,offset>>8,offset&255,item.key?128:0),item.data));
  }
  clusters.push(element(0x1f43b675,...blocks));
  return new Blob([header,element(0x18538067,info,tracks,...clusters)],{type:"video/webm"});
}

export async function video(packet,active,progress){
  const config={codec:"vp8",width:1280,height:720,framerate:10,bitrate:1600000};
  const fallback=Error("This browser could not encode WebM. Download the animation or subtitles instead.");
  if(!window.VideoEncoder||!(await VideoEncoder.isConfigSupported(config)).supported)throw fallback;
  const canvas=node("canvas");
  canvas.width=config.width;canvas.height=config.height;
  const ctx=canvas.getContext("2d",{alpha:false}),chunks=[];
  let failed=false;
  const encoder=new VideoEncoder({error:()=>{failed=true;},output:chunk=>{
    const data=new Uint8Array(chunk.byteLength);
    chunk.copyTo(data);
    chunks.push({data,key:chunk.type==="key",ms:chunk.timestamp/1000});
  }});
  try{
    encoder.configure(config);
    for(const frame of packet.frames){
      const illustrated=image(frame.svg);
      await illustrated.decode();
      for(let ms=frame.start_ms;ms<frame.end_ms;ms+=100){
        if(!active())return;
        // Generated scenes are opaque, static 1280×720 images. Paint each
        // once, then extend the solid progress bar on successive samples.
        if(ms===frame.start_ms)ctx.drawImage(illustrated,0,0);
        ctx.fillStyle="#92efd0";
        ctx.fillRect(0,708,1280*(ms+100)/packet.duration_ms,12);
        const sample=new VideoFrame(canvas,{timestamp:ms*1000,duration:100000});
        try{encoder.encode(sample,{keyFrame:ms===frame.start_ms});}finally{sample.close();}
        if(ms%1000===900){
          await encoder.flush();
          progress(Math.round(100*(ms+100)/packet.duration_ms));
        }
      }
    }
    await encoder.flush();
    if(failed||chunks.length!==packet.duration_ms/100||!chunks[0]?.key)throw fallback;
    return mux(chunks,packet.duration_ms);
  }catch{throw fallback;}
  finally{if(encoder.state!=="closed")encoder.close();}
}

function options(label,entries){
  const select=node("select");
  select.setAttribute("aria-label",label);
  for(const [value,name] of entries)select.add(new Option(name,value));
  return select;
}

// Local reader choices belong only to this exact storyboard, not a review ID.
const selections=new WeakMap();
export function storyboardSelection(detail){
  return selections.get(detail?.querySelector(".storyboard"))?.();
}

export function storyboardPanel(work,send,ask,selection){
  const {story,sources,media:m}=work;
  const panel=node("section","storyboard");
  const fields={project_id:m.project_id,work_id:m.work_id,pin:m.pin,review_id:m.review_id};
  const title="Storyboard · v"+work.version+(m.supersedes?" · replaces Work #"+m.supersedes:"");
  const labels={pending:"Awaiting review",held:"On hold",manager:"Manager reviewed",owner:"Owner reviewed"};
  const display=value=>value.replace(/^./,c=>c.toUpperCase());
  const rights=story.rights?"Declared rights: "+display(story.rights):"Rights not declared";
  const state=node("small","needed",labels[m.review]+" · "+rights);
  const list=node("ol"),preview=node("div"),controls=node("div","buttons");
  const notice=node("small");
  notice.setAttribute("role","status");
  // Native options are single-line. Keep the language tag compact, and
  // retain the full distinction in the option group and visible label.
  const languages=options("Caption language",[]);
  const original=node("optgroup"),translations=node("optgroup");
  original.label="Original caption";translations.label="Translated captions";
  m.languages.forEach((tag,index)=>{
    const label=tag==="und"?"Unspecified":tag.toUpperCase();
    const name=index===0&&tag==="und"?"Original · Unspecified":
      label+" · "+(index===0?"Original":"Translation");
    const option=new Option(name,tag);
    option.label=label;
    option.setAttribute("aria-label",name);
    (index===0?original:translations).append(option);
  });
  languages.append(...[original,translations].filter(group=>group.children.length));
  const captionLanguage=node("label","caption-language"),captionKind=node("small");
  captionKind.id="caption-kind-"+m.project_id+"-"+m.work_id;
  languages.setAttribute("aria-describedby",captionKind.id);
  captionLanguage.append(captionKind,languages);
  const formats=[["svg","Animated SVG"],["vtt","WebVTT subtitles"],["json","Storyboard JSON"]];
  if(window.VideoEncoder)formats.unshift(["webm","WebM video"]);
  const format=options("Download format",formats);
  if(selection&&selection.project_id===m.project_id&&selection.work_id===m.work_id&&selection.pin===m.pin)
    for(const [select,value] of [[languages,selection.language],[format,selection.format]])
      if([...select.options].some(option=>option.value===value))select.value=value;
  const currentSelection=()=>({project_id:m.project_id,work_id:m.work_id,pin:m.pin,
    language:languages.value,format:format.value});
  selections.set(panel,currentSelection);
  const play=node("button","","Preview"),save=node("button","primary","Download");
  controls.append(captionLanguage,play,format,save);
  const heading=node("strong","",title);heading.tabIndex=-1;
  panel.append(heading,state,list);
  for(const [i,source] of sources.entries()){
    const link=citation(source.url,"["+(i+1)+"] "+source.title);
    if(link)panel.append(link);
  }
  if(story.license_source)panel.append(node("small","","License · source "+story.license_source));
  panel.append(preview,controls,notice);
  function transcript(){
    captionKind.textContent=languages.selectedIndex<0?"Caption language not specified":
      languages.selectedIndex===0?"Original caption":"Translated caption";
    preview.replaceChildren();play.textContent="Preview";
    list.replaceChildren(...story.frames.map((frame,i)=>{
      const text=story.subtitles?.[languages.value]?.[i]??frame.caption;
      const stage=["Scene: "+display(frame.scene),
        frame.stage?"Declared claim stage: "+display(frame.stage):"Claim stage not specified",
        frame.source?"Source ["+frame.source+"]":""].filter(Boolean).join(" · ");
      const li=node("li");
      li.append(node("small","",stage),node("p","",text));
      return li;
    }));
  }
  transcript();
  languages.onchange=()=>{
    const reveal=document.activeElement===languages&&elementPlacement(languages)?.full;
    transcript();
    // Translation can change the height of the local transcript above the
    // still-focused chooser; preserve its visible caption and selection.
    if(reveal&&document.activeElement===languages&&!elementPlacement(captionLanguage)?.full)
      captionLanguage.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  };
  const actions=node("div","buttons");
  const approve=node("button","","Review rights and claims"),hold=node("button","","Hold for correction");
  const release=node("button","","Clear hold");
  if(!m.issues.length&&m.review!=="owner"&&m.review!=="held")actions.append(approve);
  actions.append(m.review==="held"?release:hold);
  const revise=ask?.();
  if(revise)actions.append(revise);
  if(m.issues.length)panel.append(node("small","",m.issues.join(" ")));
  const renewal=node("small");
  renewal.setAttribute("aria-live","polite");
  panel.append(renewal,actions);
  const visible=()=>panel.isConnected&&panel.closest("details")?.open&&
    !panel.closest("[hidden]")&&!document.hidden&&location.hash==="#activity";
  let busy=false;
  async function run(task){
    if(busy||!visible())return;
    // Returning to Work does not revive an export started before navigation.
    let left=false;
    const leave=()=>{left=true;};
    const active=()=>!left&&visible();
    window.addEventListener("hashchange",leave);
    document.addEventListener("visibilitychange",leave);
    busy=true;
    const prior=document.activeElement;
    let owned=panel.contains(prior)&&prior.matches("button,select");
    let reveal=owned&&elementPlacement(prior)?.full,parked;
    const watch=new AbortController(),ports=new Set([document.scrollingElement]);
    for(let parent=panel;parent;parent=parent.parentElement)ports.add(parent);
    const position=()=>{
      const r=prior.getBoundingClientRect(),vp=window.visualViewport,x=vp?.offsetLeft||0,y=vp?.offsetTop||0;
      return {offsets:[...ports].flatMap(p=>[p.scrollLeft,p.scrollTop]).concat(x,y),
        x:r.left-x,y:r.top-y,width:vp?.width??innerWidth,height:vp?.height??innerHeight};
    };
    // Observe actual movement (wheel, keys, touch or scrollbar), not an
    // input gesture alone. An unchanged anchor or resized viewport can
    // reflect normal layout instead of a reader's deliberate scroll.
    const checkScroll=()=>{
      if(!reveal||!parked)return;
      const next=position();
      const resized=next.width!==parked.width||next.height!==parked.height;
      if(!resized&&next.offsets.some((n,i)=>Math.abs(n-parked.offsets[i])>.5)&&
        (Math.abs(next.x-parked.x)>.5||Math.abs(next.y-parked.y)>.5))reveal=false;
      if(resized&&reveal&&ownsFocus()&&!elementPlacement(notice)?.full){
        handoff(notice);parked=position();
      }else parked=next;
    };
    const draw=update=>{checkScroll();update();if(reveal)parked=position();};
    notice.textContent="Checking this revision…";
    // Disabling the focused control otherwise drops keyboard focus to the
    // body. First blur abandons this operation's handoff, even if the
    // reader deliberately returns to the same status later.
    if(owned){
      notice.tabIndex=-1;notice.focus({preventScroll:true});
      owned=document.activeElement===notice;
      notice.addEventListener("blur",()=>{owned=false;},{once:true,signal:watch.signal});
    }
    const ownsFocus=()=>owned&&document.activeElement===notice&&active();
    const handoff=target=>{
      target.focus({preventScroll:true});
      if(!reveal||document.activeElement!==target)return;
      target.scrollIntoView({block:"nearest",behavior:"instant"});
      // A rotation can leave nearest scrolling a fraction short. Correct
      // only the binding edge of a control that fits, never a reader clip.
      const vp=window.visualViewport,r=target.getBoundingClientRect();
      let top=vp?.offsetTop||0,bottom=top+(vp?.height??innerHeight),above=window,below=window;
      for(let parent=target.parentElement;parent&&parent!==document.scrollingElement;parent=parent.parentElement){
        if(!parent.getClientRects().length)continue;
        const overflow=getComputedStyle(parent).overflowY;
        if(overflow==="visible")continue;
        const bounds=parent.getBoundingClientRect(),start=bounds.top+parent.clientTop,end=start+parent.clientHeight;
        const port=overflow!=="clip"&&parent.scrollHeight>parent.clientHeight?parent:null;
        if(start>top){top=start;above=port;}
        if(end<bottom){bottom=end;below=port;}
      }
      if(document.activeElement!==target||r.height<=0||r.height>bottom-top)return;
      const delta=r.top<top?Math.floor(r.top-top):r.bottom>bottom?Math.ceil(r.bottom-bottom):0;
      if(delta&&Math.abs(delta)<=1)(delta<0?above:below)?.scrollBy({top:delta,behavior:"instant"});
    };
    const replace=next=>{
      checkScroll();
      const follow=ownsFocus();
      panel.replaceWith(next);
      if(follow&&next.getClientRects().length){
        const target=next.querySelector("strong")||next;
        target.tabIndex=-1;handoff(target);
      }
    };
    for(const el of panel.querySelectorAll("button,select"))el.disabled=true;
    if(reveal&&owned){
      // A visible keyboard launcher hands off to visible busy feedback,
      // not a status beyond the compact viewport. Sample after that move.
      if(!elementPlacement(notice)?.full)handoff(notice);
      parked=position();
      const options={capture:true,passive:true,signal:watch.signal};
      document.addEventListener("scroll",checkScroll,options);
      window.addEventListener("resize",checkScroll,options);
      window.visualViewport?.addEventListener("scroll",checkScroll,options);
      window.visualViewport?.addEventListener("resize",checkScroll,options);
    }
    try{await task(active,replace,draw);}
    catch(error){
      checkScroll();
      if(error.status===428){
        const link=node("a","story-renew","Confirm with Google");
        link.href="/signin.html?confirm=1#activity";
        renewal.replaceChildren(link,", then reopen this storyboard in Work to review it.");
        if(ownsFocus())handoff(link);
        notice.textContent="";
      }else if([401,403,409].includes(error.status)){
        const follow=ownsFocus(),retiring=active()&&document.activeElement===notice,
          expired=node("p","","This preview expired. Refresh Work.");
        selections.delete(panel);
        panel.replaceChildren(expired);
        if(follow){expired.tabIndex=-1;handoff(expired);}
        // A later deliberate focus on the status is not the old operation's
        // reveal intent. Its removal still needs a neutral keyboard stop.
        else if(retiring&&!notice.isConnected&&document.activeElement===document.body){
          expired.tabIndex=-1;expired.focus({preventScroll:true});
        }
      }
      else notice.textContent=error.message||"Reopen this storyboard and try again.";
    }finally{
      window.removeEventListener("hashchange",leave);
      document.removeEventListener("visibilitychange",leave);
      watch.abort();
      if(!active())notice.textContent="";
      busy=false;
      for(const el of panel.querySelectorAll("button,select"))el.disabled=false;
      if(ownsFocus()&&prior.isConnected&&prior.getClientRects().length){
        handoff(prior);
      }
    }
  }
  async function load(){
    const packet=await send({...fields,action:"export",language:languages.value});
    if(packet.pin!==m.pin||packet.language!==languages.value)throw Object.assign(Error(),{status:409});
    return packet;
  }
  play.onclick=()=>run(async(active,_replace,draw)=>{
    if(preview.childNodes.length){draw(()=>{transcript();notice.textContent="";});return;}
    const packet=await load();
    if(!active())return;
    const img=image(packet.svg);
    img.alt="Looping illustrated lesson with the captions listed above";
    draw(()=>{
      preview.replaceChildren(img);play.textContent="Stop preview";
      notice.textContent=packet.duration_ms/1000+" s · Silent loop with captions";
    });
  });
  save.onclick=()=>run(async(active,_replace,draw)=>{
    const packet=await load();
    if(!active())return;
    const ext=format.value;
    let file;
    if(ext==="webm"){
      file=await video(packet,active,pct=>draw(()=>{notice.textContent="Encoding locally · "+pct+"%";}));
      if(!active()||!file)return;
      await load(); // A correction, hold or withdrawal may have happened during encoding.
    }else if(ext==="json"){
      file=new Blob([JSON.stringify(packet.source,null,2)],{type:"application/json"});
    }else{
      file=new Blob([packet[ext]],{type:ext==="vtt"?"text/vtt":"image/svg+xml"});
    }
    if(!active())return;
    const link=node("a");
    link.href=URL.createObjectURL(file);
    link.download="lesson-"+work.id+"-v"+work.version+"-"+m.pin.slice(0,10)+"-"+packet.language+"."+ext;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),10000);
    draw(()=>{notice.textContent="Download requested. Nothing was posted.";});
  });
  for(const [button,action] of [[approve,"approve"],[hold,"hold"],[release,"release"]]){
    button.onclick=()=>{
      const approving=action==="approve";
      const question=approving?"Confirm the rights and evidence for every caption and claim stage in "+
        m.languages.join(", ")+"? This reviews v"+work.version+" only. It does not post.":
        action==="release"?"Clear the hold on Work #"+m.work_id+" in every project? Each project will need a new review.":
        "Hold Work #"+m.work_id+" in every project? Existing downloads and posts cannot be recalled.";
      if(!confirm(question))return;
      run(async(_active,replace)=>{
        const next=await send({...fields,action,...(approving?{claims:true,rights:true}:{})});
        if(panel.isConnected)replace(storyboardPanel({...work,media:next},send,ask,currentSelection()));
      });
    };
  }
  return panel;
}
