// Vercel static build and response policies. Python API behavior is covered separately.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {execFileSync}=require("node:child_process");
const {mkdirSync,mkdtempSync,readFileSync,readdirSync,rmSync,symlinkSync,truncateSync,writeFileSync}=require("node:fs");
const {tmpdir}=require("node:os");
const path=require("node:path");
const config=require("../vercel.json");
const stageHelper="scripts/stage_call_assets.py";
const mediaCatalog="studio/call_assets.py";
const noMedia={STUDIO_ARTICULATED_PORTRAITS:"",STUDIO_PRESENTATION_CLIPS:""};
const assets=["access.js","app-sandbox.html","app-view.js","app.js","apps-shell.css","apps-shell.js","apps.css","apps.js","call-media.css","call-media.js","chat-nav.js","chat-size.js","chat.js","community.js","engineering.js","groups.js","hosting.js","inbox.js","index.html","knowledge.css","knowledge.js","learning.js","media.js","oversight.js","p01.png","participants.css","participants.js","peer-compute.js","peers.js","portrait-image.js","portraits.css","portraits.js","presence.js","public.js","research.js","resources.js","signin.html","signin.js","stage.css","stage.js","storyboard.js","style.css","syscoin.svg","team.png","thread-files.js","turn.js","ui.js","voice.js","work.js","worklog.js"];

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
  for(const helper of [stageHelper,mediaCatalog])
    writeFileSync(path.join(cwd,helper),readFileSync(path.join(__dirname,"..",helper)));
  writeFileSync(path.join(cwd,"scripts/build_portal.py"),readFileSync(path.join(__dirname,"../scripts/build_portal.py")));
  writeFileSync(path.join(cwd,"scripts/setup_org_models.py"),"def main(argv): pass");

  for(const file of assets){
    writeFileSync(path.join(cwd,"portal",file),readFileSync(path.join(__dirname,"../portal",file)));
  }
  for(const file of [".env","api/studio.py","portal/.env","portal/unused.js","portal/app.js.map","vercel.json"]){
    writeFileSync(path.join(cwd,file),"fixture");
  }
  execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin",...noMedia}});
  const out=path.join(cwd,config.outputDirectory);
  assert.deepEqual(readdirSync(out).sort(),assets);
  writeFileSync(path.join(out,"unexpected"),"fixture");
  assert.throws(()=>execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin",...noMedia},stdio:"pipe"}), /Command failed/);

  for(const file of assets)assert.deepEqual(readFileSync(path.join(out,file)),readFileSync(path.join(cwd,"portal",file)));
  const page=readFileSync(path.join(out,"index.html"),"utf8");
  const style=page.indexOf('href="/style.css"');
  assert.ok(style>=0);
  for(const css of ["portraits.css","call-media.css","stage.css"])
    assert.ok(page.indexOf('href="/'+css+'"')>style,css);
});

test("The deployment filter preserves a pinned Git commit for private Studio fixes",t=>{
  const root=mkdtempSync(path.join(tmpdir(),"studio-git-build-"));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  const env={PATH:process.env.PATH,HOME:root,GIT_CONFIG_NOSYSTEM:"1"};
  const git=(...args)=>execFileSync("git",args,{cwd:root,env,encoding:"utf8"}).trim();
  git("init","-q","--template=");
  for(const dir of ["studio","scripts","portal"])mkdirSync(path.join(root,dir));
  for(const file of ["studio/cloud_snapshot.py","scripts/build_portal.py",stageHelper,mediaCatalog]){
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
  required.push("portal/motion/p01-listening.webm","portal/motion/p16-speaking.webm","portal/clips/intro.webm",
    "portal/motion/p01-articulation.webm","portal/motion/p16-articulation.webm");
  const ignored=git("check-ignore","--no-index",...files,...required).split("\n");
  assert.deepEqual(required.filter(file=>ignored.includes(file)),[],
    "The Vercel filter must include every file needed to build the portal");
  assert.ok(ignored.includes(".git/config")&&ignored.includes(".git/index"));
  for(const file of ignored)rmSync(path.join(root,file));
  const build=target=>execFileSync("/bin/sh",["-c",config.buildCommand],{cwd:root,env:{...env,...noMedia,
    VERCEL_ENV:target,VERCEL_GIT_REPO_OWNER:"sidhujag",VERCEL_GIT_REPO_SLUG:"syscoin-education-studio",
    VERCEL_GIT_COMMIT_SHA:head}});
  build("production");
  assert.equal(readFileSync(path.join(root,"studio/deployment.pack")).subarray(0,44).toString(),head+"PACK");
  assert.deepEqual(readdirSync(path.join(root,"public")).sort(),assets);
  assert.match(build("preview").toString(), /Verified Studio Git snapshot/);
  assert.ok(!readdirSync(path.join(root,"studio")).includes("deployment.pack"));
  assert.match(config.functions["api/studio.py"].excludeFiles,/\.git\/\*\*/);
});

test("Only the isolated Apps relay permits embedding and only public portraits permit revalidation",()=>{
  for(const route of ["/","/api/studio","/other.png","/private/team.png","/motion/p01-speaking.webm",
    "/motion/p16-articulation.webm","/clips/intro.webm",...assets.map(file=>"/"+file)]){
    const fields=headers(route);
    const art=route==="/p01.png"||route==="/team.png";
    assert.equal(fields["Cache-Control"],art?"private, no-cache":"private, no-store");
    assert.equal(fields["X-Content-Type-Options"],"nosniff");
    const policy=fields["Content-Security-Policy"];
    const permissions=fields["Permissions-Policy"];
    assert.match(policy,/default-src 'none'/);
    if(route==="/app-sandbox.html"){
      assert.match(permissions,/^camera=\(\), microphone=\(\), display-capture=\(\),/);
      assert.match(policy,/media-src data:(?:;|$)/);
      assert.equal(fields["X-Frame-Options"],"SAMEORIGIN");
      assert.equal(fields["Referrer-Policy"],"no-referrer");
      assert.match(policy,/frame-ancestors 'self';/);
      assert.match(policy,/^sandbox allow-scripts;/);
      for(const directive of ["connect-src","frame-src","form-action","object-src","base-uri","worker-src"])
        assert.ok(policy.includes(directive+" 'none';"),directive);
      assert.doesNotMatch(policy,/unsafe-eval|allow-same-origin|https?:/);
      continue;
    }
    const workspace=route==="/"||route==="/index.html";
    if(workspace)assert.match(policy,/media-src 'self' blob:;/);
    assert.equal(permissions,"camera="+(workspace?"(self)":"()")+
      ", microphone=(self), display-capture=(self), geolocation=(), payment=()");
    assert.equal(fields["X-Frame-Options"],"DENY");
    assert.match(policy,/frame-ancestors 'none'/);
    assert.doesNotMatch(policy,/unsafe-inline|unsafe-eval/);
  }
});

test("The optional Meet stage excludes the portal, scripts and private settings",t=>{
  const root=mkdtempSync(path.join(tmpdir(),"studio-meet-build-"));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  const host=path.join(root,"ops/meet"),out=path.join(host,"stage-assets");
  for(const dir of [host,path.join(root,"scripts"),path.join(root,"portal")])mkdirSync(dir,{recursive:true});
  const copy=file=>writeFileSync(path.join(root,file),readFileSync(path.join(__dirname,"..",file)));
  const script="scripts/build_meet_stage.py";
  copy(script);
  copy(stageHelper);
  mkdirSync(path.join(root,"studio"));
  copy(mediaCatalog);
  const build=()=>execFileSync("python3",["-B",script],{cwd:root,env:{PATH:process.env.PATH,...noMedia},stdio:"pipe"});
  copy("scripts/stage_fonts.py");
  for(const file of ["ops/meet/.env","ops/meet/api-token","portal/app.js","portal/team.png","portal/p01.png"])
    writeFileSync(path.join(root,file),"fixture");
  const fontBuild=()=>execFileSync("python3",["-B",script],{cwd:root,
    env:{PATH:process.env.PATH,...noMedia,STUDIO_MEET_FONT_PACKAGES:host},stdio:"pipe"});
  assert.throws(fontBuild,/Expected the pinned Debian package/);
  assert.ok(!readdirSync(host).includes("stage-assets"));
  build();
  assert.deepEqual(readdirSync(out),["fonts"]);
  assert.deepEqual(readdirSync(path.join(out,"fonts")),[]);
  assert.throws(build,/clean staging copy/);
});

test("Public and Meet builds opt into the same reviewed media on clean copies only",t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-media-build-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  const write=(file,data)=>writeFileSync(path.join(cwd,file),data);
  for(const dir of ["ops/meet","scripts","studio","portal/motion","portal/clips"])
    mkdirSync(path.join(cwd,dir),{recursive:true});
  for(const file of ["scripts/build_portal.py","scripts/build_meet_stage.py",stageHelper,mediaCatalog])
    write(file,readFileSync(path.join(__dirname,"..",file)));
  write("studio/cloud_snapshot.py","def package(): pass");
  write("scripts/setup_org_models.py","def main(argv): pass");
  for(const file of assets)write("portal/"+file,file);
  const build=(script,options={})=>execFileSync("python3",["-B","scripts/build_"+script+".py"],
    {cwd,env:{PATH:process.env.PATH,...options},stdio:"pipe"});
  const options={STUDIO_MOTION_PORTRAITS:"p01,p16",STUDIO_ARTICULATED_PORTRAITS:"p02,p10",
    STUDIO_PRESENTATION_CLIPS:"intro,review-steps"};
  const expected=["motion/p01-listening.webm","motion/p01-speaking.webm","motion/p16-speaking.webm",
    "motion/p02-articulation.webm","motion/p10-articulation.webm",
    "clips/intro.webm","clips/review-steps.webm","motion/p16-listening.webm"];
  const media=file=>Buffer.from("\x1aE\xdf\xa3\x87\x42\x82\x84webm\x18\x53\x80\x67"+file,"latin1");
  const last=expected.at(-1);
  for(const file of [...expected.slice(0,-1),"clips/other.webm","motion/p02-listening.webm","motion/p03-articulation.webm"])
    write("portal/"+file,media(file));
  build("portal",noMedia);
  assert.deepEqual(readdirSync(path.join(cwd,"public")).sort(),assets);
  for(const script of ["portal","meet_stage"])assert.throws(()=>build(script,options),/p16-listening/);
  assert.deepEqual(readdirSync(path.join(cwd,"public")).sort(),assets);
  assert.ok(!readdirSync(path.join(cwd,"ops/meet")).includes("stage-assets"));
  symlinkSync("p01-listening.webm",path.join(cwd,"portal",last));
  assert.throws(()=>build("portal",options),/linked/);
  rmSync(path.join(cwd,"portal",last));
  write("portal/"+last,"fixture");
  assert.throws(()=>build("meet_stage",options),/Expected a WebM/);
  truncateSync(path.join(cwd,"portal",last),8*1024*1024+1);
  assert.throws(()=>build("portal",options),/oversized/);
  write("portal/"+last,media(last));
  for(const value of ["../intro","/intro","https://example.invalid","Intro","a,,b","a,a","z".repeat(41),
    Array.from({length:13},(_,i)=>"test"+i).join(",")])
    assert.throws(()=>build("portal",{STUDIO_PRESENTATION_CLIPS:value}),/Invalid STUDIO_PRESENTATION_CLIPS/);
  assert.throws(()=>build("meet_stage",{STUDIO_MOTION_PORTRAITS:"p17"}),/Invalid STUDIO_MOTION_PORTRAITS/);
  for(const script of ["portal","meet_stage"]){
    const withGrid=value=>build(script,{...options,STUDIO_ARTICULATED_PORTRAITS:value});
    for(const value of ["p00","p17","p02, p10","p02,p02"])
      assert.throws(()=>withGrid(value),/Invalid STUDIO_ARTICULATED_PORTRAITS/);
    assert.throws(()=>withGrid("p02,p16"),/must not overlap/);
    assert.throws(()=>withGrid("p02,p04"),/Missing or linked call asset: motion\/p04-articulation/);
  }
  for(const [script,output] of [["portal","public"],["meet_stage","ops/meet/stage-assets"]]){
    build(script,options);
    for(const dir of ["motion","clips"])assert.deepEqual(readdirSync(path.join(cwd,output,dir)).sort(),
      expected.filter(file=>file.startsWith(dir+"/")).map(file=>path.basename(file)).sort());
    for(const file of expected)assert.deepEqual(readFileSync(path.join(cwd,output,file)),media(file));
    assert.throws(()=>build(script),/clean/);
  }
});

test("A standard build includes every teammate performance and the original walkthrough",t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-bundled-media-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  for(const dir of ["ops/meet","scripts","studio","portal/motion","portal/clips"])
    mkdirSync(path.join(cwd,dir),{recursive:true});
  const media=Array.from({length:16},(_,i)=>"motion/p"+String(i+1).padStart(2,"0")+"-articulation.webm");
  media.push("clips/team-portraits.webm");
  for(const file of ["scripts/build_portal.py","scripts/build_meet_stage.py",stageHelper,mediaCatalog,
                    ...assets.concat(media).map(name=>"portal/"+name)])
    writeFileSync(path.join(cwd,file),readFileSync(path.join(__dirname,"..",file)));
  writeFileSync(path.join(cwd,"studio/cloud_snapshot.py"),"def package(): pass");
  writeFileSync(path.join(cwd,"scripts/setup_org_models.py"),"def main(argv): pass");
  writeFileSync(path.join(cwd,"portal/clips/unused.webm"),"unused");
  for(const [script,output] of [["portal","public"],["meet_stage","ops/meet/stage-assets"]]){
    execFileSync("python3",["-B","scripts/build_"+script+".py"],{cwd,env:{PATH:process.env.PATH}});
    const root=path.join(cwd,output);
    assert.deepEqual(readdirSync(path.join(root,"clips")),["team-portraits.webm"]);
    assert.equal(readdirSync(path.join(root,"motion")).length,16);
    for(const name of media)
      assert.deepEqual(readFileSync(path.join(root,name)),readFileSync(path.join(cwd,"portal",name)),name);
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
