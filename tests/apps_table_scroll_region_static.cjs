// Detached fictional table presentation only; no application, records or requests.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core");
const root=path.join(__dirname,".."),source=fs.readFileSync(path.join(root,"portal/apps.js"),"utf8");
const css=["style.css","apps.css"].map(name=>fs.readFileSync(path.join(root,"portal",name),"utf8")).join("\n");
const first=source.indexOf('const headers=node("tr"),head=node("thead"),body=node("tbody"),table=node("table");');
const last=source.indexOf("return wrap;",first);
assert.ok(first>=0&&last>first);
const tableBlock=source.slice(first,last+"return wrap;".length);
for(const engine of [process.env.STUDIO_TEST_WEBKIT==="1"?"webkit":"chromium"]){
 test("Fictional table scroll region has a distinct accessible name and real Tab landing "+engine,async t=>{
  const browser=await ({chromium,webkit})[engine].launch(engine==="chromium"?{executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]}:{});
  t.after(()=>browser.close());
  let sawClipped=false,sawFit=false;
  for(const width of [320,1180])for(const scale of [1,3])for(const dir of ["ltr","rtl"]){
   const page=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"});
   try{
    const requests=[],errors=[];page.on("request",r=>requests.push(r.url()));page.on("pageerror",e=>errors.push(e.message));
    await page.setContent('<body dir="'+dir+'"><button id="before">Before table</button><div class="ap-result" id="result"></div><button id="after">After table</button></body>');
    await page.addStyleTag({content:css});
    await page.evaluate(({tableBlock,scale})=>{
     const node=(tag,cls,value)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(value!=null)e.textContent=value;return e;};
     const div=(cls,...children)=>{const e=node("div","ap-"+cls);e.append(...children);return e;};
     const fieldNames=columns=>new Map(columns.map(title=>[title,{name:title}]));
     const tableCell=value=>node("td","",value),id=()=>"fictional",label=String;
     const columns=["First","Second","Third","Fourth","Fifth","Sixth"],rows=[["Alpha","Beta","Gamma","Delta","Epsilon","Zeta"]];
     const make=new Function("node","div","fieldNames","tableCell","id","label","columns","rows","depth","groupLabel","group",tableBlock);
     const wrap=make(node,div,fieldNames,tableCell,id,label,columns,rows,0,"Fictional data",null);
     document.querySelector("#result").append(wrap);
     const nodes=[...wrap.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
     nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
    },{tableBlock,scale});
    const scroll=page.locator(".ap-table"),table=page.getByRole("table",{name:"Fictional data",exact:true});
    assert.equal(await table.count(),1);
    assert.equal(await table.getByRole("columnheader").count(),6);
    assert.equal(await table.getByRole("cell").count(),6);
    assert.match(await table.ariaSnapshot(),/table "Fictional data"/);
    await page.locator("#before").focus();await page.keyboard.press("Tab");
    assert.ok(await scroll.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
    assert.equal(await page.getByRole("region",{name:"Fictional data scroll area",exact:true}).count(),1);
    assert.match(await scroll.ariaSnapshot(),/region "Fictional data scroll area"/);
    const geometry=await scroll.evaluate(el=>({overflow:el.scrollWidth>el.clientWidth+1,rect:el.getBoundingClientRect().toJSON(),tabIndex:el.tabIndex}));
    assert.ok(geometry.rect.width>0&&geometry.rect.height>0&&geometry.tabIndex===0);
    sawClipped ||= geometry.overflow;sawFit ||= !geometry.overflow;
    const hint=page.locator(".ap-table-hint");
    await page.waitForFunction(()=>{const el=document.querySelector(".ap-table"),tip=document.querySelector(".ap-table-hint");return tip.hidden===(el.scrollWidth<=el.clientWidth+1);});
    assert.equal(await hint.isVisible(),geometry.overflow);
    assert.equal(await scroll.getAttribute("aria-describedby"),geometry.overflow?await hint.getAttribute("id"):null);
    await page.keyboard.press("Tab");assert.ok(await page.locator("#after").evaluate(el=>el===document.activeElement));
    assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
   }finally{await page.close();}
  }
  assert.ok(sawClipped&&sawFit,"exercise both actual overflow and fitted table");
 });
}
