// Actor-local rendered calls must use the approved TURN relay at both ends.
// Do not accidentally send an ICE related address, direct candidate or host.
const fail=()=>{throw new Error("Private media relay unavailable.");};
export function preparation(value){
  const {relay,ice,proof,expires}=value||{};
  const urls=relay?.urls;
  const approved=["udp","tcp"].map(protocol=>`turn:${relay?.ip}:3478?transport=${protocol}`);
  const validUrls=Array.isArray(urls)?
    urls.length===2&&urls[0]===approved[0]&&urls[1]===approved[1]&&Array.isArray(ice?.urls)&&
      ice.urls.length===2&&ice.urls[0]===urls[0]&&ice.urls[1]===urls[1]:
    approved.includes(urls)&&ice?.urls===urls;
  if(!relay||!ice||typeof relay.ip!=="string"||!/^\d{1,3}(\.\d{1,3}){3}$/.test(relay.ip)||
      !Number.isInteger(relay.first)||!Number.isInteger(relay.last)||relay.first<1024||
      relay.last>65535||relay.last<relay.first||relay.last-relay.first>255||
      !validUrls||typeof ice.username!=="string"||!ice.username||
      typeof ice.credential!=="string"||!ice.credential||!/^[a-f0-9]{64}$/.test(proof||"")||
      !Number.isInteger(expires)||Date.now()/1000>=expires)fail();
  return {relay,ice,proof,expires};
}
function endpoint(ip,port,relay){return ip===relay.ip&&Number.isInteger(port)&&port>=relay.first&&port<=relay.last;}
export function sanitize(sdp,relay,strip=true,video=true){
  if(typeof sdp!=="string"||new TextEncoder().encode(sdp).length>12288||!sdp.startsWith("v=0")||
      /[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(sdp))fail();
  const lines=sdp.split(/\r?\n/);if(lines.at(-1)==="")lines.pop();
  const result=[],mids=[],endpoints=new Set(),candidates=new Map(),kinds=new Set();
  let bundled=null,section=-1,current=null;
  for(const line of lines){
    if(!line||line.length>2048||line.trim()!==line)fail();
    for(const prefix of ["a=candidate","a=remote-candidates","a=source-filter","a=connection:","a=ice-options:","a=rtcp:","c=","o="]){
      if(line.toLowerCase().startsWith(prefix)&&!line.startsWith(prefix+(["a=candidate","a=remote-candidates","a=source-filter"].includes(prefix)?":":"")))fail();
    }
    if(line.startsWith("a=candidate:")){
      const f=line.split(/\s+/);
      if(strip&&f.length>=8&&["host","srflx","prflx"].includes(f[7]))continue;
      if(section<0||f.length<8||!/^a=candidate:[A-Za-z0-9+/._-]{1,64}$/.test(f[0])||
          f[1]!=="1"||f[2].toLowerCase()!=="udp"||f[6]!=="typ"||f[7]!=="relay"||
          !/^[0-9]{1,10}$/.test(f[3])||Number(f[3])<=0||Number(f[3])>=2**32||
          !/^[0-9]{1,5}$/.test(f[5])||!endpoint(f[4],Number(f[5]),relay))fail();
      const key=f[4]+":"+Number(f[5]);let seen=candidates.get(section);
      if(!seen){seen=new Set();candidates.set(section,seen);}
      if(seen.has(key)||endpoints.size>=16)fail();
      seen.add(key);endpoints.add(key);f[2]="udp";f[5]=String(Number(f[5]));
      result.push(f.slice(0,8).join(" "));
    }else if(line.startsWith("a=group:BUNDLE ")){
      if(section>=0||bundled)fail();bundled=line.split(/\s+/).slice(1);result.push(line);
    }else if(line.startsWith("m=")){
      const f=line.split(/\s+/);
      if(f.length<4||!["m=audio","m=video","m=application"].includes(f[0])||
          !/^[0-9]{1,5}$/.test(f[1])||Number(f[1])<=0||Number(f[1])>65535||
          (section>=0&&current===null))fail();
      if(kinds.has(f[0]))fail();kinds.add(f[0]);
      f[1]="9";section++;current=null;result.push(f.join(" "));
    }else if(line.startsWith("a=mid:")){
      if(current!==null||section<0)fail();current=line.slice(6);
      if(!/^[A-Za-z0-9_-]{1,32}$/.test(current)||mids.includes(current))fail();
      mids.push(current);result.push(line);
    }else if(line.startsWith("o=")){
      const f=line.split(/\s+/);
      if(f.length!==6||f[3]!=="IN"||!["IP4","IP6"].includes(f[4])||
          !/^\d{1,20}$/.test(f[1])||!/^\d{1,20}$/.test(f[2]))fail();
      result.push("o=- "+f[1]+" "+f[2]+" IN IP4 0.0.0.0");
    }else if(line.startsWith("c=")){
      if(!/^c=IN (?:IP4|IP6) [^ \t]+$/.test(line))fail();
      result.push("c=IN IP4 0.0.0.0");
    }else if(["a=rtcp:","a=remote-candidates:","a=ice-options:","a=source-filter:","a=connection:"].some(p=>line.startsWith(p))){
      continue;
    }else result.push(line);
  }
  if(!bundled||!mids.length||mids.length>3||mids.length!==section+1||bundled.length!==mids.length||
      new Set(bundled).size!==mids.length||!mids.every(mid=>bundled.includes(mid))||
      bundled[0]!==mids[0]||!kinds.has("m=audio")||!kinds.has("m=application")||
      kinds.has("m=video")!==video||!candidates.get(0)?.size)fail();
  const clean=result.join("\r\n")+"\r\n";
  if(!strip&&sdp!==clean)fail();
  return clean;
}
export async function gathered(peer,relay,video=true){
  const unavailable=()=>[peer.connectionState,peer.iceConnectionState,peer.signalingState]
    .some(state=>state==="closed"||state==="failed");
  if(unavailable())fail();
  if(peer.iceGatheringState!=="complete")await new Promise((resolve,reject)=>{
    const check=()=>{
      if(unavailable()){finish(reject);}
      else if(peer.iceGatheringState==="complete"){finish(resolve);}
    };
    const finish=done=>{
      clearTimeout(timeout);peer.removeEventListener("icegatheringstatechange",check);
      peer.removeEventListener("connectionstatechange",check);done();
    };
    // Chromium can still be gathering after usable UDP/TCP relay candidates
    // exist. At this deadline snapshot only already gathered, approved ones.
    const timeout=setTimeout(()=>finish(unavailable()?reject:resolve),7000);
    peer.addEventListener("icegatheringstatechange",check);peer.addEventListener("connectionstatechange",check);check();
  });
  if(unavailable())fail();
  // No valid relay in the first BUNDLE section means sanitize() fails,
  // before any paid dispatch. Close this non-trickle offer; the worker
  // separately pins these exact endpoints and rejects later candidates.
  const clean=sanitize(peer.localDescription?.sdp,relay,true,video);
  const result=[];
  let media=false,ended=false;
  for(const line of clean.slice(0,-2).split("\r\n")){
    if(line.startsWith("m=")){
      if(media&&!ended)result.push("a=end-of-candidates");
      media=true;ended=false;
    }
    if(line==="a=end-of-candidates"){
      if(!media||ended)fail();
      ended=true;
    }
    result.push(line);
  }
  if(media&&!ended)result.push("a=end-of-candidates");
  return result.join("\r\n")+"\r\n";
}
function selected(report,relay){
  const pairs=[...report.values()].filter(x=>x.type==="transport"&&x.selectedCandidatePairId);
  let pending=!pairs.length;
  for(const transport of pairs){
    const pair=report.get(transport.selectedCandidatePairId);
    if(!pair){pending=true;continue;}
    // A selected pair can be reported before Chromium settles its ICE check.
    // Missing evidence may settle; any known wrong endpoint is terminal now.
    if(!["succeeded","in-progress","waiting","frozen"].includes(pair.state))return false;
    for(const id of [pair.localCandidateId,pair.remoteCandidateId]){
      const candidate=report.get(id);
      if(!candidate){pending=true;continue;}
      if(candidate.candidateType!=="relay"||!endpoint(candidate.address??candidate.ip,candidate.port,relay))return false;
    }
    if(pair.state!=="succeeded")pending=true;
  }
  return pending?null:true;
}
export async function qualified(peer,relay,{current=()=>true,onPending=()=>{},timeout=4000}={}){
  let stopped=false,deadline,delay;
  const end=performance.now()+timeout;
  const live=()=>!stopped&&performance.now()<end&&current()&&![peer.connectionState,peer.iceConnectionState,peer.signalingState]
    .some(state=>state==="failed"||state==="closed");
  const limit=new Promise(resolve=>{deadline=setTimeout(()=>{stopped=true;resolve(false);},timeout);});
  try{
    return await Promise.race([limit,(async()=>{
      let waiting=false;
      while(live()){
        const report=await peer.getStats();
        if(!live())return false;
        const result=selected(report,relay);
        if(result!==null)return result;
        if(!waiting){waiting=true;onPending();}
        await new Promise(resolve=>{delay=setTimeout(resolve,100);});
      }
      return false;
    })()]);
  }catch{return false;}
  finally{stopped=true;clearTimeout(deadline);clearTimeout(delay);}
}
