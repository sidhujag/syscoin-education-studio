// Vercel static build and response policies. Python API behavior is covered separately.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {execFileSync}=require("node:child_process");
const {mkdirSync,mkdtempSync,readFileSync,readdirSync,rmSync,writeFileSync}=require("node:fs");
const {tmpdir}=require("node:os");
const path=require("node:path");
const config=require("../vercel.json");
const assets=["access.js","app-sandbox.html","app-view.js","app.js","apps-shell.css","apps-shell.js","apps.css","apps.js","chat-nav.js","chat-size.js","chat.js","community.js","engineering.js","groups.js","hosting.js","inbox.js","index.html","knowledge.css","knowledge.js","learning.js","media.js","oversight.js","participants.css","participants.js","peer-compute.js","peers.js","public.js","research.js","resources.js","signin.html","signin.js","storyboard.js","style.css","syscoin.svg","thread-files.js","ui.js","voice.js","work.js","worklog.js"];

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

test("The deployment filter preserves a pinned Git commit for private Studio fixes",t=>{
  const root=mkdtempSync(path.join(tmpdir(),"studio-git-build-"));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  const env={PATH:process.env.PATH,HOME:root,GIT_CONFIG_NOSYSTEM:"1"};
  const git=(...args)=>execFileSync("git",args,{cwd:root,env,encoding:"utf8"}).trim();
  git("init","-q","--template=");
  for(const dir of ["studio","scripts","portal"])mkdirSync(path.join(root,dir));
  for(const file of ["studio/cloud_snapshot.py","scripts/build_portal.py"]){
    writeFileSync(path.join(root,file),readFileSync(path.join(__dirname,"..",file)));
  }
  writeFileSync(path.join(root,"scripts/setup_org_models.py"),"def main(argv): pass");
  for(const file of assets)writeFileSync(path.join(root,"portal",file),file);
  git("add",".");
  git("-c","user.name=Fixture","-c","user.email=test@example.invalid","commit","-qm","fixture");
  const head=git("rev-parse","HEAD");
  git("pack-refs","--all");
  git("repack","-ad");
  // Exercise the actual allowlist against a checkout, including its packed refs.
  writeFileSync(path.join(root,".gitignore"),readFileSync(path.join(__dirname,"../.vercelignore")));
  const files=readdirSync(path.join(root,".git"),{recursive:true,withFileTypes:true})
    .filter(f=>f.isFile()).map(f=>path.relative(root,path.join(f.parentPath,f.name)));
  const required=git("ls-files").split("\n");
  const ignored=git("check-ignore","--no-index",...files,...required).split("\n");
  assert.deepEqual(required.filter(file=>ignored.includes(file)),[],
    "The Vercel filter must include every file needed to build the portal");
  assert.ok(ignored.includes(".git/config")&&ignored.includes(".git/index"));
  for(const file of ignored)rmSync(path.join(root,file));
  const build=target=>execFileSync("/bin/sh",["-c",config.buildCommand],{cwd:root,env:{...env,
    VERCEL_ENV:target,VERCEL_GIT_REPO_OWNER:"sidhujag",VERCEL_GIT_REPO_SLUG:"syscoin-education-studio",
    VERCEL_GIT_COMMIT_SHA:head}});
  build("production");
  assert.equal(readFileSync(path.join(root,"studio/deployment.pack")).subarray(0,44).toString(),head+"PACK");
  assert.deepEqual(readdirSync(path.join(root,"public")).sort(),assets);
  assert.match(build("preview").toString(), /Verified Studio Git snapshot/);
  assert.ok(!readdirSync(path.join(root,"studio")).includes("deployment.pack"));
  assert.match(config.functions["api/studio.py"].excludeFiles,/\.git\/\*\*/);
});

test("Only the isolated Apps relay permits embedding and all assets forbid caching",()=>{
  for(const route of ["/","/api/studio",...assets.map(file=>"/"+file)]){
    const fields=headers(route);
    assert.match(fields["Cache-Control"],/\bno-store\b/);
    assert.equal(fields["X-Content-Type-Options"],"nosniff");
    const policy=fields["Content-Security-Policy"];
    assert.match(policy,/default-src 'none'/);
    if(route==="/app-sandbox.html"){
      assert.equal(fields["X-Frame-Options"],"SAMEORIGIN");
      assert.equal(fields["Referrer-Policy"],"no-referrer");
      assert.match(policy,/frame-ancestors 'self';/);
      assert.match(policy,/^sandbox allow-scripts;/);
      for(const directive of ["connect-src","frame-src","form-action","object-src","base-uri","worker-src"])
        assert.ok(policy.includes(directive+" 'none';"),directive);
      assert.doesNotMatch(policy,/unsafe-eval|allow-same-origin|https?:/);
      continue;
    }
    assert.equal(fields["X-Frame-Options"],"DENY");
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
