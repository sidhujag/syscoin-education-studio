const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test}=require('node:test');
const read=name=>fs.readFileSync(path.join(__dirname,'../portal',name+'.js'),'utf8'),source=read('learning'),ui=read('ui');
const helper=ui.slice(ui.indexOf('export function showProgress('),ui.indexOf('function focusedPostControl(')).replace('export ','');
const outer=source.match(/message\.setAttribute\("role","status"\);/)[0];
const caller=source.match(/const slow=access\?[\s\S]*?controls\(\);if\(!progress\)showProgress\(message,"Loading…",slow[^;]*\);/)[0];
const parked=source.match(/showProgress\(message,initial,slow,\{announce:false\}\);/)[0];
class Element {
  constructor(tag,cls='',text=''){this.tag=tag;this.className=cls;this.children=[];this.attrs={};this.isConnected=true;this.textContent=text;}
  setAttribute(k,v){this.attrs[k]=v;}
  replaceChildren(...children){this.children=children;}
  get firstChild(){return this.children[0];}
  set textContent(value){this.text=value;this.children=[];}
  get textContent(){return this.children.length?this.children.map(x=>x.textContent).join(''):this.text;}
}
const count=el=>Number(el.attrs.role==='status')+el.children.reduce((sum,child)=>sum+count(child),0);
const create=new Function('message','access','action','movingPage','node','setTimeout',helper+'\n'+outer+'\nconst controls=()=>{};const actionProgress=(action,reading,initial,slow)=>{'+parked+';return {}};'+caller);
for(const [name,access,action,moving] of [['initial experiments',false,null,false],['experiment refresh',false,{},false],['initial access',true,null,false],['parked access refresh',true,{},false],['parked experiment page',false,{},true]])test('Learning single live status · '+name,()=>{
  const message=new Element('p','learn-message'),timers=[];
  create(message,access,action,moving,(...args)=>new Element(...args),(fn,delay)=>{assert.equal(delay,2000);timers.push(fn);});
  assert.equal(timers.length,1);assert.equal(message.textContent,'Loading…');assert.equal(count(message),1);
  timers[0]();assert.equal(message.textContent,access?'Still loading access…':'Still loading experiments…');assert.equal(count(message),1);
  message.textContent='Could not refresh. Check your connection and try again.';timers[0]();
  assert.equal(message.textContent,'Could not refresh. Check your connection and try again.');assert.equal(count(message),1);
});
