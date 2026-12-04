"use strict";
(()=>{
const by=id=>document.getElementById(id);
const call=(path,data)=>session.request(path,data);
function show(text){by("status").textContent=text;}
async function load(){
  const s=await call("/items");
  by("review-provider").textContent=s.available?"Daybreak defensive review is available.":"Waiting for a designated Daybreak credential.";
  by("list").replaceChildren();
  for(const item of s.items){
    const a=document.createElement("article"), title=document.createElement("strong");
    title.textContent="Private observation · "+item.status; a.append(title);
    const inspect=document.createElement("button");inspect.textContent="Inspect";a.append(inspect);
    inspect.onclick=async()=>{try{const d=await call("/items/"+encodeURIComponent(item.id)); const pre=document.createElement("pre");pre.style.whiteSpace="pre-wrap";pre.textContent=JSON.stringify(d,null,2);a.append(pre);inspect.disabled=true;}catch(e){session.report(e);}};
    const review=document.createElement("button");review.textContent="Review evidence";review.disabled=!s.available||item.status==="reviewed";a.append(review);
    review.onclick=async()=>{review.disabled=true;try{await call("/review",{id:item.id});await load();show("Review status updated.");}catch(e){session.report(e);review.disabled=false;}};
    by("list").append(a);
  }
}
by("flag").onsubmit=async e=>{e.preventDefault();try{await call("/flag",{title:by("title").value,evidence:by("evidence").value,origin:by("origin").value});e.target.reset();await load();show("Observation saved privately.");}catch(err){session.report(err);}};
const session=ownerBrowserSession({
  ready:()=>{by("panel").hidden=false;return load();},
  clear:()=>{by("panel").hidden=true;by("flag").reset();by("review-provider").textContent="";by("list").replaceChildren();show("");},
  message:show
});
session.activate();
})();
