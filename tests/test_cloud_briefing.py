"""Owner-facing review and team discussion against a fresh shared workspace."""
import time
from unittest import TestCase

from tests import test_vercel_http as web
from studio import org_chat, org_store


class Briefing(TestCase):
    setUp,open,cold,identity,login = (web.VercelHTTP.setUp,web.VercelHTTP.open,web.VercelHTTP.cold,
                                     web.VercelHTTP.identity,web.VercelHTTP.login)

    def test_no_viewer_or_anonymous_access(self):
        for expected in (401,403):
            if expected==403:
                self.login("reader")
            for query in ("briefing","conversation&member=dm:coordinator"):
                self.assertEqual(self.client.get(web.API+query).status_code,expected)
            self.assertEqual(self.client.post(web.API+"group-message",json={}).status_code,expected)

    def test_owner_keeps_project_and_private_message_across_restarts(self):
        self.login()
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            db.execute("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                VALUES('coordinator','coordinator','coordinator','New developer guide','Hidden detail','active',1,1)""")
        first=self.client.get(web.API+"briefing")
        self.assertEqual(first.status_code,200,first.text)
        self.assertEqual(first.json()["items"][0]["title"],"New developer guide")
        self.assertNotIn("Hidden detail",first.text)
        version=self.client.get(web.API+"settings").json()["version"]
        sent=self.client.post(web.API+"message",json=dict(member_id="coordinator",version=version,
                   request_id="ask-guide",body="What is left for the developer guide?"))
        self.assertEqual(sent.status_code,200,sent.text)
        client=self.cold(self.client)
        brief=client.get(web.API+"briefing").json()
        self.assertEqual(brief["threads"][0]["thread"],"dm:coordinator")
        self.assertNotIn("developer guide",client.get(web.API+"snapshot").text)
        self.assertIn("What is left",client.get(web.API+"conversation&member=dm:coordinator").text)

    def test_group_membership_fences_and_exact_replays(self):
        self.login()
        path=self.service.swarm.db_path
        with org_store.database(path,write=True) as db:
            members=[r[0] for r in db.execute("SELECT id FROM org_members WHERE active LIMIT 3")]
            org_chat.change(db,int(time.time()),dict(action="create_group",members=members[:2],title="Engineering review"))
        url=web.API+"conversation&member=group:1"
        first=self.client.get(url)
        self.assertEqual(first.status_code,200,first.text)
        group=first.json()["group"]
        self.assertEqual(sorted(group["members"]),sorted(members[:2]))
        version=self.client.get(web.API+"settings").json()["version"]
        payload=dict(request_id="our-review",group_id=1,version=version,revision=group["revision"],body="Which patch?")
        for client in (self.client,self.cold(self.client)):
            posted=client.post(web.API+"group-message",json=payload)
            self.assertEqual(posted.status_code,200,posted.text)
        self.assertEqual(len(self.client.get(url).json()["items"]),1)
        with org_store.database(path,write=True) as db:
            org_chat.change(db,int(time.time()),dict(action="add_group",members=members[2:],
                                                    group_id=1,revision=group["revision"]))
        payload.update(request_id="old-roster",version=self.client.get(web.API+"settings").json()["version"])
        self.assertEqual(self.client.post(web.API+"group-message",json=payload).status_code,409)
        self.assertEqual(len(self.client.get(url).json()["items"]),1)
        last=self.client.get(web.API+"briefing").json()["threads"][0]
        self.assertEqual(last["title"],"Engineering review")
        self.assertEqual(last["revision"],group["revision"]+1)
