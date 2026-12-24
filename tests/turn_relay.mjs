import assert from "node:assert/strict";
import {test} from "node:test";
import {preparation,sanitize,qualified,gathered} from "../portal/turn.js";
const relay={urls:"turn:8.8.8.8:3478?transport=udp",ip:"8.8.8.8",first:50000,last:50015};
const raw=["v=0","o=- 123 1 IN IP4 192.168.0.1","s=-","t=0 0","a=group:BUNDLE 0 1 2",
 "m=audio 50000 UDP/TLS/RTP/SAVPF 111","c=IN IP4 8.8.8.8","a=rtcp:2255 IN IP4 10.0.0.10",
 "a=candidate:1 1 udp 100 10.0.0.10 23456 typ host",
 "a=candidate:2 1 udp 100 8.8.8.8 50000 typ relay raddr 10.0.0.10 rport 2233",
 "a=mid:0","a=end-of-candidates","m=video 9 UDP/TLS/RTP/SAVPF 96","c=IN IP4 0.0.0.0","a=mid:1",
 "a=recvonly","a=rtpmap:96 H264/90000","m=application 9 UDP/DTLS/SCTP webrtc-datachannel","c=IN IP4 0.0.0.0","a=mid:2",""].join("\r\n");
test("relay-only offer and answer scrub related and direct IP metadata",()=>{
 const clean=sanitize(raw,relay);
 assert(!/192\.168|10\.0\.0\.10|raddr|rport|typ host|a=rtcp:/.test(clean));
 assert.equal(sanitize(clean,relay,false),clean);
 for(const bad of [raw,clean.replace("8.8.8.8","1.1.1.1"),clean.replace("50000","50016"),
                   clean.replace(" udp "," tcp "),clean.replace(" typ relay"," typ srflx"),
                   clean.replace("a=candidate:","a=CANDIDATE:"),clean.replace("BUNDLE 0 1 2","BUNDLE 2 1 0")])
   assert.throws(()=>sanitize(bad,relay,false));
});
test("preparation needs fresh credential and exact relay, qualification requires actual selected relay pair",async()=>{
 const ice={urls:relay.urls,username:"test",credential:"synthetic"};
 const value={relay,ice,proof:"a".repeat(64),expires:Math.ceil(Date.now()/1000)+60};
 assert.equal(preparation(value).proof,value.proof);
 assert.throws(()=>preparation({...value,expires:1}));
 assert.throws(()=>preparation({...value,ice:{...ice,urls:"stun:8.8.8.8"}}));
 const rows=new Map([
  ["t",{type:"transport",selectedCandidatePairId:"p"}],
  ["p",{state:"succeeded",localCandidateId:"l",remoteCandidateId:"r"}],
  ["l",{candidateType:"relay",address:relay.ip,port:50000}],
  ["r",{candidateType:"relay",address:relay.ip,port:50001}]
 ]);
 const peer={getStats:async()=>rows};
 assert(await qualified(peer,relay));
 rows.get("r").candidateType="prflx";assert.equal(await qualified(peer,relay),false);
 rows.get("r").candidateType="relay";rows.get("r").port=1234;assert.equal(await qualified(peer,relay),false);
 rows.delete("t");assert.equal(await qualified(peer,relay,{timeout:20}),false);
});

function pair(state="succeeded"){
 return new Map([
  ["t",{type:"transport",selectedCandidatePairId:"p"}],
  ["p",{state,localCandidateId:"l",remoteCandidateId:"r"}],
  ["l",{candidateType:"relay",address:relay.ip,port:50000}],
  ["r",{candidateType:"relay",address:relay.ip,port:50001}]
 ]);
}
test("a TCP relay candidate pair can settle after its selected stats appear",async()=>{
 let reads=0,waiting=0;
 const peer={getStats:async()=>pair(++reads===1?"in-progress":"succeeded")};
 assert.equal(await qualified(peer,relay,{onPending:()=>waiting++}),true);
 assert.equal(reads,2);assert.equal(waiting,1);
 reads=0;
 assert.equal(await qualified({getStats:async()=>++reads===1?new Map():pair()},relay),true);
 assert.equal(reads,2);
});
test("known wrong selected relay endpoint fails immediately even when another selected pair is pending",async()=>{
 for(const change of [r=>r.candidateType="prflx",r=>r.address="1.1.1.1",r=>r.port=50016]){
   let reads=0,waiting=0;
   const rows=pair("in-progress");change(rows.get("r"));
   rows.set("t2",{type:"transport",selectedCandidatePairId:"missing"});
   assert.equal(await qualified({getStats:async()=>{reads++;return rows;}},relay,{onPending:()=>waiting++}),false);
   assert.equal(reads,1);assert.equal(waiting,0);
 }
 let reads=0;
 assert.equal(await qualified({getStats:async()=>{reads++;return pair("failed");}},relay),false);
 assert.equal(reads,1);
});
test("selected-pair qualification is bounded and stale successes cannot qualify",async()=>{
 let reads=0,waiting=0;
 assert.equal(await qualified({getStats:async()=>{reads++;return pair("in-progress");}},relay,{timeout:25,onPending:()=>waiting++}),false);
 assert.equal(reads,1);assert.equal(waiting,1);
 // Even a wedged browser getStats() must not hold a call open indefinitely.
 assert.equal(await qualified({getStats:()=>new Promise(()=>{})},relay,{timeout:25}),false);
 let current=true,complete;
 const result=qualified({getStats:()=>new Promise(resolve=>{complete=resolve;})},relay,{current:()=>current});
 current=false;complete(pair());assert.equal(await result,false);
 assert.equal(await qualified({connectionState:"closed",getStats:()=>{throw Error("stale");}},relay),false);
});

test("browser may gather canonical UDP and TCP controls only on one approved relay",()=>{
 const urls=[relay.urls,relay.urls.replace("=udp","=tcp")];
 const both={...relay,urls};
 const ice={urls:[...urls],username:"test",credential:"synthetic"};
 const value={relay:both,ice,proof:"a".repeat(64),expires:Math.ceil(Date.now()/1000)+60};
 assert.deepEqual(preparation(value).ice.urls,urls);
 const clean=sanitize(raw,both);
 assert.equal(sanitize(clean,both,false),clean);
 for(const bad of [[...urls].reverse(),[urls[0]],[urls[0],urls[0]],[...urls,urls[0]],
   [urls[0],urls[1].replace("8.8.8.8","1.1.1.1")],[urls[0],urls[1].replace("3478","3479")],
   [urls[0],"stun:8.8.8.8:3478"],[undefined,urls[1]]]){
   assert.throws(()=>preparation({...value,relay:{...both,urls:bad},ice:{...ice,urls:bad}}));
 }
 assert.throws(()=>preparation({...value,ice:{...ice,urls:urls[0]}}));
 assert.throws(()=>preparation({...value,ice:{...ice,urls:[...urls].reverse()}}));
});

test("bounded browser gathering snapshots only already approved non-trickle candidates",async t=>{
 t.mock.timers.enable({apis:["setTimeout"]});
 const peer=Object.assign(new EventTarget(),{iceGatheringState:"gathering",connectionState:"new",
   localDescription:{sdp:raw}});
 const ready=gathered(peer,relay);
 t.mock.timers.tick(7000);
 const offer=await ready;
 assert.equal(sanitize(offer,relay,false),offer);
 assert.equal(offer.match(/a=end-of-candidates/g).length,3);
 assert(!/raddr|rport|typ host/.test(offer));
 // Late candidates cannot alter the already returned non-trickle offer.
 peer.localDescription.sdp=raw.replace("50000 typ relay","50001 typ relay");
 assert(!offer.includes("50001 typ relay"));
 const missing=Object.assign(new EventTarget(),{iceGatheringState:"gathering",connectionState:"new",
   localDescription:{sdp:raw.replace(/^a=candidate:2.*\r\n/m,"")}});
 const refused=assert.rejects(gathered(missing,relay));
 t.mock.timers.tick(7000);await refused;
 const closed=Object.assign(new EventTarget(),{iceGatheringState:"gathering",connectionState:"new",
   localDescription:{sdp:raw}});
 const stopped=assert.rejects(gathered(closed,relay));
 closed.connectionState="closed";closed.dispatchEvent(new Event("connectionstatechange"));await stopped;
 const complete=Object.assign(new EventTarget(),{iceGatheringState:"complete",connectionState:"new",
   localDescription:{sdp:raw}});
 assert.equal(await gathered(complete,relay),offer);
 complete.connectionState="failed";
 await assert.rejects(gathered(complete,relay));
});
