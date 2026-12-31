// Detached fictional modal Inbox labels. No application, reads, handlers or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),css=read("style.css"),source=read("inbox.js");
const markup=read("index.html").match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0];
assert.match(source,/const button=node\("button","lineitem"\),copy=node\("span","copy"\)/);
assert.match(source,/button\.append\(copy\);\s*if\(row.kind!=="decision"\)button\.append\(node\("small","count",row.count\)\);/);
const W=process.env.STUDIO_STATIC_WEBKIT==="1",rows=[["Fictional reader","Direct message","9"],["قارئ تجريبي","Replied in Sample قناة تجريبية","2"],["Example agent","Decision needed · قناة تجريبية",""]];
let browser;before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])
test(`Modal Inbox logical text start ${width} ${scale}x ${dir}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await p.evaluate(({rows,scale})=>{const modal=document.querySelector("dialog"),list=document.getElementById("inbox-items");
    for(const [name,caption,count] of rows){const row=document.createElement("button"),copy=document.createElement("span"),strong=document.createElement("strong"),small=document.createElement("small");row.type="button";row.className="lineitem";copy.className="copy";strong.textContent=name;small.textContent=caption;copy.append(strong,small);row.append(copy);if(count){const badge=document.createElement("small");badge.className="count";badge.textContent=count;row.append(badge);}list.append(row);}
    const es=[modal,...modal.querySelectorAll("*")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");modal.showModal();
  },{rows,scale});
  const measure=async()=>{const result=[];for(let i=0;i<rows.length;i++){const row=p.locator("#inbox-items>.lineitem").nth(i);
    await row.evaluate(e=>e.scrollIntoView({block:"start",behavior:"instant"}));result.push(await row.evaluate(e=>{
      const box=e.getBoundingClientRect(),copy=e.querySelector(".copy").getBoundingClientRect(),dir=getComputedStyle(e).direction;
      return {box:[box.width,box.height],copy:[copy.left-box.left,copy.top-box.top,copy.width,copy.height],dir,count:e.querySelector(".count")?.textContent||"",labels:[...e.querySelectorAll(".copy>*")].map(label=>{const er=label.getBoundingClientRect(),r=new Range();r.selectNodeContents(label);const rects=[...r.getClientRects()].filter(q=>q.width>0&&q.height>0);
        return {text:label.textContent,box:[er.left-box.left,er.top-box.top,er.width,er.height],start:Math.min(...rects.map(q=>dir==="rtl"?er.right-q.right:q.left-er.left)),rects:rects.map(q=>[q.left-box.left,q.top-box.top,q.width,q.height]),contained:rects.every(q=>q.left>=er.left-.5&&q.right<=er.right+.5),hit:rects.some(q=>label.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)))};
      })};}));}return result;};
  const original=await measure();
  for(let i=0;i<rows.length;i++){const row=original[i];assert.equal(row.dir,dir);assert.equal(row.count,rows[i][2]);assert.deepEqual(row.labels.map(l=>l.text),rows[i].slice(0,2));
    assert.ok(row.labels.every(l=>l.rects.length&&l.contained&&l.hit),JSON.stringify({width,scale,dir,i,row}));}
  // Compare native glyph placement against an explicit physical reference, not just computed alignment.
  const reference=await p.addStyleTag({content:'#inbox-items .lineitem{text-align:'+(dir==="rtl"?"right":"left")+'}'});
  const expected=await measure();await reference.evaluate(e=>e.remove());
  assert.equal(requests.length,0);assert.ok(expected.every(r=>r.labels.every(l=>Math.abs(l.start)<=1)),JSON.stringify(expected));
  assert.deepEqual(original,expected,"Original modal labels must start at the logical row edge without geometry or hit changes");
  assert.deepEqual(await measure(),original);assert.equal(requests.length,0);
});
