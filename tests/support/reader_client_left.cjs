// Keep detached source snippets self-contained when a reader helper gains a dependency.
const assert=require("node:assert/strict");
module.exports=(ui,source)=>{
  assert.ok(typeof source==="string"&&source.length>0);
  if(!source.includes("readerClientLeft(")||source.includes("function readerClientLeft("))return source;
  const dependency=ui.match(/^function readerClientLeft\([^\n]*\)\{[\s\S]*?^\}/m)?.[0];
  assert.ok(dependency,"exact readerClientLeft source required");
  return source+"\n"+dependency;
};
