// Offline static chooser title rendering; no app mount, catalog request or action.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {test,before,after}=require('node:test');
const {chromium}=require('playwright-core');
const portal=path.join(__dirname,'../portal');
const css=['style.css','apps-shell.css'].map(file=>fs.readFileSync(path.join(portal,file),'utf8')).join('\n');
const names=['Developer Documentation Quality Review — English','Developer Documentation Quality Review — Spanish',
  'DocumentationReviewWorkspaceWithAnUnbrokenDescriptiveName','Notes'];
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const width of [320,568,1180])for(const scale of [1,2])for(const forcedColors of ['none','active'])
test(`Chooser full app titles ${width}px, ${scale}x, ${forcedColors}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:'block',hasTouch:true,forcedColors});
  t.after(()=>page.close());const requests=[];await page.route('**/*',route=>{requests.push(route.request().url());return route.abort();});
  await page.setContent(`<!doctype html><html lang="en"><meta name="viewport" content="width=device-width, initial-scale=1"><style>${css}</style><dialog class="apps-chooser"><input type="search" aria-label="Find an app"><div class="apps-found"></div><button type="button" class="apps-browse">Browse apps</button><button type="button" class="apps-shared">Shared in this chat</button></dialog></html>`);
  const result=await page.evaluate(({names,scale})=>{
    const menu=document.querySelector('dialog'),list=menu.querySelector('.apps-found');
    // Copy just the current chooser's inert row markup. Opaque IDs do not supply
    // a human-readable distinction between the two similar display names.
    for(const [index,name] of names.entries()){
      const row=document.createElement('button');row.type='button';row.className='apps-result';
      row.title=name+' · Fictional provider · app-'+index;
      const mark=document.createElement('span');mark.className='apps-letter';mark.setAttribute('aria-hidden','true');mark.textContent=name[0];
      const title=document.createElement('strong');title.textContent=name;
      const source=document.createElement('small');source.textContent='Fictional provider · app-'+index;
      row.append(mark,title,source);list.append(row);
    }
    menu.showModal();menu.style.left='8px';menu.style.top='8px';
    const all=[...menu.querySelectorAll('*')],sizes=all.map(n=>parseFloat(getComputedStyle(n).fontSize));
    if(scale!==1)all.forEach((node,i)=>node.style.setProperty('font-size',sizes[i]*scale+'px','important'));
    const rows=[...list.querySelectorAll('strong')].map(el=>{
      const box=el.getBoundingClientRect(),range=document.createRange();range.selectNodeContents(el);
      const rects=[...range.getClientRects()].filter(r=>r.width&&r.height);
      return {name:el.textContent,full:rects.every(r=>r.left>=box.left-.5&&r.right<=box.right+.5&&r.top>=box.top-.5&&r.bottom<=box.bottom+.5),
        horizontal:el.scrollWidth<=el.clientWidth+1,lines:rects.length};
    });
    return {rows,menuHorizontal:menu.scrollWidth<=menu.clientWidth+1,listHorizontal:list.scrollWidth<=list.clientWidth+1};
  },{names,scale});
  assert.deepEqual(result.rows.map(r=>r.name),names);
  for(const row of result.rows)assert.ok(row.lines>0&&row.full&&row.horizontal,JSON.stringify(row));
  assert.equal(result.rows.at(-1).lines,1,'A short name still uses one line');
  assert.ok(result.menuHorizontal&&result.listHorizontal,JSON.stringify(result));
  // No request or activation; the list itself retains native keyboard focus.
  const last=page.getByRole('button',{name:/Notes/});await last.focus();
  assert.ok(await last.evaluate(el=>document.activeElement===el));
  assert.deepEqual(requests,[]);
});
