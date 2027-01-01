// Exact passive search field declarations; no app mount or search execution.
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const get=file=>fs.readFileSync(path.resolve(__dirname,'../portal',file),'utf8');
function visibleName(label,placeholder,scope){
  assert.ok(label.startsWith(placeholder+': '),`Accessible name "${label}" should begin with visible cue "${placeholder}"`);
  assert.equal(label.slice(placeholder.length+2),scope);
}
test('Rail search accessible name begins with its visible cue',()=>{
  const markup=get('index.html').match(/<input\b[^>]*\bid="rail-search"[^>]*>/g);
  assert.equal(markup.length,1);
  const attr=name=>markup[0].match(new RegExp('\\b'+name+'="([^"]+)"'))[1];
  assert.equal(attr('placeholder'),'Find chats');
  visibleName(attr('aria-label'),attr('placeholder'),'channels and people');
});
test('Workspace search accessible name begins with its visible cue',()=>{
  const source=get('participants.js');
  const declaration=source.match(/input\.type="search";input\.placeholder="([^"]+)";\s*input\.setAttribute\("aria-label","([^"]+)"\);/g);
  assert.equal(declaration.length,1);
  const [,placeholder,label]=declaration[0].match(/placeholder="([^"]+)";\s*input\.setAttribute\("aria-label","([^"]+)"/);
  assert.equal(placeholder,'Search workspace');
  visibleName(label,placeholder,'channels, members and tasks');
});
