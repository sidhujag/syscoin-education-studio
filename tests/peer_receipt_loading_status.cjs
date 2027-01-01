// Isolated passive receipt-reading status only. No app mount, data, requests,
// or actions; run the exact current source call and progress helper.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{test}=require('node:test');
const get=name=>fs.readFileSync(path.join(__dirname,'../portal',name),'utf8');
const peers=get('peers.js'),ui=get('ui.js'),html=get('index.html');
const helper=ui.slice(ui.indexOf('export function showProgress('),ui.indexOf('function focusedPostControl(')).replace('export ','');
const call=peers.match(/else (showProgress\(status,"Loading receipts…","Still loading receipts…"[^;]*\);)/)[1];
const markup=html.match(/<small id="uses-status" role="status"><\/small>/)[0];
assert.match(peers,/status=\$\("uses-status"\)/);
class Element{
  constructor(tag,cls='',text=''){this.tag=tag;this.className=cls;this.attrs={};this.children=[];this.isConnected=true;this.textContent=text;}
  setAttribute(k,v){this.attrs[k]=v;}
  replaceChildren(...nodes){for(const old of this.children)old.isConnected=false;this.children=nodes;}
  get firstChild(){return this.children[0];}
  set textContent(value){this.text=value;for(const old of this.children)old.isConnected=false;this.children=[];}
  get textContent(){return this.children.length?this.children.map(x=>x.textContent).join(''):this.text;}
}
const count=el=>Number(el.attrs.role==='status')+el.children.reduce((sum,child)=>sum+count(child),0);
test('Passive receipt loading uses the existing single live status through slow feedback and settlement',()=>{
  const status=new Element('small'),timers=[];
  status.setAttribute('role',markup.match(/role="([^"]+)"/)[1]);
  const show=new Function('status','node','setTimeout',helper+'\n'+call);
  const run=()=>show(status,(...args)=>new Element(...args),(fn,delay)=>{assert.equal(delay,2000);timers.push(fn);});
  run();assert.equal(timers.length,1);assert.equal(status.textContent,'Loading receipts…');assert.equal(count(status),1);
  timers[0]();assert.equal(status.textContent,'Still loading receipts…');assert.equal(status.firstChild.className,'still-loading');assert.equal(count(status),1);
  status.textContent='No receipts here yet.';timers[0]();assert.equal(status.textContent,'No receipts here yet.');assert.equal(count(status),1);
  run();status.textContent='Couldn’t load receipts. Refresh to try again.';timers[1]();assert.equal(status.textContent,'Couldn’t load receipts. Refresh to try again.');assert.equal(count(status),1);
});

test('Explicit receipt decision uses the existing single live status through slow feedback and settlement',()=>{
  const status=new Element('small'),timers=[];
  status.setAttribute('role',markup.match(/role="([^"]+)"/)[1]);
  const decisionCall=peers.match(/if\(decision\)(showProgress\(status,"Saving decision…","Still checking the decision…"[^;]*\);)/)[1];
  const show=new Function('status','node','setTimeout',helper+'\n'+decisionCall);
  const run=()=>show(status,(...args)=>new Element(...args),(fn,delay)=>{assert.equal(delay,2000);timers.push(fn);});
  run();assert.equal(timers.length,1);assert.equal(status.textContent,'Saving decision…');assert.equal(count(status),1);
  timers[0]();assert.equal(status.textContent,'Still checking the decision…');assert.equal(status.firstChild.className,'still-loading');assert.equal(count(status),1);
  status.textContent='Decision recorded. 1 receipt';timers[0]();assert.equal(status.textContent,'Decision recorded. 1 receipt');assert.equal(count(status),1);
  run();status.textContent='Refresh receipts to check the decision before trying again.';timers[1]();assert.equal(status.textContent,'Refresh receipts to check the decision before trying again.');assert.equal(count(status),1);
});
