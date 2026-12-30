import { $, node, elementPlacement, watchReaderScroll } from "./ui.js";

// Independent distribution receipts are a read-only projection. Never expose
// old central provider actions or infer account authority from receipt IDs.
export function projectAccounts({members,visible}){
  const section=$("project-accounts"),list=$("project-receipts");
  let readOnlyMark=null;
  const name=id=>members().get(id)?.name||id;
  // A pending report observes only its current receipt reader.
  function watchReader(){
    if(!visible()||section.hidden)return;
    const focused=()=>{
      const active=document.activeElement;
      return visible()&&!section.hidden&&active?.matches("#project-accounts > summary,#project-receipts > details > summary")?active:null;
    };
    return watchReaderScroll({events:document,scrollEvents:window,focused,
      position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
  }
  function readerPosition(summary,motion){
    return {placement:summary===motion?null:elementPlacement(summary),position:scrollY};
  }
  function focusedReceipt(motion){
    const summary=document.activeElement;
    if(!summary?.matches("#project-receipts > details > summary"))return;
    const key=summary.parentElement.dataset.channelReceipt;
    if(key)return {key,...readerPosition(summary,motion)};
  }
  function showReceiptFocus(target,same,reader,from=null){
    const active=document.activeElement;
    // A summary may remain active until the browser processes its hidden
    // ancestor. Permit only that exact hidden prior element, not newer focus.
    if(active!==target&&active!==document.body&&(!from||active!==from||active.getClientRects().length))return;
    if(!target?.getClientRects().length)return;
    const replacing=active!==target;
    if(replacing)target.focus({preventScroll:true});
    if(document.activeElement!==target)return;
    const {placement,position}=reader;
    if(!placement?.full){
      // A reflow can move the viewport even when focus itself does not.
      // Restore only an owned replacement, never reveal an offscreen reader.
      if(replacing&&scrollY!==position)scrollTo({top:position,behavior:"instant"});
      return;
    }
    // Preserve a visible receipt's reading position. A retired identity
    // uses the safe heading.
    if(same&&scrollY)scrollBy(0,target.getBoundingClientRect().top-placement.rect.top);
    const after=target.getBoundingClientRect();
    if(after.top<0||after.bottom>innerHeight){
      target.scrollIntoView({block:"nearest",behavior:"instant"});
      // Complete only this intended reveal if nearest scrolling rounds a
      // fractional edge outside the viewport. Deliberate scroll stays put.
      if(document.activeElement!==target)return;
      const revealed=target.getBoundingClientRect();
      if(revealed.height<=innerHeight){
        const correction=revealed.top<0?Math.floor(revealed.top):revealed.bottom>innerHeight?Math.ceil(revealed.bottom-innerHeight):0;
        if(correction)scrollBy({top:correction,behavior:"instant"});
      }
    }
  }
  function reset(motion){
    const previous=document.activeElement;
    const follow=visible()&&(focusedReceipt(motion)||previous===section.querySelector(":scope > summary")&&readerPosition(previous,motion));
    readOnlyMark=null;section.open=false;section.hidden=true;list.replaceChildren();
    if(follow)showReceiptFocus($("resources").querySelector(":scope > summary"),false,follow,previous);
  }
  function draw(data,motion){
    const channels=data?.channels||[];
    if(!channels.length){if(!section.hidden)reset(motion);return;}
    section.hidden=false;
    const mark=JSON.stringify([channels,channels.map(r=>[name(r.author||r.operator),r.reviewer&&name(r.reviewer)])]);
    if(mark===readOnlyMark)return;
    const focused=focusedReceipt(motion);
    const expandedChannels=new Set([...list.querySelectorAll("details[data-channel-receipt][open]")].map(b=>b.dataset.channelReceipt));
    const channelRows=document.createDocumentFragment();
    for(const r of channels){
      const local=r.provider==="folder";
      const title=(local?"Local feed":"Mastodon")+" · @"+r.handle+(r.id?" · "+r.mode+" #"+r.id:"");
      const delivery=r.state||r.account_state;
      const block=node("details");
      block.dataset.ref=title;
      block.append(node("summary","",title+" · "+(delivery==="verified"?(local?"local file verified":"status verified"):delivery)));
      // Use the read-only account/job identity, not a human-readable label or
      // destination. Account revisions and other jobs cannot inherit focus.
      const key=JSON.stringify([r.binding,r.provider,r.account_id||null,r.account_id?null:r.handle,r.revision,r.id??null,r.mode??null]);
      block.dataset.channelReceipt=key;
      // Historical revisions can share a display label. Only the exact
      // channel receipt identity owns its disclosure.
      block.open=expandedChannels.has(key);
      block.append(node("p","",[r.destination,r.account_id&&"Account "+r.account_id,r.revision&&"v"+r.revision,
        "By "+name(r.author||r.operator),r.reviewer&&"Reviewer "+name(r.reviewer),
        r.remote&&"Receipt "+r.remote,r.media&&"Attachment "+r.media].filter(Boolean).join(" · ")));
      if(["unknown","sending","uploading","checking"].includes(delivery))
        block.append(node("p","","Check the original account with the custodian before any further action."));
      else if(delivery==="verified"){
        const counts=Object.entries(r.counters||{}).map(([k,v])=>k.replaceAll("_"," ")+" "+v);
        block.append(node("p","",counts.join(" · ")||"No audience counters available."));
      }else if(delivery==="accepted")block.append(node("p","","Awaiting an independent read of the exact copy."));
      else if(delivery==="processing")block.append(node("p","","Check processing using the existing attachment ID."));
      else if(delivery==="requested")block.append(node("p","","The custodian must check the project identity and platform policy."));
      else if(delivery==="allowed")block.append(node("p","","Check the project identity with the custodian."));
      else if(delivery==="held")block.append(node("p","","Check current permissions and evidence before drafting a revision."));
      channelRows.append(block);
    }
    const rows=[...channelRows.children],previous=[...list.children];
    readOnlyMark=mark;
    if(previous.length===rows.length&&rows.every((row,i)=>previous[i].isEqualNode(row)))return;
    const byKey=items=>{
      const unique=new Map();
      for(const row of items){
        const key=row.dataset.channelReceipt;
        unique.set(key,unique.has(key)?null:row);
      }
      return unique;
    };
    const old=byKey(previous),incoming=byKey(rows);
    const wanted=rows.map(row=>{
      const key=row.dataset.channelReceipt,prior=old.get(key);
      return incoming.get(key)===row&&prior?.isEqualNode(row)?prior:row;
    });
    // Keep a reader's exact unchanged selected/focused receipt in the DOM,
    // even if another receipt changes or the surrounding order changes.
    const selection=getSelection(),active=document.activeElement;
    const retained=wanted.filter(row=>row.parentElement===list);
    const pinned=retained.find(row=>selection&&!selection.isCollapsed&&
      row.contains(selection.anchorNode)&&row.contains(selection.focusNode))||
      retained.find(row=>row.contains(active));
    const keep=new Set(wanted);
    for(const row of previous)if(!keep.has(row))row.remove();
    const pivot=wanted.indexOf(pinned);
    if(pinned){
      let next=pinned;
      for(let i=pivot-1;i>=0;i--){
        const row=wanted[i];
        if(row.nextElementSibling!==next||row.parentElement!==list)list.insertBefore(row,next);
        next=row;
      }
    }
    let next=pinned?pinned.nextElementSibling:list.firstElementChild;
    for(const row of wanted.slice(pivot+1)){
      if(row===next)next=next.nextElementSibling;
      else list.insertBefore(row,next);
    }
    if(focused&&visible()&&section.open){
      const matches=[...list.children].filter(row=>row.dataset.channelReceipt===focused.key);
      const same=matches.length===1&&matches[0].querySelector(":scope > summary");
      showReceiptFocus(same||section.querySelector(":scope > summary"),!!same,focused);
    }
  }
  function update(data){if(data&&section.hidden)draw(data);}
  return {draw,update,reset,watchReader};
}
