// Pure fictional Calendar label projection. No Calendar connector or reads.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{spawnSync}=require("node:child_process");
const read=name=>fs.readFileSync(path.join(__dirname,"..",name),"utf8");
const ui=read("portal/ui.js"),app=read("portal/app.js");
const visible=ui.match(/^export const visibleName=[\s\S]*?;$/m)?.[0]?.replace(/^export /,"");
const authored=ui.match(/^export const authoredDisplayName=.*;$/m)?.[0]?.replace(/^export /,"");
const definition=name=>app.match(new RegExp(`^function ${name}\\([^\\n]*\\)\\{[\\s\\S]*?^\\}`,"m"))?.[0];
const parts=[visible,authored,definition("invitationTime"),definition("meetHealth"),definition("invitationDetails")];
assert.ok(parts.every(Boolean),"actual shared visibility and Calendar display definitions");
const details=Function(parts.join("\n")+"\nreturn invitationDetails;")();
const start="2030-01-01T12:00:00Z",end="2030-01-01T13:00:00Z",stamp=()=>"Jan 1, noon";
const projected=title=>details({state:"checked",invitations:[{title,start,end}]},0,stamp,false);
const expected=title=>["Calendar · Jan 1, noon · "+title,"Meet connector status unavailable."];

test("Calendar display falls back for invisible labels accepted by the actual backend title filter",()=>{
  // Compile only the pure display_title definition, not the Calendar module
  // or any of its other functions. These are literal fictional strings.
  const input=["\u3164","\uffa0","\u115f","\u1160","\u3164\u3164","Agenda","회의","\u115fAgenda\u1160","\u200b","  "];
  const python=`import ast, json, re, sys, unicodedata
from pathlib import Path
source=ast.parse(Path(sys.argv[1]).read_text(encoding="utf-8"))
fn=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=="display_title")
ns={"re":re,"normalize":unicodedata.normalize}
exec(compile(ast.Module(body=[fn],type_ignores=[]),"<fictional display title>","exec"),ns)
print(json.dumps([ns["display_title"](x,"Invitation") for x in json.load(sys.stdin)]))`;
  const result=spawnSync(process.env.PYTHON||"python3",["-c",python,path.join(__dirname,"../studio/cloud_invitation_reader.py")],{
    input:JSON.stringify(input),encoding:"utf8"
  });
  assert.equal(result.status,0,result.stderr||String(result.error||""));
  const accepted=JSON.parse(result.stdout);
  assert.deepEqual(accepted,["\u1160","\u1160","\u115f","\u1160","\u1160\u1160","Agenda","회의","\u115fAgenda\u1160","Invitation","Invitation"]);
  const labels=["Invitation","Invitation","Invitation","Invitation","Invitation",...accepted.slice(5)];
  assert.deepEqual(accepted.map(projected),labels.map(expected));
});

test("Calendar title visibility guard keeps visible authored bytes and existing URL filtering",()=>{
  const cases=[
    ["", "Invitation"],["  ","Invitation"],[null,"Invitation"],[7,"Invitation"],
    ["\u200b","Invitation"],["\u2800","Invitation"],["\u115f\u1160","Invitation"],
    ["  Agenda  ","Agenda"],[" \u115fAgenda\u1160 ","\u115fAgenda\u1160"],
    ["회의","회의"],["é e\u0301","é e\u0301"],["Agenda – noon","Agenda – noon"],
    ["Agenda https://example.test","Invitation"],["Agenda HTTP://example.test","Invitation"],
    ["www.example.test","Invitation"],["meet.google.com","Invitation"],["person@example.test","Invitation"]
  ];
  for(const [title,label] of cases)assert.deepEqual(projected(title),expected(label),JSON.stringify(title));
  assert.deepEqual(details({state:"unavailable"},0,stamp,false),["Calendar unavailable.",""]);
  assert.deepEqual(details({state:"checked",invitations:[]},0,stamp,false),["Calendar · No eligible invitations.",""]);
});
