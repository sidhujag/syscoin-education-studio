// Model the exact passive viewer selection guard; no browser, runtime,
 // actual data or action. Native DOM behavior is qualified separately.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const app=fs.readFileSync(path.join(__dirname,"../portal/app.js"),"utf8");
const i=app.indexOf("function viewerSharedReadingGuard("),j=app.indexOf("// The public viewer rows",i);
const sharedStart=app.indexOf("function readingPassageGuard("),sharedEnd=app.indexOf("function drawBriefing(",sharedStart);
const source=(i<0?"function viewerSharedReadingGuard(){}":app.slice(i,j))+
 (sharedStart<0?"":app.slice(sharedStart,sharedEnd));
function fixture(backward,single=false){
 const text=data=>({data,get length(){return this.data.length}}),row=data=>{const n=text(data);return {n,contains:x=>x===n};};
 const a=row("First"),b=row("Middle"),c=row("Last"),other=row("Other"),outside=text("Outside"),body={},list={children:[a,b,c,other],contains(n){return n===this||this.children.some(row=>row===n||row.contains(n));}};
 const owner={contains:n=>n===owner||list.contains(n)},back={},externalInput={};
 const order=()=>list.children.map(row=>row.n);
 const range=(start=null,from=0,end=null,to=0)=>({startContainer:start,startOffset:from,endContainer:end,endOffset:to,
   get collapsed(){return this.startContainer===this.endContainer&&this.startOffset===this.endOffset||order().indexOf(this.startContainer)>order().indexOf(this.endContainer);},
   setStart(n,o){this.startContainer=n;this.startOffset=o;},setEnd(n,o){this.endContainer=n;this.endOffset=o;},
   intersectsNode(n){const nodes=order(),i=nodes.indexOf(n),first=nodes.indexOf(this.startContainer),last=nodes.indexOf(this.endContainer);return first>=0&&last>=first&&i>=first&&i<=last;}});
 const start=single?b.n:a.n,end=single?b.n:c.n;
 let anchor=backward?end:start,focus=backward?start:end,ao=backward?3:1,fo=backward?1:3,copy=single?"id":"irstMiddleLas";
 const selection={rangeCount:1,isCollapsed:false,clears:0,restores:0,get anchorNode(){return anchor},get focusNode(){return focus},get anchorOffset(){return ao},get focusOffset(){return fo},
  getRangeAt(){return backward?range(focus,fo,anchor,ao):range(anchor,ao,focus,fo)},
  toString(){return copy},removeAllRanges(){this.clears++;this.rangeCount=0;this.isCollapsed=true;copy="";anchor=focus=null;ao=fo=0;},
  setBaseAndExtent(a,o,f,p){this.restores++;anchor=a;focus=f;ao=o;fo=p;const r=this.getRangeAt();copy=order().filter(n=>r.intersectsNode(n)).map(n=>n.data.slice(n===r.startContainer?r.startOffset:0,n===r.endContainer?r.endOffset:n.length)).join("");this.isCollapsed=r.collapsed;this.rangeCount=1;}
 };
 const document={body,activeElement:owner,hasFocus:()=>true,getSelection:()=>selection,createRange:()=>range(),createTreeWalker(){const nodes=order();let i=0;return {nextNode:()=>nodes[i++]||null};}};
 const capture=Function("document","NodeFilter","$",source+";return viewerSharedReadingGuard;")(document,{SHOW_TEXT:4},id=>id==="shared-activity"?owner:back);
 const values=()=>[anchor,ao,focus,fo,copy];
 const original=values();
 return {selection,list,original,values,capture:()=>capture(list),
  shift(){list.children=[other,a,b,c];},
  moveSingle(){list.children=[b,a,c,other];},
  reorder(){list.children=[c,b,a,other];},
  edit(){b.n.data="Different";},
  replace(){list.children[1]=row("Middle");},
  collapse(nonempty=false){anchor=focus=list;ao=fo=0;selection.isCollapsed=true;copy=nonempty?"Unrelated":"";},
  newerLocal(){anchor=focus=other.n;ao=0;fo=3;copy="Oth";selection.isCollapsed=false;selection.rangeCount=1;},
  newerExternal(){anchor=focus=outside;ao=0;fo=3;copy="Out";selection.isCollapsed=false;selection.rangeCount=1;},
  focusExternal(){document.activeElement=externalInput;},
  focusBack(){document.activeElement=back;},
  bodyFocus(){document.activeElement=body;}
 };
}
for(const backward of [false,true])for(const mode of ["moved title","same passage shift","changed order","changed text","same words replacement","newer local","newer external","already outside","unrelated focus","local Back focus","native collapse nonempty"])test("Viewer Shared exact selected passage model "+backward+" "+mode,()=>{
 const f=fixture(backward,mode==="moved title"),s=f.selection;
 if(mode==="already outside")f.newerExternal();
 if(mode==="unrelated focus")f.focusExternal();
 if(mode==="local Back focus")f.focusBack();
 const afterMutation=f.capture();
 if(mode==="moved title"){f.moveSingle();f.collapse();}
 else if(mode==="changed order"){f.reorder();f.collapse(true);}
 else if(mode==="changed text")f.edit();
 else if(mode==="same words replacement")f.replace();
 else if(!["already outside","unrelated focus"].includes(mode))f.shift();
 const afterFocus=afterMutation?.();
 if(mode==="newer local")f.newerLocal();
 else if(mode==="newer external")f.newerExternal();
 else if(mode==="native collapse nonempty"){f.bodyFocus();f.collapse(true);}
 else if(mode==="same passage shift"||mode==="local Back focus")f.collapse();
 const later=f.values();afterFocus?.();
 if(["changed order","changed text","same words replacement"].includes(mode)){assert.equal(s.toString(),"");assert.equal(s.clears,1);assert.equal(s.restores,0);}
 else if(["newer local","newer external","already outside","unrelated focus"].includes(mode)){assert.deepEqual(f.values(),later);assert.equal(s.clears,0);assert.equal(s.restores,0);}
 else {assert.deepEqual(f.values(),f.original);assert.equal(s.isCollapsed,false);assert.equal(s.restores,1);}
});
