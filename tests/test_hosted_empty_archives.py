"""Exercise the owner portal's actual HTTP contract and persisted PostgreSQL batches."""
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase

from tests import test_vercel_http as web
from studio import cloud_assembly, org_chat, org_groups, org_store as store

URL = web.API+"cleanup"


class ArchiveHTTP(TestCase):
    open=web.VercelHTTP.open
    identity=web.VercelHTTP.identity
    setUp=web.VercelHTTP.setUp
    login=web.VercelHTTP.login
    cold=web.VercelHTTP.cold

    def seed(self,count):
        now=int(web.time.time())
        with store.database(self.service.swarm.db_path,write=True) as db:
            # The fixture joins and places real independent signers. Seed only
            # the previously recorded group history, not a hosted roster or turn.
            actor=self.engineering
            for i in range(count):
                g=org_chat.change(db,now,dict(action="create_group",title=f"Example {i}",
                    members=[actor,self.marketing]),actor=actor)["group_id"]
                org_chat.post(db,now,dict(group_id=g,revision=1,
                    body=f"For reference only. Example {i}."),actor=actor,opening=True,passive=True)
            for room in org_groups.groups(db,now).values():
                org_groups._record(db,now,room,"owner","archived")
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        # Cleanup authority is separately authorized by explicit current pause.
        access=cloud_assembly.status(self.service)["access"]
        cloud_assembly.change(self.service,dict(action="access",preview=access["preview"],
            enabled=False,goal=access["goal"]),authorize=lambda:True)

    def test_owner_only_page_contract(self):
        self.seed(129)
        self.login("reader")
        self.assertEqual(self.client.get(URL+"&page=2").status_code,403)
        self.assertEqual(self.client.post(URL,json={"archives":"0"*64,"all":True}).status_code,403)
        c=self.open()
        self.login(client=c)
        for suffix in ("&page=2&page=1","&page=1.5","&page=0","&page=5000000000000000000"):
            self.assertEqual(c.get(URL+suffix).status_code,400)
        self.assertEqual(c.post(URL,json={"page":"1"}).status_code,400)
        self.assertEqual(c.post(URL+"&page=1",json={"all":True}).status_code,400)
        first=c.get(URL).json()["empty_archives"]
        second=c.get(URL+"&page=2").json()["empty_archives"]
        self.assertEqual(first["digest"],second["digest"])
        self.assertEqual((first["stopped"],first["total"],first["pages"],len(first["rows"])),(True,129,2,128))
        self.assertEqual((second["page"],len(second["rows"])),(2,1))
        result=c.post(URL,json=dict(archives=second["digest"],selected=[second["rows"][0]["key"]]))
        self.assertEqual(result.json()["count"],1)
        c=self.cold(c)
        self.assertEqual(c.post(URL,json=dict(archives=first["digest"],all=True)).status_code,409)
        self.assertEqual(c.get(URL).json()["empty_archives"]["total"],128)
        self.assertEqual(c.post(URL,json=dict(restore=result.json()["deleted"])).status_code,200)
        self.assertEqual(c.get(URL).json()["empty_archives"]["total"],129)
        settings=c.get(web.API+"settings").json()
        self.assertFalse(settings["shared_work"]["enabled"])
        self.assertNotIn("enabled",settings)

    def test_two_tabs_and_repeat_after_lost_result(self):
        self.seed(4)
        self.login()
        first=self.client
        other=self.open(cookies=first.cookies)
        action=dict(archives=first.get(URL).json()["empty_archives"]["digest"],all=True)
        with ThreadPoolExecutor(2) as executor:
            answers=list(executor.map(lambda c:c.post(URL,json=action).json(),[first,other]))
        self.assertEqual(answers[0],answers[1])
        self.assertEqual(answers[0]["count"],4)
        cold=self.cold(first)
        self.assertEqual(cold.post(URL,json=action).json(),answers[0])
        status=cold.get(URL).json()
        self.assertNotIn("empty_archives",status)
        self.assertEqual(len(status["deleted"]),1)
        self.assertEqual(cold.post(URL,json=dict(restore=answers[0]["deleted"])).status_code,200)
        self.assertEqual(cold.post(URL,json=action).status_code,409)
        self.assertEqual(cold.get(URL).json()["empty_archives"]["total"],4)
