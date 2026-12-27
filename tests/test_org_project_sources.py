"""Historical project fields and exact reviewed sources, without a hosted turn."""
from tests import historical_delivery_fixture as historical_delivery
from unittest import TestCase
from tests import archived_review_fixture

from studio import cloud_briefing, org_delivery, org_knowledge, org_project_sources, org_projects, org_review_links, org_store as store, org_work
from tests import org_quality_fixture as q, test_org_review_memory as fixture


LEAD="auxpow"
TITLE="Network documentation"
FACT=q.EVIDENCE[0]["quote"]
QUOTE="Verification record · «"+FACT+"»"
PLAN="Draft a table of client versions."
LAYOUT="Use legible headings on the Red v12 page."


def create(**changes):
    return dict(dict(action="create",id=0,title=TITLE,body=PLAN,lead_id=LEAD,status="active"),**changes)


def update(body,**changes):
    return dict(dict(action="update",id=1,title="",body=body,lead_id="",status=""),**changes)


def work(body,prior=0):
    return dict(kind="brief",title="Client reference",body=body,revision_of=prior,code="",fixture="")


class ProjectSources(TestCase):
    def setUp(self):
        self.t=t=archived_review_fixture.ArchivedReview()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f,self.boss=t.f,t.boss

    def project(self,decision,*,actor=None,context=None,deliverable=None):
        """Seed the exact saved historical write, not a simulated worker response."""
        actor=actor or self.boss
        context=context or dict(you=dict(id=actor))
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,actor)
            self.f.now+=1
            before=db.execute("SELECT coalesce(max(id),0) FROM org_project_updates").fetchone()[0]
            artifact=None
            if deliverable:
                spec=org_work.prepare(deliverable,{})
                artifact=org_work.save(db,self.f.now,who,spec,[])
                org_review_links.bind_work(db,context,artifact,spec)
            key=org_projects.apply(db,who,self.f.now,decision,artifact)
            row=org_project_sources.recorded(db,key,before,actor)
            if row:
                org_project_sources.bind(db,context,row)
            return key

    def review(self,project,**extra):
        job,self.source=self.t.result()
        self.context=self.t.reviewed(job)
        self.project(project,context=self.context,**extra)

    def card(self):
        board=cloud_briefing.read(self.f.swarm,self.f.now+2)
        item,=[row for row in board["items"] if row["category"]=="Project"]
        detail=cloud_briefing.details(self.f.swarm,"project:1",self.f.now+2)
        self.assertEqual(item.get("held_fields"),detail.get("held_fields"))
        self.assertEqual(item["revision"],detail["revision"])
        self.assertEqual(item["title"],detail["title"])
        return detail

    def test_creation_and_original_notice_retire_but_independent_update_and_work_survive(self):
        self.review(create(body=QUOTE))
        self.project(update(LAYOUT),deliverable=work(PLAN))
        before=self.card()
        self.assertEqual(before["body"],QUOTE)
        self.t.withdraw(self.source)
        after=self.card()
        self.assertEqual(after["held_fields"],["body"])
        self.assertEqual((after["title"],after["body"],after["latest"],after["work"]["body"]),
                         (TITLE,"",LAYOUT,PLAN))
        event=self.f.one("SELECT id,body FROM org_events WHERE kind='project'")
        self.assertEqual(event["body"],"Project #1 (active)\n"+QUOTE)
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[event["id"]]),{event["id"]})
            messages,*_=historical_delivery.packet(db,LEAD,now=self.f.now+2)
            self.assertFalse(any(m["id"]==event["id"] for m in messages))
        self.assertEqual([v[0] for v in self.f.rows("SELECT body FROM org_project_updates ORDER BY id")],
                         [QUOTE,LAYOUT])

    def test_quote_reused_from_a_brief_does_not_taint_the_creation_or_notice(self):
        self.review(create(),deliverable=work(QUOTE))
        self.project(update(QUOTE),context=self.context,deliverable=work("Rechecked: "+FACT,1))
        self.assertIn(FACT,self.card()["work"]["body"])
        self.t.withdraw(self.source)
        after=self.card()
        self.assertEqual(after["held_fields"],["latest","work"])
        self.assertNotIn("work",after)
        self.assertEqual((after["body"],after["latest"]),(PLAN,""))

    def test_changed_source_invalidates_exact_published_fields_without_rewriting_history(self):
        self.project(create())
        self.review(update(QUOTE))
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,LEAD)
            context=dict(projects=org_projects.context(db,who))
            pin=set()
            org_project_sources.visible(db,context["projects"],pin)
            self.assertTrue(pin)
            self.assertTrue(org_project_sources.current(db,pin))
            org_knowledge.supersede(db,self.source,now=self.f.now+1,title="Correction",
                                    body="Run the new version.",source="New trial")
            self.assertFalse(org_project_sources.current(db,pin))
        self.f.restart()
        self.assertEqual(self.card()["latest"],"")
        self.assertEqual(self.f.one("SELECT body FROM org_project_updates WHERE id=2")[0],QUOTE)

    def test_duplicate_creation_does_not_rebind_independent_project(self):
        first=self.project(create())
        self.review(create())
        self.assertEqual(first,1)
        self.t.withdraw(self.source)
        self.assertEqual(self.card()["body"],PLAN)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE kind='project' AND unread=0"))

    def test_current_member_source_reassignment_and_legacy_part(self):
        first=self.project(create(title='Original title',body='Creation details.'))
        self.review(update(QUOTE,title=FACT));source=self.source;ctx=self.context
        self.project(update('Independent heading revision.',title='Original title'))
        first_text=QUOTE+' First project observation.';second_text=QUOTE+' Second project observation.'
        self.project(update(first_text,status='blocked'),context=ctx)
        second=self.project(create(title='Second project',body='Independent second creation.'))
        self.project(update(second_text,id=second),context=ctx)
        p=self.f
        with store.database(p.path,write=True) as db:
            self.assertTrue(store.retire(db,p.now+1,store.member(db,self.boss),'Synthetic manager succession.',True,owner=True))
            job=db.execute('SELECT id FROM org_sessions WHERE note=%s',(source,)).fetchone()[0]
            second_member=db.execute("SELECT max(id) FROM org_project_updates WHERE project_id=%s AND kind!='reassign'",(second,)).fetchone()[0]
            earlier_title=db.execute('SELECT max(id) FROM org_project_updates WHERE project_id=%s AND title=%s',(first,FACT)).fetchone()[0]
            # Existing schema admits non-null legacy part strings. Preserve exact current-title fallback.
            db.execute("INSERT INTO org_project_sources(entry,part,job,source,project_id) VALUES(%s,'legacy',%s,%s,%s)",(second_member,job,source,second))
            db.execute("INSERT INTO org_project_sources(entry,part,job,source,project_id) VALUES(%s,'legacy',%s,%s,%s)",(earlier_title,job,source,first))
        p.now+=2;p.restart()
        def capture():
            with store.database(p.path) as db:
                cards=org_projects.context(db,store.member(db,LEAD))
                watch=set();items=org_project_sources.visible(db,cards,watch)
                relayed=tuple(org_project_sources.relayed(db,dict(projects=items)))
            owner=[cloud_briefing.details(p.swarm,'project:'+str(k),p.now) for k in (first,second)]
            return items,watch,relayed,owner
        initial=capture();items,watch,relayed,owner=initial
        self.assertEqual({x['id']:x['last_update'] for x in items},{first:first_text,second:second_text})
        self.assertEqual(tuple(relayed),((job,first_text),(job,second_text)))
        self.assertIn((second_member,'legacy',job),watch);self.assertNotIn((earlier_title,'legacy',job),watch)
        self.assertTrue(all('took over' in x['latest'] for x in owner))
        self.assertEqual([x['title'] for x in owner],['Original title','Second project'])
        with store.database(p.path,write=True) as db:db.execute('ANALYZE')
        self.assertEqual(capture(),initial)
        self.t.withdraw(source)
        items,_,relayed,owner=capture()
        self.assertTrue(all(x['last_update']=='' for x in items))
        self.assertFalse(relayed)
        self.assertTrue(all('took over' in x['latest'] for x in owner))
        self.assertEqual([x['title'] for x in owner],['Original title','Second project'])

    def test_title_source_follows_current_title_not_unrelated_later_update(self):
        self.review(create(title=FACT))
        self.project(update(PLAN,title="Independent agenda"))
        self.t.withdraw(self.source)
        after=self.card()
        self.assertEqual(after["title"],"Independent agenda")
        self.assertEqual(after["latest"],PLAN)
