"""Disposable native shared workspace and synthetic in-memory keys only."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
import traceback
from unittest import TestCase
from unittest.mock import patch
from psycopg import DataError, IntegrityError

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import org_private_records as private, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_signed_checks import stored_text
from studio.pg_org import Result


NOW=1_800_000_000
A,B="protocol","auxpow"
BINDING=("reddit","fixture-account-173")
LABEL="Travel schedule"
NOTE="Meet a friend at the quiet lilac café."
ALIAS="Community desk"
OPAQUE=b"fixture-service-value-Q7xy"


class PrivateRecords(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW)
        self.key=AESGCM.generate_key(bit_length=256)
        self.records=self.open()

    def open(self,*,key=None,namespace="workspace-1",adapters=None,member_cipher=None):
        return private.Records(AESGCM(key or self.key),namespace=namespace,adapters=adapters,
                               member_cipher=member_cipher)

    def seed(self,db):
        note=self.records.put_note(db,A,"first",0,LABEL,NOTE)
        credential=self.records.put_credential(db,A,"second",0,ALIAS,BINDING,OPAQUE)
        return [note,credential]

    def test_empty_read_does_not_modify_the_workspace(self):
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(self.records.list(db,A),[])
            self.assertEqual(self.records.count(db,A),0)
            self.assertFalse(db.table_exists("org_private_records"))
            self.assertFalse(db.table_exists("org_private_index"))

    def test_restart_and_exact_account(self):
        with store.database(self.path,write=True) as db:
            metadata=self.seed(db)
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()
        adapters={(A,*BINDING):lambda value:value==OPAQUE}
        reopened=self.open(adapters=adapters)
        adapters.clear()
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(reopened.list(db,A),metadata)
            self.assertEqual(metadata,[dict(slot="first",kind="note",label=LABEL,revision=1),
                                       dict(slot="second",kind="credential",label=ALIAS,revision=1)])
            self.assertEqual(reopened.count(db,A),2)
            self.assertEqual(reopened.read_note(db,A,"first",1),NOTE)
            self.assertIs(reopened.use_credential(db,A,"second",1,BINDING),True)
            with self.assertRaises(ValueError):
                reopened.read_note(db,A,"second",1)
            with self.assertRaises(ValueError):
                reopened.use_credential(db,A,"first",1,BINDING)

    def test_same_slot_for_two_members_never_selects_another_adapter(self):
        seen=[]
        r=self.open(adapters={(A,*BINDING):lambda data:seen.append(data) is None})
        with store.database(self.path,write=True) as db:
            self.seed(db)
            r.put_note(db,B,"first",0,LABEL,"Independent observation.")
            r.put_credential(db,B,"second",0,ALIAS,BINDING,b"opaque-different-value")
            self.assertNotEqual(r.read_note(db,A,"first",1),r.read_note(db,B,"first",1))
            with self.assertRaises(private.Unavailable):
                r.use_credential(db,B,"second",1,BINDING)
            self.assertFalse(seen)
            self.assertTrue(r.use_credential(db,A,"second",1,BINDING))
            self.assertEqual(seen,[OPAQUE])
            r.forget(db,A,"first",1)
            self.assertEqual((r.count(db,A),r.count(db,B)),(1,2))

    def test_replacement_cannot_inherit_or_impersonate(self):
        with store.database(self.path,write=True) as db:
            self.seed(db)
            replacement=store.retire(db,NOW+5,store.member(db,A),"Change of assignment.",True,owner=True)
        r=self.open(adapters={(A,*BINDING):lambda data:True})
        with store.database(self.path,write=True) as db:
            self.assertEqual(r.list(db,replacement),[])
            for who in ("owner","studio",A,"nobody"):
                with self.assertRaises(ValueError):
                    r.list(db,who)
                with self.assertRaises(ValueError):
                    r.use_credential(db,who,"second",1,BINDING)
            with self.assertRaises(store.Conflict):
                r.read_note(db,replacement,"first",1)
            r.put_credential(db,replacement,"second",0,ALIAS,BINDING,OPAQUE)
            with self.assertRaises(private.Unavailable):
                r.use_credential(db,replacement,"second",1,BINDING)

    def test_supersession_forget_and_reuse_require_exact_revision(self):
        r=self.records
        with store.database(self.path,write=True) as db:
            self.seed(db)
            self.assertEqual(r.put_note(db,A,"first",1,"Later","Updated.")["revision"],2)
            with self.assertRaises(store.Conflict):
                r.read_note(db,A,"first",1)
            with self.assertRaises(store.Conflict):
                r.forget(db,A,"first",1)
            self.assertEqual(r.read_note(db,A,"first",2),"Updated.")
            self.assertEqual(r.forget(db,A,"first",2),dict(slot="first",revision=3))
        with store.database(self.path,write=True) as db:
            self.assertEqual(self.open().count(db,A),1)
            for old in (0,1,2):
                with self.assertRaises(store.Conflict):
                    r.put_note(db,A,"first",old,LABEL,NOTE)
            with self.assertRaises(store.Conflict):
                r.read_note(db,A,"first",3)
            self.assertEqual(r.put_note(db,A,"first",3,LABEL,NOTE)["revision"],4)

    def test_wrong_binding_kind_and_obsolete_credential_never_dispatch(self):
        calls=[]
        r=self.open(adapters={(A,*BINDING):lambda value:calls.append(value) is None})
        with store.database(self.path,write=True) as db:
            self.seed(db)
            for binding in (("reddit","other"),("other",BINDING[1]),("reddit",BINDING[1].upper())):
                with self.assertRaises(ValueError):
                    r.use_credential(db,A,"second",1,binding)
                with self.assertRaises(ValueError):
                    r.put_credential(db,A,"second",1,ALIAS,binding,OPAQUE)
            with self.assertRaises(ValueError):
                r.put_note(db,A,"second",1,LABEL,NOTE)
            other=b"binary-\x00\xff-opaque-value"
            r.put_credential(db,A,"second",1,ALIAS,BINDING,other)
            with self.assertRaises(store.Conflict):
                r.use_credential(db,A,"second",1,BINDING)
            self.assertFalse(calls)
            self.assertTrue(r.use_credential(db,A,"second",2,BINDING))
            r.forget(db,A,"second",2)
            with self.assertRaises(store.Conflict):
                r.use_credential(db,A,"second",2,BINDING)
            self.assertEqual(calls,[other])

    def test_missing_key_wrong_key_and_wrong_workspace_never_overwrite(self):
        with self.assertRaises(private.Unavailable):
            private.Records(None,namespace="workspace-1")
        with store.database(self.path,write=True) as db:
            expected=self.seed(db)
            for r in (self.open(key=AESGCM.generate_key(bit_length=256)),self.open(namespace="other")):
                with self.assertRaises(private.Unavailable):
                    r.list(db,A)
                with self.assertRaises(private.Unavailable):
                    r.count(db,B)
                with self.assertRaises(private.Unavailable):
                    r.forget(db,A,"first",1)
                with self.assertRaises(private.Unavailable):
                    r.put_credential(db,A,"second",1,ALIAS,BINDING,b"new-disposable")
                with self.assertRaises(private.Unavailable):
                    r.put_note(db,B,"new",0,LABEL,NOTE)
            self.assertEqual(self.records.list(db,A),expected)
            self.assertEqual(self.records.count(db,B),0)

    def test_no_plaintext_in_storage_trace_notes_or_public_metadata(self):
        trace=[]
        with store.database(self.path,write=True) as db:
            execute=db.execute
            def record(query,params=None):
                trace.append((query,tuple(params or ())))
                return execute(query,params)
            with patch.object(db,"execute",side_effect=record):
                meta=self.seed(db)
                self.assertEqual(db.execute("SELECT count(*) FROM org_notes").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0],0)
                observed=repr(self.records)+json.dumps(meta)+json.dumps(self.records.list(db,A))
            # This native check reads every actual stored field; BYTEA is
            # represented as hex, including its encrypted label/value bytes.
            all_fields=stored_text(db).encode()
            ciphertext=tuple(tuple(row) for row in db.execute(
                "SELECT label,value,binding FROM org_private_records ORDER BY slot"))
        for term in (OPAQUE.decode(),OPAQUE[-4:].decode(),NOTE,BINDING[1]):
            self.assertNotIn(term,observed)
        for term in (OPAQUE,NOTE.encode(),LABEL.encode(),ALIAS.encode(),BINDING[1].encode()):
            self.assertNotIn(term,all_fields)
            self.assertNotIn(term.hex().encode(),all_fields)
            for label,value,binding in ciphertext:
                for field in (label,value,bytes.fromhex(binding)):
                    self.assertNotIn(term,field)
            for query,params in trace:
                self.assertNotIn(term,query.encode())
                for arg in params:
                    if isinstance(arg,(str,bytes)):
                        data=arg.encode() if isinstance(arg,str) else arg
                        self.assertNotIn(term,data)
                        self.assertNotIn(term.hex().encode(),data)

    def test_adapter_failure_and_raw_results_are_not_public(self):
        def failed(value):
            raise ValueError(value.decode())
        with store.database(self.path,write=True) as db:
            self.seed(db)
            for callback in (failed,lambda value:value,lambda value:dict(value=value)):
                with self.assertRaises(private.Unavailable) as error:
                    self.open(adapters={(A,*BINDING):callback}).use_credential(db,A,"second",1,BINDING)
                self.assertNotIn(OPAQUE.decode(),"".join(traceback.format_exception(error.exception)))
                self.assertIsNone(error.exception.__context__)
            self.assertIs(self.open(adapters={(A,*BINDING):lambda _:False}).use_credential(
                db,A,"second",1,BINDING),False)

    def test_rejected_key_material_in_label_or_note_and_no_hint(self):
        fake="sk-"+"A"*36
        with store.database(self.path,write=True) as db:
            for label in (fake,OPAQUE.decode(),"Login "+OPAQUE[-4:].decode(),"password="+fake):
                with self.assertRaises(ValueError) as error:
                    self.records.put_credential(db,A,"service",0,label,BINDING,OPAQUE)
                self.assertNotIn(label,str(error.exception))
            for text in (fake,"Password: tiny","API key=short"):
                with self.assertRaises(ValueError):
                    self.records.put_note(db,A,"note",0,LABEL,text)
            for rev in (-1,False,None,1.5,"0"):
                with self.assertRaises(ValueError):
                    self.records.put_note(db,A,"note",rev,LABEL,NOTE)
            self.assertEqual(self.records.count(db,A),0)

    def test_outer_rollback_and_caught_partial_write(self):
        with self.assertRaises(RuntimeError):
            with store.database(self.path,write=True) as db:
                self.seed(db)
                raise RuntimeError("caller rolled back")
        with store.database(self.path,write=True) as db:
            self.assertEqual(self.records.count(db,A),0)
            self.assertFalse(db.table_exists("org_private_records"))
            self.assertFalse(db.table_exists("org_private_index"))
            expected=self.seed(db)
            rows=tuple(db.execute("SELECT * FROM org_private_records ORDER BY actor,slot"))
            guards=tuple(db.execute("SELECT * FROM org_private_index ORDER BY actor"))
            db.execute("""CREATE FUNCTION private_fixture_interrupt() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'synthetic index write failure' USING ERRCODE='23514'; END; $$""")
            db.execute("""CREATE TRIGGER private_fixture_interrupted BEFORE INSERT OR UPDATE ON org_private_index
                FOR EACH ROW EXECUTE FUNCTION private_fixture_interrupt()""")
            with self.assertRaises(IntegrityError):
                self.records.forget(db,A,"second",1)
            self.assertEqual(self.records.list(db,A),expected)
            self.assertEqual(tuple(db.execute("SELECT * FROM org_private_records ORDER BY actor,slot")),rows)
            self.assertEqual(tuple(db.execute("SELECT * FROM org_private_index ORDER BY actor")),guards)

    def test_replaying_whole_previous_row_does_not_revive_forgotten_value(self):
        with store.database(self.path,write=True) as db:
            self.seed(db)
            row=db.execute("SELECT * FROM org_private_records WHERE slot='second'").fetchone()
            self.records.forget(db,A,"second",1)
            db.execute("""INSERT INTO org_private_records VALUES(%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(actor,slot) DO UPDATE SET revision=excluded.revision,kind=excluded.kind,
                binding=excluded.binding,label=excluded.label,value=excluded.value""",tuple(row))
            with self.assertRaises(private.Unavailable):
                self.records.list(db,A)
            with self.assertRaises(private.Unavailable):
                self.records.forget(db,A,"second",1)

    def test_partial_damage_and_missing_guard_are_not_empty_slots(self):
        with store.database(self.path,write=True) as db:
            self.seed(db)
            with db.transaction(force_rollback=True):
                db.execute("DROP TABLE org_private_index")
                with self.assertRaises(private.Unavailable):
                    self.records.put_note(db,B,"first",0,LABEL,NOTE)
            self.assertEqual(self.records.read_note(db,A,"first",1),NOTE)
            db.execute("UPDATE org_private_records SET value=decode(repeat('00',octet_length(value)),'hex') WHERE slot='second'")
            with self.assertRaises(private.Unavailable):
                self.records.put_credential(db,A,"second",1,ALIAS,BINDING,OPAQUE)
            db.execute("DELETE FROM org_private_index")
            with self.assertRaises(private.Unavailable):
                self.records.put_note(db,B,"first",0,LABEL,NOTE)

    def test_damaged_inventory_locks_only_its_member(self):
        seen=[]
        records=self.open(adapters={(a,*BINDING):lambda v:seen.append(v) is None for a in (A,B)})
        with store.database(self.path,write=True) as db:
            self.seed(db)
            records.forget(db,A,"first",1)
            records.put_credential(db,B,"second",0,ALIAS,BINDING,b"fixture-B-only")
            # Native TEXT cannot represent invalid UTF-8. Confirm that the
            # original malformed-byte case fails at the database boundary,
            # then use valid UTF-8 but invalid slot identity to test the guard.
            with self.assertRaises(DataError), db.transaction():
                db.execute("UPDATE org_private_records SET slot=convert_from(decode('ff','hex'),'UTF8') WHERE actor=%s AND slot='first'",(A,))
            for edit,params in (
                ("UPDATE org_private_records SET value=%s WHERE actor=%s",(bytes(30),A)),
                ("UPDATE org_private_records SET slot=%s WHERE actor=%s AND slot='first'",(" invalid slot ",A)),
                ("DELETE FROM org_private_records WHERE actor=%s AND kind='forgotten'",(A,)),
                ("DELETE FROM org_private_records WHERE actor=%s",(A,)),
                ("DELETE FROM org_private_index WHERE actor=%s",(A,)),
                ("UPDATE org_private_index SET seal=%s WHERE actor=%s",(bytes(28),A)),
                ("UPDATE org_private_index SET seal=(SELECT seal FROM org_private_index WHERE actor='auxpow') WHERE actor=%s",(A,)),
            ):
                with self.subTest(edit=edit):
                    db.execute("SAVEPOINT damage")
                    db.execute(edit,params)
                    seen.clear()
                    with self.assertRaises(private.Unavailable):
                        records.use_credential(db,A,"second",1,BINDING)
                    with self.assertRaises(private.Unavailable):
                        records.put_note(db,A,"new",0,LABEL,NOTE)
                    self.assertEqual(records.count(db,B),1)
                    self.assertTrue(records.use_credential(db,B,"second",1,BINDING))
                    self.assertEqual(seen,[b"fixture-B-only"])
                    records.put_note(db,B,"new",0,LABEL,NOTE)
                    self.assertEqual(self.open().read_note(db,B,"new",1),NOTE)
                    with self.assertRaises(private.Unavailable):
                        self.open().count(db,A)
                    db.execute("ROLLBACK TO damage")
                    db.execute("RELEASE damage")

    def test_only_the_callers_slots_are_fetched_and_only_its_seal_changes(self):
        r=self.records
        with store.database(self.path,write=True) as db:
            r.put_note(db,B,"middle",0,LABEL,NOTE)
            for i in range(64):
                r.put_note(db,A,"a"+str(i),0,LABEL,NOTE)
            seals=dict(db.execute("SELECT actor,seal FROM org_private_index"))
            fetched=[]
            next_row=Result.__next__
            def observe(result):
                row=next_row(result)
                if "slot" in row.keys() and "actor" in row.keys():
                    fetched.append((row["actor"],row["slot"]))
                return row
            with patch.object(Result,"__next__",observe):
                self.assertEqual(r.read_note(db,B,"middle",1),NOTE)
                r.put_note(db,B,"earlier",0,LABEL,NOTE)
            self.assertEqual(fetched,[(B,"middle")]*2)
            after=dict(db.execute("SELECT actor,seal FROM org_private_index"))
            self.assertEqual([k for k in after if after[k]!=seals[k]],[B])
        with store.database(self.path) as db:
            self.assertEqual([i["slot"] for i in self.open().list(db,B)],["earlier","middle"])
            self.assertEqual(self.open().count(db,A),64)

    def test_a_different_member_key_cannot_reseal_another_inventory(self):
        keys={A:AESGCM(AESGCM.generate_key(bit_length=256)),B:AESGCM(AESGCM.generate_key(bit_length=256))}
        selected=[]
        def select(actor):
            selected.append(actor)
            return keys[actor]
        with store.database(self.path,write=True) as db:
            r=self.open(member_cipher=select)
            for actor in (A,B):
                r.put_note(db,actor,"first",0,LABEL,NOTE)
                r.put_credential(db,actor,"second",0,ALIAS,BINDING,OPAQUE)
            self.assertEqual(selected,[A,A,B,B])
            with self.assertRaises(private.Unavailable):
                self.records.list(db,A)
            original=keys[A]
            keys[A]=keys[B]
        with store.database(self.path,write=True) as db:
            seen=[]
            r=self.open(member_cipher=select,adapters={(A,*BINDING):lambda value:seen.append(value) is None})
            with self.assertRaises(private.Unavailable):
                r.put_note(db,A,"first",1,LABEL,"Changed")
            with self.assertRaises(private.Unavailable):
                r.use_credential(db,A,"second",1,BINDING)
            self.assertFalse(seen)
            r.put_note(db,B,"first",1,LABEL,"Changed")
            self.assertEqual(r.read_note(db,B,"first",2),"Changed")
            keys[A]=original
            self.assertEqual(r.read_note(db,A,"first",1),NOTE)
            self.assertTrue(r.use_credential(db,A,"second",1,BINDING))
            self.assertEqual(seen,[OPAQUE])
            self.assertEqual(selected[4:],[A,A,B,B,A,A])

    def test_member_key_is_required_even_for_empty_members_and_existing_workspace_records(self):
        def failed(actor):
            raise RuntimeError(OPAQUE.decode())
        with self.assertRaises(private.Unavailable):
            self.open(member_cipher=False)
        with store.database(self.path,write=True) as db:
            with self.assertRaises(private.Unavailable):
                self.open(member_cipher=failed).put_note(db,A,"first",0,LABEL,NOTE)
            self.assertFalse(db.table_exists("org_private_index"))
            self.assertFalse(db.table_exists("org_private_records"))
            metadata=self.seed(db)
            for selector in (failed,lambda actor:None,lambda actor:self.key):
                seen=[]
                r=self.open(member_cipher=selector,adapters={(A,*BINDING):lambda v:seen.append(v) is None})
                for attempt in (lambda:r.list(db,A),lambda:r.count(db,B),lambda:r.read_note(db,A,"first",1),
                                lambda:r.use_credential(db,A,"second",1,BINDING),lambda:r.forget(db,A,"first",1),
                                lambda:r.put_note(db,B,"first",0,LABEL,NOTE)):
                    with self.assertRaises(private.Unavailable) as error:
                        attempt()
                    self.assertNotIn(OPAQUE.decode(),"".join(traceback.format_exception(error.exception)))
                    self.assertIsNone(error.exception.__context__)
                self.assertFalse(seen)
            self.assertEqual(self.records.list(db,A),metadata)
            self.assertEqual(self.records.count(db,B),0)

    def test_retirement_precedes_key_lookup_and_an_unavailable_member_does_not_block_a_peer(self):
        selected=[]
        def select(actor):
            selected.append(actor)
            return AESGCM(self.key) if actor==B else None
        r=self.open(member_cipher=select)
        with store.database(self.path,write=True) as db:
            self.seed(db)
            with self.assertRaises(private.Unavailable):
                r.list(db,A)
            r.put_note(db,B,"first",0,LABEL,NOTE)
            self.assertEqual(r.read_note(db,B,"first",1),NOTE)
            store.retire(db,NOW+5,store.member(db,A),"Change of assignment.",True,owner=True)
            for actor in (A,"owner","studio","unknown"):
                with self.assertRaises(ValueError):
                    r.list(db,actor)
            self.assertEqual(selected,[A,B,B])

    def test_distinct_nonces_even_for_identical_inputs(self):
        with store.database(self.path,write=True) as db:
            for actor in (A,B):
                self.records.put_credential(db,actor,"slot",0,ALIAS,BINDING,OPAQUE)
            rows=db.execute("SELECT label,value,binding FROM org_private_records").fetchall()
            self.assertEqual(len({r[2] for r in rows}),2)
            self.assertEqual(len({raw[:12] for label,value,binding in rows
                                  for raw in (label,value,bytes.fromhex(binding))}),6)

    def test_service_alias_may_match_a_standard_prefix(self):
        with store.database(self.path,write=True) as db:
            meta=self.records.put_credential(db,A,"reddit",0,"Reddit account",BINDING,b"reddit-fixture-token")
            self.assertEqual(self.records.list(db,A),[meta])

    def test_field_authentication_is_independent_of_the_inventory_guard(self):
        # Authenticate the synthetic inventory after each edit to isolate the
        # individual field checks. None may allow a substituted value to run.
        seen=[]
        r=self.open(adapters={(who,*BINDING):lambda v:seen.append(v) is None for who in (A,B)})
        with store.database(self.path,write=True) as db:
            self.seed(db)
            r.put_credential(db,A,"another",0,ALIAS,BINDING,OPAQUE)
            for edit,actor,slot,revision in (
                    ("actor='auxpow'", B,"second",1),
                    ("slot='moved'", A,"moved",1),
                    ("revision=9", A,"second",9),
                    ("binding=(SELECT binding FROM org_private_records WHERE slot='another')", A,"second",1),
                    ("kind='note'",A,"second",1),
                    ("value=label,label=value",A,"second",1)):
                with self.subTest(edit=edit):
                    db.execute("SAVEPOINT field")
                    db.execute("UPDATE org_private_records SET "+edit+" WHERE slot='second'")
                    rows={row["slot"]:row for row in db.execute(
                        "SELECT * FROM org_private_records WHERE actor=%s",(actor,))}
                    db.execute("""INSERT INTO org_private_index VALUES(%s,%s)
                               ON CONFLICT(actor) DO UPDATE SET seal=excluded.seal""",
                               (actor,r._seal(AESGCM(self.key),b"",r._index(actor,rows))))
                    with self.assertRaises(private.Unavailable):
                        r.list(db,actor)
                    with self.assertRaises(private.Unavailable):
                        if edit=="kind='note'":
                            r.read_note(db,actor,slot,revision)
                        else:
                            r.use_credential(db,actor,slot,revision,BINDING)
                    db.execute("ROLLBACK TO field")
                    db.execute("RELEASE field")
            self.assertFalse(seen)

    def test_key_still_required_after_last_forget(self):
        with store.database(self.path,write=True) as db:
            self.records.put_note(db,A,"slot",0,LABEL,NOTE)
            self.records.forget(db,A,"slot",1)
            self.assertEqual(self.records.list(db,A),[])
            other=self.open(key=AESGCM.generate_key(bit_length=256))
            with self.assertRaises(private.Unavailable):
                other.put_note(db,B,"slot",0,LABEL,NOTE)
            self.assertEqual(self.records.put_note(db,A,"slot",2,LABEL,NOTE)["revision"],3)

    def test_concurrent_edits_one_revision_one_winner(self):
        # Two independent members may both be the first trusted writer.
        # Both must share the one authenticated workspace guard, not replace
        # it with a new key or lose the other member's exact ciphertext.
        ready=Barrier(2)
        def first(actor):
            ready.wait(timeout=3)
            with store.database(self.path,write=True) as db:
                return self.open().put_note(db,actor,"initial",0,LABEL,"Private "+actor)
        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual([r["revision"] for r in workers.map(first,(A,B))],[1,1])
        with store.database(self.path,write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_private_index").fetchone()[0],3)
            for actor in (A,B):
                self.assertEqual(self.records.read_note(db,actor,"initial",1),"Private "+actor)
            self.seed(db)
        ready=Barrier(2)
        def edit(body):
            ready.wait(timeout=3)
            try:
                with store.database(self.path,write=True) as db:
                    self.open().put_note(db,A,"first",1,LABEL,body)
            except store.Conflict:
                return None
            return body
        with ThreadPoolExecutor(max_workers=2) as workers:
            saved=[result for result in workers.map(edit,("Option 1","Option 2")) if result]
        with store.database(self.path) as db:
            self.assertEqual(saved,[self.records.read_note(db,A,"first",2)])
