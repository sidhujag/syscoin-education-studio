"""Explicit current guide sources and unrelated knowledge remain separate."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_voice, guide_sources, org_guides, org_knowledge, org_lineage, org_store as store
from tests import test_org_guides as fixture

URL=fixture.URL


class GuideSources(TestCase):
    def setUp(self):
        self.g=fixture.Guides()
        self.addCleanup(self.g.doCleanups)
        self.g.setUp()
        self.f=self.g.f

    def test_team_reference_explicit_origin_controls_only_dependent_card(self):
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"auxpow")
            note=store.remember(db,self.f.now,"owner","shared",who,"core","Source",
                                "Private source text.",URL)
            self.assertIn("held",self.g.action(db,action="share_studio",source_note=note))
            self.assertIn("Shared",self.g.action(db,source_note=note))
            self.assertIn("Shared",self.g.action(db,action="share_studio",title="Independent public guide",
                                                url="https://docs.example.invalid/independent"))
            refs=org_lineage.Inputs()
            card,=self.g.search(db,"@guides:1",inputs=refs)["guides"]
            self.assertEqual(card["source_note"],note)
            self.assertNotIn("Private source text.",str(card))
            self.assertTrue(refs.current(db,self.f.now))
            self.assertFalse(self.g.search(db,"@guides:1",actor="marketing").get("guides"))
            self.assertIn("Independent public guide",str(self.g.search(db,"@guides:2",actor="marketing")))
            self.assertNotIn(URL,str(cloud_voice._shared_search(db,who,"@guides:1",self.f.now,None)))
            org_knowledge.withdraw(db,note,now=self.f.now)
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertFalse(refs.current(db,self.f.now))
            self.assertFalse(self.g.search(db,"@guides:1").get("guides"))
            self.assertFalse(self.g.search(db,"@guides:1",actor="auxpow").get("guides"))
            self.assertIn("Independent public guide",str(self.g.search(db,"@guides:2",actor="marketing")))
            self.assertNotIn("Private source text.",str(self.g.search(db,"@guides",actor="rpc")))

    def test_replacing_explicit_source_requires_current_origin_and_exact_revision(self):
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"auxpow")
            source=store.remember(db,self.f.now,"owner","shared",who,"core","Origin","Original text.",URL)
            self.assertIn("Shared",self.g.action(db,source_note=source))
            inputs=org_lineage.Inputs()
            self.g.search(db,"@guides:1",inputs=inputs)
            self.assertIn("Shared",self.g.action(db,title="Separate guide",url="https://docs.example.invalid/other"))
            org_knowledge.supersede(db,source,now=self.f.now,title="Correction",body="Current source.",source=URL)
            self.assertFalse(inputs.current(db,self.f.now))
            self.assertFalse(self.g.search(db,"@guides:1").get("guides"))
            self.assertIn("Separate guide",str(self.g.search(db,"@guides:2")))
            self.assertIn("held",self.g.action(db,id=1,revision=1,action="replace",source_note=source))
            self.assertIn("Shared",self.g.action(db,id=1,revision=1,action="replace",source_note=0))
            self.assertEqual(self.g.search(db,"@guides:1")["guides"][0]["revision"],2)
            self.assertIn("held",self.g.action(db,id=1,revision=1,action="withdraw"))
