"""Shared Apps native SQL witness, with the real loopback transaction boundary."""
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import (app_directory, app_mcp, app_native, cloud_apps, cloud_identity,
                    org_app_chat, org_app_forms, org_app_results, org_apps,
                    org_arrivals, org_chat, org_people, org_store, pg_workspace)
from studio.agent_store import digest
from studio.text_rules import canonical_casefold
from tests.pg_fixture import pg_pool


def apps_bootstrap(db, _sources):
    """Interim native domain bootstrap; shared installers are the production ones."""
    org_store.install_core(db)
    db.execute(org_chat.SCHEMA)
    org_arrivals.install(db)
    org_people._install(db)
    org_app_forms.install(db)
    org_apps.install(db)
    org_app_chat._install(db)
    org_app_results._install(db)
    app_native.install(db)
    app_directory.install(db)
    org_store.seed_core(db, 100)


class NativeApps(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        # Temporary isolated domain bootstrap until the remaining shared
        # installers are composed. No replacement of authorization or SQL.
        self.enterContext(patch.object(pg_workspace, "_bootstrap", apps_bootstrap))
        self.enterContext(patch.object(pg_workspace.org_updates, "watch", return_value=None))
        self.enterContext(patch("studio.org_guide_catalog.upgrade"))
        self.workspace = pg_workspace.Workspace(self.pool, None)
        self.path = Path(self.enterContext(TemporaryDirectory())) / "apps.json"
        self.human = "human-" + "a"*32
        self.owner = cloud_identity.Principal("owner@example.invalid", "owner", 2**60, 2**60)
        self.guest = cloud_identity.Principal(self.human, "participant", 2**60, 2**60)
        self.users = {"owner": self.owner, "guest": self.guest}
        self.tool=dict(name="review",title="Résumé review",description="Read a record.",
                       version="a"*64,inputSchema=dict(type="object",properties={}))
        self.html="<p>Fixture private provider view</p>"
        self.answer=dict(summary="Café reference: résultat",data={"choice":["One","Two"]})
        grant=dict(invoke=[self.tool["name"]], present=[self.tool["name"]],subscribe=True)
        self.entry=dict(id="reference",name="Reference reader",provider="Synthetic",
                        description="Private result test",revision="1",
                        server=dict(command=["/never/run-support"],views={
                            self.tool["name"]:dict(uri="ui://example/view",
                                sha256=sha256(self.html.encode()).hexdigest())}),
                        access={"owner":grant,self.human:grant})
        self.save_config()
        self.service=SimpleNamespace(pool=self.pool,swarm=SimpleNamespace(db_path=self.workspace),
                                     config=SimpleNamespace(deployment="fixture"),
                                     apps=org_apps.Hub(self.path,owner="fixture"),
                                     identity=SimpleNamespace(validate=lambda token,**_:self.users.get(token)))
        with self.workspace.org_database(write=True) as db:
            self.room=db.execute("INSERT INTO org_chat_groups(title,creator,created_at) VALUES(%s,%s,%s) RETURNING id",
                                 ("Fixture room","owner",100)).fetchone()[0]
            db.execute("INSERT INTO org_people(id,address,name,name_key) VALUES(%s,%s,%s,%s)",
                       (self.human,"b"*64,"Fixture guest","fixture guest"))
            db.execute("INSERT INTO org_people_channels VALUES(%s,%s,0)",(self.room,self.human))
        self.invocations = []
        self.reads = []

    def save_config(self):
        self.path.write_text(json.dumps(dict(installations=[self.entry])))

    def api(self, actor="owner", **data):
        return cloud_apps.portal(self.service,actor,self.users[actor],data)

    def enable(self, actor="owner", **changes):
        item,=self.api(actor,action="catalog")["items"]
        target=dict(app=item["id"],revision=item["revision"])
        result=self.api(actor,action="preferences",**target,
                        preference_stamp=item["preference_stamp"],enabled=True,**changes)["item"]
        self.assertTrue(result["enabled"])
        return target

    def invoke(self, server, name, version, arguments, *, before_call, **options):
        if not before_call():
            raise app_mcp.Rejected()
        self.invocations.append((name,version,arguments,options))
        return self.answer

    def view(self, server, name, version, *, before_read, **options):
        before_read()
        self.reads.append((name,version,options))
        return self.html

    def test_receipts_and_canonical_search_exact_private_owner_and_participant(self):
        owner=self.enable(pinned=True);guest=self.enable("guest")
        call=dict(action="call",request_id="request_fixture_0001",tool=self.tool["name"],
                  version=self.tool["version"],arguments={})
        with patch.object(app_mcp,"invoke",side_effect=self.invoke):
            first=self.api(**owner,**call)["item"]
            self.assertEqual(first,self.api(**owner,**call)["item"])
            with self.assertRaises(ValueError):
                self.api("guest",**guest,action="receipt",request_id=call["request_id"])
            other=self.api("guest",**guest,**call)["item"]
            self.assertEqual(other["data"],first["data"])
            for i in range(8):
                self.answer=dict(summary="Other archive %s"%i,data={"sample":i})
                self.api(**owner,**dict(call,request_id="request_fixture_%04d"%(i+2)))
        self.assertEqual(len(self.invocations),10)
        for query in ("CAFE\u0301","café","REVIEW"):
            result=self.api(**owner,action="results",query=query)
            items=result["items"]
            self.assertIn(first,items if query!="REVIEW" else
                          self.api(**owner,action="results",query=query,cursor=result["next"])["items"])
        page=self.api(**owner,action="results")
        self.assertEqual(len(page["items"]),6)
        older=self.api(**owner,action="results",cursor=page["next"])
        self.assertEqual(len(older["items"]),3)
        self.assertEqual(older["items"][-1],first)
        self.assertEqual(self.api("guest",**guest,action="results")["items"],[other])
        with self.workspace.org_database() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            rows=db.execute("SELECT summary,summary_key,tool,tool_key FROM org_app_results").fetchall()
            self.assertTrue(all(r[1]==canonical_casefold(r[0]) and r[3]==canonical_casefold(r[2]) for r in rows))
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_results").fetchone()[0],10)

    def test_managed_service_exact_preview_replay_and_retirement(self):
        self.entry["managed"] = True
        self.save_config()
        self.assertEqual(self.api(action="catalog")["items"], [])
        item, = self.api(action="managed")["items"]
        self.assertFalse(item["installed"])
        target = dict(app=item["id"], installed=True)
        preview = self.api(action="install_preview", **target)
        self.assertEqual(preview["affected"], 2)
        change = dict(target, preview=preview["preview"], request_id="install_fixture_0001")
        installed = self.api(action="install_change", **change)
        self.assertTrue(installed["receipt"]["installed"])
        self.assertEqual(installed, self.api(action="install_change", **change))
        owner = self.enable()
        guest = self.enable("guest")
        self.assertEqual(owner, guest)
        remove = dict(app=item["id"], installed=False)
        preview = self.api(action="install_preview", **remove)
        retired = self.api(action="install_change", **remove, preview=preview["preview"],
                           request_id="install_fixture_0002")
        self.assertFalse(retired["receipt"]["installed"])
        self.assertEqual(self.api(action="catalog")["items"], [])
        self.assertEqual(self.api("guest", action="catalog")["items"], [])
        self.assertEqual(installed, self.api(action="install_change", **change))
        self.assertEqual(self.api(action="catalog")["items"], [])
        with self.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_installations").fetchone()[0], 2)

    def test_native_provider_view_exact_stamp_and_revoked_guest(self):
        target=self.enable();guest=self.enable("guest")
        with patch.object(app_mcp,"discovery",return_value=[dict(self.tool,interactive=True)]):
            form=self.api(**target,action="describe",tool=self.tool["name"],version=self.tool["version"])["item"]
        self.assertTrue(form["provider_view"])
        fields=dict(**target,tool=self.tool["name"],version=self.tool["version"],provider_stamp=form["provider_stamp"])
        with patch.object(app_mcp,"read_view",side_effect=self.view):
            self.assertEqual(self.api(**fields,action="view_check"),dict(current=True))
            self.assertEqual(self.reads,[])
            self.assertEqual(self.api(**fields,action="view")["html"],self.html)
            self.assertEqual(len(self.reads),1)
            with self.assertRaises(ValueError):
                self.api("guest",**fields,action="view")
            self.assertEqual(len(self.reads),1)
        with self.workspace.org_database(write=True) as db:
            db.execute("DELETE FROM org_people_channels WHERE person=%s",(self.human,))
        with self.assertRaises(PermissionError):
            self.api("guest",**guest,action="results")
        with self.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_results").fetchone()[0],0)

    def test_native_updates_reject_malformed_group_suffixes(self):
        target=self.enable("guest",subscribed=True)
        aliases=(f"group:0{self.room}",f"group:{self.room}tail",
                 f"GROUP:{self.room}",f"group:{self.room}.0",
                 "group:99999999999999999999999999999",f"group: {self.room}")
        with self.workspace.org_database(write=True) as db:
            for seq, thread in enumerate(aliases, 1):
                event=org_store.event(db,100,"owner","group","Fixture",org_app_chat._BODY)
                db.execute("INSERT INTO org_chat_log VALUES(%s,%s,0)",(event,thread))
                db.execute("""INSERT INTO org_app_cards(event,actor,thread,root,parent,
                    app,revision,source,checksum,mode,updated,seq)
                    VALUES(%s,'owner',%s,0,NULL,%s,%s,'unused','fixture','snapshot',100,%s)""",
                    (event,thread,target["app"],target["revision"],seq))
        self.assertEqual(self.api("guest",action="updates",after=0),
                         dict(items=[],after=0,more=False))

    def test_eager_native_card_join_and_forms_witness(self):
        target=self.enable()
        with self.workspace.org_database(write=True) as db:
            access=self.service.apps.read().target(db,100,"owner",target)
            item=dict(self.tool,present=True)
            signer=org_app_forms.signer(db,access)
            self.assertIsInstance(signer,bytes)
            org_app_forms.offer(access,signer,item)
            source=item["form_source"]
            self.assertEqual(org_app_forms.parse(db,access,source,False),
                             (self.tool["version"],self.tool["name"],self.tool["title"]))
            self.assertIsNone(org_app_forms.parse(db,access,source.replace("Résumé","Different"),False))
            def card(body,inferred,parent,reply):
                event=org_store.event(db,100,"owner","group","Fixture",body,reply_to=None)
                if reply is not None:
                    db.execute("UPDATE org_events SET reply_to=%s WHERE id=%s",(reply,event))
                thread="group:"+str(self.room)
                db.execute("INSERT INTO org_chat_log VALUES(%s,%s,%s)",(event,thread,inferred))
                db.execute("""INSERT INTO org_app_cards(event,actor,thread,root,parent,app,revision,source,checksum,mode,updated)
                    VALUES(%s,%s,%s,0,%s,%s,%s,%s,%s,'form',100)""",
                    (event,"owner",thread,parent,target["app"],target["revision"],source,digest(item)))
                return event
            good=card(org_app_chat._FORM_BODY,0,None,None)
            wrong_parent=card(org_app_chat._FORM_BODY,0,good,None)
            inferred=card(org_app_chat._FORM_BODY,1,None,None)
            different_body=card("Edited public message",0,None,None)
            rows=list(org_app_chat._rows(db,"c.event = ANY(%s)",([good,wrong_parent,inferred,different_body],)))
            self.assertEqual([r["event"] for r in rows],[good])
            revisions=org_store.compact({target["app"]:target["revision"]})
            self.assertTrue(org_app_chat._forms_possible(db,revisions,True))
            self.assertEqual([r["event"] for r in org_app_chat._stamp_rows(db,revisions)], [good])
        with self.workspace.org_database() as db:
            access=self.service.apps.read().target(db,100,"owner",target)
            self.assertEqual(org_app_forms.signer(db,access),signer)
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards").fetchone()[0],4)
