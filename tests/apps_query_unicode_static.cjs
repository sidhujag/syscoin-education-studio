// Exact frontend query projection and public lexical ranking, fictional rows only.
const {test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),{spawnSync}=require("node:child_process");
const root=path.resolve(__dirname,".."),read=name=>fs.readFileSync(path.join(root,"portal",name),"utf8");
const source=process.env.STUDIO_APPS_PARENT?fs.readFileSync(process.env.STUDIO_APPS_PARENT,"utf8"):read("apps.js"),shell=process.env.STUDIO_APPS_SHELL_PARENT?fs.readFileSync(process.env.STUDIO_APPS_SHELL_PARENT,"utf8"):read("apps-shell.js"),ui=read("ui.js");
const take=(s,a,b)=>{const i=s.indexOf(a),j=s.indexOf(b,i);assert.ok(i>=0&&j>i);return s.slice(i,j);};
const helper=take(ui,"export function trimUnicodeWhitespace(","\n}").replace("export ","")+"\n}";
const queryError=take(source,"export function appQueryError(","\n}").replace("export ","")+"\n}";
const findKinds=take(source,"const findKinds=","const findLabel=");
const browse=take(source,"  function browse(v,token)","    function item(hit)");
const find=take(browse,"    function find(query,filter,cursor)","    async function read(cursor)");
const browseRead=take(browse,"    async function read(cursor)","\n    }")+"\n    }";
const submit=source.match(/^    const submitKey=.*;$/m)?.[0],local=source.match(/^    const filterText=.*;$/m)?.[0];
const chooserBody=take(shell,"    async function find(){","    let serial=0;");
const chooser=take(chooserBody,"      const raw=","      if(error)") + take(chooserBody,"      const query=trimUnicodeWhitespace(raw);","      const valid=");
assert.ok(submit&&local&&shell.includes("const page=await panel.catalog({query});"));
const project=Function("v",`${helper}\n${submit}\n${local}\nreturn {key:submitKey(),local:filterText()};`);
const choose=Function("search",`${helper}\n${queryError}\nlet serial=0;${chooser}\nreturn {query,error,turn};`);
const make=Function("v","initialDiscovery","catalogHook",`${helper}\n${queryError}\n${findKinds}\nconst options=["enabled","pinned","subscribed"],authorKinds=["method","tool","note"],token=1,calls=[];let discovery=initialDiscovery;const live=()=>true,findLabel=k=>k;
const host={owner:true,api:async request=>{calls.push(request);return {items:[],next:null};}};
const catalog=async request=>{calls.push({action:"catalog",...request});return catalogHook?catalogHook(()=>{discovery=true}):{items:[],next:null};};
${find}\n${browseRead}\nreturn {read,calls};`);
const lexical=String.raw`import json,sys
from studio.app_discovery import search
rows=[{'id':'ordinary','name':'Review','description':'Fictional ordinary label'},{'id':'marked','name':'\ufeffReview','description':'Fictional marked label'}]
print(json.dumps([[r['id'] for r in search(rows,q)['items']] for q in json.load(sys.stdin)]))`;
function ranking(queries){const r=spawnSync(process.env.PYTHON||"python3",["-c",lexical],{cwd:root,input:JSON.stringify(queries),encoding:"utf8"});assert.equal(r.status,0,r.stderr);return JSON.parse(r.stdout);}
test("Apps exact query normalization retains FEFF and trims Python whitespace",async()=>{
 const rows=[["Review","Review"],["\ufeffReview","\ufeffReview"],[" \ufeffReview\u0085","\ufeffReview"],["\u0085Review\u0085","Review"],["\ufeff","\ufeff"],["\u0085",""]];
 const actual=[];
 for(const [raw,query] of rows){
  const v={kind:"directory",query:raw,filter:"all",pages:1},wire=make(v,true);await wire.read(0);
  assert.equal(wire.calls.length,1);assert.equal(wire.calls[0].query,query);assert.equal(wire.calls[0].action,query?"discover":"catalog");
  assert.equal(v.query,raw);assert.equal(JSON.parse(project(v).key)[2],query);assert.equal(project(v).local,query.toLocaleLowerCase());
  assert.deepEqual(choose({value:raw}),{query,error:"",turn:1});actual.push(wire.calls[0].query);
  const author=make({...v,author:"fictional"},true);await author.read(4);assert.deepEqual(author.calls,[{action:"discover",query,cursor:4,author:"fictional",kinds:["method","tool","note"]}]);
 }
 assert.deepEqual(ranking(actual),[["ordinary","marked"],["marked","ordinary"],["marked","ordinary"],["ordinary","marked"],["marked"],["ordinary","marked"]]);
 const astral=String.fromCodePoint(0x20000).repeat(160);
 assert.equal(choose({value:astral}).error,"");assert.equal(choose({value:"\ufeff"+astral}).error,"Use up to 160 characters.");
 assert.equal(choose({value:"\u0085"+astral+"\u0085"}).error,"Use up to 160 characters.");
 assert.equal(choose({value:"\x0bReview"}).error,"Use plain text for search.");
});
test("An older catalogue read cannot start discovery for a different exact FEFF query",async()=>{
 const v={kind:"directory",query:"\ufeffReview",filter:"all"},gate=Promise.withResolvers();
 const wire=make(v,false,async discovered=>{discovered();await gate.promise;return {items:[],next:null};});
 const pending=wire.read(0);v.query="Review";gate.resolve();await pending;
 assert.deepEqual(wire.calls,[{action:"catalog",cursor:0,query:"\ufeffReview",filter:"all"}]);
 const same={kind:"directory",query:"\u0085Review",filter:"all"},again=Promise.withResolvers(),valid=make(same,false,async discovered=>{discovered();await again.promise;return {items:[],next:null};});
 const samePending=valid.read(0);same.query="Review";again.resolve();await samePending;
 assert.deepEqual(valid.calls,[{action:"catalog",cursor:0,query:"Review",filter:"all"},{action:"discover",query:"Review",cursor:0}]);
 for(const raw of ["\x0bReview","Review\x0c"," ".repeat(160)+"Review"]){
  const invalid={kind:"directory",query:"Review",filter:"all"},deferred=Promise.withResolvers(),wire=make(invalid,false,async discovered=>{discovered();await deferred.promise;return {items:[],next:null};});
  const request=wire.read(0);invalid.query=raw;assert.notEqual(choose({value:raw}).error,"");deferred.resolve();await request;
  assert.deepEqual(wire.calls,[{action:"catalog",cursor:0,query:"Review",filter:"all"}]);
 }
});
