"""Fixed native commands and assertion checks for the network-disabled Sandbox only."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import TemporaryFile

PROFILES = {"core-cpp":"src/test/studio_regression.cpp",
            "sysgeth-go":"studio_regression_test.go",
            "zksys-rust":"tests/studio_regression.rs",
            "pali-ts":"tests/studio_regression.test.ts"}


def regression(profile):
    return str(Path(profile.get("module","")) / PROFILES[profile["profile"]])


def commands(profile, phase):
    """Every phase has a fresh filesystem. Compile again before any native test."""
    target = profile["profile"]
    path = PROFILES[target]
    if target == "core-cpp":
        # Use a clean sibling of the entire source tree for every module depth.
        scratch = Path.cwd() / "tmp"
        exe = str(scratch/"studio-regression")
        objects = str(scratch/"build")
        compile_test = [["c++","-std=c++20","-UNDEBUG","-I.","-Isrc",path,"-o",exe]]
        if profile.get("build") == "autotools":
            build = [["./autogen.sh"],["./configure","--enable-tests","--without-gui"],["make","-j2"]]
            full = [["make","-j2","check"]]
        else:
            build = [["cmake","-S",".","-B",objects,"-DBUILD_TESTING=ON","-DFETCHCONTENT_FULLY_DISCONNECTED=ON"],
                     ["cmake","--build",objects,"--parallel","2"]]
            full = [["ctest","--test-dir",objects,"--output-on-failure","--no-tests=error"]]
        focused = compile_test+[[exe]]
    elif target == "sysgeth-go":
        build = [["go","build","-mod=readonly","."]]
        focused = [["go","test","-mod=readonly","-json","-count=1","-run","^TestStudioRegression$","."]]
        full = [["go","test","-mod=readonly","-count=1","./..."]]
    elif target == "zksys-rust":
        build = [["cargo","build","--locked","--offline"]]
        test = ["cargo","test","--locked","--offline"]
        focused = [test+["--test","studio_regression","--","--exact","studio_regression"]]
        full = [test]
    elif target == "pali-ts":
        build = [["node","/opt/studio/node_modules/typescript/bin/tsc","--noEmit","-p","tsconfig.json"]]
        run = ["node","/opt/studio/node_modules/vitest/vitest.mjs","run"]
        focused = [run+[path,"--reporter=json"]]
        full = [run]
    else:
        raise ValueError("Unknown native test profile.")
    if phase == "build":
        return build,[]
    # The final focused command supplies evidence. Full must also run the project's suite.
    return focused,(build+full if phase == "full" else [])


def verdict(target, code, text):
    """Only an assertion in the selected test can establish the original regression."""
    try:
        return _verdict(target,code,text)
    except (ValueError,TypeError,AttributeError,KeyError,RecursionError):
        return False


def _verdict(target, code, text):
    passed = code == 0
    if target == "core-cpp":
        return passed or (code == -signal.SIGABRT and re.search(
            r"studio_regression\.cpp:\d+:.*Assertion .* failed\.", text) is not None)
    if target == "sysgeth-go":
        if code not in (0,1):
            return False
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        checks = [r for r in rows if r.get("Test")=="TestStudioRegression"]
        expected = "pass" if passed else "fail"
        return ([r["Action"] for r in checks if r.get("Action") in ("pass","fail","skip")]==[expected]
                and any(r.get("Action")=="run" for r in checks)
                and not any("panic:" in str(r.get("Output","")) for r in rows)
                and (passed or any(re.search(r"studio_regression_test\.go:\d+:",r.get("Output","")) for r in checks)))
    if target == "zksys-rust":
        return (code==0 and "test studio_regression ... ok" in text or
                code==101 and "test studio_regression ... FAILED" in text
                and re.search(r"tests/studio_regression\.rs:\d+",text) is not None
                and re.search(r"assertion.*failed",text) is not None)
    if target == "pali-ts":
        if code not in (0,1):
            return False
        doc = json.loads(text)
        tests = [t for group in doc["testResults"]
                 if group["name"].endswith("/"+PROFILES[target]) for t in group["assertionResults"]]
        return (len(tests)==1 and tests[0]["title"]=="studio regression"
                and (passed and tests[0]["status"]=="passed" or code==1 and tests[0]["status"]=="failed"
                     and any("AssertionError" in row for row in tests[0]["failureMessages"])))
    return False


def _command(argv, root, env):
    # This module is uploaded as the Sandbox runner. No credential, receipt descriptor
    # or process environment is inherited by the checked-out project.
    with TemporaryFile() as out:
        proc = subprocess.run(argv, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=subprocess.STDOUT, check=False, close_fds=True)
        out.seek(0)
        data=out.read(1024**2+1)
    if len(data)>1024**2:
        raise ValueError("Check output is too long.")
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    return proc.returncode,data.decode("utf-8",errors="replace")


def main():
    fd,phase,tests,profile=json.loads(sys.argv[1])
    root=Path.cwd()/"src"/profile.get("module","")
    target=profile["profile"]
    if tests!=[regression(profile)] or not root.is_dir():
        return 2
    expected = hashlib.sha256((target+":"+tests[0]).encode()+ (root/PROFILES[target]).read_bytes()).digest()
    os.write(fd,b"S")
    tmp=str(Path.cwd()/"tmp")
    env=dict(PATH="/opt/studio/bin:/usr/local/bin:/usr/bin:/bin", HOME=tmp, TMPDIR=tmp,
             LC_ALL="C", LANG="C", CI="true", GOPROXY="off", GOSUMDB="off", GOTOOLCHAIN="local",
             GOMODCACHE="/opt/studio/go/pkg/mod", GOCACHE=tmp+"/go", CARGO_HOME="/opt/studio/cargo",
             CARGO_NET_OFFLINE="true", NPM_CONFIG_OFFLINE="true")
    if target=="pali-ts":
        (root/"node_modules").symlink_to("/opt/studio/node_modules",target_is_directory=True)
    primary, following = commands(profile,phase)
    for argv in primary[:-1]:
        if _command(argv,root,env)[0]:
            return 2
    code,text = _command(primary[-1],root,env)
    if phase=="build":
        if code:
            return 2
        os.write(fd,b"B")
        return 0
    if (phase=="reproduction")!=(code!=0) or not verdict(target,code,text):
        return 2
    for argv in following:
        if _command(argv,root,env)[0]:
            return 2
    os.write(fd,(b"A" if code else b"P")+expected)
    return 1 if code else 0


if __name__=="__main__":
    raise SystemExit(main())
