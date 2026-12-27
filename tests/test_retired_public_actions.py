"""Fresh Studio never revives the former central public-account actions."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_public, org_public, org_store as store
from tests import seeded_roster


class RetiredPublicActions(TestCase):
    def test_central_public_actions_never_open_a_workspace_or_vault(self):
        workspace=seeded_roster.init(self,now=1800000000)
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=workspace))
        with store.database(workspace) as db:
            before=tuple(db.execute("SELECT relname,relkind FROM pg_class WHERE relnamespace=current_schema()::regnamespace ORDER BY relname"))
            self.assertFalse(org_public.installed(db))
            self.assertEqual({key:value for key,value in org_public.view(db,1800000000).items()
                             if key in ("accounts","posts","questions")},
                             dict(accounts=[],posts=[],questions=[]))
        actions=[
            dict(action="remove",provider="x",revision=1),
            dict(action="questions",provider="x",page=1),
            dict(action="cancel",post_id=1,digest="a"*64,approved=True,remote=""),
            dict(action="media_export",post_id=1,digest="a"*64,approved=True),
            dict(action="media_file",post_id=1,digest="a"*64,approved=True,format="svg",sha256="b"*64,previous=""),
            dict(action="media_confirm",post_id=1,digest="a"*64,approved=True,format="svg",sha256="b"*64,remote="12"),
            dict(action="media_withdraw",post_id=1,digest="a"*64,approved=True),
            dict(action="draft_answer",case_id=1,revision=1,draft="Answer",evidence="https://example.invalid"),
            dict(action="verify_answer",case_id=1,revision=1,approved=True,reply_url="https://x.com/i/web/status/12",observed="Answer"),
            dict(action="confirm",case_id=1,revision=1,approved=True,evidence="https://x.com/i/web/status/13"),
            dict(action="save"),dict(action="reconcile"),
        ]
        with patch.object(store,"database",side_effect=AssertionError("No workspace access")) as shared, \
             patch("studio.cloud_resources._database",side_effect=AssertionError("No vault access")) as vault:
            for data in actions:
                with self.subTest(action=data["action"]),self.assertRaisesRegex(ValueError,"independent agents"):
                    cloud_public.edit(service,data)
            shared.assert_not_called()
            vault.assert_not_called()
        with store.database(workspace) as db:
            self.assertFalse(org_public.installed(db))
            self.assertEqual(tuple(db.execute("SELECT relname,relkind FROM pg_class WHERE relnamespace=current_schema()::regnamespace ORDER BY relname")),before)
