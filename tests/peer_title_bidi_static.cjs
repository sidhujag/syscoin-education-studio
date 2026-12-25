// Inert offline shared-work title geometry, fictional display labels only.
// Extract only the title DOM construction; no app runtime, requests, or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test");
const {chromium}=require("playwright-core");
const root=path.resolve(__dirname,"..");
const css=fs.readFileSync(path.join(root,"portal/style.css"),"utf8");
const source=fs.readFileSync(path.join(root,"portal/peers.js"),"utf8");
const ui=fs.readFileSync(path.join(root,"portal/ui.js"),"utf8");
const title=source.match(/const entry=node\("details","learn-item"\),head=node\("summary"\);([\s\S]*?)\n  const line=/)[1];
const node=ui.match(/export (function node\(tag, cls, value\) \{[\s\S]*?\n\})/)[1];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});
const samples=[{text:"Hello!",rtl:false},{text:"مرحبا!",rtl:true},{text:"שלום!",rtl:true}];
for(const width of [320,1180])for(const scale of [1,2])for(const sample of samples)test("Shared work title "+width+"px, "+scale+"× "+sample.text,async()=>{
  const page=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});
  const requests=[];
  await page.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  try{
    await page.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><section id="peer-records"></section>');
    const actual=await page.evaluate(({sample,scale,title,node})=>{
      const build=new Function("item",node+'\nconst entry=node("details","learn-item"),head=node("summary");'+title+'\nreturn {entry,head};');
      const {entry,head}=build({title:sample.text});
      const text=head.querySelector("strong"),metadata=document.createElement("small"),body=document.createElement("p");
      metadata.textContent="#42 · Fictional contributor · Update";
      body.className="peer-text";body.textContent="Fictional public educational reading.";
      head.append(metadata);entry.append(head,body);document.querySelector("#peer-records").append(entry);
      head.focus();
      if(scale===2){const nodes=[head,...head.querySelectorAll("*")],sizes=nodes.map(x=>parseFloat(getComputedStyle(x).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));}
      function measure(el){
        const n=el.firstChild,r=(a,b)=>{const range=document.createRange();range.setStart(n,a);range.setEnd(n,b);return range.getBoundingClientRect();};
        const first=r(0,1),last=r(n.length-1,n.length),box=el.getBoundingClientRect();
        return {order:Math.sign(last.left+last.right-first.left-first.right),sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,
          contained:[first,last].every(x=>x.left>=box.left-.5&&x.right<=box.right+.5),text:el.textContent};
      }
      const measured=measure(text),control=text.cloneNode(true);
      control.dir=sample.rtl?"rtl":"ltr";text.after(control);
      const expected=measure(control);control.remove();
      return {measured,expected,focused:document.activeElement===head,metadata:metadata.textContent,metadataDirection:getComputedStyle(metadata).direction,summaryDirection:getComputedStyle(head).direction};
    },{sample,scale,title,node});
    assert.equal(actual.measured.text,sample.text);
    assert.ok(actual.measured.sameLine&&actual.expected.sameLine&&actual.measured.contained&&actual.expected.contained&&actual.focused);
    assert.equal(actual.expected.order,sample.rtl?-1:1,"explicit native direction reference");
    assert.equal(actual.measured.order,actual.expected.order,JSON.stringify(actual));
    assert.equal(actual.metadata,"#42 · Fictional contributor · Update");
    assert.equal(actual.metadataDirection,"ltr");
    assert.equal(actual.summaryDirection,"ltr");
    await page.keyboard.press("Enter");
    assert.equal(await page.locator("#peer-records .peer-text").textContent(),"Fictional public educational reading.");
    assert.ok(await page.locator("#peer-records details").evaluate(e=>e.open&&e.querySelector("summary")===document.activeElement));
    assert.deepEqual(requests,[]);
  }finally{await page.close();}
});
