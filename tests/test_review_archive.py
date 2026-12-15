"""Exercise the offline helper on generated private databases only."""

from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import attention, preview_review, review_archive, triage
from tests.test_inbox_activity import seed_archive


class ReviewArchive(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.root / "studio.sqlite"
        self.private = triage._file(self.path)
        seed_archive(self.path)

    def sql(self, statement, args=(), *, path=None):
        with closing(sqlite3.connect(path or self.private)) as db, db:
            return db.execute(statement, args).fetchall()

    def cli(self, *args, path=None, refused=False):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = review_archive.main(["--db", str(path or self.private), *args])
        for sensitive in (str(self.root), "@codex", "reader", "Original reason", "syscoin/", "github.com"):
            self.assertNotIn(sensitive, out.getvalue() + err.getvalue())
        if refused:
            self.assertEqual(status, 1)
            self.assertFalse(out.getvalue())
            self.assertTrue(err.getvalue())
            return
        self.assertEqual(status, 0, err.getvalue())
        self.assertFalse(err.getvalue())
        return json.loads(out.getvalue())

    def archive(self):
        return self.cli("--apply", self.cli()["apply_digest"])["restore_digest"]

    def copy(self, label):
        dst = self.root / f"{label}.triage.sqlite3"
        dst.write_bytes(self.private.read_bytes())
        dst.chmod(0o600)
        return dst

    def test_old_schema_plan_is_read_only_apply_and_restore_preserve_cursors_and_receipts(self):
        self.sql("DROP INDEX owner_actions_item")
        self.sql("UPDATE owner_attention SET code_refs=?,code_deadline=500",
                 ('{"status": "resolved", "candidates": [], "observed_at": 400}',))
        self.sql(review_archive._NOTIFICATION)
        self.sql("INSERT INTO private_notification VALUES(1,153,500)")
        before = self.private.read_bytes()
        original = self.sql("SELECT * FROM owner_attention ORDER BY id")
        changes = self.sql("SELECT * FROM attention_changes ORDER BY id")
        with patch("studio.attention.init", side_effect=AssertionError), \
                patch("studio.triage._connection", side_effect=AssertionError), \
                patch("studio.owner_alerts.notify", side_effect=AssertionError), \
                patch("studio.code_refs.resolve", side_effect=AssertionError):
            plan = self.cli()
            self.assertEqual(plan["eligible"], 153)
            self.assertRegex(plan["apply_digest"], "^[0-9a-f]{64}$")
            self.assertEqual(plan, self.cli())
            self.assertEqual(self.private.read_bytes(), before)
            saved = self.cli("--apply", plan["apply_digest"])
            self.assertEqual(saved["archived"], 153)
            self.assertRegex(saved["restore_digest"], "^[0-9a-f]{64}$")
            self.assertNotEqual(saved["restore_digest"], plan["apply_digest"])
            self.assertEqual(self.cli(), {"eligible": 0, "apply_digest": None})
        self.assertEqual(self.sql("SELECT action,note,count(*) FROM owner_actions GROUP BY action,note"),
                         [("archive_review", "", 153)])
        columns = [entry[1] for entry in self.sql("PRAGMA table_info(owner_attention)")]
        for prior, current in zip(original, self.sql("SELECT * FROM owner_attention ORDER BY id"), strict=True):
            after = {**dict(zip(columns, prior)), "status": "resolved", "unread": 0}
            self.assertEqual(dict(zip(columns, current)), after)
        before_retry = self.private.read_bytes()
        self.assertEqual(self.cli("--apply", plan["apply_digest"]), saved)
        self.cli("--restore", plan["apply_digest"], refused=True)
        self.assertEqual(self.private.read_bytes(), before_retry)
        self.assertEqual(self.cli("--restore", saved["restore_digest"]), {"restored": 153})
        self.assertEqual(self.sql("SELECT * FROM owner_attention ORDER BY id"), original)
        self.assertEqual(self.sql("SELECT * FROM attention_changes ORDER BY id"), changes)
        self.assertEqual(self.sql("SELECT * FROM private_notification"), [(1, 153, 500)])
        self.assertEqual(self.sql("SELECT count(*) FROM owner_actions WHERE action='reopen' AND note=''"), [(153,)])
        self.assertEqual(self.sql("PRAGMA foreign_key_check"), [])
        self.assertEqual(attention.inbox_overview(self.path), {"open": 153, "unread": 153, "activity": 0})
        self.assertEqual(self.cli()["eligible"], 0)
        self.cli("--restore", saved["restore_digest"], refused=True)
        self.assertFalse(self.path.exists())

    def test_projected_history_and_explicit_owner_promotion_win_over_undo(self):
        undo = self.archive()
        page = attention.inbox_page(self.path, {"view": ["activity"]})
        self.assertEqual([item["review_activity"]["count"] for item in page["items"]], [1, 10, 64, 78])
        self.assertEqual(page["page"]["counts"]["resolved"], 0)
        self.assertEqual(page["page"]["counts"]["all"], 153)
        self.assertEqual(attention.inbox_page(self.path, {"view": ["resolved"]})["items"], [])
        history = attention.inbox_page(self.path, {"view": ["activity"], "history": ["1"],
                                                     "q": ["syscoin/syscoin#32"]})
        self.assertEqual([item["id"] for item in history["items"]], [64, 32])
        detail = attention.get_item(self.path, 1)["review_activity"]
        self.assertTrue(detail["archived"])
        self.assertEqual(detail["original"]["status"], "resolved")
        attention.act(self.path, 1, "open_activity")
        attention.act(self.path, 2, "reopen")
        attention.act(self.path, 3, "resolve", note="Keep in resolved")
        self.assertEqual(attention.inbox_overview(self.path), {"open": 2, "unread": 2, "activity": 150})
        self.assertEqual([r["id"] for r in attention.inbox_page(self.path, {"view": ["resolved"]})["items"]], [3])
        after = self.private.read_bytes()
        self.cli("--restore", undo, refused=True)
        self.assertEqual(self.private.read_bytes(), after)
        self.assertEqual(self.cli()["eligible"], 0)

    def test_near_matches_owner_decisions_holds_and_incomplete_evidence_stay_put(self):
        self.sql(preview_review.DDL)
        self.sql("INSERT INTO preview_reviews SELECT 'proof',event_key,'{}',1 FROM owner_attention WHERE id=1")
        self.sql("INSERT INTO owner_actions(item_id,action,note,created_at) VALUES(2,'reopen','',2)")
        self.sql("INSERT INTO owner_voice_examples(item_id,body,created_at) VALUES(3,'Owner note',3)")
        self.sql("""INSERT INTO private_triage(id,title,evidence,origin,status,created_at,updated_at)
                  VALUES(4,'Review','Private evidence',?,'reviewed',4,4)""", ("a" * 32,))
        self.sql("UPDATE owner_attention SET triage_id=4,category='security' WHERE id=4")
        self.sql("UPDATE owner_attention SET run_id=?,category='release_authority' WHERE id=5", ("b" * 32,))
        excluded = ("mode='demo'", "speaker_role='member'", "hint='owner_question'", f"run_id='{'c' * 32}'",
                    "source_ids='[1]'", "citations='[1]'", "draft='A reply'", "body=body||' and approve'",
                    "title='@codex review'", "refs='[]'", "speaker='@different'", "origin='operator'",
                    "event_key='community:github:syscoin/syscoin:comment:4:00000000000000000000'",
                    "status='acknowledged'", "unread=0", "category='security'", "triage_status='reviewed'",
                    "triage_snapshot='snapshot'", "receipt='{}'", "receipt='invalid'", "reason=NULL",
                    """receipt='{"method":"codex","status":"incomplete","input_tokens":1,"output_tokens":0}'""",
                    "code_refs='unverified text'", "updated_at=1000000")
        for ident, condition in enumerate(excluded, 6):
            self.sql("UPDATE owner_attention SET " + condition + " WHERE id=?", (ident,))
        through = len(excluded) + 5
        before = self.sql("SELECT * FROM owner_attention WHERE id<=? ORDER BY id", (through,))
        triage_before = self.sql("SELECT * FROM private_triage")
        held = attention.held_runs(self.path)
        self.assertEqual(held, {"a" * 32, "b" * 32, "c" * 32})
        self.assertEqual(self.cli()["eligible"], 153 - through)
        self.archive()
        self.assertEqual(before, self.sql("SELECT * FROM owner_attention WHERE id<=? ORDER BY id", (through,)))
        self.assertEqual(triage_before, self.sql("SELECT * FROM private_triage"))
        self.assertEqual(attention.held_runs(self.path), held)

    def test_digests_bind_the_file_exact_row_and_audit_stamp(self):
        plan = self.cli()
        self.cli("--apply", plan["apply_digest"], path=self.copy("other"), refused=True)
        self.sql("UPDATE owner_attention SET receipt=receipt||' ' WHERE id=4")
        after = self.private.read_bytes()
        self.cli("--apply", plan["apply_digest"], refused=True)
        self.assertEqual(self.private.read_bytes(), after)
        undo = self.archive()
        self.sql("UPDATE owner_attention SET code_refs='{}' WHERE id=4")
        after = self.private.read_bytes()
        self.cli("--restore", undo, refused=True)
        self.assertEqual(self.private.read_bytes(), after)
        self.sql("UPDATE owner_attention SET code_refs=NULL WHERE id=4")
        self.sql("UPDATE owner_actions SET created_at=created_at+1 WHERE item_id=4")
        self.cli("--restore", undo, refused=True)

    def test_broken_output_replays_exact_receipt_without_new_writes(self):
        plan = self.cli()["apply_digest"]
        lost = StringIO()
        with patch.object(lost, "write", side_effect=BrokenPipeError), redirect_stdout(lost), redirect_stderr(StringIO()):
            self.assertEqual(review_archive.main(["--db", str(self.private), "--apply", plan]), 1)
        after = self.private.read_bytes()
        receipt = self.cli("--apply", plan)
        self.assertEqual(receipt["archived"], 153)
        self.assertEqual(self.cli("--apply", plan), receipt)
        self.assertEqual(after, self.private.read_bytes())
        self.assertEqual(self.sql("SELECT count(*) FROM owner_actions"), [(153,)])
        self.assertEqual(self.cli("--restore", receipt["restore_digest"]), {"restored": 153})
        self.cli("--apply", plan, refused=True)

    def test_partial_batch_and_edited_records_cannot_get_fresh_undo_receipts(self):
        self.sql("UPDATE owner_attention SET mode='demo' WHERE id=153")
        subset = self.cli()["apply_digest"]
        self.sql("UPDATE owner_attention SET mode='openai' WHERE id=153")
        plan = self.cli()["apply_digest"]
        receipt = self.cli("--apply", plan)
        self.sql("UPDATE owner_attention SET receipt=receipt||' ' WHERE id=153")
        self.cli("--apply", plan, refused=True)
        self.sql("UPDATE owner_attention SET receipt=rtrim(receipt) WHERE id=153")
        attention.act(self.path, 153, "open_activity")
        after = self.private.read_bytes()
        self.cli("--apply", subset, refused=True)
        self.cli("--apply", plan, refused=True)
        self.cli("--restore", receipt["restore_digest"], refused=True)
        self.assertEqual(after, self.private.read_bytes())

    def test_unclaimed_private_queue_followups_and_holds_are_unchanged_throughout(self):
        # Numeric IDs can coincide across the two tables without linking the
        # records. Explicit triage, event and run references do exclude a row.
        run_id = "e" * 32
        for ident, origin in ((1, run_id), (2, None)):
            self.sql("""INSERT INTO private_triage(id,title,evidence,origin,status,created_at,updated_at,receipt)
                      VALUES(?, 'Private review','Original evidence',?,'queued',4,8,'{ }')""", (ident, origin))
        self.sql("INSERT INTO private_followups VALUES(1,'question-key',2,'Private follow-up')")
        self.sql("UPDATE owner_attention SET triage_id=1,triage_status='queued' WHERE id=3")
        self.sql("UPDATE owner_attention SET event_key='triage:2' WHERE id=4")
        self.sql("UPDATE owner_attention SET run_id=? WHERE id=5", (run_id,))

        def protected():
            return (self.sql("SELECT * FROM private_triage ORDER BY id"),
                    self.sql("SELECT * FROM private_followups"),
                    self.sql("SELECT * FROM owner_attention WHERE id IN (3,4,5) ORDER BY id"),
                    attention.held_runs(self.path))

        before = protected()
        self.assertEqual(before[-1], {run_id})
        plan = self.cli()
        self.assertEqual(plan["eligible"], 150)
        self.assertEqual(protected(), before)
        saved = self.cli("--apply", plan["apply_digest"])
        self.assertEqual(saved["archived"], 150)
        self.assertEqual(protected(), before)
        self.assertEqual(self.cli("--restore", saved["restore_digest"]), {"restored": 150})
        self.assertEqual(protected(), before)
        self.assertEqual(self.sql("SELECT count(*) FROM owner_actions WHERE item_id IN (3,4,5)"), [(0,)])

    def test_independent_batches_can_be_restored_in_either_order(self):
        self.sql("UPDATE owner_attention SET mode='demo' WHERE id=153")
        with patch("studio.review_archive.time.time", return_value=1000) as clock:
            first = self.archive()
            self.sql("UPDATE owner_attention SET mode='openai' WHERE id=153")
            plan = self.cli()
            self.cli("--apply", plan["apply_digest"], refused=True)
            clock.return_value = 1001
            second = self.archive()
        self.assertEqual(self.cli("--restore", first), {"restored": 152})
        self.assertEqual(attention.inbox_overview(self.path)["activity"], 1)
        self.assertEqual(self.cli("--restore", second), {"restored": 1})

    def test_mutation_rechecks_after_read_only_preflight_and_refuses_writer_lock(self):
        plan = self.cli()
        with closing(sqlite3.connect(self.private)) as db:
            db.execute("BEGIN IMMEDIATE")
            self.cli("--apply", plan["apply_digest"], refused=True)
        transaction = review_archive._transaction

        def overlap(*args, write=False):
            if write:
                self.sql("UPDATE owner_attention SET reason='edited' WHERE id=153")
            return transaction(*args, write=write)

        with patch.object(review_archive, "_transaction", overlap):
            self.cli("--apply", plan["apply_digest"], refused=True)
        self.assertEqual(self.sql("SELECT count(*) FROM owner_actions"), [(0,)])
        self.assertEqual(self.sql("SELECT reason FROM owner_attention WHERE id=153"), [("edited",)])

    def test_active_jobs_unrecognized_schema_and_triggers_fail_before_any_write(self):
        plan = self.cli()
        conditions = ["UPDATE owner_attention SET " + condition + " WHERE id=153" for condition in
                      ("code_token='token'", "code_state='pending'", "code_state='processing'",
                       "token='token'", "status='processing'", "status='pending'", "deadline=1",
                       "code_deadline=9999999999")]
        conditions += ["INSERT INTO private_triage VALUES(1,'x','y',NULL,'reviewing',1,1,NULL,NULL,NULL,0,NULL)",
                       "INSERT INTO private_triage VALUES(1,'x','y',NULL,'queued',1,1,NULL,NULL,NULL,0,'lease')",
                       "INSERT INTO private_triage VALUES(1,'x','y',NULL,'queued',1,1,NULL,NULL,NULL,1,NULL)",
                       "INSERT INTO private_triage VALUES(1,'x','y',NULL,'reviewed',1,1,NULL,NULL,NULL,0,'held')",
                       "CREATE TRIGGER change_note AFTER INSERT ON owner_actions BEGIN "
                       "UPDATE owner_attention SET body='overwritten'; END",
                       "CREATE TABLE unknown_schema(x TEXT)", "CREATE VIEW unsupported AS SELECT 1",
                       "ALTER TABLE owner_attention ADD COLUMN owner_note TEXT", "PRAGMA user_version=100"]
        for index, statement in enumerate(conditions):
            with self.subTest(statement=statement):
                other = self.copy(index)
                self.sql(statement, path=other)
                before = other.read_bytes()
                self.cli(path=other, refused=True)
                self.cli("--apply", plan["apply_digest"], path=other, refused=True)
                self.assertEqual(other.read_bytes(), before)

    def test_refuses_missing_wrong_or_unsafe_files_and_bad_arguments(self):
        self.cli(path=self.path, refused=True)
        self.assertFalse(self.path.exists())
        self.cli(path="relative.triage.sqlite3", refused=True)
        self.cli(path=self.root / "missing.triage.sqlite3", refused=True)
        self.assertFalse((self.root / "missing.triage.sqlite3").exists())
        self.cli("--apply", "reader@github.com", refused=True)
        self.cli("--restore", "0" * 64, "--apply", "0" * 64, refused=True)
        self.cli("--typo", "Original reason", refused=True)
        self.private.chmod(0o644)
        self.cli(refused=True)
        self.private.chmod(0o600)
        link = self.root / "link.triage.sqlite3"
        link.symlink_to(self.private)
        self.cli(path=link, refused=True)
        for suffix in ("-wal", "-shm", "-journal"):
            other = self.copy(suffix)
            Path(str(other) + suffix).touch()
            self.cli(path=other, refused=True)
        wal = self.copy("wal-header")
        self.sql("PRAGMA journal_mode=WAL", path=wal)
        self.cli(path=wal, refused=True)
        self.assertFalse(Path(str(wal) + "-shm").exists())
        os.link(self.private, self.root / "same.triage.sqlite3")
        self.cli(refused=True)
