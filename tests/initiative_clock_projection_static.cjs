// Current passive clock-only renderer, detached lawful Text-like display fields.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test}=require('node:test');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),work=read('work.js'),ui=read('ui.js');
const cut=(source,a,b)=>{const i=source.indexOf(a),j=source.indexOf(b,i);assert.ok(i>=0&&j>i);return source.slice(i,j).replace('export function','function')};
const refresh=cut(work,'export function refreshWorkTimes(','export function visibleWorkRead('),splice=cut(ui,'export function spliceSelectedText(','// A nonmodal side panel');
function model(rows){
 const counts={queries:0,splice:0,whole:0};
 const clocks=rows.map(([label,ordinary],i)=>{const el={dataset:{initiativeUpdated:String(i+1)}};let value=label;
 const text=ordinary?{nodeType:3,nextSibling:null,get data(){return value},replaceData(offset,length,replacement){counts.splice++;value=value.slice(0,offset)+replacement+value.slice(offset+length);}}:null;
 Object.defineProperties(el,{firstChild:{get:()=>text},textContent:{get:()=>value,set(next){counts.whole++;value=next;}}});return el;});
 const document={getSelection(){counts.queries++;return null}},Node={TEXT_NODE:3},$=()=>({querySelectorAll:()=>clocks});
 const run=Function('$','document','Node',splice+'\n'+refresh+'\nreturn refreshWorkTimes')($,document,Node);
 return{counts,clocks,run:labels=>run(i=>labels[i-1])};
}
test('No changed current clock label: no Selection query or Text write',()=>{
 const m=model([['Just now',true],['59m ago',true]]);m.run(['Just now','59m ago']);assert.deepEqual(m.counts,{queries:0,splice:0,whole:0});
});
test('Changed ordinary clock batch samples once, retains exact Text, equal replay is quiet',()=>{
 const m=model([['Just now',true],['59m ago',true]]),nodes=m.clocks.map(e=>e.firstChild);m.run(['1m ago','1h ago']);m.run(['1m ago','1h ago']);
 assert.deepEqual(m.clocks.map(e=>e.textContent),['1m ago','1h ago']);assert.deepEqual(m.clocks.map(e=>e.firstChild),nodes);assert.deepEqual(m.counts,{queries:1,splice:2,whole:0});
});
test('Fallback-only malformed Text shape does not sample native Selection',()=>{
 const m=model([['Just now',false]]);m.run(['1m ago']);m.run(['1m ago']);assert.equal(m.clocks[0].textContent,'1m ago');assert.deepEqual(m.counts,{queries:0,splice:0,whole:1});
});
