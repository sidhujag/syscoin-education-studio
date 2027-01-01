// Passive authored search cue only; no application, group data or actions.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
test("Group search accessible name contains its visible cue and purpose",()=>{
 const html=fs.readFileSync(path.join(__dirname,"../portal/index.html"),"utf8");
 const fields=html.match(/<input\b[^>]*\bid="group-find"[^>]*>/g);
 assert.equal(fields?.length,1);
 const attr=name=>fields[0].match(new RegExp('\\b'+name+'="([^"]*)"'))?.[1];
 assert.equal(attr("type"),"search");
 assert.equal(attr("placeholder"),"Name, role or department");
 assert.match(attr("aria-label"),/^Find members\b/);
 assert.ok(attr("aria-label").toLowerCase().includes(attr("placeholder").toLowerCase()));
});
