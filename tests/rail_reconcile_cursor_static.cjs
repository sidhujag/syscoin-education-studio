// Exact inert row reconciliation. No Chats application, records or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const source=fs.readFileSync(path.join(__dirname,"../portal/chat-nav.js"),"utf8");
const binding=source.match(/  function reconcile\(target,desired\)\{[\s\S]*?\n  \}/)[0];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function setup(t){
  const p=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent("<!doctype html><body></body>");t.after(()=>assert.deepEqual(requests,[]));
  await p.evaluate(binding=>{
    const current=Function("return "+binding)();
    // Prior indexed implementation: compare the actual mutation order, not
    // merely the resulting list after all rows have moved.
    function original(target,desired){
      const keep=new Set(desired);
      for(const child of [...target.children])if(!keep.has(child))child.remove();
      desired.forEach((item,i)=>{
        if(target.children[i]!==item)target.insertBefore(item,target.children[i]||null);
      });
    }
    const childGetter=Object.getOwnPropertyDescriptor(Element.prototype,"children").get;
    function run(fn,prior,desired,{text=false,focus=null}={}){
      const target=document.createElement("div"),items=new Map();
      const row=id=>{if(!items.has(id)){const b=document.createElement("button");b.type="button";b.dataset.id=id;b.textContent="Fictional "+id;items.set(id,b);}return items.get(id);};
      for(const id of prior){if(text)target.append(document.createTextNode("·"+id));target.append(row(id));}
      if(text)target.append(document.createTextNode("end"));
      const wanted=desired.map(row),moves=[],changes=[];
      if(focus!==null){document.body.append(target);row(focus).focus();}
      let reads=0;
      Object.defineProperty(target,"children",{get(){reads++;return childGetter.call(this);}});
      const insert=target.insertBefore.bind(target);
      target.insertBefore=(item,before)=>{moves.push([item.dataset.id,before?.dataset.id||null]);return insert(item,before);};
      const observer=new MutationObserver(()=>{});observer.observe(target,{childList:true});
      const nodeKey=n=>n.nodeType===Node.TEXT_NODE?n.data:n.dataset.id;
      fn(target,wanted);
      for(const r of observer.takeRecords())changes.push([Array.from(r.removedNodes,nodeKey),Array.from(r.addedNodes,nodeKey)]);
      observer.disconnect();
      const nodes=[...target.childNodes],identity=nodes.every(n=>n.nodeType===Node.TEXT_NODE||n===items.get(n.dataset.id));
      const active=target.contains(document.activeElement)?document.activeElement.dataset.id:null;
      const result={nodes:nodes.map(nodeKey),moves,changes,identity,active,reads};target.remove();return result;
    }
    window.runPair=(prior,desired,options)=>[run(original,prior,desired,options),run(current,prior,desired,options)];
  },binding);return p;
}

test("Unique rows retain exact order, node identity and native insertion sequence",async t=>{
  const p=await setup(t);
  const count=await p.evaluate(()=>{
    const permutations=items=>items.length?items.flatMap((x,i)=>permutations(items.filter((_,j)=>i!==j)).map(rest=>[x,...rest])):[[]];
    const subsets=Array.from({length:8},(_,bits)=>["a","b","c"].filter((_,i)=>bits>>i&1));
    const orders=subsets.flatMap(permutations);let count=0;
    for(const prior of orders)for(const desired of orders)for(const text of [false,true]){
      const [old,next]=runPair(prior,desired,{text});const {reads:a,...before}=old,{reads:b,...after}=next;
      if(JSON.stringify(before)!==JSON.stringify(after)||!after.identity)throw Error(JSON.stringify({prior,desired,text,before,after}));
      count++;
    }
    return count;
  });assert.equal(count,512);
});

test("Duplicate references and focused surviving rows preserve prior behavior",async t=>{
  const p=await setup(t);
  const count=await p.evaluate(()=>{
    let count=0;
    const priors=[[],["a"],["b"],["a","b","c"],["d","c","b","a"]];
    const desireds=[["a","a","b"],["a","b","a"],["a","b","b","c"],["c","b","a","b"],["b","a","c","d"],["c","d","a"]];
    for(const prior of priors)for(const desired of desireds)for(const text of [false,true])for(const focus of [null,...prior]){
      const [old,next]=runPair(prior,desired,{text,focus});const {reads:a,...before}=old,{reads:b,...after}=next;
      if(JSON.stringify(before)!==JSON.stringify(after)||!after.identity)throw Error(JSON.stringify({prior,desired,text,focus,before,after}));
      count++;
    }
    return count;
  });assert.equal(count,168);
});

test("A large rail reorder reads the live children collection only once",async t=>{
  const p=await setup(t);
  const result=await p.evaluate(()=>{
    const prior=Array.from({length:1000},(_,i)=>String(i)),desired=prior.slice(1).concat(prior[0]);
    const [old,next]=runPair(prior,desired,{focus:"0"});const {reads:a,...before}=old,{reads:b,...after}=next;
    if(JSON.stringify(before)!==JSON.stringify(after))throw Error("Changed row order, moves or focus");
    return {old:a,next:b,moves:after.moves.length,active:after.active,identity:after.identity};
  });
  assert.ok(result.old>1000);assert.equal(result.next,1);assert.equal(result.moves,999);assert.equal(result.active,"0");assert.ok(result.identity);
});
