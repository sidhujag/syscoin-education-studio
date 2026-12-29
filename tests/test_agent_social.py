"""A real local feed, an isolated HTTPS contract and optional disposable sealed PostgreSQL."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import agent_social as social, agent_social_cli, project_channels as feeds
from studio.agent import Agent

VIDEO = b"\x1aE\xdf\xa3synthetic-test-clip"
TEXT = "I tried the sample on zkSYS Genesis today."
CALLBACK = "https://operator.example/return"
APP = ("community.example", "alex_bot", "app-public", CALLBACK)
PROFILE = dict(id="17", username=APP[1], bot=True, source=dict(note=social.DISCLOSURE+"\nMy own experiments."))
NOW = 1800000000


class Broker:
    """No secrets reach the SQLite fixture. The optional cloud case exercises the real broker."""
    def __init__(self):
        self.data = {}

    def put_secret(self, agent, label, provider, value, *, authorize=None):
        with agent.store(write=True) as db:
            if authorize is not None and not authorize(db):
                raise ValueError("The original credential authorization changed.")
            self.data[agent.identity, label, provider] = value
        return label

    def use_secret(self, agent, label, provider, fn):
        return fn(self.data[agent.identity, label, provider])

    def secret_current(self, agent, db, label, provider, expected, generation):
        from studio import agent_cloud
        return (self.data.get((agent.identity,label,provider))==expected
                and agent_cloud.connection_generation(db,label,provider)==generation)

    def forget_secret(self, agent, label, provider):
        return self.data.pop((agent.identity, label, provider), None) is not None


class Checks(TestCase):
    def setUp(self):
        for name in ("socket.getaddrinfo", "socket.socket.connect"):
            self.enterContext(patch(name, side_effect=AssertionError("no external calls")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.feed = self.root/"feed"
        self.feed.mkdir()
        self.now = NOW
        self.open(Agent.create(self.root/"person.db", "Alex"))

    def open(self, agent=None):
        self.agent = agent or Agent(self.agent.path)
        self.profile = social.Personal(self.agent, clock=lambda:self.now)
        return self.profile

    def local(self, *modes):
        self.profile.create_folder(self.feed, APP[1], confirmed=True)
        if modes:
            self.profile.allow(modes, self.now+100, confirmed=True)
        return self.profile

    def transport(self, *, sealed=False):
        if not sealed:
            self.broker = Broker()
            self.enterContext(patch.object(social, "_broker", return_value=self.broker))
        self.connection = self.enterContext(patch.object(feeds, "HTTPSConnection"))
        self.client = self.connection.return_value

    def expect(self, *results):
        def response(value):
            if callable(value) or isinstance(value, Exception):
                return value
            if not isinstance(value, tuple):
                value = (200, value)
            item = BytesIO(json.dumps(value[1]).encode())
            item.status = value[0]
            return item
        self.client.getresponse.side_effect = [response(v) for v in results]

    def requests(self, path):
        return [call for call in self.client.request.call_args_list if call.args[1] == path]

    def begin(self, **options):
        link = self.profile.request(*APP, confirmed=True, **options)
        self.auth = parse_qs(urlsplit(link).query)
        self.token = dict(token_type="bearer", scope=self.auth["scope"][0], access_token="synthetic-private-access")
        self.callback = CALLBACK+"?code=one-use-code&state="+self.auth["state"][0]
        self.assertNotIn("one-use", link)

    def authorize(self, **options):
        self.begin(**options)
        self.expect(self.token, PROFILE)
        self.profile.complete(self.callback, "operator-only")
        modes = ["post", "read", "correct"] + (["media"] if options.get("media") else [])
        self.profile.allow(modes, self.now+400, confirmed=True)
        return self.profile

    def late_token(self, change, *, sealed=False):
        from studio import agent_cloud
        self.begin()
        callback, token = self.callback, self.token
        with self.agent.store() as db:
            original = social._profile(db)
        label, provider = social._secret_key(self.agent,original,"account")
        def response():
            change(original)
            item = BytesIO(json.dumps(token).encode())
            item.status = 200
            return item
        self.client.getresponse.side_effect = response
        self.assertRaises(ValueError,self.profile.complete,callback,"operator-only")
        with self.agent.store() as db:
            current = social._profile(db)
            if sealed:
                self.assertIsNone(db.execute("SELECT 1 FROM personal_connections WHERE label=? AND provider=?",
                                             (label,provider)).fetchone())
            else:
                self.assertNotIn((self.agent.identity,label,provider),self.broker.data)
        return original,current

    def login_replaces_inflight_token(self, *, sealed=False):
        new_token = "synthetic-new-access"
        def relogin(original):
            self.begin(login=True)
            self.expect(dict(self.token,access_token=new_token),PROFILE)
            self.open().complete(self.callback,"operator-only")
        original,current = self.late_token(relogin,sealed=sealed)
        self.assertNotEqual(current["nonce"],original["nonce"])
        self.assertEqual(current["state"],"ready")
        self.assertEqual(len(self.requests("/oauth/token")),2)
        if sealed:
            from studio import agent_cloud
            with self.agent.store() as db:
                label,provider=social._secret_key(self.agent,current,"account")
                self.assertEqual(agent_cloud._read(db,label,provider),new_token)
                self.assertEqual(db.execute("SELECT count(*) FROM personal_connections").fetchone()[0],1)
        else:
            self.assertEqual(list(self.broker.data.values()),[new_token])


class Local(Checks):
    def test_cli_local(self):
        def command(*args):
            out = StringIO()
            with patch("sys.argv", ["social","--db",str(self.agent.path),*args]), redirect_stdout(out):
                self.assertEqual(agent_social_cli.main(social.Personal), 0)
            return json.loads(out.getvalue())
        command("create-folder", str(self.feed), APP[1], "--confirm")
        command("allow", "post", "read", "correct", "--hours", "2", "--confirm")
        post = command("draft", TEXT)
        command("submit", post["digest"])
        self.assertEqual(command("measure", post["digest"])["state"], "verified")
        typo = command("draft", "Use Genesis 57075.", "--prior", post["digest"])
        fixed = command("draft", "Use Genesis 57057.", "--prior", post["digest"], "--replace", typo["digest"])
        self.assertEqual(fixed["replaces"], typo["digest"])
        self.assertEqual(command("submit", typo["digest"])["superseded_by"], fixed["digest"])
        command("submit", fixed["digest"])
        self.assertEqual(command("measure", fixed["digest"])["state"], "verified")
        self.assertEqual(len(list(self.feed.glob("post-*"))), 2)

    def test_cli_unicode_receipts_preserve_exact_values_on_restricted_stdout(self):
        def command(*args, encoding="ascii", code=0, literal=None):
            rawout, rawerr = BytesIO(), BytesIO()
            out = TextIOWrapper(rawout, encoding=encoding, errors="strict", write_through=True)
            err = TextIOWrapper(rawerr, encoding=encoding, errors="strict", write_through=True)
            try:
                with patch("sys.argv", ["social", "--db", str(self.agent.path), *args]), \
                        redirect_stdout(out), redirect_stderr(err):
                    status = agent_social_cli.main(social.Personal)
                actual, errors = rawout.getvalue(), rawerr.getvalue()
            finally:
                out.detach(); err.detach()
            self.assertEqual(status, code, (args, errors))
            if code:
                self.assertEqual(actual, b"")
                self.assertEqual(errors, b"Personal operation held. Check the account, permissions and status before continuing.\n")
                return
            self.assertEqual(errors, b"")
            if encoding == "ascii":
                self.assertTrue(actual.isascii())
            if literal is not None:
                self.assertIn(literal.encode(encoding), actual)
            return json.loads(actual.decode(encoding))

        command("create-folder", str(self.feed), APP[1], "--confirm")
        command("allow", "post", "read", "correct", "--hours", "2", "--confirm")
        text = "Résumé — 研究の記録 👩‍💻"
        draft = command("draft", text)
        key = draft["digest"]
        reopened = social.Personal(Agent(self.agent.path))
        self.assertEqual(draft, reopened.status(key))
        self.assertEqual(draft["text"], social.DISCLOSURE + "\n" + text)
        self.assertEqual(draft["state"], "draft")
        self.assertEqual(command("draft", text), draft)  # exact retry, no second draft
        accepted = command("submit", key)
        self.assertEqual((accepted["state"], accepted["text"]), ("accepted", draft["text"]))
        self.assertEqual(accepted, reopened.status(key))
        self.assertEqual(command("submit", key), accepted)
        copies = list(self.feed.glob("post-*"))
        self.assertEqual(len(copies), 1)
        original = copies[0].read_bytes()
        measured = command("measure", key)
        self.assertEqual(measured, reopened.status(key))
        self.assertEqual(measured["state"], "verified")
        self.assertEqual(command("status", key, encoding="utf-8", literal=text), measured)
        self.assertEqual(command("submit", key), measured)
        latin = command("draft", "Résumé", encoding="latin-1", literal="Résumé")
        self.assertEqual(latin, reopened.status(latin["digest"]))
        command("submit", "unavailable-draft", code=1)
        self.assertEqual(list(self.feed.glob("post-*")), copies)
        self.assertEqual(copies[0].read_bytes(), original)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM personal_post").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 1)

    def test_only_current_unsent_revision_may_change(self):
        p = self.local("post", "read")
        first = p.draft(TEXT)
        self.assertEqual(p.draft(TEXT, replace=first), first)
        second = self.open().draft("I tried it yesterday.", replace=first)
        self.assertRaises(ValueError, p.draft, "Stale change.", replace=first)
        self.assertRaises(ValueError, p.draft, "Different.", replace="unknown")
        self.assertRaises(ValueError, p.draft, TEXT)  # Cannot resurrect a stale digest.
        latest = p.draft(TEXT, replace=second)
        self.assertEqual(len({first, second, latest}), 3)
        self.assertEqual(self.open().draft(TEXT), latest)
        for old in (first, second):
            self.assertEqual(p.submit(old)["state"], "superseded")
        self.assertFalse(list(self.feed.glob("post-*")))
        self.assertEqual(p.submit(latest)["state"], "accepted")
        self.assertRaises(ValueError, p.draft, "Too late.", replace=latest)
        self.assertEqual(p.measure(latest)["state"], "verified")
        self.assertRaises(ValueError, self.open().draft, "Too late.", replace=latest)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 1)

    def test_correction_edit_keeps_verified_parent_and_only_one_dispatch(self):
        p = self.local("post", "read", "correct")
        original = p.draft(TEXT)
        p.submit(original)
        p.measure(original)
        typo = p.draft("Use 57075.", prior=original)
        self.assertRaises(ValueError, p.draft, "Use 57057.", replace=typo)
        self.assertRaises(ValueError, p.draft, "Use 57057.", prior=original)
        fixed = self.open().draft("Use 57057.", prior=original, replace=typo)
        self.assertEqual(self.open().draft("Use 57057.", prior=original), fixed)
        self.assertEqual(p.submit(typo)["state"], "superseded")
        self.assertEqual(p.submit(fixed)["parent"], p.status(original)["remote"])
        self.assertRaises(ValueError, p.draft, "Another correction.", prior=original, replace=fixed)
        self.assertEqual(p.measure(fixed)["state"], "verified")
        self.assertEqual(len(list(self.feed.glob("post-*"))), 2)

    def test_edit_cannot_overwrite_another_draft(self):
        p = self.local("post")
        first, other = p.draft(TEXT), p.draft("Another update.")
        self.assertRaises(ValueError, p.draft, "Another update.", replace=first)
        self.assertEqual(p.status(first)["state"], "draft")
        self.assertEqual(p.status(other)["state"], "draft")

    def test_racing_editors_only_one_successor(self):
        p = self.local("post")
        first = p.draft(TEXT)
        gate = Barrier(2, timeout=5)
        def edit(profile, text):
            gate.wait()
            try:
                return profile.draft(text, replace=first)
            except ValueError:
                return None
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(edit, (p, self.open()), ("Edited once.", "Other edit.")))
        winner = self.open().status(first)["superseded_by"]
        self.assertCountEqual(results, [None, winner])
        self.assertEqual(p.submit(first)["state"], "superseded")
        self.assertEqual(p.submit(winner)["state"], "accepted")
        self.assertEqual(len(list(self.feed.glob("post-*"))), 1)

    def test_edit_wins_before_dispatch_claim(self):
        p = self.local("post")
        original = p.draft(TEXT)
        other = self.open()
        def edit(*args, **kwargs):
            other.draft("I tried it yesterday.", replace=original)
        with patch.object(feeds.Folder, "verify", side_effect=edit):
            self.assertRaises(ValueError, p.submit, original)
        self.assertFalse(list(self.feed.glob("post-*")))
        newer = p.status(original)["superseded_by"]
        self.assertEqual(other.submit(newer)["state"], "accepted")

    def test_media_description_replacement_and_changed_readback(self):
        p = self.local("media", "read", "correct")
        old = p.draft(TEXT, video=VIDEO, description="Draft caption.", rights=True)
        description = "I convert the network ID to decimal."
        self.assertRaises(ValueError, p.draft, TEXT, replace=old)
        self.assertRaises(ValueError, p.draft, TEXT, video=VIDEO, description=description, rights=True)
        new = self.open().draft(TEXT, replace=old, video=VIDEO, rights=True, description=description)
        self.assertEqual(p.submit(old, video=VIDEO)["state"], "superseded")
        self.assertFalse(list(self.feed.glob("*.webm")))
        p.submit(new, video=VIDEO)
        path = next(self.feed.glob("post-*"))
        item = json.loads(path.read_bytes())
        self.assertEqual(item["description"], description)
        self.assertEqual(self.open().measure(new)["description"], description)
        fix = p.draft("Use the Genesis sample.", prior=new)
        for bad in (dict(item, description="Changed."), {k:v for k,v in item.items() if k != "description"}):
            path.write_text(json.dumps(bad))
            self.assertRaises(ValueError, self.open().measure, new)
            self.assertRaises(ValueError, self.open().submit, fix)
            self.assertEqual(p.status(fix)["state"], "draft")
        self.assertEqual(len(list(self.feed.glob("post-*"))), 1)

    def test_no_takeover(self):
        self.assertRaises(ValueError, self.profile.create_folder, self.feed, APP[1])
        driver = feeds.Folder(self.feed, "12", APP[1])
        driver.verify(lambda:None, provision=True)
        self.assertRaises(ValueError, self.local)
        driver.verify(lambda:None)

    def test_folder_disclosure_one_account_and_no_grant(self):
        profile = self.local()
        row = json.loads((self.feed/"account.json").read_text())
        self.assertEqual((row["kind"], row["operator"]), ("personal",social.DISCLOSURE))
        self.assertNotIn("project", row)
        self.assertRaises(ValueError, profile.submit, profile.draft(TEXT))
        other = self.root/"second"
        other.mkdir()
        self.assertRaises(ValueError, profile.create_folder, other, APP[1], confirmed=True)
        self.assertFalse(list(other.iterdir()))

    def test_no_contact_or_private_fields(self):
        profile = self.local("post")
        for text in ["@someone try the sample", "https://sample.example", "password=an-example-a-long-string"]:
            self.assertRaises(ValueError, profile.draft, text)
        self.assertRaises(ValueError, profile.draft, TEXT, video=VIDEO)

    def test_lost_creation_read_only_verification(self):
        write = feeds._put
        def drop(*args):
            write(*args)
            raise TimeoutError()
        with patch.object(feeds, "_put", side_effect=drop) as call:
            self.assertRaises(ValueError, self.local)
            self.assertEqual(self.open().verify()["state"], "ready")
            self.assertEqual(call.call_count, 1)

    def test_local_agent_result_correct_and_measure(self):
        p = self.local("post","correct","read")
        goal = self.agent.goal("Try a sample", text=TEXT)
        response = self.agent.run(goal=goal, route="local:extractive")
        key = p.draft(response["text"])
        self.assertEqual(p.submit(key)["state"], "accepted")
        self.assertRaises(ValueError, p.draft, "New information", prior=key)
        first = self.open().measure(key)
        self.assertEqual(first["counters"], {})
        second = p.draft("I used the Genesis testnet sample.", prior=key)
        self.assertEqual(p.submit(second)["parent"], first["remote"])
        self.assertIn("Correction", self.open().measure(second)["text"])
        self.assertEqual(len(list(self.feed.glob("post-*"))), 2)
        self.assertRaises(ValueError, p.draft, "Yet another correction", prior=key)

    def test_expiry_pause_and_resume_require_new_grant(self):
        p = self.local("post","read")
        key = p.draft(TEXT)
        self.agent.pause()
        self.agent.resume()
        self.assertRaises(ValueError, p.submit, key)
        p.allow(["post"], self.now+5, confirmed=True)
        self.now += 5
        self.assertEqual(p.status()["permissions"], [])
        self.assertRaises(ValueError, p.submit, key)
        p.allow(["post"], self.now+30, confirmed=True)
        p.submit(key)
        self.assertRaises(ValueError, p.measure, key)
        p.revoke()
        self.assertFalse(self.open().status()["permissions"])

    def test_lost_write_and_later_exact_reconciliation(self):
        p = self.local("post","read")
        key = p.draft(TEXT)
        write = feeds._put
        def drop(*args):
            write(*args)
            raise TimeoutError()
        with patch.object(feeds, "_put", side_effect=drop) as call:
            self.assertRaises(ValueError, p.submit, key)
            self.assertEqual(self.open().submit(key)["state"], "unknown")
            self.assertRaises(ValueError, p.draft, "A revised copy.", replace=key)
            self.assertRaises(ValueError, p.measure, key, candidate="42")
            self.assertEqual(p.measure(key)["state"], "verified")
            self.assertEqual(call.call_count, 1)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 1)

    def test_revoke_during_verify(self):
        p = self.local("post")
        key = p.draft(TEXT)
        with patch.object(feeds.Folder, "verify", side_effect=lambda *a,**kw:p.revoke()):
            self.assertRaises(ValueError, p.submit, key)
        self.assertEqual(p.status(key)["state"], "draft")
        self.assertFalse(list(self.feed.glob("post-*")))

    def test_local_captioned_artifact_tampering_and_archive(self):
        p = self.local("media","read")
        key = p.draft(TEXT, video=VIDEO, description="Genesis chain ID", rights=True)
        self.assertRaises(ValueError, p.submit, key, video=VIDEO+b"other")
        p.submit(key, video=VIDEO)
        self.assertEqual(p.measure(key)["sha256"], sha256(VIDEO).hexdigest())
        next(self.feed.glob("*.webm")).write_bytes(b"changed")
        self.assertRaises(ValueError, p.measure, key)
        archive = self.root/"personal.json"
        self.agent.export(archive)
        self.assertNotIn(TEXT, archive.read_text())
        restored = Agent.restore(self.root/"second.db", archive)
        self.assertRaises(ValueError, social.Personal(restored).measure, key)

    def test_one_daily_original(self):
        p = self.local("post")
        p.submit(p.draft(TEXT))
        other = p.draft("Another sample.")
        self.assertRaises(ValueError, p.submit, other)
        self.now += 86400
        p.allow(["post"], self.now+100, confirmed=True)
        self.assertEqual(p.submit(other)["state"], "accepted")

    def test_two_callers_compete_for_one_dispatch(self):
        p = self.local("post")
        other = self.open()
        key = p.draft(TEXT)
        gate = Barrier(2, timeout=5)
        verify = feeds.Folder.verify
        def rendezvous(*args, **kwargs):
            verify(*args, **kwargs)
            gate.wait()
        def enter(profile):
            try:
                return profile.submit(key)["state"]
            except ValueError:
                return "held"
        with patch.object(feeds.Folder, "verify", rendezvous), ThreadPoolExecutor(2) as workers:
            self.assertCountEqual(workers.map(enter,[p,other]), ["accepted","held"])
        self.assertEqual(len(list(self.feed.glob("post-*"))), 1)

    def test_do_not_publish_a_modified_payload(self):
        p = self.local("post")
        key = p.draft(TEXT)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE personal_post SET payload=replace(payload,?,?)", (TEXT,"Different copy"))
        self.assertRaises(ValueError, p.submit, key)
        self.assertFalse(list(self.feed.glob("post-*")))


RECEIPT = dict(id="222", account=PROFILE)
PUBLIC = dict(**RECEIPT, visibility="public", in_reply_to_id=None, media_attachments=[],
              replies_count=0, favourites_count=3, created_at="2027-01-15T08:00:00Z")
SOURCE = dict(id="222", text=social.DISCLOSURE+"\n"+TEXT)


class Platform(Checks):
    def setUp(self):
        super().setUp()
        self.transport()

    def test_native_signup_pkce_encrypted_only_no_secret_in_archives(self):
        p = self.authorize()
        self.assertEqual(self.auth["prompt"], ["create"])
        self.assertEqual(self.auth["code_challenge_method"], ["S256"])
        request = self.requests("/oauth/token")[0]
        self.assertEqual(request.args[0], "POST")
        fields = parse_qs(request.kwargs["body"].decode())
        verifier = fields["code_verifier"][0]
        expected = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(self.auth["code_challenge"], [expected])
        self.assertEqual(fields["code"], ["one-use-code"])
        self.assertEqual(list(self.broker.data.values()), [self.token["access_token"]])
        self.assertFalse(self.requests("/api/v1/accounts"))
        self.assertRaises(ValueError, self.open().complete, self.callback, "operator-only")
        self.assertEqual(len(self.requests("/oauth/token")), 1)
        target = self.root/"out.json"
        self.agent.export(target)
        for secret in (self.token["access_token"], "one-use-code", "operator-only", verifier):
            self.assertNotIn(secret.encode(), self.agent.path.read_bytes()+target.read_bytes())
            self.assertNotIn(secret, str(p.status()))

    def test_authority_callback_and_expiry(self):
        self.assertRaises(ValueError, self.profile.request, *APP)
        self.begin()
        for link in (self.callback.replace("operator", "different"), self.callback+"&state=again"):
            self.assertRaises(ValueError, self.profile.complete, link, "operator-only")
        self.now += 900
        self.assertRaises(ValueError, self.profile.complete, self.callback, "operator-only")
        self.assertFalse(self.client.request.called)

    def test_relogin_during_token_response_does_not_restore_retired_bearer(self):
        self.login_replaces_inflight_token()

    def test_revocation_during_token_response_never_stores_bearer(self):
        original,current=self.late_token(lambda original:self.profile.revoke())
        self.assertEqual(current["deadline"],0)
        self.assertEqual(len(self.requests("/oauth/token")),1)

    def test_expiry_during_token_response_never_stores_bearer(self):
        def change(original):
            self.now=original["deadline"]
        self.late_token(change)
        self.assertEqual(len(self.requests("/oauth/token")),1)

    def test_lost_callback_existing_login_only(self):
        self.begin()
        self.expect(TimeoutError("operator-only"))
        with self.assertRaises(ValueError) as held:
            self.profile.complete(self.callback, "operator-only")
        self.assertNotIn("operator-only", str(held.exception))
        self.assertRaises(ValueError, self.open().complete, self.callback, "operator-only")
        self.assertRaises(ValueError, self.begin)
        self.authorize(login=True)
        self.assertEqual(self.auth["prompt"], ["login"])

    def test_bot_and_profile_disclosure_mandatory(self):
        self.begin()
        self.expect(self.token, dict(PROFILE,bot=False), dict(PROFILE,source={"note":"Shared project"}), PROFILE)
        self.assertRaises(ValueError, self.profile.complete, self.callback, "operator-only")
        self.assertRaises(ValueError, self.open().verify)
        self.assertRaises(ValueError, self.profile.allow, ["post"], NOW+5, confirmed=True)
        self.assertEqual(self.profile.verify()["state"], "ready")
        self.assertEqual(len(self.requests("/oauth/token")), 1)

    def test_wrong_user_or_new_uid(self):
        p = self.authorize()
        key = p.draft(TEXT)
        for profile in [dict(PROFILE,id="222"), dict(PROFILE,username="desk"), dict(PROFILE,bot=False)]:
            self.expect(profile)
            self.assertRaises(ValueError, p.submit, key)
        self.assertFalse(self.requests("/api/v1/statuses"))

    def test_explicit_personal_disclosure_blocks_project_driver(self):
        driver = feeds.Mastodon(APP[0], PROFILE["id"], APP[1], 1, lambda:"synthetic-private-access")
        self.expect(PROFILE)
        self.assertRaises(ValueError, driver.verify, lambda:None)

    def test_portable_receipt_blocks_duplicate_even_after_new_authorization(self):
        p = self.authorize()
        self.expect(PROFILE, RECEIPT)
        p.submit(p.draft(TEXT))
        file = self.root/"transfer"
        self.agent.export(file)
        other = self.open(Agent.restore(self.root/"new.db", file))
        self.assertRaises(ValueError, other.status)
        self.authorize(login=True)
        self.assertRaises(ValueError, other.draft, TEXT.upper(), objective="A different effort")
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)

    def test_credential_rotation_stops_write(self):
        p = self.authorize()
        original = feeds.disclosed_bot
        def change(*args):
            result = original(*args)
            self.broker.data[next(iter(self.broker.data))] = "different-test-value"
            return result
        with patch.object(feeds, "disclosed_bot", side_effect=change):
            self.expect(PROFILE)
            self.assertRaises(ValueError, p.submit, p.draft(TEXT))
        self.assertFalse(self.requests("/api/v1/statuses"))

    def _credential_change_during_write_tls(self, change):
        from studio import agent_cloud
        p = self.authorize()
        key = p.draft(TEXT)
        account, = self.broker.data
        _, label, provider = account
        if change == "reinstall":
            # The real encrypted broker renews this generation on deletion or
            # replacement, even if the same bytes are later restored.
            with self.agent.store(write=True) as db:
                agent_cloud.connection_generation(db,label,provider,renew=True)
        self.client.reset_mock()
        self.expect(PROFILE, RECEIPT)
        dial = 0
        def connect():
            nonlocal dial
            dial += 1
            if dial == 2:
                if change == "rotate":
                    self.broker.data[account] = "different-test-value"
                elif change == "remove":
                    del self.broker.data[account]
                else:
                    with self.agent.store(write=True) as db:
                        agent_cloud.connection_generation(db,label,provider,renew=True)
        self.client.connect.side_effect = connect
        self.assertRaises(ValueError,p.submit,key)
        self.assertEqual(dial,2)
        self.assertEqual(len(self.requests("/api/v1/accounts/verify_credentials")),1)
        self.assertFalse(self.requests("/api/v1/statuses"))
        # A claimed write stays fenced, even after restoring the secret and
        # opening a cold worker; never silently re-post an uncertain attempt.
        self.broker.data[account] = self.token["access_token"]
        self.assertEqual(self.open().submit(key)["state"],"unknown")
        self.assertFalse(self.requests("/api/v1/statuses"))
        self.assertEqual(dial,2)

    def test_credential_rotation_during_write_tls_prevents_old_bearer(self):
        self._credential_change_during_write_tls("rotate")

    def test_credential_removal_during_write_tls_prevents_old_bearer(self):
        self._credential_change_during_write_tls("remove")

    def test_same_credential_reinstall_during_write_tls_fences_old_generation(self):
        self._credential_change_during_write_tls("reinstall")

    def _credential_change_during_final_consent_read(self, change):
        from studio import agent_cloud
        p = self.authorize()
        key = p.draft(TEXT)
        account, = self.broker.data
        _, label, provider = account
        with self.agent.store(write=True) as db:
            prior = agent_cloud.connection_generation(db,label,provider,renew=True)
        original = p._guard
        dial, changed = 0, False
        def connect():
            nonlocal dial
            dial += 1
        def consent(*args, **kwargs):
            nonlocal changed
            # The post-connect credential check in the old implementation
            # completed before a separate, potentially blocking consent read.
            # Model a real credential change committed before that read opens.
            if dial==2 and not changed:
                changed = True
                if change=="rotate":
                    self.broker.data[account] = "different-test-value"
                elif change=="remove":
                    del self.broker.data[account]
                # Even identical reinstalled bytes have a new generation.
                with self.agent.store(write=True) as db:
                    agent_cloud.connection_generation(db,label,provider,renew=True)
            return original(*args, **kwargs)
        self.client.reset_mock()
        self.expect(PROFILE,RECEIPT)
        self.client.connect.side_effect = connect
        with patch.object(p,"_guard",side_effect=consent):
            self.assertRaises(ValueError,p.submit,key)
        self.assertTrue(changed)
        self.assertEqual(dial,2)
        self.assertEqual(len(self.requests("/api/v1/accounts/verify_credentials")),1)
        self.assertFalse(self.requests("/api/v1/statuses"))
        with self.agent.store() as db:
            self.assertNotEqual(agent_cloud.connection_generation(db,label,provider),prior)
            self.assertEqual(db.execute("SELECT state FROM org_cost_usage").fetchone()[0],"unknown")
        self.broker.data[account] = self.token["access_token"]
        self.assertEqual(self.open().submit(key)["state"],"unknown")
        self.assertFalse(self.requests("/api/v1/statuses"))
        self.assertEqual(dial,2)

    def test_credential_rotation_at_final_consent_snapshot_prevents_old_bearer(self):
        self._credential_change_during_final_consent_read("rotate")

    def test_credential_removal_at_final_consent_snapshot_prevents_old_bearer(self):
        self._credential_change_during_final_consent_read("remove")

    def test_same_credential_reinstall_at_final_consent_snapshot_prevents_old_bearer(self):
        self._credential_change_during_final_consent_read("reinstall")

    def test_pkce_removal_at_final_consent_snapshot_prevents_token_request(self):
        from studio import agent_cloud
        self.begin()
        account, = self.broker.data
        _, label, provider = account
        with self.agent.store(write=True) as db:
            agent_cloud.connection_generation(db,label,provider,renew=True)
        p = self.profile
        original = p._guard
        dial, removed = 0, False
        def connect():
            nonlocal dial
            dial += 1
        def consent(*args, **kwargs):
            nonlocal removed
            if dial==1 and not removed:
                removed = True
                del self.broker.data[account]
                with self.agent.store(write=True) as db:
                    agent_cloud.connection_generation(db,label,provider,renew=True)
            return original(*args, **kwargs)
        self.expect(self.token,PROFILE)
        self.client.connect.side_effect = connect
        with patch.object(p,"_guard",side_effect=consent):
            self.assertRaises(ValueError,p.complete,self.callback,"operator-only")
        self.assertTrue(removed)
        self.assertEqual(dial,1)
        self.assertFalse(self.requests("/oauth/token"))
        self.assertRaises(ValueError,self.open().complete,self.callback,"operator-only")
        self.assertFalse(self.requests("/oauth/token"))

    def test_credential_removal_during_verify_tls_prevents_request(self):
        p = self.authorize()
        key = p.draft(TEXT)
        self.client.reset_mock()
        self.expect(PROFILE)
        self.client.connect.side_effect = self.broker.data.clear
        self.assertRaises(ValueError,p.submit,key)
        self.assertFalse(self.client.request.called)
        self.assertEqual(p.status(key)["state"],"draft")

    def test_pkce_removal_during_oauth_tls_prevents_token_request(self):
        self.begin()
        self.expect(self.token,PROFILE)
        self.client.connect.side_effect = self.broker.data.clear
        self.assertRaises(ValueError,self.profile.complete,self.callback,"operator-only")
        self.assertFalse(self.requests("/oauth/token"))
        self.assertRaises(ValueError,self.open().complete,self.callback,"operator-only")
        self.assertFalse(self.requests("/oauth/token"))

    def test_upload_and_resume_same_draft_one_post_and_correction(self):
        p = self.authorize(media=True)
        key = p.draft(TEXT, video=VIDEO, rights=True, description="Captioned sample")
        self.expect(PROFILE, (202,dict(id="90")), PROFILE, (206,dict(id="90")),
                    PROFILE, dict(id="90",url="https://community.example/test"), RECEIPT)
        self.assertEqual(p.submit(key, video=VIDEO)["state"], "processing")
        self.assertRaises(ValueError, self.open().draft, TEXT, replace=key, video=VIDEO,
                          description="Revised caption", rights=True)
        self.assertRaises(ValueError, self.open().submit, key, video=VIDEO+b"changed")
        self.assertEqual(self.open().submit(key)["state"], "processing")
        self.assertEqual(p.submit(key)["state"], "accepted")
        self.assertEqual(len(self.requests("/api/v2/media")), 1)
        call = self.requests("/api/v1/statuses")[0]
        self.assertEqual(call.kwargs["headers"]["Idempotency-Key"], key)
        self.assertEqual(parse_qs(call.kwargs["body"])[b"media_ids[]"], [b"90"])
        post = dict(PUBLIC,media_attachments=[dict(id="90")])
        self.expect(PROFILE, post, SOURCE, PROFILE, post, SOURCE, dict(RECEIPT,id="223"))
        self.assertEqual(self.open().measure(key)["counters"], {"replies_count":0, "favourites_count":3})
        correction = p.draft("A new version is available.", prior=key)
        p.submit(correction)
        second = self.requests("/api/v1/statuses")[1]
        self.assertEqual(parse_qs(second.kwargs["body"])[b"in_reply_to_id"], [b"222"])

    def test_blank_upload_description_needs_positive_readiness_on_same_id(self):
        p = self.authorize(media=True)
        key = p.draft(TEXT, video=VIDEO, rights=True, description="Genesis conversion.")
        media = dict(id="90", url="https://community.example/test")
        self.expect(PROFILE, dict(media, description=""))
        self.assertRaises(ValueError, p.submit, key, video=VIDEO)
        self.assertEqual(self.open().status(key)["state"], "processing")
        self.assertFalse(self.requests("/api/v1/media/90"))
        for response in (media, dict(media, description=None), dict(media, description="Different.")):
            self.expect(PROFILE, response)
            self.assertRaises(ValueError, self.open().submit, key)
            self.assertEqual(p.status(key)["hold"], "media_description_mismatch")
        self.assertFalse(self.requests("/api/v1/statuses"))
        match = dict(media, description="Genesis conversion.")
        post = dict(PUBLIC, media_attachments=[match])
        self.expect(PROFILE, match, RECEIPT, PROFILE, post, SOURCE)
        self.assertEqual(self.open().submit(key)["state"], "accepted")
        result = p.measure(key)
        self.assertEqual(result["state"], "verified")
        self.assertNotIn("hold", result)
        self.assertEqual(len(self.requests("/api/v2/media")), 1)
        self.assertEqual(len(self.requests("/api/v1/media/90")), 4)
        call, = self.requests("/api/v1/statuses")
        self.assertEqual(call.kwargs["headers"]["Idempotency-Key"], key)
        self.assertEqual(parse_qs(call.kwargs["body"])[b"media_ids[]"], [b"90"])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 1)

    def test_ready_description_mismatch_survives_reopen_and_poll_limit(self):
        p = self.authorize(media=True)
        key = p.draft(TEXT, video=VIDEO, rights=True, description="Genesis conversion.")
        media = dict(id="90", url="https://community.example/test")
        self.expect(PROFILE, (202, dict(id="90")))
        self.assertEqual(p.submit(key, video=VIDEO)["state"], "processing")
        self.assertNotIn("hold", p.status(key))
        for response in (dict(media, description="Other."), media, media, media, media):
            self.expect(PROFILE, response)
            self.assertRaises(ValueError, self.open().submit, key)
            self.assertEqual(p.status(key)["hold"], "media_description_mismatch")
        calls = self.client.request.call_count
        self.assertRaises(ValueError, self.open().submit, key)
        self.assertEqual(self.client.request.call_count, calls)
        self.assertEqual(len(self.requests("/api/v2/media")), 1)
        self.assertEqual(len(self.requests("/api/v1/media/90")), 5)
        self.assertFalse(self.requests("/api/v1/statuses"))

    def test_omitted_ready_cannot_erase_overlapping_mismatch(self):
        p = self.authorize(media=True)
        key = p.draft(TEXT, video=VIDEO, rights=True, description="Genesis conversion.")
        self.expect(PROFILE, (202, dict(id="90")))
        self.assertEqual(p.submit(key, video=VIDEO)["state"], "processing")
        q = self.open()
        ready = feeds.Mastodon.ready
        old_read, new_read, old_done = (Barrier(2, timeout=5) for _ in range(3))
        def overlap(*args, **kw):
            result = ready(*args, **kw)
            if result is None:
                old_read.wait()
                new_read.wait()
            else:
                new_read.wait()
                old_done.wait()
            return result
        def first():
            try:
                self.assertRaises(ValueError, p.submit, key)
            finally:
                old_done.wait()
        media = dict(id="90", url="provider-url")
        self.expect(PROFILE, dict(media, description="Other."), PROFILE, media, RECEIPT)
        with patch.object(feeds.Mastodon, "ready", overlap), ThreadPoolExecutor(1) as pool:
            task = pool.submit(first)
            old_read.wait()
            self.assertRaises(ValueError, q.submit, key)
            task.result()
        self.assertFalse(self.requests("/api/v1/statuses"))
        self.assertEqual(self.open().status(key)["hold"], "media_description_mismatch")
        self.expect(PROFILE, dict(media, description="Genesis conversion."), RECEIPT)
        self.assertEqual(p.submit(key)["state"], "accepted")
        self.assertEqual(len(self.requests("/api/v2/media")), 1)
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)

    def test_media_description_match_still_requires_current_permission(self):
        p = self.authorize(media=True)
        key = p.draft(TEXT, video=VIDEO, rights=True, description="Genesis conversion.")
        media = dict(id="90", url="https://community.example/test")
        self.expect(PROFILE, dict(media, description=None))
        self.assertRaises(ValueError, p.submit, key, video=VIDEO)
        p.revoke()
        self.assertRaises(ValueError, self.open().submit, key)
        self.assertFalse(self.requests("/api/v1/media/90"))
        p.allow(["media"], self.now+30, confirmed=True)
        self.expect(PROFILE, dict(media, description="Genesis conversion."), RECEIPT)
        self.assertEqual(self.open().submit(key)["state"], "accepted")
        self.assertEqual(len(self.requests("/api/v2/media")), 1)
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)

    def test_correction_rechecks_source_and_revision_but_allows_new_counts(self):
        p = self.authorize()
        key = p.draft(TEXT)
        self.expect(PROFILE, RECEIPT, PROFILE, PUBLIC, SOURCE)
        p.submit(key)
        p.measure(key)
        fix = p.draft("Use Genesis 57057.", prior=key)
        for post, source in ((PUBLIC, dict(SOURCE, text="Different post.")),
                             (dict(PUBLIC, in_reply_to_id="7"), SOURCE),
                             (dict(PUBLIC, media_attachments=[dict(id="99")]), SOURCE),
                             (dict(PUBLIC, edited_at="2027-01-15T08:00:23Z"), SOURCE)):
            self.expect(PROFILE, post, source)
            self.assertRaises(ValueError, self.open().submit, fix)
            self.assertEqual(p.status(fix)["state"], "draft")
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 1)
        self.expect(PROFILE, dict(PUBLIC, replies_count=4), SOURCE, dict(RECEIPT, id="223"))
        self.assertEqual(self.open().submit(fix)["state"], "accepted")
        self.assertEqual(len(self.requests("/api/v1/statuses")), 2)

    def _verified_correction_parent(self):
        p = self.authorize()
        original = p.draft(TEXT)
        other = p.draft("A contradictory historical receipt.")
        self.expect(PROFILE, RECEIPT, PROFILE, PUBLIC, SOURCE)
        self.assertEqual(p.submit(original)["state"],"accepted")
        self.assertEqual(p.measure(original)["state"],"verified")
        return p,original,other

    def _conflicting_original(self, other):
        # Two distinct native receipts could have been retained on an older
        # worker. Do not delete or overwrite either historical operation.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE personal_post SET state='accepted',remote='222' WHERE digest=?",(other,))

    def _assert_retained_originals(self, p, original, other):
        self.assertEqual((p.status(original)["state"],p.status(original)["remote"]),("verified","222"))
        self.assertEqual((p.status(other)["state"],p.status(other)["remote"]),("accepted","222"))
        self.assertEqual(len(self.requests("/api/v1/statuses")),1)

    def test_legacy_conflicting_original_cannot_authorize_correction_draft(self):
        p,original,other = self._verified_correction_parent()
        self._conflicting_original(other)
        requests = self.client.request.call_count
        self.assertRaises(ValueError,p.measure,original)
        self.assertRaises(ValueError,p.draft,"Use Genesis 57057.",prior=original)
        self.assertEqual(self.client.request.call_count,requests)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM personal_post").fetchone()[0],2)
        self._assert_retained_originals(p,original,other)

    def test_existing_correction_draft_cannot_submit_conflicting_original(self):
        p,original,other = self._verified_correction_parent()
        fix = p.draft("Use Genesis 57057.",prior=original)
        self._conflicting_original(other)
        requests = self.client.request.call_count
        self.assertRaises(ValueError,p.draft,"Use Genesis 57057.",prior=original)
        self.assertRaises(ValueError,self.open().submit,fix)
        self.assertEqual(self.client.request.call_count,requests)
        self.assertEqual(p.status(fix)["state"],"draft")
        self._assert_retained_originals(p,original,other)

    def test_correction_parent_conflict_after_read_stops_claim(self):
        p,original,other = self._verified_correction_parent()
        fix = p.draft("Use Genesis 57057.",prior=original)
        self.expect(PROFILE, PUBLIC, SOURCE, dict(RECEIPT,id="223"))
        actual = feeds.Mastodon.read
        def read(driver,key,guard):
            result = actual(driver,key,guard)
            self._conflicting_original(other)
            return result
        with patch.object(feeds.Mastodon,"read",side_effect=read,autospec=True):
            self.assertRaises(ValueError,p.submit,fix)
        self.assertEqual(p.status(fix)["state"],"draft")
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0],1)
        self._assert_retained_originals(p,original,other)

    def _change_parent_during_correction_tls(self, change):
        p,original,other = self._verified_correction_parent()
        fix = p.draft("Use Genesis 57057.",prior=original)
        self.expect(PROFILE, PUBLIC, SOURCE, dict(RECEIPT,id="223"))
        dial = 0
        def connect():
            nonlocal dial
            dial += 1
            if dial == 4:  # Identity, status, source, then correction POST.
                self.assertEqual(p.status(fix)["state"],"unknown")
                if change == "duplicate":
                    self._conflicting_original(other)
                else:
                    with self.agent.store(write=True) as db:
                        if change == "closure":
                            db.execute("UPDATE personal_post SET closure='changed' WHERE digest=?",(original,))
                        else:
                            db.execute("UPDATE personal_post SET counters='{}',observed=? WHERE digest=?",
                                       (self.now+1,original))
        self.client.connect.side_effect = connect
        if change == "counts":
            self.assertEqual(p.submit(fix)["state"],"accepted")
            self.assertEqual(len(self.requests("/api/v1/statuses")),2)
        else:
            self.assertRaises(ValueError,p.submit,fix)
            self.assertEqual(self.open().submit(fix)["state"],"unknown")
            self.assertEqual(len(self.requests("/api/v1/statuses")),1)
            with self.agent.store() as db:
                self.assertEqual(sorted(r[0] for r in db.execute("SELECT state FROM org_cost_usage")),
                                 ["completed","unknown"])
            if change == "duplicate":
                self._assert_retained_originals(p,original,other)
            else:
                self.assertEqual((p.status(original)["state"],p.status(original)["remote"]),("verified","222"))
        self.assertEqual(dial,4)

    def test_correction_parent_conflict_during_post_tls_prevents_dispatch(self):
        self._change_parent_during_correction_tls("duplicate")

    def test_correction_original_receipt_change_during_post_tls_prevents_dispatch(self):
        self._change_parent_during_correction_tls("closure")

    def test_correction_original_counts_may_change_during_post_tls(self):
        self._change_parent_during_correction_tls("counts")

    def test_lost_correction_receipt_stays_fenced(self):
        p = self.authorize()
        key = p.draft(TEXT)
        self.expect(PROFILE, RECEIPT, PROFILE, PUBLIC, SOURCE)
        p.submit(key)
        p.measure(key)
        fix = p.draft("Use Genesis 57057.", prior=key)
        self.expect(PROFILE, PUBLIC, SOURCE, TimeoutError())
        self.assertRaises(ValueError, p.submit, fix)
        self.assertRaises(ValueError, self.open().draft, "More information.", replace=fix, prior=key)
        self.assertEqual(p.submit(fix)["state"], "unknown")
        self.assertEqual(len(self.requests("/api/v1/statuses")), 2)

    def test_native_media_description_if_available(self):
        p = self.authorize(media=True)
        key = p.draft(TEXT, video=VIDEO, description="Genesis conversion.", rights=True)
        post = dict(PUBLIC, media_attachments=[dict(id="90", description="Genesis conversion.")])
        self.expect(PROFILE, dict(id="90", url="https://community.example/test"), RECEIPT, PROFILE, post, SOURCE)
        p.submit(key, video=VIDEO)
        p.measure(key)
        fix = p.draft("Use Genesis 57057.", prior=key)
        for media in (dict(id="90", description="New description."), dict(id="90")):
            self.expect(PROFILE, dict(PUBLIC, media_attachments=[media]), SOURCE)
            self.assertRaises(ValueError, self.open().submit, fix)
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)

    def test_receipt_lost_never_reposts_and_rejects_wrong_matches(self):
        p = self.authorize()
        self.expect(PROFILE, TimeoutError("synthetic-private-access"))
        key = p.draft(TEXT)
        self.assertRaises(ValueError, p.submit, key)
        self.assertEqual(self.open().submit(key)["state"], "unknown")
        self.assertRaises(ValueError, p.measure, key)
        for row,source in ((dict(PUBLIC,created_at="2026-06-01T00:00:00Z"),SOURCE),
                           (PUBLIC,dict(SOURCE,text="different")), (dict(PUBLIC,in_reply_to_id="5"),SOURCE)):
            self.expect(PROFILE,row,source)
            self.assertRaises(ValueError, p.measure, key, candidate="222")
        self.expect(PROFILE, PUBLIC, SOURCE)
        self.assertEqual(p.measure(key, candidate="222")["state"], "verified")
        self.assertEqual(len(self.requests("/api/v1/statuses")), 1)

    def _prior_and_new_draft(self):
        p = self.authorize()
        first = p.draft(TEXT)
        self.expect(PROFILE, RECEIPT)
        self.assertEqual(p.submit(first)["state"],"accepted")
        self.now += 86401
        p.allow(["post","read"],self.now+100,confirmed=True)
        second = p.draft("A new synthetic report.")
        return p,first,second

    def test_legacy_native_receipts_remain_quarantined_with_bounded_lookup(self):
        p = self.authorize()
        first = p.draft(TEXT)
        second = p.draft("A contradictory historical receipt.")
        fresh = p.draft("An independent current draft.")
        # Model a large pre-upgrade store, including the contradictory IDs
        # the old submission path could have accepted. Migration must not
        # delete either receipt or make the store impossible to reopen.
        def ident(i):
            return sha256(f"legacy:{i}".encode()).hexdigest()
        def work(db, key, remote, *, duplicate=False):
            steps = []
            db.set_progress_handler(lambda: steps.append(1) or 0,1)
            try:
                if duplicate:
                    with self.assertRaises(ValueError):
                        social._unique_remote(db,key,remote)
                else:
                    social._unique_remote(db,key,remote)
            finally:
                db.set_progress_handler(None,0)
            return len(steps)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE personal_post SET state='accepted',remote='222' WHERE digest IN (?,?)",
                       (first,second))
            db.executemany("""INSERT INTO personal_post(digest,operation,payload,state,remote)
                VALUES(?,?,'{}','accepted',?)""",
                ((ident(i),ident(i+12000),str(10000+i)) for i in range(12000)))
            # Simulate the old schema even when creating the fixture on an
            # updated worker. The original query did a full table scan.
            db.execute("DROP INDEX IF EXISTS personal_post_remote")
            baseline = work(db,fresh,"999999")
            self.assertGreater(baseline,12000)
            history = [tuple(row) for row in db.execute("SELECT digest,remote,state FROM personal_post ORDER BY digest")]
        cold = self.open()
        with self.agent.store() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT digest,remote,state FROM personal_post ORDER BY digest")],history)
            self.assertLess(work(db,fresh,"999999"),100)
            self.assertLess(work(db,ident(11999),"21999"),100)
            self.assertLess(work(db,fresh,"21999",duplicate=True),100)
            self.assertLess(work(db,first,"222",duplicate=True),100)
            self.assertLess(work(db,second,"222",duplicate=True),100)
        requests = self.client.request.call_count
        self.assertRaises(ValueError,cold.measure,first)
        self.assertRaises(ValueError,cold.measure,second)
        self.assertEqual(self.client.request.call_count,requests)
        self.assertEqual((cold.status(first)["state"],cold.status(first)["remote"]),("accepted","222"))
        self.assertEqual((cold.status(second)["state"],cold.status(second)["remote"]),("accepted","222"))

    def test_duplicate_native_submit_id_keeps_second_receipt_unknown(self):
        p,first,second = self._prior_and_new_draft()
        self.expect(PROFILE, RECEIPT)
        self.assertRaises(ValueError,p.submit,second)
        self.assertEqual((p.status(first)["state"],p.status(first)["remote"]),("accepted","222"))
        self.assertEqual((p.status(second)["state"],p.status(second)["remote"]),("unknown",None))
        self.assertEqual(self.open().submit(second)["state"],"unknown")
        self.assertEqual(len(self.requests("/api/v1/statuses")),2)
        with self.agent.store() as db:
            self.assertEqual(sorted(r[0] for r in db.execute("SELECT state FROM org_cost_usage")),
                             ["completed","unknown"])

    def test_duplicate_native_id_cannot_reconcile_unknown_draft(self):
        from datetime import datetime,timezone
        p,first,second = self._prior_and_new_draft()
        self.expect(PROFILE, TimeoutError())
        self.assertRaises(ValueError,p.submit,second)
        post = dict(PUBLIC,created_at=datetime.fromtimestamp(self.now,timezone.utc).isoformat())
        source = dict(SOURCE,text=p.status(second)["text"])
        # Even a contradictory provider read matching the second copy cannot
        # move an ID already assigned to the first operation.
        self.expect(PROFILE,post,source)
        reads = self.client.request.call_count
        self.assertRaises(ValueError,p.measure,second,candidate="222")
        self.assertEqual(self.client.request.call_count,reads)
        self.assertEqual((p.status(first)["state"],p.status(first)["remote"]),("accepted","222"))
        self.assertEqual((p.status(second)["state"],p.status(second)["remote"]),("unknown",None))
        self.expect(PROFILE,dict(post,id="223"),dict(source,id="223"))
        self.assertEqual(self.open().measure(second,candidate="223")["state"],"verified")
        self.assertEqual(p.status(second)["remote"],"223")
        self.assertEqual(p.status(first)["remote"],"222")
        self.assertEqual(len(self.requests("/api/v1/statuses")),2)

    def test_native_readback_conflict_after_read_stays_unknown(self):
        from datetime import datetime,timezone
        p = self.authorize()
        original = p.draft(TEXT)
        other = p.draft("An earlier separate draft.")
        self.expect(PROFILE,TimeoutError())
        self.assertRaises(ValueError,p.submit,original)
        post = dict(PUBLIC,created_at=datetime.fromtimestamp(self.now,timezone.utc).isoformat())
        self.expect(PROFILE,post,SOURCE)
        actual = feeds.Mastodon.read
        def competing_receipt(driver,key,guard):
            result=actual(driver,key,guard)
            # Simulate a delayed native receipt from another local operation
            # arriving after this read, before its transaction commits.
            with self.agent.store(write=True) as db:
                db.execute("UPDATE personal_post SET state='accepted',remote=? WHERE digest=?",(key,other))
            return result
        with patch.object(feeds.Mastodon,"read",side_effect=competing_receipt,autospec=True):
            self.assertRaises(ValueError,p.measure,original,candidate="222")
        self.assertEqual((p.status(original)["state"],p.status(original)["remote"]),("unknown",None))
        self.assertEqual((p.status(other)["state"],p.status(other)["remote"]),("accepted","222"))
        self.assertEqual(len(self.requests("/api/v1/statuses")),1)

    def test_no_implicit_media_scope(self):
        p = self.authorize()
        self.assertRaises(ValueError, p.allow, ["media"],self.now+200,confirmed=True)

    def test_unknown_upload_is_never_resent(self):
        p = self.authorize(media=True)
        self.expect(PROFILE, TimeoutError())
        key = p.draft(TEXT,video=VIDEO,rights=True,description="Captioned")
        self.assertRaises(ValueError, p.submit, key,video=VIDEO)
        self.assertEqual(self.open().submit(key,video=VIDEO)["state"],"upload_unknown")
        self.assertRaises(ValueError, p.draft, TEXT, replace=key, video=VIDEO, rights=True,
                          description="Revised caption.")
        self.assertRaises(ValueError, p.measure, key,candidate="222")
        self.assertEqual(len(self.requests("/api/v2/media")),1)
        self.assertFalse(self.requests("/api/v1/statuses"))
        self.assertRaises(ValueError, p.retire_unpublished, key, "case-42", confirmed_absent=True)
        self.agent.pause()
        self.assertRaises(ValueError, p.retire_unpublished, key, "case-42")
        p.retire_unpublished(key, "case-42", confirmed_absent=True)
        self.agent.resume()
        self.assertEqual(self.open().submit(key, video=VIDEO)["state"], "retired")
        self.assertRaises(ValueError, p.draft, TEXT, replace=key, video=VIDEO, rights=True,
                          description="Revised caption.")
        self.assertEqual(len(self.requests("/api/v2/media")),1)


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"), "Use a disposable personal Postgres store")
class Encrypted(Checks):
    def test_relogin_during_token_response_does_not_restore_retired_sealed_bearer(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        self.transport(sealed=True)
        fleet=agent_cloud.Fleet(self.enterContext(pg_pool()),os.urandom(32))
        self.open(Agent.create(fleet.slot("personal"),"Alex"))
        self.login_replaces_inflight_token(sealed=True)

    def test_reinstalled_pkce_during_token_response_cannot_store_bearer(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        self.transport(sealed=True)
        fleet=agent_cloud.Fleet(self.enterContext(pg_pool()),os.urandom(32))
        self.open(Agent.create(fleet.slot("personal"),"Alex"))
        def change(original):
            label,provider=social._secret_key(self.agent,original,"pkce")
            value=agent_cloud.use_secret(self.agent,label,provider,lambda v:v)
            self.assertTrue(agent_cloud.forget_secret(self.agent,label,provider))
            agent_cloud.put_secret(self.agent,label,provider,value)
        self.late_token(change,sealed=True)
        self.assertEqual(len(self.requests("/oauth/token")),1)

    def test_real_reinstalled_credential_at_final_consent_snapshot_never_posts(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        pool = self.enterContext(pg_pool())
        fleet = agent_cloud.Fleet(pool,os.urandom(32))
        self.transport(sealed=True)
        self.open(Agent.create(fleet.slot("personal"),"Alex"))
        p = self.authorize()
        key = p.draft(TEXT)
        with self.agent.store() as db:
            label, provider = db.execute("SELECT label,provider FROM personal_connections").fetchone()
            prior = agent_cloud.connection_generation(db,label,provider)
        original = p._guard
        dial, changed = 0, False
        def connect():
            nonlocal dial
            dial += 1
        def consent(*args, **kwargs):
            nonlocal changed
            if dial==2 and not changed:
                changed = True
                self.assertTrue(agent_cloud.forget_secret(self.agent,label,provider))
                agent_cloud.put_secret(self.agent,label,provider,self.token["access_token"])
            return original(*args, **kwargs)
        self.client.reset_mock()
        self.expect(PROFILE,RECEIPT)
        self.client.connect.side_effect = connect
        with patch.object(p,"_guard",side_effect=consent):
            self.assertRaises(ValueError,p.submit,key)
        self.assertTrue(changed)
        self.assertEqual(dial,2)
        self.assertFalse(self.requests("/api/v1/statuses"))
        with self.agent.store() as db:
            self.assertNotEqual(agent_cloud.connection_generation(db,label,provider),prior)
            self.assertEqual(db.execute("SELECT state FROM org_cost_usage").fetchone()[0],"unknown")
        self.assertEqual(self.open().submit(key)["state"],"unknown")
        self.assertFalse(self.requests("/api/v1/statuses"))

    def test_provider_token_scoped_to_sealed_personal_slot(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        pool = self.enterContext(pg_pool())
        fleet = agent_cloud.Fleet(pool, os.urandom(32))
        self.transport(sealed=True)
        self.assertRaises(ValueError, self.begin)  # A file store cannot hold a provider secret.
        slot = fleet.slot("personal")
        self.open(Agent.create(slot,"Alex"))
        p = self.authorize()
        key = p.draft(TEXT)
        self.expect(PROFILE,RECEIPT,PROFILE,PUBLIC,SOURCE)
        self.open(Agent(slot)).submit(key)
        self.assertEqual(p.measure(key)["counters"]["favourites_count"], 3)
        with self.agent.store() as db:
            label, provider = db.execute("SELECT label,provider FROM personal_connections").fetchone()
        other = Agent.create(fleet.slot("second"), "Another person")
        self.assertRaises(ValueError, agent_cloud.use_secret, other, label, provider, lambda _: True)
        target = self.root/"transfer"
        self.agent.export(target)
        with pool.connection() as pg:
            blobs = pg.execute("SELECT payload FROM agent_snapshot_blocks").fetchall()
            self.assertIsNone(pg.execute("SELECT to_regclass('studio_workspace')").fetchone()[0])
        raw = target.read_bytes() + b"".join(b[0] for b in blobs)
        for value in ("synthetic-private-access", "operator-only", TEXT, self.callback):
            self.assertNotIn(value.encode(), raw)
