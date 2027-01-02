// Exact Shared shelf module and authored dialog, fictional empty categories; no live data.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8").replace('<script type="module" src="/app.js"></script>',""),origin="https://shared.example.invalid";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,568,1180])for(const scale of [1,3])for(const dir of ["ltr","rtl"])
test("Shared tabs readable "+[width,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,reducedMotion:"reduce",serviceWorkers:"block"});t.after(()=>p.close());const unexpected=[];
 await p.route("**/*",r=>{const u=new URL(r.request().url());if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:html});if(u.origin===origin&&/^\/(?:style\.css|participants\.css|knowledge\.css|portraits\.css|call-media\.css|stage\.css|team-board\.css|syscoin\.svg|thread-files\.js|ui\.js|media\.js|document-reader\.js|pdf-reader\.js|chat-size\.js|portrait-image\.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});unexpected.push(u.href);return r.abort();});
 await p.goto(origin);await p.evaluate(async({scale,dir})=>{
  const {threadFiles}=await import("/thread-files.js"),d=document.querySelector("#detail"),root=document.querySelector("#side-shared");document.documentElement.dir=dir;d.dataset.side="shared";d.querySelector("#chat-side").hidden=false;root.hidden=false;d.querySelector("#person").textContent="Fictional reader";d.querySelector("#side-title").textContent="Shared";d.showModal();window.reads=[];
  const shelf=threadFiles({root,api:async(op,body,q)=>{const category=new URLSearchParams(q).get("category");reads.push([op,body,category]);return {items:[],before:0,thread:"dm:eng",category};},name:()=>"Fictional reader",jump:()=>{throw Error("Unexpected jump");}});await shelf.open("dm:eng");
  const es=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },{scale,dir});
 const tabs=p.getByRole("tablist",{name:"Shared files and links"}),names=["Files & media","Links"];assert.deepEqual(await tabs.getByRole("tab").allTextContents(),names);
 for(let i=0;i<names.length;i++){
  const tab=tabs.getByRole("tab",{name:names[i],exact:true});if(!i)await tab.focus();else await p.keyboard.press(dir==="rtl"?"ArrowLeft":"ArrowRight");
  assert.equal(await tab.getAttribute("aria-selected"),"true");assert.ok(await tab.evaluate(e=>e===document.activeElement));await p.getByRole("tabpanel").getByText(i?"No links yet.":"No files or media yet.").waitFor();
  const geometry=await tabs.evaluate(row=>{
   const box=row.getBoundingClientRect(),buttons=[...row.children],out=[];
   for(const b of buttons){
    const m=b.cloneNode(true);Object.assign(m.style,{position:"fixed",display:"inline-block",width:"max-content",whiteSpace:"nowrap",visibility:"hidden"});row.append(m);const natural=m.getBoundingClientRect().width;m.remove();
    const q=new Range();q.selectNodeContents(b);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0),r=b.getBoundingClientRect(),lines=new Set(rs.map(r=>Math.round(r.top*4)/4));
    out.push({label:b.textContent,natural,width:r.width,lines:lines.size,positive:rs.length,full:rs.every(g=>g.left>=r.left-.5&&g.right<=r.right+.5&&g.top>=r.top-.5&&g.bottom<=r.bottom+.5&&g.left>=0&&g.right<=innerWidth&&b.contains(document.elementFromPoint(g.left+g.width/2,g.top+g.height/2)))});
   }return {width:box.width,buttons:out};
  });assert.ok(geometry.buttons.every(b=>b.positive>0&&b.full&&(b.natural>b.width+.5||b.lines===1)),JSON.stringify(geometry));
  if(scale===1)assert.ok(geometry.buttons.every(b=>Math.abs(b.width-geometry.width/names.length)<.5),JSON.stringify(geometry));
 }
 assert.deepEqual(await p.evaluate(()=>reads),["media","links"].map(n=>["thread_files",null,n]));assert.deepEqual(unexpected,[]);
});
