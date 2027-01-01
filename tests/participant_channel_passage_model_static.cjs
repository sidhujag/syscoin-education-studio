const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test}=require("node:test");
const root=path.join(__dirname,"../portal"),source=fs.readFileSync(path.join(root,process.env.STUDIO_PARTICIPANT_SOURCE||"participants.js"),"utf8");
const ui=import("data:text/javascript;base64,"+Buffer.from(fs.readFileSync(path.join(root,"ui.js"),"utf8")).toString("base64"));
function extract(name){const a=source.indexOf("  function "+name+"("),b=source.indexOf("\n  }",a);assert.ok(a>=0&&b>a,name);return source.slice(a,b+4);}
function passageFixture(backward,activeKind){
 const row=id=>{const n={data:"Public reading "+id};n.length=n.data.length;return {id,n,dataset:{anchor:"channel:"+id},matches:q=>q===".ph-nav[data-anchor]",contains:x=>x===n,
   get previousElementSibling(){return pane.children[pane.children.indexOf(this)-1]||null;},
   get nextElementSibling(){return pane.children[pane.children.indexOf(this)+1]||null;}};};
 const rows=[34,33,32,31,30,29].map(row),by=id=>rows.find(r=>r.id===id),body={},search={selectionStart:2,selectionEnd:5,selectionDirection:"backward"},heading={},close={},outside={},outsideText={data:"Outside",length:7};
 const pane={children:[...rows],matches:q=>q===".ph-list",contains(n){return n===this||this.children.some(r=>r===n||r.contains(n));}},owner={contains:n=>[search,heading,close].includes(n)||pane.contains(n)};pane.parentElement=owner;
 const active=activeKind==="search"?search:activeKind==="heading"?heading:activeKind==="close"?close:activeKind==="external"?outside:by(34);
 const order=()=>pane.children.map(r=>r.n),range=(start,from,end,to)=>({startContainer:start,startOffset:from,endContainer:end,endOffset:to,
  get collapsed(){return this.startContainer===this.endContainer&&this.startOffset===this.endOffset;},
  setStart(n,o){this.startContainer=n;this.startOffset=o;},setEnd(n,o){this.endContainer=n;this.endOffset=o;},
  intersectsNode(n){const list=order(),i=list.indexOf(n),a=list.indexOf(this.startContainer),b=list.indexOf(this.endContainer);return i>=0&&a>=0&&b>=a&&i>=a&&i<=b;}});
 const copyOf=r=>order().filter(n=>r.intersectsNode(n)).map(n=>n.data.slice(n===r.startContainer?r.startOffset:0,n===r.endContainer?r.endOffset:n.length)).join("\n");
 const original=range(by(31).n,0,by(31).n,by(31).n.length);let initial=original;
 const s={rangeCount:1,isCollapsed:false,clears:0,restores:0,range:initial,copy:copyOf(initial),
  getRangeAt(){return this.range;},toString(){return this.copy;},removeAllRanges(){this.clears++;this.rangeCount=0;this.isCollapsed=true;this.copy="";},
  setBaseAndExtent(a,ao,f,fo){this.restores++;this.anchorNode=a;this.anchorOffset=ao;this.focusNode=f;this.focusOffset=fo;const list=order(),reverse=list.indexOf(a)>list.indexOf(f)||a===f&&ao>fo;
   this.range=reverse?range(f,fo,a,ao):range(a,ao,f,fo);this.copy=copyOf(this.range);this.rangeCount=1;this.isCollapsed=this.range.collapsed;}};
 const reset=(a,b,from=0,to=b.length)=>{initial=range(a,from,b,to);Object.assign(s,{range:initial,copy:copyOf(initial),rangeCount:1,isCollapsed:false,anchorNode:backward?b:a,anchorOffset:backward?to:from,focusNode:backward?a:b,focusOffset:backward?from:to});};reset(by(31).n,by(31).n);
 const document={activeElement:active,body,hasFocus:()=>true,getSelection:()=>s,createRange:()=>range(null,0,null,0),
  createTreeWalker(item){let once=false;return {nextNode(){if(once)return null;once=true;return item.n;}};}};
 const uiSource=fs.readFileSync(path.join(root,"ui.js"),"utf8"),selectedStart=uiSource.indexOf("export function selectedChildRange("),selectedEnd=uiSource.indexOf("// A surviving focused control",selectedStart);
 const selectionSource=uiSource.slice(selectedStart,selectedEnd).replace("export ",""),guard=source.match(/^function preserveTaskSelection\(pane,rows\)\{[\s\S]*?^\}/m)[0];
 const capture=Function("document","NodeFilter",selectionSource+guard+";return preserveTaskSelection;")(document,{SHOW_TEXT:4});
 return {pane,owner,document,s,by,row,search,close,heading,outside,outsideText,reset,capture,move(){pane.children=[by(31),...rows.filter(r=>r.id!==31)];},
  corrupt(){s.anchorNode=s.focusNode=by(34).n;s.anchorOffset=s.focusOffset=0;s.isCollapsed=true;s.copy="Public reading 34";s.range=range(by(34).n,0,by(34).n,0);},
  drift(){s.isCollapsed=true;s.copy="Public reading 34";},newerOutside(){s.anchorNode=s.focusNode=outsideText;s.anchorOffset=0;s.focusOffset=7;s.copy="Outside";s.isCollapsed=false;document.activeElement=outside;}};
}

for(const backward of [false,true])for(const mode of ["changed interior","removed interior","unaffected sibling","zero end same key","same-row changed","external focus"])test("Exact local channel passage model "+backward+" "+mode,()=>{
 const x=passageFixture(backward,mode==="external focus"?"external":"search"),s=x.s;
 if(mode==="same-row changed")x.reset(x.by(31).n,x.by(31).n);
 else x.reset(x.by(33).n,x.by(31).n,0,mode==="zero end same key"?0:x.by(31).n.length);
 const before={copy:s.copy,anchor:s.anchorNode,focus:s.focusNode,a:s.anchorOffset,f:s.focusOffset};
 const id=mode==="unaffected sibling"?29:mode==="zero end same key"||mode==="same-row changed"?31:32,old=x.by(id),fresh=x.row(id);fresh.n.data="Changed channel caption "+id;fresh.n.length=fresh.n.data.length;
 const next=mode==="removed interior"?x.pane.children.filter(r=>r!==old):x.pane.children.map(r=>r===old?fresh:r);
 const restore=x.capture(x.pane,next);x.pane.children=next;
 if(mode==="changed interior")s.copy=before.copy.replace("Public reading 32",fresh.n.data);
 if(mode==="removed interior")s.copy=before.copy.replace("Public reading 32\n","");
 if(mode==="same-row changed")x.corrupt();
 if(mode==="zero end same key")x.corrupt();
 restore?.();
 if(mode==="changed interior"||mode==="removed interior"||mode==="same-row changed")assert.equal(s.copy,"");
 else if(mode==="zero end same key"){assert.equal(s.copy,before.copy);assert.equal(s.focusNode,backward?x.by(33).n:fresh.n);assert.equal(s.anchorNode,backward?fresh.n:x.by(33).n);}
 else if(mode==="unaffected sibling")assert.deepEqual([s.copy,s.anchorNode,s.focusNode,s.anchorOffset,s.focusOffset],[before.copy,before.anchor,before.focus,before.a,before.f]);
 else assert.equal(s.copy,before.copy);
});

for(const backward of [false,true])for(const mode of ["zero start removed","zero end removed","zero end removed no adjacent"])test("Exact channel zero removed model "+backward+" "+mode,()=>{
 const x=passageFixture(backward,"search"),s=x.s;
 const start=mode==="zero end removed no adjacent"?x.by(31).n:x.by(33).n,end=mode==="zero end removed no adjacent"?x.by(29).n:x.by(31).n;
 x.reset(start,end,mode==="zero start removed"?start.length:0,mode==="zero start removed"?end.length:0);
 const copy=s.copy,retired=mode==="zero start removed"?33:mode==="zero end removed"?31:29;
 const next=x.pane.children.filter(r=>r!==x.by(retired)),restore=x.capture(x.pane,next);x.pane.children=next;x.corrupt();restore?.();
 if(mode==="zero end removed no adjacent"){assert.equal(s.copy,"");return;}
 assert.equal(s.copy,copy);assert.equal(s.isCollapsed,false);
 const a=mode==="zero start removed"?x.by(34).n:start,f=mode==="zero start removed"?end:x.by(30).n;
 assert.equal(s.anchorNode,backward?f:a);assert.equal(s.focusNode,backward?a:f);
});
