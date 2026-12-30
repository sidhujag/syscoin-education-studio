// Isolate the exact account display label. No account data, session or app.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),source=fs.readFileSync(path.join(portal,"app.js"),"utf8"),index=fs.readFileSync(path.join(portal,"index.html"),"utf8");
const label=source.match(/function showWorkspace\(user\)\{\n([\s\S]*?)\n  \$\("human-channels"\)/)[1];
const markup=index.match(/<span id="account">[\s\S]*?<\/span>/)[0];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function setup(t){
  const p=await browser.newPage({offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent("<!doctype html><main>"+markup+"</main>");t.after(()=>assert.deepEqual(requests,[]));
  await p.evaluate(label=>{
    const $=id=>document.getElementById(id),node=tag=>document.createElement(tag),account=$("account");
    const render=Function("$","node","user",label);
    window.render=user=>render($,node,user);
    window.shape=()=>[...account.childNodes].map(n=>n.nodeType===Node.TEXT_NODE?["text",n.data]:[n.tagName]);
  },label);return p;
}

test("Identical passive label refresh preserves the selected email and every wrapping node",async t=>{
  const p=await setup(t);
  const result=await p.evaluate(()=>{
    const account=document.getElementById("account"),user={email:"fictional.person@example.invalid",role:"viewer"};
    render(user);const nodes=[...account.childNodes],beforeShape=shape();
    const selection=getSelection(),range=new Range();range.setStart(nodes[0],0);range.setEnd(nodes.at(-2),nodes.at(-2).length);
    selection.removeAllRanges();selection.addRange(range);const before=selection.toString();
    const observer=new MutationObserver(()=>{});observer.observe(account,{childList:true,subtree:true});
    for(let i=0;i<3;i++)render({...user,channels:i%2===0});
    const same=selection.toString(),identity=nodes.every((n,i)=>n===account.childNodes[i]),mutations=observer.takeRecords().length,refreshShape=shape();
    render({...user,email:"different@example.invalid"});const changedText=account.textContent,changedShape=shape(),changedMutation=observer.takeRecords().length;
    observer.disconnect();return {before,same,identity,mutations,beforeShape,refreshShape,changedText,changedShape,changedMutation};
  });
  assert.equal(result.before,"fictional.person@example.invalid");assert.equal(result.same,result.before);
  assert.ok(result.identity);assert.equal(result.mutations,0);assert.deepEqual(result.refreshShape,result.beforeShape);
  assert.equal(result.changedText,"different@example.invalid · viewer");assert.ok(result.changedMutation>0);
  assert.deepEqual(result.changedShape,[["text","different@"],["WBR"],["text","example."],["WBR"],["text","invalid"],["text"," · viewer"]]);
});

test("Changed address, role and ordinary empty label preserve exact text and WBR projection",async t=>{
  const p=await setup(t);
  const result=await p.evaluate(()=>{
    const account=document.getElementById("account"),states=[];
    // Original native node sequence, including the empty address Text node.
    const original=user=>{
      const target=document.createElement("span"),address=String(user.email).split(/(?<=[@.])/);
      target.replaceChildren(...address.flatMap((part,i)=>i?[document.createElement("wbr"),part]:[part])," · "+user.role);
      return {text:target.textContent,shape:[...target.childNodes].map(n=>n.nodeType===Node.TEXT_NODE?["text",n.data]:[n.tagName])};
    };
    for(const user of [{email:"",role:"viewer"},{email:"person",role:"viewer"},{email:"person@example.invalid",role:"viewer"},
      {email:"person@example.invalid",role:"owner"},{email:"école..name@example.invalid",role:"owner"},{email:"fictional@example.invalid",role:"viewer"}]){
      render(user);const expected=original(user),actual={text:account.textContent,shape:shape()};
      if(JSON.stringify(expected)!==JSON.stringify(actual))throw Error(JSON.stringify({user,expected,actual}));
      const nodes=[...account.childNodes],observer=new MutationObserver(()=>{});observer.observe(account,{childList:true,subtree:true});
      render({...user});states.push({unchanged:nodes.every((n,i)=>n===account.childNodes[i]),mutations:observer.takeRecords().length});observer.disconnect();
    }
    return states;
  });
  assert.equal(result.length,6);assert.ok(result.every(r=>r.unchanged&&r.mutations===0),JSON.stringify(result));
});
