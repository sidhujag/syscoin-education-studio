const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const {headers}=require("../../vercel.json");

// Playwright's WebKit screenshotter synchronizes paint by briefly adding
// this empty stylesheet. Only the synthetic raster page needs its exact hash.
const syncStyle=createHash("sha256").update("body {}").digest("base64");
function portalHeaders(pathname,{engine,rasterScreenshot=false}={}){
  const rules=headers.filter(rule=>new RegExp("^"+rule.source+"$").test(pathname));
  const result=Object.fromEntries(rules.flatMap(rule=>rule.headers.map(h=>[h.key,h.value])));
  if(rasterScreenshot&&engine==="webkit"&&(pathname==="/"||pathname==="/index.html")){
    const csp=result["Content-Security-Policy"];
    assert.ok(csp.includes("style-src 'self';"));
    result["Content-Security-Policy"]=csp.replace("style-src 'self';","style-src 'self' 'sha256-"+syncStyle+"';");
  }
  return result;
}
module.exports={portalHeaders};
