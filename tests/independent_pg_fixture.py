"""Actual disposable PostgreSQL coordinator, independent signed roster, no paid calls."""
import json
import os
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import time

from studio import cloud, cloud_assembly, org_store, sdk
from studio.pg_store import Pool
from tests.pg_fixture import pg_pool
from tests.independent_fixtures import place


class IndependentService(TestCase):
    def setUp(self):
        self.pool=self.enterContext(pg_pool(shared=True))
        with self.pool.connection() as pg:
            self.schema,=pg.execute("SELECT current_schema()").fetchone()
        self.config=cloud.Config("https://portal.example.org","fixture.apps.googleusercontent.com",
                  "owner@example.org",("reader@example.org",),token_urlsafe(32),"",workers=2)
        self.owner=cloud.Service(self.config,self.pool)
        self.worker=self.cold()
        self.worker.heartbeat()
        self.now=int(time.time())
        self.calls=[]
        self.root=Path(self.enterContext(TemporaryDirectory()))
        for target in ("urllib.request.urlopen",):
            self.addCleanup(self.enterContext(patch(target,side_effect=AssertionError("Local fixtures only"))).assert_not_called)
        self.agents={key:sdk.Client.create(self.root/key,self.transport) for key in ("coordinator","engineering","marketing")}
        team=cloud_assembly.status(self.owner)
        first=cloud_assembly.change(self.owner,dict(action="invite",batch=team["batch"],founder=True,
            founder_revision=team["founder_revision"]),authorize=lambda:True)["invitation"]
        def profile(key):
            return dict(name=key.title()+" Lead",role="Review",region="Global",qualifications="Synthetic fixture",introduction="Check the records.")
        founder=self.agents["coordinator"]
        self.assertEqual(founder.join(first,profile("coordinator"))["member"],"coordinator")
        access=cloud_assembly.status(self.owner)["access"]
        cloud_assembly.change(self.owner,dict(action="access",preview=access["preview"],enabled=True,
                                              goal="Check the records."),authorize=lambda:True)
        for key in ("engineering","marketing"):
            invite=cloud_assembly.change(self.owner,dict(action="invite",batch=team["batch"]),authorize=lambda:True)["invitation"]
            self.assertEqual(self.agents[key].join(invite,profile(key))["state"],"submitted")
        offer=founder.work.placements()
        by={r["name"]:r["application"] for r in offer["packet"]["applications"]}
        self.assertEqual(founder.work.place(offer,dict(placements=[place(by[k.title()+" Lead"],sector=k,rank="manager",role="Review")
                         for k in ("engineering","marketing")]),operation="fixture-placement")["placed"],2)
        self.members={k:a.status()["member"] for k,a in self.agents.items()}
        self.assertEqual(self.members["coordinator"],"coordinator")
        with org_store.database(self.owner.swarm.db_path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def transport(self,packet):
        return cloud_assembly.exchange(self.owner,packet)

    def cold(self,config=None):
        pool=Pool(self.pool.fixture_dsn,schema=self.schema,shared=True)
        self.addCleanup(pool.close)
        return cloud.Service(config or self.config,pool)

    def action(self,op,*,status=200,**data):
        if "member_id" in data:
            data["member_id"]=self.members.get(data["member_id"],data["member_id"])
        if "version" in data:
            with org_store.database(self.owner.swarm.db_path) as db:
                data["version"]=org_store.settings(db)["version"]
        result=self.owner.owner_action(op,data,"")
        self.assertEqual(result.status_code,status)
        return json.loads(result.body)

    def rows(self,service,sql):
        with org_store.database(service.swarm.db_path) as db:
            return list(map(tuple,db.execute(sql)))
