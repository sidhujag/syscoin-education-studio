const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");

const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name+".js"),"utf8");
const source=read("thread-files"),mediaSource=read("media"),ui=read("ui");
function take(text,start,end){
  const a=text.indexOf(start),b=text.indexOf(end,a+start.length);
  assert.ok(a>=0&&b>a,start);
  return text.slice(a,b);
}
const linkLabels=take(source,"function linkLabelChanges(","function button(");
const labels=take(ui,"export const visibleName=","// Keep readable schema keys")
  .replace("export const visibleName=","const visibleName=")
  .replace("export function identitySuffixes(","function identitySuffixes(");
const line=ui.match(/^export const line=.*$/m)[0].replace("export const line=","const line=");
const render=source.slice(source.indexOf("  function render(items){"),source.indexOf("  async function load(path,"));
const constants=source.match(/^const endings=.*$/m)[0]+source.match(/^const positive=.*$/m)[0];
const validation=mediaSource.slice(mediaSource.indexOf("const chunk="),mediaSource.indexOf("const normalize="))+
  mediaSource.slice(mediaSource.indexOf("export function validMedia("),mediaSource.indexOf("export function mediaViewer(")).replace("export ","");
assert.ok(render.includes("rows.size===entries.size")&&render.includes("if(entries.has(id))return;"));
const validMedia=Function(validation+"return validMedia;")();

function fixture(category="media",Intl=globalThis.Intl){
  // Model only the render subtree. No media decoding, requests, actions,
  // layout, focus or browser state is exercised by this pure source fixture.
  const changes={insert:0,remove:0,frame:0,anchor:0};
  class Element{
    constructor(text=""){this.textContent=text;this.children=[];this.dataset={};}
    get firstElementChild(){return this.children[0];}
    append(...nodes){for(const n of nodes){n.parent=this;this.children.push(n);}}
    insertBefore(row,before){
      if(row.parent)row.remove();
      const index=before?this.children.indexOf(before):this.children.length;
      this.children.splice(index,0,row);row.parent=this;changes.insert++;
    }
    remove(){if(this.parent){const children=this.parent.children;children.splice(children.indexOf(this),1);this.parent=null;changes.remove++;}}
    contains(n){return n===this||this.children.some(child=>child.contains(n));}
  }
  const list=new Element(),node=(_tag,_cls,value)=>new Element(value),button=(_cls,value)=>new Element(value);
  const viewer={render(){changes.frame++;const frame=new Element();
    frame.setOpenLabel=(value,name)=>{
      if(name!==undefined)frame.filename=name;
      frame.ariaLabel=value;
    };
    frame.release=()=>{};frame.original=()=>{throw Error("No media reads in a pure fixture");};return frame;}};
  const save=(_title,_name,_original)=>new Element(),workFile=row=>row.append(new Element());
  const args={Intl,list,node,button,viewer,save,workFile,validMedia,category,name:id=>id,request:null,jump:null,
    rememberReaderScroll(){},entryControl:()=>false,document:{activeElement:null},readingAnchor:()=>{changes.anchor++;return null;}};
  const run=Function(...Object.keys(args),constants+";\n"+line+"\n"+labels+"\n"+linkLabels+"\nlet entries=new Map();\n"+render+"\nreturn render;")(...Object.values(args));
  return {run,list,changes};
}
const now=Date.UTC(2026,10,2,3,4)/1000;
const media=(n=16,count=4)=>Array.from({length:n},(_,i)=>({id:i+1,member_id:i%2?"owner":"Reader",created_at:now-86400*i,
  media:Array.from({length:count},(_,j)=>({id:i+"-"+j,mime:["image/jpeg","image/png","image/webp","image/gif"][j],size:1024*(j+1)}))}));
const label=at=>new Date(at*1000).toLocaleDateString([],{day:"numeric",month:"short"});
function visible(f){
  return f.list.children.map(row=>[row.dataset.event,row.mediaName?.day,row.mediaName?.filename,row.mediaName?.back.textContent,row.mediaName?.back.ariaLabel]);
}
test("Media shelf prepares one day formatter only for new visible cards",()=>{
  let constructors=0,native=0;
  const Original=Intl.DateTimeFormat,old=Date.prototype.toLocaleDateString;
  const f=fixture("media",{DateTimeFormat:function(...args){constructors++;return new Original(...args);}});
  const items=media();
  const expected=items.flatMap(item=>item.media.map(()=>label(item.created_at)));
  Date.prototype.toLocaleDateString=function(...args){native++;return old.apply(this,args);};
  try{
    f.run(items);
    assert.deepEqual([constructors,native],[1,0]);assert.equal(f.list.children.length,64);
    for(const row of f.list.children){
      const {open,filename}=row.mediaName;
      assert.equal(row.firstElementChild.filename,filename);
      assert.equal(row.firstElementChild.ariaLabel,open+" · "+filename);
    }
    assert.deepEqual(visible(f).map(row=>row[1]),expected);
    const rows=[...f.list.children],before={...f.changes},shown=visible(f);
    f.run(items.map(item=>({...item,media:item.media.map(file=>({...file}))})));
    assert.deepEqual([constructors,native],[1,0]);assert.deepEqual(f.changes,before);
    assert.ok(f.list.children.every((row,i)=>row===rows[i]));assert.deepEqual(visible(f),shown);
    // One newly visible media card uses one fresh formatter; old cards keep identity.
    const changed=items.map((item,i)=>i?item:{...item,media:[...item.media.slice(0,3),{...item.media[3],id:"replacement"}]});
    f.run(changed);assert.deepEqual([constructors,native],[2,0]);
    assert.equal(f.changes.frame,before.frame+1);assert.ok(f.list.children.every((row,i)=>i===3||row===rows[i]));
    // No card and a wholly invalid date never construct a formatter.
    const empty=fixture("media",{DateTimeFormat:function(...args){constructors++;return new Original(...args);}});
    empty.run([]);empty.run([{...items[0],media:[{id:"bad",mime:"image/png",size:0}]}]);
    assert.deepEqual([constructors,native],[2,0]);
    empty.run([{...items[0],created_at:8640000000001,media:[items[0].media[0]]}]);
    assert.deepEqual([constructors,native],[2,1]);
    assert.equal(empty.list.children[0].mediaName.day,"Invalid Date");
    const files=fixture("files",{DateTimeFormat:function(...args){constructors++;return new Original(...args);}});
    files.run([{...items[0],work:{id:1,version:1,title:"Fictional file"}}]);
    assert.deepEqual([constructors,native],[2,1]);assert.equal(files.list.children.length,1);
  }finally{Date.prototype.toLocaleDateString=old;}
});
test("Media day labels retain native locale, DST, local date and invalid values",()=>{
  const prior=process.env.TZ;
  try{
    for(const zone of ["UTC","America/New_York","Pacific/Auckland","Asia/Kathmandu"]){
      process.env.TZ=zone;
      const dates=[Date.UTC(2026,2,8,4,59),Date.UTC(2026,2,8,7,1),Date.UTC(2026,10,1,4,59),
        Date.UTC(2026,10,1,6,1),Date.UTC(2026,3,5,1,59),Date.UTC(2026,8,27,2,1)].map(v=>v/1000);
      dates.push(0,-1,8640000000001,-8640000000001);
      const items=media(dates.length,2).map((row,i)=>({...row,created_at:dates[i]})),f=fixture();
      f.run(items);
      assert.deepEqual(visible(f).map(row=>row[1]),dates.flatMap(at=>[label(at),label(at)]),zone);
    }
  }finally{if(prior==null)delete process.env.TZ;else process.env.TZ=prior;}
});
