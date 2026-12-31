// Pure display-only fictional labels; no portal import, app or actions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test}=require("node:test");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const mark=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarInitials"));
const visible=ui.slice(ui.indexOf("export const visibleName="),ui.indexOf("// Reserve complete rendered labels"));
const make=new Function("Intl",(mark+visible).replace(/^export /gm,"")+"\nreturn displayMark;");
const cases=[
 ["Writing","W"],["文章","文"],["ملاحظات","م"],["e\u0301criture","E\u0301"],["👩‍💻 Notes","👩‍💻"],["⠃Braille","⠃"],["ßchrift","SS"],
 [" Writing","W"],["\t\nWriting","W"],["\u2800Writing","W"],["\u200BWriting","W"],["\uFEFF\u2800Writing","W"],["\u0000Writing","W"],["\u2800\u2800⠃Reading","⠃"],["\u2800e\u0301criture","E\u0301"],["\u200B👩‍💻 Notes","👩‍💻"],["\u200Fملاحظات","م"],["\u200B\u200D文章","文"],["\uFE0FWriting","W"],
 ["",""],[" \t"," "],["\u2800\u2800","\u2800"],["\u200B\uFEFF","\u200B"],["\r\n","\r"],["\n\r","\n"],["\r\nWriting","W"],["\u0000","\u0000"]
];
// Native segmentation treats CRLF as one grapheme; fallback retains one codepoint.
for(const [mode,intl,combining,emoji,crlf] of [["grapheme",Intl,"E\u0301","👩‍💻","\r\n"],["codepoint",{},"E","👩","\r"]]){
 const displayMark=make(intl);
 for(const [name,expected] of cases)test(`${mode} mark ${JSON.stringify(name)}`,()=>assert.equal(displayMark(name),expected==="E\u0301"?combining:expected==="👩‍💻"?emoji:name==="\r\n"?crlf:expected));
}
