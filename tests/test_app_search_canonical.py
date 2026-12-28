"""Apps and operations keep canonical display spellings without changing exact names."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import app_discovery, app_native, app_semantics, org_apps
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps


def forbidden(*args):
    raise AssertionError("Searching or describing a tool must not execute it")


def app(ident, name, tools):
    def offer(ctx):
        if ctx.owner or ctx.agent:
            yield from tools
    return app_native.App(ident,name,"Public reading library",offer)


class CanonicalSearch:
    def setUp(self):
        f = self.f = setup_fixture(self,test_studio_apps.Apps())
        if self.postgres:
            from tests.native_pg_fixture import reopen_workspace
            previous=f.p.path
            f.p.path=f.service.swarm.db_path=reopen_workspace(self,previous)
            if hasattr(f.service,"pool"):
                f.service.pool=f.p.path.pool
            previous.pool.close()
        self.accent = app("studio.accent","Café",[app_native.Tool("review","Review", "Public reading",forbidden)])
        self.plain = app("studio.plain","Cafe",[app_native.Tool("review","Review", "Public reading",forbidden)])
        self.tools = app("studio.operations","Assignments",[
            app_native.Tool("plain_reader","Cafe","Public reading",forbidden),
            app_native.Tool("accent_reader","Cafe\u0301","Public reading",forbidden),
            app_native.Tool("Résumé","Original operation","Read a reference.",forbidden),
            app_native.Tool("Re\u0301sume\u0301","Other operation","Read a reference.",forbidden),
        ])
        f.service.apps = f.service.swarm.org_apps = org_apps.Hub(native=(self.plain,self.accent,self.tools))
        f.service.swarm.org_index = object()
        self.addCleanup(f.discovery.assert_not_called)
        self.addCleanup(f.transport.assert_not_called)

    def catalog(self, query):
        return (self.f.api(dict(action="catalog",query=query)),self.f.client.catalog(query))

    def operations(self, query):
        profile = self.tools.profile()
        return (self.f.api(dict(action="tools",app=profile["id"],revision=profile["revision"],query=query)),
                self.f.client.tools(profile,query))

    def test_same_display_spelling_and_literal_selection_in_both_routes(self):
        # Actual composed app name and decomposed tool title deliberately
        # follow their accentless competitor in the directory's stable order.
        for query in ("Café","Cafe\u0301","CAFÉ","CAFE\u0301","Cafe"):
            expected_apps = ["studio.accent","studio.plain"]
            expected_tools = ["accent_reader","plain_reader"]
            if query == "Cafe":
                expected_apps.reverse()
                expected_tools.reverse()
            with patch.object(app_semantics,"prepare",wraps=app_semantics.prepare) as rank:
                catalogs = self.catalog(query)
                operations = self.operations(query)
            if query in ("Café","Cafe\u0301","Cafe"):
                with self.subTest(query=query,check="semantic preparation"):
                    rank.assert_not_called()
            for route,page in zip(("owner","signed"),catalogs):
                with self.subTest(query=query,route=route,kind="catalog"):
                    self.assertEqual([r["id"] for r in page["items"]],expected_apps)
                    self.assertEqual(page["items"][0]["name"],"Cafe" if query=="Cafe" else "Café")
            for route,page in zip(("owner","signed"),operations):
                with self.subTest(query=query,route=route,kind="operation"):
                    self.assertEqual([r["name"] for r in page["items"]],expected_tools)
                    self.assertEqual(page["items"][0]["title"],"Cafe" if query=="Cafe" else "Cafe\u0301")

        # Raw operation names remain independent and exact. Canonical-folded
        # retrieval never rewrites the selected name, version or invocation.
        versions = {}
        for name in ("Résumé","Re\u0301sume\u0301"):
            owner, agent = self.operations(name)
            for page in (owner,agent):
                self.assertEqual(page["items"][0]["name"],name)
                self.assertEqual(len(page["items"]),2)
            selected = agent["items"][0]
            tool = self.f.client.describe(self.tools.profile(),selected)
            self.assertEqual((tool["name"],tool["version"]),(name,selected["version"]))
            versions[name] = tool["version"]
        self.assertEqual(len(set(versions.values())),2)
        self.assertFalse(app_discovery.exact([dict(name="Café")],"CAFÉ"))
        self.assertFalse(app_discovery.exact([dict(name="Résumé",title="Original operation")],"Re\u0301sume\u0301"))


class SQLiteCanonicalSearch(CanonicalSearch,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL")
class PostgresCanonicalSearch(CanonicalSearch,TestCase):
    postgres=True
