// Vercel static build and response policies. Python API behavior is covered separately.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {execFileSync}=require("node:child_process");
const {mkdirSync,mkdtempSync,readFileSync,readdirSync,renameSync,rmSync,linkSync,symlinkSync,truncateSync,writeFileSync}=require("node:fs");
const {tmpdir}=require("node:os");
const path=require("node:path");
const config=require("../vercel.json");
const stageHelper="scripts/stage_call_assets.py";
const mediaCatalog="studio/call_assets.py";
const noMedia={STUDIO_PRESENTATION_CLIPS:""};
const assets=["app-sandbox.html","app-view.js","app.js","apps-shell.css","apps-shell.js","apps.css","apps.js","call-media.css","call-media.js","chat-nav.js","chat-size.js","chat.js","community.js","document-reader.js","groups.js","hosting.js","inbox.js","index.html","jbig2_nowasm_fallback.js","knowledge.css","knowledge.js","learning.js","media.js","message-edits.js","openjpeg_nowasm_fallback.js","oversight.js","p01.png","participants.css","participants.js","pdf-reader.js","pdf.mjs","pdf.worker.mjs","pdfjs-decoder-licenses.txt","pdfjs-license.txt","peer-compute.js","peers.js","portrait-image.js","portraits.css","portraits.js","presence.js","resources.js","signin.html","signin.js","stage.css","stage.js","style.css","syscoin.svg","team-board.css","team-board.js","team.png","thread-files.js","turn.js","ui.js","voice.js","work.js","worklog.js"];
const publicAssets=["LICENSE.txt",...assets];
const license=readFileSync(path.join(__dirname,"../LICENSE"));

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
  // The separately deployed service worker must not trigger Vercel daemon builds.
  assert.equal(Object.hasOwn(config,"daemons"),false);
  assert.ok(config.buildCommand.length <= 256, "Vercel rejects build commands over 256 characters");
  assert.equal(config.buildCommand,"python3 -B scripts/build_portal.py");
  assert.match(config.functions["api/studio.py"].includeFiles,/\{LICENSE,/);
  assert.match(config.functions["api/studio.py"].includeFiles,/studio\/memory_model\/\*\.onnx/);
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-portal-build-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  writeFileSync(path.join(cwd,"LICENSE"),license);
  mkdirSync(path.join(cwd,"portal"));
  mkdirSync(path.join(cwd,"studio"));
  mkdirSync(path.join(cwd,"api"));
  mkdirSync(path.join(cwd,"scripts"));
  for(const helper of [stageHelper,mediaCatalog])
    writeFileSync(path.join(cwd,helper),readFileSync(path.join(__dirname,"..",helper)));
  writeFileSync(path.join(cwd,"scripts/build_portal.py"),readFileSync(path.join(__dirname,"../scripts/build_portal.py")));
  writeFileSync(path.join(cwd,"scripts/setup_org_models.py"),"def main(argv): pass");

  for(const file of assets){
    writeFileSync(path.join(cwd,"portal",file),readFileSync(path.join(__dirname,"../portal",file)));
  }
  for(const file of [".env","api/studio.py","portal/.env","portal/unused.js","portal/public.js","portal/app.js.map","vercel.json"]){
    writeFileSync(path.join(cwd,file),"fixture");
  }
  execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin",...noMedia}});
  const out=path.join(cwd,config.outputDirectory);
  assert.deepEqual(readdirSync(out).sort(),publicAssets);
  assert.deepEqual(readFileSync(path.join(out,"LICENSE.txt")),license);
  // A clean repeated build permits only its one exact copy of the original license.
  execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin",...noMedia}});
  assert.deepEqual(readFileSync(path.join(out,"LICENSE.txt")),license);
  rmSync(path.join(cwd,"LICENSE"));
  symlinkSync(".env",path.join(cwd,"LICENSE"));
  assert.throws(()=>execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin",...noMedia},stdio:"pipe"}), /original repository license/);
  assert.deepEqual(readFileSync(path.join(out,"LICENSE.txt")),license);
  rmSync(path.join(cwd,"LICENSE"));
  writeFileSync(path.join(cwd,"LICENSE"),license);
  writeFileSync(path.join(out,"unexpected"),"fixture");
  assert.throws(()=>execFileSync("/bin/sh",["-c",config.buildCommand],{cwd,env:{PATH:"/usr/bin:/bin",...noMedia},stdio:"pipe"}), /Command failed/);

  for(const file of assets)assert.deepEqual(readFileSync(path.join(out,file)),readFileSync(path.join(cwd,"portal",file)));
  const page=readFileSync(path.join(out,"index.html"),"utf8");
  const style=page.indexOf('href="/style.css"');
  assert.ok(style>=0);
  for(const css of ["portraits.css","call-media.css","stage.css","team-board.css"])
    assert.ok(page.indexOf('href="/'+css+'"')>style,css);
});

test("Portal build rejects missing or linked sources before private preparation or publishing",t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-portal-sources-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  for(const dir of ["portal","scripts","studio"])mkdirSync(path.join(cwd,dir));
  const write=(file,data)=>writeFileSync(path.join(cwd,file),data);
  for(const file of ["scripts/build_portal.py",stageHelper,mediaCatalog])
    write(file,readFileSync(path.join(__dirname,"..",file)));
  write("scripts/setup_org_models.py","def main(argv): raise RuntimeError('unexpected model setup')");
  for(const file of assets)write("portal/"+file,file);
  const build=()=>execFileSync("python3",["-B","scripts/build_portal.py"],
    {cwd,env:{PATH:process.env.PATH,...noMedia},stdio:"pipe"});
  // Never stage file contents from outside the explicitly approved source tree.
  write(".env","SYNTHETIC_PRIVATE_VALUE=not-a-real-secret");
  rmSync(path.join(cwd,"portal/app.js"));
  symlinkSync("../.env",path.join(cwd,"portal/app.js"));
  assert.throws(build,/Missing or linked portal asset: app.js/);
  assert.ok(!readdirSync(cwd).includes("public"));
  rmSync(path.join(cwd,"portal/app.js"));
  assert.throws(build,/Missing or linked portal asset: app.js/);
  assert.ok(!readdirSync(cwd).includes("public"));
  write("portal/app.js","app.js");
  renameSync(path.join(cwd,"portal"),path.join(cwd,"linked-assets"));
  symlinkSync("linked-assets",path.join(cwd,"portal"));
  assert.throws(build,/Missing or linked portal source directory/);
  assert.ok(!readdirSync(cwd).includes("public"));
});

test("Portal build rejects multiply-linked approved paths before copying",t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-portal-alias-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  for(const dir of ["portal","scripts","studio"])mkdirSync(path.join(cwd,dir));
  const write=(file,data)=>writeFileSync(path.join(cwd,file),data);
  for(const file of ["scripts/build_portal.py",stageHelper,mediaCatalog])
    write(file,readFileSync(path.join(__dirname,"..",file)));
  write("scripts/setup_org_models.py","def main(argv): pass");
  for(const file of assets)write("portal/"+file,file);
  write("LICENSE",license);
  write("fixture.txt","ordinary synthetic fixture");
  const build=()=>execFileSync("python3",["-B","scripts/build_portal.py"],
    {cwd,env:{PATH:process.env.PATH,...noMedia},stdio:"pipe"});
  for(const [file,expected] of [["portal/app.js",/Missing or linked portal asset/],
                                ["LICENSE",/original repository license/]]){
    const target=path.join(cwd,file),original=readFileSync(target);
    rmSync(target);linkSync(path.join(cwd,"fixture.txt"),target);
    assert.throws(build,expected);
    assert.ok(!readdirSync(cwd).includes("public"));
    rmSync(target);write(file,original);
  }
  build();
  const published=path.join(cwd,"public/app.js");
  rmSync(published);linkSync(path.join(cwd,"fixture.txt"),published);
  assert.throws(build,/clean public output directory/);
  assert.equal(readFileSync(path.join(cwd,"fixture.txt"),"utf8"),"ordinary synthetic fixture");
  // Recheck after preparation rather than trusting the earlier inventory.
  rmSync(published);
  write("scripts/setup_org_models.py","import os\ndef main(argv): os.link('fixture.txt','public/app.js')");
  assert.throws(build,/linked portal asset at copy boundary/);
  assert.equal(readFileSync(path.join(cwd,"fixture.txt"),"utf8"),"ordinary synthetic fixture");
});

test("The deployment filter excludes Git objects and builds without a private source pack",t=>{
  const root=mkdtempSync(path.join(tmpdir(),"studio-git-build-"));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  const env={PATH:process.env.PATH,HOME:root,GIT_CONFIG_NOSYSTEM:"1"};
  const git=(...args)=>execFileSync("git",args,{cwd:root,env,encoding:"utf8"}).trim();
  git("init","-q","--template=");
  for(const dir of ["studio","scripts","portal"])mkdirSync(path.join(root,dir));
  for(const file of ["scripts/build_portal.py",stageHelper,mediaCatalog]){
    writeFileSync(path.join(root,file),readFileSync(path.join(__dirname,"..",file)));
  }
  writeFileSync(path.join(root,"scripts/setup_org_models.py"),"def main(argv): pass");
  for(const file of assets)writeFileSync(path.join(root,"portal",file),file);
  writeFileSync(path.join(root,"LICENSE"),license);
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
  required.push("portal/clips/intro.webm");
  assert.match(git("check-ignore","--no-index","portal/motion/p01-articulation.webm"),/motion/);
  const ignored=git("check-ignore","--no-index",...files,...required).split("\n");
  assert.deepEqual(required.filter(file=>ignored.includes(file)),[],
    "The Vercel filter must include every file needed to build the portal");
  assert.ok(ignored.includes(".git/config")&&ignored.includes(".git/index"));
  assert.deepEqual(files.filter(file=>!ignored.includes(file)),[], "All Git files, including refs and objects, must be excluded");
  for(const file of ignored)rmSync(path.join(root,file));
  const build=target=>execFileSync("/bin/sh",["-c",config.buildCommand],{cwd:root,env:{...env,...noMedia,
    VERCEL_ENV:target,VERCEL_GIT_REPO_OWNER:"sidhujag",VERCEL_GIT_REPO_SLUG:"syscoin-education-studio",
    VERCEL_GIT_COMMIT_SHA:head}});
  build("production");
  assert.ok(!readdirSync(path.join(root,"studio")).includes("deployment.pack"));
  assert.deepEqual(readdirSync(path.join(root,"public")).sort(),publicAssets);
  assert.deepEqual(readFileSync(path.join(root,"public/LICENSE.txt")),license);
  build("preview");
  assert.deepEqual(readdirSync(path.join(root,"public")).sort(),publicAssets);
  assert.deepEqual(readFileSync(path.join(root,"public/LICENSE.txt")),license);
  assert.ok(!readdirSync(path.join(root,"studio")).includes("deployment.pack"));
  assert.match(config.functions["api/studio.py"].excludeFiles,/\.git\/\*\*/);
  assert.match(config.functions["api/studio.py"].excludeFiles,/studio\/deployment\.pack/);
  assert.doesNotMatch(config.functions["api/studio.py"].includeFiles,/deployment\.pack/);
});

test("Only the isolated Apps relay permits embedding and only public portraits permit revalidation",()=>{
  for(const route of ["/","/api/studio","/other.png","/private/team.png","/motion/p01-speaking.webm",
    "/motion/p16-articulation.webm","/clips/intro.webm",...publicAssets.map(file=>"/"+file)]){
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
  for(const file of ["ops/meet/.env","ops/meet/api-token","portal/app.js"])
    writeFileSync(path.join(root,file),"fixture");
  for(const file of ["portal/team.png","portal/p01.png"])copy(file);
  const fontBuild=()=>execFileSync("python3",["-B",script],{cwd:root,
    env:{PATH:process.env.PATH,...noMedia,STUDIO_MEET_FONT_PACKAGES:host},stdio:"pipe"});
  assert.throws(fontBuild,/Expected the pinned Debian package/);
  assert.ok(!readdirSync(host).includes("stage-assets"));
  build();
  assert.deepEqual(readdirSync(out).sort(),["fonts","p01.png","team.png"]);
  assert.deepEqual(readdirSync(path.join(out,"fonts")),[]);
  assert.throws(build,/clean staging copy/);
});

test("Public and Meet builds stage only selected silent clips, never retired camera footage",t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-media-build-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  const write=(file,data)=>writeFileSync(path.join(cwd,file),data);
  for(const dir of ["ops/meet","scripts","studio","portal/motion","portal/clips"])
    mkdirSync(path.join(cwd,dir),{recursive:true});
  for(const file of ["scripts/build_portal.py","scripts/build_meet_stage.py",stageHelper,mediaCatalog])
    write(file,readFileSync(path.join(__dirname,"..",file)));
  write("scripts/setup_org_models.py","def main(argv): pass");
  for(const file of assets)write("portal/"+file,readFileSync(path.join(__dirname,"../portal",file)));
  write("LICENSE",license);
  const build=(script,options={})=>execFileSync("python3",["-B","scripts/build_"+script+".py"],
    {cwd,env:{PATH:process.env.PATH,...options},stdio:"pipe"});
  const options={STUDIO_PRESENTATION_CLIPS:"intro,review-steps"};
  const media=file=>Buffer.from("\x1aE\xdf\xa3\x87\x42\x82\x84webm\x18\x53\x80\x67"+file,"latin1");
  const last="clips/review-steps.webm";
  for(const file of ["clips/intro.webm","clips/other.webm","motion/p01-articulation.webm"])
    write("portal/"+file,media(file));
  build("portal",noMedia);
  assert.deepEqual(readdirSync(path.join(cwd,"public")).sort(),publicAssets);
  for(const script of ["portal","meet_stage"])assert.throws(()=>build(script,options),/review-steps/);
  assert.deepEqual(readdirSync(path.join(cwd,"public")).sort(),publicAssets);
  assert.ok(!readdirSync(path.join(cwd,"ops/meet")).includes("stage-assets"));
  symlinkSync("intro.webm",path.join(cwd,"portal",last));
  assert.throws(()=>build("portal",options),/linked/);
  rmSync(path.join(cwd,"portal",last));
  // Selected clips share the regular, unaliased source boundary.
  linkSync(path.join(cwd,"portal/clips/intro.webm"),path.join(cwd,"portal",last));
  for(const script of ["portal","meet_stage"])assert.throws(()=>build(script,options),/linked call asset/);
  assert.ok(!readdirSync(path.join(cwd,"public")).includes("clips"));
  assert.ok(!readdirSync(path.join(cwd,"ops/meet")).includes("stage-assets"));
  rmSync(path.join(cwd,"portal",last));
  write("portal/"+last,"fixture");
  assert.throws(()=>build("meet_stage",options),/Expected a WebM/);
  truncateSync(path.join(cwd,"portal",last),8*1024*1024+1);
  assert.throws(()=>build("portal",options),/oversized/);
  write("portal/"+last,media(last));
  for(const value of ["../intro","/intro","https://example.invalid","Intro","a,,b","a,a","z".repeat(41),
    Array.from({length:13},(_,i)=>"test"+i).join(",")])
    assert.throws(()=>build("portal",{STUDIO_PRESENTATION_CLIPS:value}),/Invalid STUDIO_PRESENTATION_CLIPS/);
  for(const [script,output] of [["portal","public"],["meet_stage","ops/meet/stage-assets"]]){
    build(script,options);
    const root=path.join(cwd,output);
    assert.deepEqual(readdirSync(path.join(root,"clips")).sort(),["intro.webm","review-steps.webm"]);
    assert.ok(!readdirSync(root).includes("motion"));
    for(const file of ["clips/intro.webm",last])assert.deepEqual(readFileSync(path.join(root,file)),media(file));
    for(const name of ["p01.png","team.png"])
      assert.deepEqual(readFileSync(path.join(root,name)),readFileSync(path.join(cwd,"portal",name)));
    assert.throws(()=>build(script,options),/clean/);
  }
});

test("A standard build includes exact static portraits and the original walkthrough only",t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"studio-bundled-media-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  for(const dir of ["ops/meet","scripts","studio","portal/motion","portal/clips"])
    mkdirSync(path.join(cwd,dir),{recursive:true});
  const media=["clips/team-portraits.webm"];
  for(const file of ["LICENSE","scripts/build_portal.py","scripts/build_meet_stage.py",stageHelper,mediaCatalog,
                    ...assets.concat(media).map(name=>"portal/"+name)])
    writeFileSync(path.join(cwd,file),readFileSync(path.join(__dirname,"..",file)));
  writeFileSync(path.join(cwd,"scripts/setup_org_models.py"),"def main(argv): pass");
  writeFileSync(path.join(cwd,"portal/clips/unused.webm"),"unused");
  writeFileSync(path.join(cwd,"portal/motion/p01-articulation.webm"),"unused");
  for(const [script,output] of [["portal","public"],["meet_stage","ops/meet/stage-assets"]]){
    execFileSync("python3",["-B","scripts/build_"+script+".py"],{cwd,env:{PATH:process.env.PATH}});
    const root=path.join(cwd,output);
    assert.deepEqual(readdirSync(path.join(root,"clips")),["team-portraits.webm"]);
    assert.ok(!readdirSync(root).includes("motion"));
    for(const name of [...media,"p01.png","team.png"])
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
