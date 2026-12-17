"""Synthetic public checkouts and sandbox receipts. Never fetch source or run a project."""
from base64 import b64encode
from contextlib import asynccontextmanager,nullcontext
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import signal
import sys
import tarfile
from tempfile import TemporaryDirectory,TemporaryFile
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_ci,cloud_engineering,cloud_profiles,cloud_source,org_builder,org_native
from studio import org_engineering as eng, org_store, organization
from tests.hosted_fixture import hosted

SOURCES = Path(__file__).resolve().parents[1]/"sources"
NOW=1_800_000_000
REPO="example/offline"
TARGETS={"core-cpp":"src/example.cpp","sysgeth-go":"example.go","zksys-rust":"src/lib.rs","pali-ts":"src/example.ts"}


def result(profile,fail):
    if profile=="core-cpp":
        return (-signal.SIGABRT,"regression: src/test/studio_regression.cpp:9: int main(): Assertion x failed.") if fail else (0,"")
    if profile=="sysgeth-go":
        return int(fail),"\n".join(json.dumps(dict(Action=kind,Test="TestStudioRegression",Output="studio_regression_test.go:27: mismatch"))
                                   for kind in ["run","output","fail" if fail else "pass"])
    if profile=="zksys-rust":
        return (101,"test studio_regression ... FAILED\ntests/studio_regression.rs:1:2: assertion left == right failed") if fail else (0,"test studio_regression ... ok")
    return int(fail),json.dumps({"testResults":[{
        "name":"/checkout/tests/studio_regression.test.ts","assertionResults":[{
            "title":"studio regression","status":"failed" if fail else "passed",
            "failureMessages":["AssertionError: expected 42"] if fail else []}]}]})


class Sandbox:
    """Exercise the runner, substituting deterministic native process outputs."""
    def __init__(self, profile):
        self.profile=profile
        self.SandboxClient=NS(create=lambda **kw:self)
        self.SandboxServiceOptions=NS
        self.NetworkPolicy=NS(deny_all=lambda:"deny-all")
        self.SnapshotSource=NS
        self.commands=[]

    @asynccontextmanager
    async def create_sandbox(self, **kwargs):
        assert kwargs["source"].snapshot_id==self.profile["snapshot"]
        assert kwargs["network_policy"]=="deny-all" and kwargs["destroy"] and not kwargs["persistent"]
        with TemporaryDirectory() as folder:
            box=Path(folder)
            async def upload(name, payload):
                assert name=="inputs.tgz"
                (box/name).write_bytes(payload)
                with tarfile.open(fileobj=BytesIO(payload),mode="r:gz") as archive:
                    archive.extractall(box,filter="data")
                assert (box/"runner.py").read_bytes()==Path(org_native.__file__).read_bytes()
                assert not (box/"src/.git").exists()
                (box/"tmp").mkdir()
            async def run(command,args,**options):
                assert command=="python3" and args[:5]==["-I","-B","-S","-u","-c"]
                assert sha256((box/"inputs.tgz").read_bytes()).hexdigest()==args[-4]
                assert "snapshot" not in args[-1]
                job,tests,profile=args[-3],json.loads(args[-2]),json.loads(args[-1])
                target=profile["profile"]
                assert (box/"src"/TARGETS[target]).read_text()==("old" if job=="reproduction" else "new")
                assert (box/"src"/tests[0]).read_text()=="regression"
                self.commands.append(job)
                def command(argv,root,env):
                    assert "HOME" in env and env["GOPROXY"]=="off" and env["CARGO_NET_OFFLINE"]=="true"
                    if argv==org_native.commands(profile,"repeat")[0][-1]:
                        return result(target,job=="reproduction")
                    return 0,"build passed"
                with TemporaryFile() as fd,patch.object(org_native,"_command",side_effect=command), \
                        patch.object(Path,"cwd",return_value=box),patch.object(sys,"argv",["runner",json.dumps([fd.fileno(),job,tests,profile])]):
                    code=org_native.main()
                    fd.seek(0)
                    answer=json.dumps([code,fd.read().hex(),b64encode(b"fixture").decode()])
                return NS(returncode=0,session_id=kwargs["name"],stdout=answer)
            yield NS(current_session=NS(id=kwargs["name"],network_policy=NS(mode="deny-all"),
                fs=NS(write_bytes=upload),run_command=run))
    async def aclose(self):
        pass


class NativeProfiles(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{},clear=True))
        for key in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(key,side_effect=AssertionError("offline")))

    def test_no_shell_or_environment_supplied_commands(self):
        spec=dict(profile="core-cpp",snapshot="snap_fixture")
        for bad in (dict(profile="other"),dict(snapshot=""),dict(module="../src"),
                    dict(module="/src"),dict(module="-arg"),dict(commands=["anything"]),dict(build="binary")):
            with self.assertRaises(eng.Refused):
                cloud_profiles.parse(dict(spec,**bad))
        for value in ("[]","{","null",json.dumps({"unknown/repo":spec})):
            with self.assertRaises(eng.Refused),patch.dict(os.environ,{"CLOUD_ENGINEERING_PROFILES":value}):
                cloud_profiles.configured({REPO})

    def test_compilation_and_setup_errors_cannot_count_as_reproduction(self):
        for target in TARGETS:
            for failed in (False,True):
                self.assertTrue(org_native.verdict(target,*result(target,failed)))
            self.assertFalse(org_native.verdict(target,2,"compilation failed"))
        self.assertFalse(org_native.verdict("sysgeth-go",1,'{"Action":"fail"}'))
        self.assertFalse(org_native.verdict("zksys-rust",101,"error: could not compile"))
        self.assertFalse(org_native.verdict("core-cpp",1,"linker error"))
        self.assertFalse(org_native.verdict("pali-ts",1,'{"testResults":[]}'))

    def test_all_profiles_issue_to_5_receipts_and_private_review(self):
        for target,file in TARGETS.items():
            with self.subTest(target=target),TemporaryDirectory() as folder:
                self.check(Path(folder).resolve(),target,file)

    def check(self,folder,target,file):
        src=folder/"project"
        (src/file).parent.mkdir(parents=True)
        (src/file).write_text("old")
        eng._git(src,"init","--quiet","--template=")
        eng._git(src,"add",file)
        eng._git(src,"-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","Base")
        base=eng._head(src)
        config=dict(profile=target,snapshot="snap_fixture")
        os.environ.update(CLOUD_REPOSITORIES=REPO+"@"+base,CLOUD_ENGINEERING_PROFILES=json.dumps({REPO:config}))
        sdk=Sandbox(config)
        s=hosted(folder/"workspace.sqlite",SOURCES)
        s.org_api_model="hosted-issue-model"
        s.org_cloud_engineering=True
        s.org_parallelism=1
        test=org_native.regression(config)
        def model(name,model,context,schema,instructions,**kwargs):
            self.assertEqual(name,"engineering_issue")
            self.assertEqual(context["issue"]["native"]["test_pattern"],test)
            self.assertNotIn(config["snapshot"],str(context))
            kwargs["before_send"]()
            return dict(changes=[dict(path=file,before="old",content="new"),
                                 dict(path=test,before="",content="regression")],tests=[test],
                        title="Check example",summary="Changed example",drafts=[],read=[],search=[]),(45,10)
        s.org_api_request=model
        org_store.init(s.db_path,NOW)
        repo,=cloud_source.configure(s)
        organization.act(s,dict(action="start",version=1,request_id="start",budget=10,concurrency=1),now=NOW)
        assignment=dict(action="code_issue",version=2,request_id="assign",repo=REPO,base=base,
            approved=True,submit_pr=False,model=s.org_api_model,confirm_source=True,confirm_sandbox=True,
            registration=repo["registration"],description="Update example")
        organization.act(s,assignment,now=NOW)
        with patch.object(cloud_source,"checkout",return_value=nullcontext(src)),patch.object(cloud_ci,"_sdk",return_value=sdk):
            self.assertTrue(org_builder.process(s,lambda:NOW))
        with org_store.database(s.db_path) as db:
            row,=cloud_engineering._rows(db)
            self.assertEqual(row["status"],"ready",row["detail"])
            item=cloud_engineering._job(db,row,cloud_engineering._repositories(db),detail=True)
            self.assertTrue(item["reviewable"])
            self.assertEqual(item["native"],cloud_profiles.scope(config))
            self.assertEqual(sdk.commands,list(eng._LOCAL))
            self.assertEqual(row["sandbox_starts"],5)
        self.assertEqual(eng._head(src),base)
        os.environ["CLOUD_ENGINEERING_PROFILES"]=json.dumps({REPO:dict(config,snapshot="snap_changed")})
        updated,=cloud_source.configure(s)
        self.assertNotEqual(updated["registration"],repo["registration"])
        return s,assignment,updated

    def test_fresh_snapshot_allows_one_new_assignment_for_a_historical_private_patch(self):
        with TemporaryDirectory() as folder:
            s,assignment,updated=self.check(Path(folder).resolve(),"sysgeth-go",TARGETS["sysgeth-go"])
            with org_store.database(s.db_path) as db:
                version=org_store.settings(db)["version"]
                old,=cloud_engineering._rows(db)
                item=cloud_engineering._job(db,old,cloud_engineering._repositories(db),detail=True)
                self.assertTrue(item["historical"] and not item["reviewable"] and not item["reassignable"])
            with self.assertRaises(org_store.Conflict):
                organization.act(s,dict(assignment,request_id="stale",version=version),now=NOW)
            fresh=dict(assignment,registration=updated["registration"],request_id="fresh",version=version)
            organization.act(s,fresh,now=NOW)
            with org_store.database(s.db_path) as db:
                version=org_store.settings(db)["version"]
                rows=db.execute("SELECT status,registration FROM org_coding ORDER BY id")
                self.assertEqual([tuple(row) for row in rows],
                                 [("ready",assignment["registration"]),("queued",updated["registration"])])
            with self.assertRaisesRegex(org_store.Conflict,"already assigned"):
                organization.act(s,dict(fresh,request_id="duplicate",version=version),now=NOW)
