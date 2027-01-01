// Detached source-only status tree; no peer data, readers, requests or actions.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test}=require('node:test');
const get=name=>fs.readFileSync(path.join(__dirname,'../portal',name),'utf8');
const peers=get('peers.js'),ui=get('ui.js'),html=get('index.html');
const helper=ui.slice(ui.indexOf('export function showProgress('),ui.indexOf('function focusedPostControl(')).replace('export ','');
const call=peers.match(/showProgress\(status,"Loading peer work…","Still loading peer work…"[^;]*\);/)[0];
const markup=html.match(/<small id="peer-status" role="status"><\/small>/)[0];
assert.match(peers,/const box=\$\("peers"\),status=\$\("peer-status"\)/);
class Element{
  constructor(tag,cls='',text=''){this.tag=tag;this.className=cls;this.attrs={};this.children=[];this.isConnected=true;this.textContent=text;}
  setAttribute(k,v){this.attrs[k]=v;}
  replaceChildren(...nodes){this.children=nodes;}
  get firstChild(){return this.children[0];}
  set textContent(value){this.text=value;this.children=[];}
  get textContent(){return this.children.length?this.children.map(x=>x.textContent).join(''):this.text;}
}
const count=el=>Number(el.attrs.role==='status')+el.children.reduce((sum,child)=>sum+count(child),0);
test('Peer work loading uses its existing single live status',()=>{
  const status=new Element('small'),timers=[];
  status.setAttribute('role',markup.match(/role="([^"]+)"/)[1]);
  new Function('status','node','setTimeout',helper+'\n'+call)(status,(...args)=>new Element(...args),(fn,delay)=>{assert.equal(delay,2000);timers.push(fn);});
  assert.equal(timers.length,1);assert.equal(status.textContent,'Loading peer work…');assert.equal(count(status),1);
  timers[0]();assert.equal(status.textContent,'Still loading peer work…');assert.equal(status.firstChild.className,'still-loading');assert.equal(count(status),1);
  status.textContent='Could not load peer work.';timers[0]();assert.equal(status.textContent,'Could not load peer work.');assert.equal(count(status),1);
});
