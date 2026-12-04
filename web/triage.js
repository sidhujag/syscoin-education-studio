"use strict";
const key=location.hash.slice(1);
history.replaceState(null,"","/private-review/");
const by=id=>document.getElementById(id);
async function call(path,data){
  const r=await fetch("/api/private"+path,{method:data?"POST":"GET",headers:{"Authorization":"Bearer "+key,"Content-Type":"application/json"},...(data?{body:JSON.stringify(data)}:{})});
  const body=await r.json(); if(!r.ok) throw Error(body.error||"Private inbox unavailable."); return body;
}
function show(text){by("status").textContent=text;}
async function load(){
  const s=await call("/items"); by("panel").hidden=false;by("gate").textContent=s.available?"Daybreak defensive review is available.":"Waiting for a designated Daybreak credential.";
  by("list").replaceChildren();
  for(const item of s.items){
    const a=document.createElement("article"), title=document.createElement("strong");
    title.textContent="Private observation · "+item.status; a.append(title);
    const inspect=document.createElement("button");inspect.textContent="Inspect";a.append(inspect);
    inspect.onclick=async()=>{try{const d=await call("/items/"+encodeURIComponent(item.id)); const pre=document.createElement("pre");pre.style.whiteSpace="pre-wrap";pre.textContent=JSON.stringify(d,null,2);a.append(pre);inspect.disabled=true;}catch(e){show(e.message);}};
    const review=document.createElement("button");review.textContent="Review evidence";review.disabled=!s.available||item.status==="reviewed";a.append(review);
    review.onclick=async()=>{review.disabled=true;try{await call("/review",{id:item.id});await load();show("Review status updated.");}catch(e){show(e.message);review.disabled=false;}};
    by("list").append(a);
  }
}
if(key){
  const back=document.createElement("a");back.href="#";back.textContent="Open owner inbox";
  back.onclick=e=>{e.preventDefault();location.href="/attention/#"+encodeURIComponent(key);};
  by("panel").prepend(back);
}
by("flag").onsubmit=async e=>{e.preventDefault();try{await call("/flag",{title:by("title").value,evidence:by("evidence").value,origin:by("origin").value});e.target.reset();await load();show("Observation saved privately.");}catch(err){show(err.message);}};
if(key)load().catch(e=>show(e.message));
