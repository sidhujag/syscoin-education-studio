from contextlib import nullcontext
from time import time
from unittest import TestCase
from unittest.mock import patch

from studio import org_decisions, org_store as store, org_work
from tests import historical_hosted_receipts as archived, test_cloud_people as people
from tests.historical_workspace_fixture import BRIEF
from tests.native_pg_metrics import trace_statements


class StableOwnerQuestions(TestCase):
    def setUp(self):
        self.web=web=people.Channels()
        self.addCleanup(web.doCleanups)
        web.setUp()
        self.path=web.service.swarm.db_path
        self.now=int(time())
        self.linked=[]
        with store.database(self.path) as db:
            self.assertEqual(list(org_decisions.owner_requests(db,self.now)),[])

    def seed(self,start,end):
        with store.database(self.path,write=True) as db:
            who=store.member(db,self.web.engineering)
            for i in range(start,end):
                work=org_work.save(db,self.now,who,org_work.prepare(dict(BRIEF,revision_of=0),{}),[]) if i%10==0 else None
                key=store.event(db,self.now,who['id'],'owner','Build decision',f'Choose option {i}.',attention=True,work_id=work)
                archived.direct(db,self.now,key)
                if work:self.linked.append(key)

    def endpoint(self,*,scalar=False):
        captured=[]
        original=org_decisions.owner_board
        def inspect(db,now,**kw):
            self.assertFalse(db.write)
            self.assertEqual(db.execute('SHOW transaction_read_only').fetchone()[0],'on')
            self.assertEqual(db.execute('SHOW transaction_isolation').fetchone()[0],'repeatable read')
            with trace_statements() as sql:
                result=original(db,now,**kw)
            captured.append((result,list(sql)))
            return result
        with patch.object(org_decisions,'owner_board',side_effect=inspect), (patch.object(org_decisions,'_bulk_stable',return_value=False) if scalar else nullcontext()):
            self.web.ok(self.web.client.get(people.API+'briefing'))
        self.assertEqual(len(captured),1)
        return captured[0]

    def test_native_owner_selector_calls_do_not_scale_with_direct_linked_questions(self):
        scalar_counts=[];bulk_counts=[];start=0
        for end in (10,100,1000):
            self.seed(start,end);start=end
            revision=self.path.revision()
            prior,old_sql=self.endpoint(scalar=True)
            current,new_sql=self.endpoint()
            self.assertEqual(current,prior)
            self.assertEqual(len(current[0]),end)
            self.assertEqual(current[1]['open'],end)
            self.assertEqual(sum(bool(card['work_id']) for card in current[0]),end//10)
            self.assertEqual(self.path.revision(),revision)
            self.assertEqual(sum('WITH requests(question,work,actor,answered)' in q for q in new_sql),1)
            self.assertFalse(any(q.startswith('SELECT version FROM org_work WHERE id=') for q in new_sql))
            scalar_counts.append(len(old_sql));bulk_counts.append(len(new_sql))
        self.assertGreaterEqual(scalar_counts[-1]-scalar_counts[0],2*(100-1))
        self.assertLessEqual(max(bulk_counts)-min(bulk_counts),2)
        self.assertLessEqual(max(bulk_counts),scalar_counts[0]+2)
        with store.database(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM org_turns').fetchone()[0],0)

    def test_exact_question_and_nonstable_scopes_keep_scalar_checks(self):
        self.seed(0,10)
        with store.database(self.path) as db:
            expected=list(org_decisions.owner_requests(db,self.now))
            target=next(card for card in expected if card['id']==self.linked[0])
            with trace_statements() as sql:
                one=list(org_decisions.owner_requests(db,self.now,target['id']))
            self.assertEqual(one,[target])
            self.assertNotIn('SHOW transaction_isolation',sql)
            self.assertFalse(any('WITH requests(question,work,actor,answered)' in q for q in sql))
            self.assertIn('SELECT version FROM org_work WHERE id=%s',sql)
        for options in (dict(write=True),dict(current_media=True)):
            with store.database(self.path,**options) as db:
                if not db.write:
                    self.assertEqual(db.execute('SHOW transaction_read_only').fetchone()[0],'on')
                    self.assertEqual(db.execute('SHOW transaction_isolation').fetchone()[0],'read committed')
                with trace_statements() as sql:
                    current=list(org_decisions.owner_requests(db,self.now))
                self.assertEqual(current,expected)
                self.assertFalse(any('WITH requests(question,work,actor,answered)' in q for q in sql))
                self.assertIn('SELECT version FROM org_work WHERE id=%s',sql)
                self.assertEqual('SHOW transaction_isolation' in sql,not db.write)
        # Real owner-answer HTTP gate, exact stale revision rejects and no receipt.
        version=self.web.ok(self.web.client.get(people.API+'settings'))['version']
        data=dict(request_id='bad-version',version=version,event_id=target['id'],revision=target['revision'],member_id=target['lead_id'],work_id=target['work_id'],work_version=0,body='Hold.')
        self.assertEqual(self.web.client.post(people.API+'decision',json=data).status_code,409)
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE reply_to=%s AND member_id='owner'",(target['id'],)).fetchone())
        self.web.owner_post('decision',event_id=target['id'],revision=target['revision'],member_id=target['lead_id'],work_id=target['work_id'],work_version=target['work_version'],body='Hold.')
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE reply_to=%s AND member_id='owner'",(target['id'],)).fetchone()[0],1)

    def test_bulk_keeps_exact_question_work_and_answer_custody(self):
        from studio import org_coordination
        with store.database(self.path,write=True) as db:
            who=store.member(db,self.web.engineering)
            def work(parent=0):
                return org_work.save(db,self.now,who,org_work.prepare(dict(BRIEF,revision_of=parent),{}),[])
            def question(work_id=None,actor=who["id"]):
                key=store.event(db,self.now,actor,"owner","Build decision","Hold or proceed?",attention=True,work_id=work_id)
                archived.direct(db,self.now,key)
                return key
            old=work()
            answered=question(old)
            org_decisions.owner_answer(db,self.now,dict(event_id=answered,revision=answered,
                member_id=who["id"],work_id=old,work_version=1,body="Hold."))
            superseded=question(old)
            latest=work(old)
            stale=question(old)
            good=question(latest)
            wrong=question(latest,self.web.marketing)
            fake_work=work()
            simulated=question(fake_work)
            db.execute("INSERT INTO org_simulated_work VALUES(%s)",(fake_work,))
            hidden_work=work()
            hidden=question(hidden_work)
            project=archived.brief(db,self.now,dict(track="engineering",title="Evidence",body="Check."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('work',%s,%s)",(hidden_work,project))
            org_coordination.owner_review(db,self.now,dict(project_id=project,
                revision=org_coordination.brief(db,project)["revision"],decision="archive"))
            stale_hidden=question(hidden_work)
            plain=question()
        revision=self.path.revision()
        old_result,_=self.endpoint(scalar=True)
        new_result,_=self.endpoint()
        self.assertEqual(new_result,old_result)
        self.assertEqual({item["id"] for item in new_result[0]},{good,plain})
        self.assertEqual(next(item["work_version"] for item in new_result[0] if item["id"]==good),2)
        self.assertEqual(new_result[1]["answered_30d"],1)
        self.assertEqual(new_result[1]["superseded_30d"],2)
        self.assertEqual(new_result[1]["unavailable"],4)
        statuses={row["id"]:row["status"] for row in new_result[1]["history"]}
        self.assertEqual(statuses,{answered:"answered",superseded:"superseded",hidden:"superseded",
            stale:"unavailable",wrong:"unavailable",simulated:"unavailable",stale_hidden:"unavailable"})
        self.assertEqual(self.path.revision(),revision)
