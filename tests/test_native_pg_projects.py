"""Actual native project, decision and inbox spine milestone."""
from unittest import TestCase
from unittest.mock import patch
from psycopg import errors

from studio import (org_store, org_roster, org_knowledge, org_projects, org_readers,
                    org_coordination, org_lineage, org_chat, org_growth, org_agenda,
                    org_inboxes, org_decisions, org_work, org_delivery, pg_workspace)
from tests.pg_fixture import pg_pool


def core(db, sources):
    org_store.install_core(db)
    for schema in (org_knowledge.SCHEMA, org_projects.SCHEMA, org_readers.SCHEMA,
                   org_readers.ASSIGNMENTS, org_coordination.SCHEMA, org_lineage.SCHEMA,
                   org_chat.SCHEMA, org_growth.SCHEMA, org_agenda.SCHEMA,
                   org_inboxes.SCHEMA, org_decisions.SCHEMA):
        db.execute(schema)
    org_store.seed_core(db,100)


class ProjectSpine(TestCase):
    def setUp(self):
        self.pool=self.enterContext(pg_pool())
        self.enterContext(patch.object(pg_workspace,"_bootstrap",core))
        self.enterContext(patch.object(pg_workspace.org_updates,"watch",return_value=None))
        self.enterContext(patch("studio.org_guide_catalog.upgrade"))
        self.workspace=pg_workspace.Workspace(self.pool,None)

    def member(self,db,name,rank="staff",parent="coordinator"):
        key=org_roster.add(db,parent,rank,name,"Scientist","Global",101)
        db.execute("INSERT INTO org_minds(id) VALUES(%s)",(key,))
        return org_store.member(db,key)

    def test_exact_project_work_attachment_and_current_branch(self):
        root="coordinator"
        with self.workspace.org_database(write=True) as db:
            staff=self.member(db,"Nia")
            other=self.member(db,"İpek")
            coach=org_store.member(db,root)
            spec=org_work.prepare(dict(kind="brief",title="Orchid",body="Timetable",revision_of=0,code="",fixture=""),None)
            work=org_work.save(db,102,staff,spec,[])
            decision=dict(action="create",id=0,title="Orchid project",body="Check the timetable",status="active",lead_id=staff["id"])
            project=org_projects.apply(db,coach,103,decision)
            self.assertEqual(org_projects.apply(db,coach,103,decision),project)
            update=dict(action="update",id=project,title="",body="Measured timings",status="active",lead_id="")
            self.assertEqual(org_projects.apply(db,staff,104,update,work),project)
            self.assertTrue(org_projects.confirmed(db,project,work))
            self.assertEqual(org_projects.board(db,staff["id"])["items"][0]["work_id"],work)
            self.assertEqual(org_projects.board(db,other["id"])["items"],[])
            self.assertEqual(org_projects.context(db,staff,project)[0]["id"],project)
            with self.assertRaisesRegex(ValueError,"Only the owning manager"):
                org_projects.apply(db,staff,105,dict(update,title="Changed"),work)
            new=org_work.save(db,105,staff,dict(spec,revision_of=work,title="Corrected orchid"),[])
            self.assertFalse(org_projects.confirmed(db,project,new))
            self.assertTrue(org_projects.confirmed(db,project,work))
            self.assertEqual(org_delivery._item(db,staff["id"],new)["version"],2)
            # Explicitly attached original revision remains the exact old
            # evidence; a private newer draft cannot replace it.
            self.assertEqual(org_projects.context(db,staff,project)[0]["work_id"],work)
            db.execute("INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes) VALUES(%s,%s,108,0)",(staff["id"],"Follow up"))
            milestone=org_growth._record(db,106,staff["id"],"inquiry",project,"Observed","Exact event",work)
            self.assertIsInstance(milestone,int)
            self.assertIsNone(org_growth._record(db,106,staff["id"],"inquiry",project,"Observed","Exact event",work))
        with self.workspace.org_database() as db:
            self.assertEqual(org_projects.board(db,root)["items"][0]["work_id"],work)
            self.assertEqual(db.execute("SELECT count(*) FROM org_project_updates WHERE project_id=%s",(project,)).fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_milestones").fetchone()[0],1)

    def test_owner_decision_exact_current_receipt_and_no_stale_response(self):
        with self.workspace.org_database(write=True) as db:
            staff=self.member(db,"Nia")
            key=org_store.event(db,102,staff["id"],"owner","Approve timetable?","Question",attention=True)
            db.execute("INSERT INTO org_decision_queue(event_id,queued_at,action) VALUES(%s,102,'direct')",(key,))
            card=next(org_decisions.owner_requests(db,103,key))
            self.assertEqual(card["id"],key)
            args=dict(event_id=key,revision=key,work_id=0,work_version=0,member_id=staff["id"],body="Proceed with the check.")
            with self.assertRaises(org_store.Conflict):
                org_decisions.owner_answer(db,104,dict(args,revision=key+1))
            answer=org_decisions.owner_answer(db,104,args)
            with self.assertRaises(org_store.Conflict):
                org_decisions.owner_answer(db,104,args)
            row=db.execute("SELECT member_id,peer_id,reply_to,body FROM org_events WHERE id=%s",(answer["event_id"],)).fetchone()
            self.assertEqual(tuple(row),("owner",staff["id"],key,args["body"]))
        with self.workspace.org_database() as db:
            self.assertEqual(list(org_decisions.owner_requests(db,105,key)),[])
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE reply_to=%s",(key,)).fetchone()[0],1)

    def test_mailbox_metadata_counts_and_native_case_unique(self):
        with self.workspace.org_database(write=True) as db:
            first=self.member(db,"Nia")
            second=self.member(db,"İpek")
            db.execute("INSERT INTO org_mail_pool(provider,revision,enabled) VALUES('agentmail',1,2)")
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at,next_at)
                VALUES(%s,'email','agentmail','a','Mailbox@example.invalid','fixture',100,220)""",(first["id"],))
            self.assertEqual(org_inboxes.health(db,101),{"linked":1,"attention":0,"recent":1})
            self.assertEqual(org_inboxes._email_state(db,first["id"])["state"],"personal")
            self.assertEqual(org_inboxes._email_state(db,second["id"])["state"],"unassigned")
            with self.assertRaises(errors.UniqueViolation):
                with db.transaction():
                    db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                        VALUES(%s,'email','agentmail','b','mailbox@example.invalid','fixture')""",(second["id"],))
            self.assertEqual(org_inboxes.health(db,101)["linked"],1)
