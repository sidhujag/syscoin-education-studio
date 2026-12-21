// Private renderer. Attendee receives one composited canvas. The meeting
// microphone is never accepted here. PCM remains on Studio's voice socket.
import {createPresence} from "./presence.js";
import {portraitImage} from "./portrait-image.js";
import {drawStep, parsePresentation, STEP_SECONDS, CLIP_SECONDS, CLIP_TIMEOUT} from "./stage.js";

const canvas=document.querySelector("canvas"),ctx=canvas.getContext("2d",{alpha:false});
let deck,started,sequence=-1,face,appearance="",label="",expires=0;
let clip,lastTime,advanced;
let peer,silence,active=false,closed=false;
let levels=[],cameraOrder=0;
function clear(){
  ctx.fillStyle="#132027";
  ctx.fillRect(0,0,1280,720);
}
function end(){
  active=false;
  levels=[];
  stopClip();
  face?.stop();
  face=deck=null;
  label=appearance="";
  clear();
}
function stopClip(){
  if(!clip)return;
  clip.onended=clip.onerror=null;
  clip.pause();
  clip.removeAttribute("src");
  clip.load();
  clip=null;
}
function playClip(src){
  const video=clip=document.createElement("video");
  video.muted=video.defaultMuted=video.playsInline=true;
  // A superseded play promise may settle after the next sequence arrives.
  const done=()=>{if(clip===video)stopClip();};
  video.onended=video.onerror=done;
  lastTime=0;
  advanced=started;
  video.src=src;
  video.play().catch(done);
}
function paint(){
  if(!active)return clear();
  const clock=Date.now();
  if(clock>=expires)return end();
  // Follow the queued playout time, not the arrival of a socket message.
  // A missed update or pause always returns to the resting position.
  const sample=levels.findLast(([at])=>at<=clock);
  face?.level(sample&&clock-sample[0]<100?sample[1]:0);
  clear();
  const now=performance.now(),n=(now-started)/(STEP_SECONDS*1000);
  if(deck&&n>=deck.steps.length)deck=null;
  if(clip){
    if(clip.currentTime>lastTime){lastTime=clip.currentTime;advanced=now;}
    // Limit both a stalled decoder and a long clip, even if consent renews.
    if(now-advanced>=CLIP_TIMEOUT||now-started>=CLIP_SECONDS*1000)stopClip();
  }
  const playable=clip&&clip.readyState>=2&&clip.videoWidth>0&&clip.videoHeight>0;
  const live=face?.state==="ready";
  const inline=!!(deck||playable)&&live;
  const left=inline?992:0,width=inline?268:1280;
  if(deck||playable){
    ctx.save();
    // Reserve a separate strip for the speaker. No slide text is covered.
    if(inline){ctx.translate(0,90);ctx.scale(.75,.75);}
    else{ctx.translate(64,0);ctx.scale(.9,.9);}
    if(deck){
      const i=Math.floor(n);
      drawStep(ctx,deck,i,n-i);
    }else{
      const scale=Math.min(1280/clip.videoWidth,720/clip.videoHeight);
      const w=clip.videoWidth*scale,h=clip.videoHeight*scale;
      ctx.drawImage(clip,(1280-w)/2,(720-h)/2,w,h);
    }
    ctx.restore();
  }
  if(live)ctx.drawImage(face.canvas,left,inline?235:0,width,width*9/16);
  // Keep identity visible even if a clip fails or the camera is off.
  const x=inline?left:24,y=inline?453:652;
  ctx.fillStyle="rgba(10,20,23,.93)";
  ctx.beginPath();
  ctx.roundRect(x,y,inline?width:480,56,12);
  ctx.fill();
  ctx.fillStyle="#f4f5ed";
  ctx.font="600 22px system-ui,sans-serif";
  ctx.textAlign="left";
  ctx.fillText(label,x+16,y+24,(inline?width:480)-32);
  ctx.fillStyle="#a5edc7";
  ctx.font="500 16px system-ui,sans-serif";
  ctx.fillText("Studio agent",x+16,y+46);
}

function update(frame){
  if(closed)return false;
  if(!Number.isSafeInteger(frame?.expires)||frame.expires<=Date.now()||frame.expires>Date.now()+6000||
     !Number.isSafeInteger(frame.sequence)||frame.sequence<0||frame.sequence<sequence){
    end();
    return false;
  }
  const articulated=frame.motion==="articulation";
  if(!Number.isSafeInteger(frame.camera_order)||frame.camera_order<cameraOrder)return false;
  cameraOrder=frame.camera_order;
  expires=frame.expires;
  levels=articulated&&frame.speaking&&Array.isArray(frame.levels)&&frame.levels.length<=16&&
    frame.levels.every(item=>Array.isArray(item)&&item.length===2&&Number.isSafeInteger(item[0])&&
      item[0]<expires&&Number.isInteger(item[1])&&item[1]>=0&&item[1]<=3)?frame.levels:[];
  label=frame.name;
  const id=frame.portrait, key=id+":"+frame.motion;
  if(appearance!==key){
    appearance=key;
    face?.stop();
    const image=portraitImage(id);
    const source=articulated?{portrait:id,articulation:"/motion/"+id+"-articulation.webm"}:
      frame.motion?{portrait:id,listening:"/motion/"+id+"-listening.webm",
      speaking:"/motion/"+id+"-speaking.webm"}:null;
    face=image&&source?createPresence({portrait:id,image,source}):null;
  }
  face?.speaking(frame.speaking);
  // Turning Present off can clear the payload without advancing sequence.
  // Do not resurrect an ended, revoked or failed clip on a heartbeat.
  if(!frame.deck||frame.sequence!==sequence){
    deck=null;
    stopClip();
  }
  if(frame.sequence!==sequence){
    sequence=frame.sequence;
    const item=parsePresentation(frame.deck);
    if(frame.deck&&!item){
      end();
      return false;
    }
    started=performance.now();
    if(item?.clip)playClip(item.src);
    else deck=item;
  }
  active=true;
  paint();
  return peer?.connectionState==="connected"?"rendered":"waiting";
}

async function answer(offer){
  if(peer)throw Error("This renderer is in use");
  peer=new RTCPeerConnection({iceServers:[]});
  await peer.setRemoteDescription(offer);
  const stream=canvas.captureStream(24);
  // Attendee requires both tracks before displaying video. Send silence;
  // never capture, play or relay any conference audio through this page.
  silence=new AudioContext();
  const empty=silence.createMediaStreamDestination();
  stream.addTrack(empty.stream.getAudioTracks()[0]);
  for(const track of stream.getTracks())peer.addTrack(track,stream);
  for(const channel of peer.getTransceivers())channel.direction=channel.sender.track?"sendonly":"inactive";
  await peer.setLocalDescription(await peer.createAnswer());
  if(peer.iceGatheringState!=="complete"){
    await new Promise(resolve=>{
      peer.onicegatheringstatechange=()=>{if(peer.iceGatheringState==="complete")resolve();};
    });
  }
  const {type,sdp}=peer.localDescription;
  return {type,sdp};
}

clear();
setInterval(paint,1000/24);
window.studioStage={answer,update,end(){closed=true;end();}};
