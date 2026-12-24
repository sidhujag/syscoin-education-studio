"""Local identity metadata only. No provider or user data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_calendar, org_personal as directory, org_public, org_store as store
from tests import seeded_roster


MEMO=dict(action="remember",id=0,revision=0,channel="email",label="Design",
          identifier="design@example.invalid")


def edit(row,action="forget",**data):
    return dict(action=action,id=row["id"],revision=row["revision"],**data)


class PersonalDirectory(TestCase):
    now=1_800_000_000

    def setUp(self):
        folder=self.enterContext(TemporaryDirectory())
        self.path=Path(folder)/"org"
        seeded_roster.init(self.path,self.now)
        self.db=self.enterContext(store.database(self.path,write=True))
        self.who=store.member(self.db,"rpc")
        self.context={"you":{"id":"rpc"}}

    def offer(self,context):
        schema={"properties":{},"required":[]}
        text=directory.offer(self.db,self.who,context,schema,self.now)
        return text,schema

    def read(self,actor="rpc"):
        inputs=SimpleNamespace(personal_views=[])
        rows=directory.lookup(self.db,store.member(self.db,actor),"@accounts",inputs,
                              self.now,{"you":{"id":actor}})["accounts"]
        return rows,inputs

    def save(self,data,inputs=None):
        return directory.apply(self.db,self.who,self.context,{"personal_account":data},self.now,inputs=inputs)

    def saved(self,data,inputs=None):
        receipt=self.save(data,inputs)
        self.assertIs(type(receipt),str)
        self.assertNotIn(data.get("identifier","@"),receipt)

    def link(self,actor="rpc",address="office@example.invalid"):
        self.db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
            VALUES(?,'email','agentmail','private-provider-id',?,'agentmail',?)""",(actor,address,self.now))
        self.db.execute("INSERT INTO org_mail_pool VALUES('agentmail',1,1,0)")

    def project(self):
        org_public.configure(self.db,self.now,"x",1,dict(member_id="rpc",handle="project",account_id="714915",
            purpose="education",subreddit="",custodian="Human operator",writable=False,approved=True,fee=400000))
        self.db.execute("UPDATE org_public_accounts SET state='ready',checked=?",(self.now,))

    def test_summary_strict_action_and_no_details_by_default(self):
        context={"you":{"id":"rpc"}}
        text,schema=self.offer(context)
        self.assertIn("@accounts",text)
        self.assertNotIn("personal_accounts",context)
        self.assertIn("personal_account",schema["required"])
        for obj in schema["properties"]["personal_account"]["anyOf"][1:]:
            self.assertFalse(obj["additionalProperties"])
            self.assertEqual(set(obj["required"]),set(obj["properties"]))
            self.assertTrue(set(obj["properties"])<=set(MEMO))
        self.link()
        self.project()
        self.saved(MEMO)
        self.offer(context)
        self.assertEqual(context["personal_accounts"],dict(remembered=1,verified=1,project=1))
        self.assertNotIn("example.invalid",str(context))
        self.assertTrue(directory.summary_current(self.db,self.who,context,self.now))
        self.db.execute("UPDATE org_public_accounts SET state='disconnected'")
        self.assertFalse(directory.summary_current(self.db,self.who,context,self.now))

    def test_multiple_accounts_survive_reopen_without_authority(self):
        for channel,identifier in (("email","second@example.invalid"),("email","third@example.invalid"),
                                    ("x","@design"),("x","tester"),("reddit","design"),("social","other")):
            self.saved(dict(MEMO,channel=channel,identifier=identifier,label="Diseño"))
        self.db.commit()
        seeded_roster.init(self.path,self.now+100)
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            result=directory.lookup(db,store.member(db,"rpc"),"@accounts",SimpleNamespace(personal_views=[]),
                                    self.now+100,self.context)
            self.assertEqual(len(result["accounts"]),6)
            self.assertEqual({r["source"] for r in result["accounts"]},{"remembered"})
            self.assertEqual(len({r["id"] for r in result["accounts"]}),6)
            self.assertFalse(cloud_calendar.contacts(db))
            for table in ("org_accounts","org_mail_requests","org_notes","org_events"):
                self.assertFalse(db.execute("SELECT 1 FROM "+table).fetchone())
            self.assertFalse(org_public.installed(db))

    def test_project_operator_is_separate_and_neither_source_is_editable(self):
        self.link()
        self.project()
        self.db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
            VALUES('rpc','reddit','reddit','external-id','local_user','reference',?)""",(self.now,))
        rows,inputs=self.read()
        self.assertEqual([(r["source"],r["identifier"]) for r in rows],
            [("verified","office@example.invalid"),("verified","local_user"),("project","project")])
        for r in rows:
            self.assertEqual(set(r),{"source","identifier","label","channel"})
            self.assertIsInstance(self.save(dict(MEMO,channel=r["channel"],identifier=r["identifier"])),store.Held)
        for value in ("714915","private-provider-id","external-id","reference","Human operator"):
            self.assertNotIn(value,str(rows))
        self.assertIsInstance(self.save(dict(action="forget",id=1,revision=1),inputs),store.Held)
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
            self.assertIsInstance(self.save(edit(self.read()[0][0]),inputs),store.Held)
        for query in ("@accounts:engineering","@accounts:1","@accounts rpc","@accounts:"):
            self.assertEqual(directory.lookup(self.db,self.who,query,SimpleNamespace(personal_views=[]),
                                              self.now,self.context),{"accounts":[]})

    def test_no_offer_or_read_or_write_in_shared_or_ambiguous_context(self):
        self.saved(MEMO)
        for ctx in (None,{},{"you":{"id":"engineering"}},*(dict(self.context,**extra) for extra in (
            {"group_request":{}},{"team_result":{}},{"huddle":{}},{"public":True},{"shared":True},
            {"group_review":[]},{"group_id":1},{"decision_request":{}},{"simulation":True},
            {"reading_project":0},{"voice_request":{"source":"Meet"}},{"voice_followup":{"source":"Meet"}}))):
            with self.subTest(context=ctx):
                self.assertEqual(self.offer(ctx),("",dict(properties={},required=[])))
                inputs=SimpleNamespace(personal_views=[])
                self.assertEqual(directory.lookup(self.db,self.who,"@accounts",inputs,self.now,ctx),{"accounts":[]})
                self.assertEqual(inputs.personal_views,[])
                self.assertIsInstance(directory.apply(self.db,self.who,ctx,dict(personal_account=dict(
                    MEMO,identifier="other@example.invalid")),self.now),store.Held)
        self.assertEqual(len(self.read()[0]),1)
        self.assertIn("@accounts",self.offer(dict(self.context,voice_request={"source":"Studio call"}))[0])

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
        self.assertIsInstance(self.save(edit(rows[-1]),inputs),store.Held)
        self.assertEqual(self.read(actor)[0],[])

    def test_concurrent_edits_and_forget_need_current_read(self):
        self.saved(MEMO)
        rows,first=self.read()
        _,second=self.read()
        before=rows[0]
        change=edit(before,"revise",label="Spain",channel="email",identifier="new@example.invalid")
        self.assertIsInstance(self.save(change),store.Held)
        self.saved(change,first)
        self.assertFalse(directory.current(self.db,self.now,second.personal_views))
        self.assertIsInstance(self.save(edit(before),second),store.Held)
        rows,latest=self.read()
        self.assertEqual((rows[0]["revision"],rows[0]["label"]),(2,"Spain"))
        self.assertIsInstance(self.save(edit(before),latest),store.Held)
        self.saved(edit(rows[0]),latest)
        self.assertFalse(self.read()[0])
        self.assertFalse(directory.current(self.db,self.now,latest.personal_views))
        self.saved(MEMO)
        self.assertNotEqual(self.read()[0][0]["id"],before["id"])

    def test_empty_lookup_and_unrelated_member_changes(self):
        _,mine=self.read()
        _,theirs=self.read("engineering")
        self.saved(MEMO,mine)
        self.assertFalse(directory.current(self.db,self.now,mine.personal_views))
        self.assertTrue(directory.current(self.db,self.now,theirs.personal_views))
        self.assertIsInstance(self.save(dict(MEMO,identifier="other@example.invalid"),mine),store.Held)
        self.assertIsInstance(self.save(dict(MEMO,identifier="DESIGN@EXAMPLE.INVALID")),store.Held)
        self.assertEqual(len(self.read()[0]),1)

    def test_sensitive_or_malformed_data_is_never_echoed_or_stored(self):
        for data in (dict(MEMO,key="forbidden"),dict(MEMO,member_id="other"),dict(MEMO,source="verified"),
                     dict(MEMO,channel="wallet"), dict(MEMO,id=False),dict(MEMO,revision=True),
                     dict(MEMO,identifier=None), dict(MEMO,label="https://example.invalid"),dict(MEMO,label="seed phrase"),
                     dict(MEMO,label="private key"),dict(MEMO,label="Test\nLabel"),dict(MEMO,label="safe\u202elabel"),
                     dict(MEMO,identifier="sk-"+"a"*21+"@example.invalid"),dict(MEMO,label="login:pass"),
                     *(dict(MEMO,channel="social",identifier=value) for value in (
                         "https://example.invalid","www.example.invalid","x.com/name","am_"+"a"*14,
                         "0x"+"a"*18,"sys1"+"a"*18,"123456","example secret","passphrase","ghp_test",
                         "sk-proj-synthetic","one two three four five six seven eight nine ten eleven twelve"))):
            with self.subTest(channel=data["channel"]):
                receipt=self.save(data)
                self.assertIsInstance(receipt,store.Held)
                self.assertNotIn(str(data.get("identifier")),receipt)
        self.assertEqual(self.read()[0],[])
        self.assertFalse(self.db.execute("SELECT 1 FROM org_notes").fetchone())

    def test_wrong_member_provider_unverified_or_bad_handle_not_projected(self):
        self.link()
        self.project()
        for slot in ("agentmail:engineering","unknown","botsinbox:engineering"):
            self.db.execute("UPDATE org_accounts SET provider=?",(slot,))
            self.assertEqual([r["source"] for r in self.read()[0]],["project"])
        self.db.execute("UPDATE org_accounts SET provider='agentmail:rpc'")
        self.assertEqual([r["source"] for r in self.read()[0]],["verified","project"])
        self.db.execute("UPDATE org_accounts SET issue='provider temporarily unavailable'")
        self.db.execute("UPDATE org_public_accounts SET handle='https://example.invalid'")
        self.assertEqual(self.read()[0],[])
        self.db.execute("UPDATE org_accounts SET issue='',checked_at=NULL")
        self.assertEqual(self.read()[0],[])

    def test_duplicate_after_lost_ack_and_rollback(self):
        self.db.execute("SAVEPOINT commit_turn")
        self.saved(MEMO)
        self.db.execute("ROLLBACK TO commit_turn")
        self.assertEqual(self.read()[0],[])
        self.db.execute("RELEASE commit_turn")
        self.saved(MEMO)
        self.assertIsInstance(self.save(MEMO),store.Held)
        rows,inputs=self.read()
        self.assertEqual(len(rows),1)
        change=edit(rows[0],"revise",label="Office",channel="x",identifier="@NewName")
        self.saved(change,inputs)
        self.assertIsInstance(self.save(change,inputs),store.Held)
        updated,latest=self.read()
        self.assertEqual([(r["identifier"],r["revision"]) for r in updated],[("NewName",2)])
        self.assertIsInstance(self.save(dict(MEMO,channel="x",identifier="newname")),store.Held)
        self.assertTrue(directory.current(self.db,self.now,latest.personal_views))

    def test_foreign_read_cannot_authorize_an_edit_even_with_exact_ids(self):
        self.saved(MEMO)
        rows,inputs=self.read()
        who=store.member(self.db,"engineering")
        self.assertIsInstance(directory.apply(self.db,who,{"you":{"id":"engineering"}},
            {"personal_account":edit(rows[0])},self.now,inputs=inputs),store.Held)
        self.assertTrue(directory.current(self.db,self.now,inputs.personal_views))
        self.assertEqual(self.read()[0],rows)
