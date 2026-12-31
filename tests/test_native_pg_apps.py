"""Shared Apps native SQL witness, with the real loopback transaction boundary."""
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import (app_mcp, cloud_apps, cloud_identity, org_app_chat, org_app_forms, org_app_results,
                    org_apps, org_store)
from studio.agent_store import digest
from studio.text_rules import canonical_casefold
from tests.native_pg_fixture import native_workspace
from tests.test_studio_apps import commit_identity
from tests.native_pg_metrics import trace_statements


class NativeApps(TestCase):
    def setUp(self):
        self.workspace = self.enterContext(native_workspace("founder", now=100))
        self.pool = self.workspace.pool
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
                                     apps=org_apps.Hub(self.path,owner="fixture"))
        self.service.identity=commit_identity(self.service,lambda token,**_:self.users.get(token))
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

    def test_fresh_form_and_empty_receipts_read_workspace_rows_directly(self):
        target=self.enable()
        with self.workspace.org_database() as db:
            access=self.service.apps.read().target(db,100,"owner",target)
            with trace_statements() as reads:
                self.assertIsInstance(org_app_forms.signer(db,access),bytes)
                self.assertIsNone(org_app_results.saved(db,access.actor,"request_fixture_0001"))
                self.assertEqual(org_app_results.prepare(db,access,dict(target,action="results")),
                                 dict(items=[],next=None))
            self.assertTrue(reads)
            self.assertFalse(any("pg_catalog.pg_class" in sql for sql in reads))
        self.assertFalse(self.invocations)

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

    def test_current_form_head_rechecks_invalid_raw_source_and_older_visible_form(self):
        target=self.enable()
        self.enable("guest")
        thread="group:"+str(self.room)
        destination=dict(thread=thread,root=0)
        with (patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:100)),
              patch.object(app_mcp,"discovery",return_value=[self.tool])):
            described=self.api(action="describe",**target,tool=self.tool["name"],version=self.tool["version"])["item"]
            source=described.get("form_source",f"form:{self.tool['version']}:{self.tool['name']}")
            def share(request):
                preview=self.api(action="preview",**target,source=source,destination=destination)
                return self.api(action="share",**target,source=source,destination=destination,
                                mode="form",stamp=preview["stamp"],request_id=request)["item"]["event"]
            old=share("form_head_source_0001")
            invalid=[share(f"form_head_source_{i:04d}") for i in range(2,6)]
            with self.workspace.org_database(write=True) as db:
                db.execute("UPDATE org_events SET body='Edited public message' WHERE id = ANY(%s::bigint[])",(invalid,))
            with self.workspace.org_database() as db:
                hub=self.service.apps.read()
                current=org_app_chat._View(db,100,hub,self.human)
                self.assertTrue(org_app_chat._visible_form(current,thread,"owner",target["app"],
                                                            target["revision"],0,invalid[-1]))
                self.assertEqual([row["event"] for row in org_app_chat._stamp_rows(
                    db,org_store.compact({target["app"]:target["revision"]}),thread)],[old])
                expected=org_app_chat.stamp(db,100,hub,self.human,self.room)
            with self.workspace.org_database(write=True) as db:
                db.execute("DROP TABLE studio_app_card_heads")
            with self.workspace.org_database() as db:
                self.assertEqual(org_app_chat.stamp(db,100,self.service.apps.read(),self.human,self.room),expected)
                self.assertFalse(db.table_exists("studio_app_card_heads"))
            with self.workspace.org_database(write=True) as db:
                org_app_chat._install(db)
            with self.workspace.org_database() as db:
                self.assertEqual(org_app_chat.stamp(db,100,self.service.apps.read(),self.human,self.room),expected)
        self.assertEqual(self.invocations,[])

    def test_form_range_raw_head_above_rejected_cutoff_keeps_older_exact_source(self):
        second=dict(self.tool,name="review-other",title="Other review")
        for grant in self.entry["access"].values():
            grant["invoke"]=[self.tool["name"],second["name"]]
            grant["present"]=[self.tool["name"],second["name"]]
        self.save_config()
        target=self.enable()
        self.enable("guest")
        thread="group:"+str(self.room)
        destination=dict(thread=thread,root=0)
        with (patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:100)),
              patch.object(app_mcp,"discovery",return_value=[self.tool,second])):
            def source(tool):
                item=self.api(action="describe",**target,tool=tool["name"],version=tool["version"])["item"]
                return item.get("form_source",f"form:{tool['version']}:{tool['name']}")
            a,b=source(self.tool),source(second)
            self.assertNotEqual(a,b)
            def share(raw,request):
                preview=self.api(action="preview",**target,source=raw,destination=destination)
                return self.api(action="share",**target,source=raw,destination=destination,mode="form",
                                stamp=preview["stamp"],request_id=request)["item"]["event"]
            older=share(a,"form_range_first_0001")
            simulated=share(b,"form_range_simulated_0002")
            newer=share(a,"form_range_invalid_0003")
            with self.workspace.org_database(write=True) as db:
                db.execute("UPDATE org_events SET body='Edited public message' WHERE id=%s",(newer,))
                db.execute("INSERT INTO org_simulated_events VALUES(%s)",(simulated,))
            with self.workspace.org_database() as db:
                hub=self.service.apps.read()
                view=org_app_chat._View(db,100,hub,self.human)
                ranges=list(org_app_chat.org_app_heads.ranges(db,thread,"owner",target["app"],target["revision"],0))
                self.assertEqual({row["source"]:row["event_head"] for row in ranges},{a:newer,b:simulated})
                # The newest raw A is invalid; the latest proof-valid B is
                # simulated. A's head lies above the B cutoff but older A remains.
                self.assertIsNone(next(org_app_chat._rows(db,"c.event=%s",(newer,)),None))
                self.assertIsNone(view.card(next(org_app_chat._rows(db,"c.event=%s",(simulated,)))))
                self.assertEqual(view.card(next(org_app_chat._rows(db,"c.event=%s",(older,))))["event"],older)
                self.assertTrue(org_app_chat._visible_form(view,thread,"owner",target["app"],target["revision"],0,newer))
                expected=org_app_chat.stamp(db,100,hub,self.human,self.room)
            with self.workspace.org_database(write=True) as db:
                db.execute("DROP TABLE studio_app_card_heads")
            with self.workspace.org_database() as db:
                hub=self.service.apps.read()
                view=org_app_chat._View(db,100,hub,self.human)
                self.assertTrue(org_app_chat._visible_form(view,thread,"owner",target["app"],target["revision"],0))
                self.assertEqual(org_app_chat.stamp(db,100,hub,self.human,self.room),expected)
            with self.workspace.org_database(write=True) as db:
                org_app_chat._install(db)
            with self.workspace.org_database() as db:
                self.assertEqual(org_app_chat.stamp(db,100,self.service.apps.read(),self.human,self.room),expected)
        self.assertEqual(self.invocations,[])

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
