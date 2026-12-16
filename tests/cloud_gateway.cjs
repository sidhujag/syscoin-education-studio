// Vercel static build and response policies. Python API behavior is covered separately.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {execFileSync}=require("node:child_process");
const {mkdirSync,mkdtempSync,readFileSync,readdirSync,rmSync,writeFileSync}=require("node:fs");
const {tmpdir}=require("node:os");
const path=require("node:path");
const config=require("../vercel.json");
const assets=["access.js","app.js","chat.js","engineering.js","groups.js","index.html","media.js","resources.js","signin.html","signin.js","style.css","syscoin.svg","ui.js","voice.js","work.js"];

function headers(route){
  const values={};
  for(const rule of config.headers){
    if(!new RegExp("^"+rule.source+"$").test(route))continue;
    for(const {key,value} of rule.headers){
      assert.ok(!Object.hasOwn(values,key),route+" has duplicate "+key);
      values[key]=value;
    }
  }
  return values;
}

test("The root Vercel build publishes only approved static assets and excludes private and source files",t=>{
  assert.equal(config.outputDirectory,"public");
  assert.equal(config.cleanUrls,false);
  assert.deepEqual(Object.keys(config.functions),["api/studio.py"]);
  assert.ok(config.buildCommand.length <= 256, "Vercel rejects build commands over 256 characters");
  assert.equal(config.buildCommand,"python3 -B scripts/build_portal.py");
  assert.match(config.functions["api/studio.py"].includeFiles,/studio\/memory_model\/\*\.onnx/);
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-portal-build-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  mkdirSync(path.join(cwd,"portal"));
  mkdirSync(path.join(cwd,"studio"));
  writeFileSync(path.join(cwd,"studio/cloud_snapshot.py"),readFileSync(path.join(__dirname,"../studio/cloud_snapshot.py")));
  mkdirSync(path.join(cwd,"api"));
  mkdirSync(path.join(cwd,"scripts"));
  writeFileSync(path.join(cwd,"scripts/build_portal.py"),readFileSync(path.join(__dirname,"../scripts/build_portal.py")));
  writeFileSync(path.join(cwd,"scripts/setup_org_models.py"),"def main(argv): pass");

  for(const file of assets){
    writeFileSync(path.join(cwd,"portal",file),readFileSync(path.join(__dirname,"../portal",file)));
  }
  for(const file of [".env","api/studio.py","portal/.env","portal/unused.js","portal/app.js.map","vercel.json"]){
    writeFileSync(path.join(cwd,file),"fixture");
  }
  execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin"}});
  const out=path.join(cwd,config.outputDirectory);
  assert.deepEqual(readdirSync(out).sort(),assets);
  writeFileSync(path.join(out,"unexpected"),"fixture");
  assert.throws(()=>execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin"},stdio:"pipe"}), /Command failed/);

  for(const file of assets)assert.deepEqual(readFileSync(path.join(out,file)),readFileSync(path.join(cwd,"portal",file)));
});

test("Static files and the same-origin Studio API forbid caching and embedding",()=>{
  for(const route of ["/","/api/studio",...assets.map(file=>"/"+file)]){
    const fields=headers(route);
    assert.match(fields["Cache-Control"],/\bno-store\b/);
    assert.equal(fields["X-Frame-Options"],"DENY");
    assert.equal(fields["X-Content-Type-Options"],"nosniff");
    const policy=fields["Content-Security-Policy"];
    assert.match(policy,/default-src 'none'/);
    assert.match(policy,/frame-ancestors 'none'/);
    assert.doesNotMatch(policy,/unsafe-inline|unsafe-eval/);
  }
});

test("Only sign-in permits Google Identity scripts and frames",()=>{
  for(const route of ["/","/index.html","/api/studio","/signin.html"]){
    const fields=headers(route);
    const policy=fields["Content-Security-Policy"];
    if(route==="/signin.html"){
      assert.ok(policy.includes("script-src 'self' https://accounts.google.com/gsi/client"));
      assert.ok(policy.includes("style-src 'self' https://accounts.google.com/gsi/style"));
      assert.ok(policy.includes("frame-src https://accounts.google.com/gsi/"));
      assert.equal(fields["Cross-Origin-Opener-Policy"],"same-origin-allow-popups");
    }else{
      assert.doesNotMatch(policy,/https?:/);
      assert.match(policy,/connect-src 'self'(?:;|$)/);
    }
  }
});
