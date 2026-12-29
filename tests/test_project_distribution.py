"""Retained public project receipts are read-only; current agents use their own feed.

Do not reconstruct the removed central project account or publication engine.
The active driver/authority/unknown-send tests are test_agent_social and
test_agent_actions; this fixture only seeds exact previously saved records.
"""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from studio import org_distribution as distribution, org_grants, org_public
from studio import org_store as store, project_channels
from tests.historical_workspace_fixture import History


class HistoricalDistribution(History):
    def setUp(self):
        super().setUp()
        for target in ("socket.getaddrinfo","socket.socket.connect",
                       "studio.project_channels.Folder.verify","studio.project_channels.Mastodon.verify",
                       "studio.project_channels._put"):
            guard=self.enterContext(patch(target,side_effect=AssertionError("History must not dispatch")))
            self.addCleanup(guard.assert_not_called)

    def seed(self):
        with store.database(self.path,write=True) as db:
            for stmt in distribution._SCHEMA:
                db.execute(stmt)
            for account,provider,operator,responder,rev in (
                    ("inventory","folder","marketing","community",1),
                    ("another","mastodon","community","marketing",2)):
                binding="historical-"+account
                db.execute("""INSERT INTO org_channels(binding,account,provider,handle,destination,uid,
                    operator,responder,revision,custodian,fee,modes,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (binding,account,provider,"Fixture","fixture.invalid","42",operator,responder,rev,
                     "Private custodian",0,store.compact(["text","reply"]),"ready"))
            now=self.now
            for key,binding,state,actor,mode in (
                    (1,"historical-inventory","unknown","marketing","text"),
                    (2,"historical-inventory","sent","community","reply"),
                    (3,"historical-another","sent","community","text")):
                target=f"fixture:{binding}:{mode}"
                db.execute("""INSERT INTO org_grants(id,actor,team,action,target,created_at,expires_at,
                    day_limit,limit_micros,max_micros,evidence,remedy)
                    VALUES(%s,%s,0,'publish',%s,%s,%s,%s,0,0,'Private approval','Manual verification')""",
                    (key,actor,target,now-10,now+100,1))
                db.execute("""INSERT INTO org_grant_claims(id,grant_id,revision,actor,action,target,
                    request_id,evidence,started,max_micros,outcome,receipt)
                    VALUES(%s,%s,1,%s,'publish',%s,%s,%s, %s,0,%s,%s)""",
                    (key,key,actor,target,"request-"+str(key),"Private source",now,
                     "unknown" if state=="unknown" else "succeeded","prior-receipt-"+str(key)))
                info={"private":"Do not return this stored payload"}
                db.execute("""INSERT INTO org_channel_jobs(id,binding,account,mode,author,reviewer,
                    grant_id,grant_revision,epoch,created,reviewed,data,digest,operation,state,claim,
                    remote,media,attempted,sent,verified,counters,closure)
                    VALUES(%s,%s,%s,%s,%s,'coordinator',%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (key,binding,binding.removeprefix("historical-"),mode,actor,key,store.settings(db)["epoch"],
                     now,now,store.compact(info),sha256(str(key).encode()).hexdigest(),"op-"+str(key),state,key,
                     "native-"+str(key) if state=="sent" else None,"media-2" if key==2 else None,
                     now,now if state=="sent" else None,now if state=="sent" else None,
                     store.compact(dict(replies=3)) if state=="sent" else None,"Private closure"))

    def test_empty_projection_has_no_creation(self):
        with store.database(self.path) as db:
            before=tuple(db.execute("SELECT relname,relkind FROM pg_class WHERE relnamespace=current_schema()::regnamespace ORDER BY relname"))
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(distribution.view(db),[])
            self.assertNotIn("channels",org_public.view(db,self.now))
            self.assertEqual(tuple(db.execute("SELECT relname,relkind FROM pg_class WHERE relnamespace=current_schema()::regnamespace ORDER BY relname")),before)

    def test_unresolved_historical_receipts_keep_original_author_and_priority(self):
        self.seed()
        with store.database(self.path) as db:
            before=tuple(db.execute("SELECT count(*),sum(id) FROM org_channel_jobs").fetchone())
            prior=list(map(tuple,db.execute("SELECT id,outcome,receipt FROM org_grant_claims ORDER BY id")))
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            rows=org_public.view(db,self.now)["channels"]
            self.assertEqual([r["id"] for r in rows],[1,3,2])
            first=rows[0]
            self.assertEqual((first["operator"],first["author"],first["reviewer"],first["mode"],first["state"],
                              first["remote"],first["verified"]),("marketing","marketing","coordinator","text","unknown",None,None))
            reply=rows[-1]
            self.assertEqual((reply["author"],reply["reviewer"],reply["mode"],reply["remote"],reply["media"],
                              reply["counters"]),("community","coordinator","reply","native-2","media-2",{"replies":3}))
            self.assertEqual(rows[1]["revision"],2)
            for secret in ("Private custodian","Private approval","Private source","Private closure","prior-receipt",
                           "Do not return this stored payload"):
                self.assertNotIn(secret,repr(rows))
        self.restart()
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(org_public.view(db,self.now)["channels"],rows)
            self.assertEqual(tuple(db.execute("SELECT count(*),sum(id) FROM org_channel_jobs").fetchone()),before)
            self.assertEqual(list(map(tuple,db.execute("SELECT id,outcome,receipt FROM org_grant_claims ORDER BY id"))),prior)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_equal_native_uids_in_distinct_folders_keep_exact_binding(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        identities={}
        with store.database(self.path,write=True) as db:
            for stmt in distribution._SCHEMA:
                db.execute(stmt)
            for name,operator in (("First","marketing"),("Second","community")):
                directory=root/name;directory.mkdir()
                identity=project_channels.Folder(directory,"42","Fixture",revision=1).identity
                identities[name]=identity.binding
                db.execute("""INSERT INTO org_channels(binding,account,provider,handle,destination,uid,
                    operator,revision,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (identity.binding,identity.account,identity.provider,identity.handle,name,identity.uid,operator,identity.revision,"ready"))
        def read():
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertFalse(db.execute("SELECT 1 FROM org_channel_jobs").fetchone())
                return org_public.view(db,self.now)["channels"]
        rows=read()
        self.assertEqual(len(rows),2)
        self.assertEqual({row["account_id"] for row in rows},{"42"})
        self.assertEqual({row["destination"]:row["binding"] for row in rows},identities)
        self.assertEqual(len(set(identities.values())),2)
        self.restart()
        self.assertEqual({row["destination"]:row["binding"] for row in read()},identities)
