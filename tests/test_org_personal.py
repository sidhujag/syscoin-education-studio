"""Local identity metadata only. No provider or user data."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_calendar, org_personal as directory, org_public, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


MEMO=dict(action="remember",id=0,revision=0,channel="email",label="Design",
          identifier="design@example.invalid")


def seed_account(db,actor,data=MEMO):
    """Synthetic historical rows only; no hosted model writer."""
    db.execute(directory.SCHEMA)
    db.execute("""INSERT INTO org_personal_accounts(member_id,revision,channel,label,identifier)
        VALUES(%s,1,%s,%s,%s)""",(actor,data["channel"],data["label"],
                             directory._identifier(data["channel"],data["identifier"])))


class PersonalDirectory(TestCase):
    now=1_800_000_000

    def setUp(self):
        self.path=seeded_roster.init(self,now=self.now)
        self.writer=self.enterContext(ExitStack())
        self.db=self.writer.enter_context(store.database(self.path,write=True))
        self.who=store.member(self.db,"rpc")
        self.context={"you":{"id":"rpc"}}

    def snapshot(self,context):
        counts=directory._counts(self.db,self.who["id"],self.now)
        if counts:
            context["personal_accounts"]=counts
        return context

    def read(self,actor="rpc"):
        inputs=SimpleNamespace(personal_views=[])
        rows=directory.lookup(self.db,store.member(self.db,actor),"@accounts",inputs,
                              self.now,{"you":{"id":actor}})["accounts"]
        return rows,inputs

    def saved(self,data):
        seed_account(self.db,self.who["id"],data)

    def link(self,actor="rpc",address="office@example.invalid"):
        self.db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
            VALUES(%s,'email','agentmail','private-provider-id',%s,'agentmail',%s)""",(actor,address,self.now))
        self.db.execute("INSERT INTO org_mail_pool VALUES('agentmail',1,1,0)")

    def project(self):
        # The historical metadata reader is retained, not the hosted project
        # provisioner. Seed only its immutable archived connection facts.
        self.db.execute(org_public.SCHEMA[0])
        self.db.execute("""INSERT INTO org_public_accounts(provider,revision,member_id,handle,account_id,
            purpose,subreddit,custodian,writable,fee,state,connected,checked,next_at,cursor)
            VALUES('x',1,'rpc','project','714915','education','','Human operator',0,400000,'ready',%s,%s,%s,%s)""",
            (self.now,self.now,self.now,self.now))

    def test_summary_has_no_details_and_rechecks_exact_counts(self):
        context={"you":{"id":"rpc"}}
        self.snapshot(context)
        self.assertNotIn("personal_accounts",context)
        self.link()
        self.project()
        self.saved(MEMO)
        self.snapshot(context)
        self.assertEqual(context["personal_accounts"],dict(remembered=1,verified=1,project=1))
        self.assertNotIn("example.invalid",str(context))
        self.assertTrue(directory.summary_current(self.db,self.who,context,self.now))
        self.db.execute("UPDATE org_public_accounts SET state='disconnected'")
        self.assertFalse(directory.summary_current(self.db,self.who,context,self.now))

    def test_multiple_accounts_survive_reopen_without_authority(self):
        for channel,identifier in (("email","second@example.invalid"),("email","third@example.invalid"),
                                    ("x","@design"),("x","tester"),("reddit","design"),("social","other")):
            self.saved(dict(MEMO,channel=channel,identifier=identifier,label="Diseño"))
        self.writer.close()
        cold=reopen_workspace(self,self.path)
        with store.database(cold) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            result=directory.lookup(db,store.member(db,"rpc"),"@accounts",SimpleNamespace(personal_views=[]),
                                    self.now+100,self.context)
            self.assertEqual(len(result["accounts"]),6)
            self.assertEqual({r["source"] for r in result["accounts"]},{"remembered"})
            self.assertEqual(len({r["id"] for r in result["accounts"]}),6)
            self.assertFalse(cloud_calendar.contacts(db))
            for table in ("org_accounts","org_mail_requests","org_notes","org_events"):
                self.assertFalse(db.execute("SELECT 1 FROM "+table).fetchone())
            self.assertFalse(org_public.installed(db))

    def test_project_operator_is_separate_and_has_no_credentials(self):
        self.link()
        self.project()
        self.db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
            VALUES('rpc','reddit','reddit','external-id','local_user','reference',%s)""",(self.now,))
        rows,inputs=self.read()
        self.assertEqual([(r["source"],r["identifier"]) for r in rows],
            [("verified","office@example.invalid"),("verified","local_user"),("project","project")])
        for r in rows:
            self.assertEqual(set(r),{"source","identifier","label","channel"})
        for value in ("714915","private-provider-id","external-id","reference","Human operator"):
            self.assertNotIn(value,str(rows))
        self.assertTrue(directory.current(self.db,self.now,inputs.personal_views))
        self.assertEqual(self.read("coordinator")[0],[])
        self.assertEqual(self.read("engineering")[0],[])

    def test_read_is_bound_to_connection_revision_not_poll_time(self):
        self.link()
        self.project()
        _,inputs=self.read()
        self.db.execute("UPDATE org_accounts SET checked_at=checked_at+1")
        self.assertTrue(directory.current(self.db,self.now+1,inputs.personal_views))
        self.db.execute("UPDATE org_mail_pool SET revision=2")
        self.assertFalse(directory.current(self.db,self.now+1,inputs.personal_views))
        self.now+=1
        _,inputs=self.read()
        self.db.execute("UPDATE org_public_accounts SET revision=2")
        self.assertFalse(directory.current(self.db,self.now,inputs.personal_views))
        self.db.execute("UPDATE org_public_accounts SET state='pending'")
        self.db.execute("UPDATE org_mail_pool SET enabled=0")
        self.assertEqual(self.read()[0],[])

    def test_no_new_authority_or_metadata_from_other_actors(self):
        self.link("engineering")
        self.saved(MEMO)
        self.assertEqual(len(self.read()[0]),1)
        for actor in ("engineering","coordinator","auxpow"):
            rows,inputs=self.read(actor)
            self.assertNotIn(MEMO["identifier"],str(rows))
        for query in ("@accounts:engineering","@accounts:1","@accounts rpc","@accounts:"):
            self.assertEqual(directory.lookup(self.db,self.who,query,SimpleNamespace(personal_views=[]),
                                              self.now,self.context),{"accounts":[]})

    def test_no_read_in_shared_or_ambiguous_context(self):
        self.saved(MEMO)
        for ctx in (None,{},{"you":{"id":"engineering"}},*(dict(self.context,**extra) for extra in (
            {"group_request":{}},{"team_result":{}},{"huddle":{}},{"public":True},{"shared":True},
            {"group_review":[]},{"group_id":1},{"decision_request":{}},{"simulation":True},
            {"reading_project":0},{"voice_request":{"source":"Meet"}},{"voice_followup":{"source":"Meet"}}))):
            with self.subTest(context=ctx):
                inputs=SimpleNamespace(personal_views=[])
                self.assertEqual(directory.lookup(self.db,self.who,"@accounts",inputs,self.now,ctx),{"accounts":[]})
                self.assertEqual(inputs.personal_views,[])
        self.assertEqual(len(self.read()[0]),1)
        self.assertTrue(directory._private(self.db,self.who,dict(self.context,voice_request={"source":"Studio call"})))

    def test_reader_and_role_replacement_cannot_reuse_old_identity(self):
        self.saved(MEMO)
        self.link()
        self.project()
        rows,inputs=self.read()
        self.db.execute("INSERT INTO org_reading VALUES('rpc',NULL)")
        self.assertFalse(directory.current(self.db,self.now,inputs.personal_views))
        self.assertFalse(self.read()[0])
        self.db.execute("DELETE FROM org_reading")
        actor=store.retire(self.db,self.now+1,self.who,"New assignment",True,owner=True)
        self.assertFalse(directory.current(self.db,self.now+2,inputs.personal_views))
        self.assertFalse(directory.lookup(self.db,self.who,"@accounts",inputs,self.now+2,self.context)["accounts"])
        self.assertEqual(self.read(actor)[0],[])

    def test_historical_revision_and_removal_invalidate_prior_read(self):
        self.saved(MEMO)
        rows,first=self.read()
        _,second=self.read()
        before=rows[0]
        self.db.execute("UPDATE org_personal_accounts SET label='Spain',revision=2,identifier='new@example.invalid'")
        self.assertFalse(directory.current(self.db,self.now,first.personal_views))
        self.assertFalse(directory.current(self.db,self.now,second.personal_views))
        rows,latest=self.read()
        self.assertEqual((rows[0]["revision"],rows[0]["label"]),(2,"Spain"))
        self.db.execute("DELETE FROM org_personal_accounts")
        self.assertFalse(self.read()[0])
        self.assertFalse(directory.current(self.db,self.now,latest.personal_views))
        self.saved(MEMO)
        self.assertNotEqual(self.read()[0][0]["id"],before["id"])

    def test_empty_lookup_and_unrelated_member_changes(self):
        _,mine=self.read()
        _,theirs=self.read("engineering")
        self.saved(MEMO)
        self.assertFalse(directory.current(self.db,self.now,mine.personal_views))
        self.assertTrue(directory.current(self.db,self.now,theirs.personal_views))
        self.assertEqual(len(self.read()[0]),1)

    def test_wrong_member_provider_unverified_or_bad_handle_not_projected(self):
        self.link()
        self.project()
        for slot in ("agentmail:engineering","unknown","botsinbox:engineering"):
            self.db.execute("UPDATE org_accounts SET provider=%s",(slot,))
            self.assertEqual([r["source"] for r in self.read()[0]],["project"])
        self.db.execute("UPDATE org_accounts SET provider='agentmail:rpc'")
        self.assertEqual([r["source"] for r in self.read()[0]],["verified","project"])
        self.db.execute("UPDATE org_accounts SET issue='provider temporarily unavailable'")
        self.db.execute("UPDATE org_public_accounts SET handle='https://example.invalid'")
        self.assertEqual(self.read()[0],[])
        self.db.execute("UPDATE org_accounts SET issue='',checked_at=NULL")
        self.assertEqual(self.read()[0],[])
