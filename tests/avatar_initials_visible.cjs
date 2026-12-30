// Pure presentation of fictional strings; no identity lookup, DOM or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const helpers=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarHue")).replace(/^export /gm,"")+
  "\n"+ui.slice(ui.indexOf("export const visibleName="),ui.indexOf("// Reserve complete rendered labels")).replace(/^export /gm,"")+
  "\n"+ui.match(/^export const memberDisplayName=.*$/m)[0].replace("export ","");
const avatarCases=[
  ["\u2800\u2800Mira","MI"],["\u200b\u200bMira","MI"],["\u2800\u2800 Mira","MI"],
  ["\u200b \u2800 Mira","MI"],["\u200eMira","MI"],["Mira \u2800 Noor","MN"],
  ["Mira \u200b Noor","MN"],["\u2800 Mira Noor","MN"],["Mira \u2800","MI"],["🐱 \u2800","🐱"],
  ["Mira","MI"],["Mira Noor","MN"],[" Mira Noor ","MN"],["ßa","SS"],
  ["漢字","漢字"],["ميرا نور","من"],["",""],["   ",""],
  ["\u2800\u2800","\u2800\u2800"],["\u2800\u200b","\u2800\u200b"],["\u2800 \u200b","\u2800\u200b"]
];
for(const fallback of [false,true])test("Visible avatar initials preserve ordinary and all-blank behavior; fallback="+fallback,()=>{
  const {avatarInitials,displayMark}=Function("Intl",helpers+";return {avatarInitials,displayMark}")(fallback?{}:Intl);
  for(const [name,expected] of avatarCases)assert.equal(avatarInitials(name),expected,JSON.stringify(name));
  for(const [name,expected] of [
    ["  École","É"],["\u2800\u2800Mira","M"],["\u200b\u200bMira","M"],["ß","SS"],["漢字","漢"],
    ["\u2800\u2800","\u2800"],["",""]
  ])assert.equal(displayMark(name),expected,JSON.stringify(name));
  for(const label of ["♥️","©️","♥︎","✈️","☀️","漢\u{E0100}"]){
    assert.equal(avatarInitials(label),label);
    assert.equal(avatarInitials("\u2800"+label),label);
  }
  if(fallback){
    assert.equal(avatarInitials("♥\u200b\ufe0fMira"),"♥M");
    assert.equal(avatarInitials("♥\u2800\ufe0fMira"),"♥M");
    assert.equal(avatarInitials("\ufe0f♥Mira"),"♥M");
    assert.equal(avatarInitials("♥️ Mira"),"♥M");
    assert.equal(avatarInitials("♥️Mira"),"♥️");
    assert.equal(displayMark("♥️"),"♥");
    assert.equal(displayMark("\ufe0f♥️"),"♥");
  }
  assert.equal(avatarInitials("E\u0301cole"),fallback?"E\u0301":"E\u0301C");
  assert.equal(avatarInitials("👩‍💻 Studio"),fallback?"👩S":"👩‍💻S");
});
