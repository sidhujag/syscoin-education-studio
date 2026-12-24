"""Historical reviewed results and explicit dependency chains, no hosted turn."""
from unittest import TestCase

from studio import org_capacity, org_knowledge, org_perspective, org_review_links, org_store as store
from tests import test_org_quality as q, historical_workspace_fixture as historical


IDLE=dict(kind="",title="",brief="",helpers=0,cents=0,targets=[],verify="")
FACT="Red v12 returned a block hash."
NOTE=FACT+" Track that result for the compatibility table."
LESSON="Recheck Red v12 before the next release."


def view(source):
    return dict(kind="insight",subject="Review plan",thought="Keep a separate checklist.",
                why="The examples use distinct criteria.",confidence="likely",
                attention="active",evidence=source,replaces=0)


class ReviewMemory(TestCase):
    def setUp(self):
        self.f=f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.tasks=q.Quality()
        with store.database(f.path,write=True) as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)
            self.tasks.configure(db,q.ASTRA)
            self.boss=store.member(db,q.AUTHOR)["parent_id"]
            self.tasks.boss=self.boss

    def result(self,actor=q.AUTHOR):
        with store.database(self.f.path,write=True) as db:
            job=self.tasks.launch(db,actor)
            return job,self.tasks.finish(db,job)

    def reviewed(self,job):
        with store.database(self.f.path,write=True) as db:
            context=self.tasks.offer(db,self.boss)[0]
            self.assertEqual(self.tasks.review(db,q.vote(job)),"met")
            return context

    def handoff(self, job, recipient, body, *, context=None):
        """Populate an existing historical handoff with actual exact reviewed-link rules."""
        context=self.reviewed(job) if context is None else context
        with store.database(self.f.path,write=True) as db:
            event=store.event(db,self.f.now,self.boss,"handoff","Reviewed evidence",body,peer=recipient,notify=True)
            related=org_review_links.dependencies(db,context,dict(to=recipient,body=body),prior=True)
            org_review_links.bind(db,event,related)
        return event

    def message(self, event, body):
        return dict(you=dict(id="auxpow"),messages=[dict(id=event,kind="handoff",body=body)])

    def withdraw(self,source):
        with store.database(self.f.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,source,now=self.f.now+1))

    def active(self,text):
        return bool(self.f.rows("""SELECT id FROM org_notes WHERE body=? AND withdrawn_at IS NULL
                                   AND superseded_by IS NULL""",text))

    def note(self, db, text, *, actor=None, lesson=False):
        who=store.member(db,actor or self.boss)
        return store.remember(db,self.f.now,who["id"],"team" if lesson else "personal",who,
                              "lesson" if lesson else "note","Review",text,"Prior result")

    def test_only_the_selected_review_is_an_implicit_source(self):
        first,other=self.result("auxpow")
        second,source=self.result()
        context=self.reviewed(second)
        self.assertCountEqual([v["task_id"] for v in context["quality_inbox"]],[first,second])
        with store.database(self.f.path,write=True) as db:
            after=db.execute("SELECT max(id) FROM org_notes").fetchone()[0]
            note=self.note(db,NOTE)
            lesson=self.note(db,LESSON,lesson=True)
            org_perspective.link_results(db,context,dict(quality=q.vote(second),memory=NOTE),
                                         after,note,lesson,None)
        self.withdraw(other)
        self.assertTrue(self.active(NOTE))
        self.assertTrue(self.active(LESSON))
        self.withdraw(source)
        self.assertFalse(self.active(NOTE))
        self.assertFalse(self.active(LESSON))

    def test_named_results_in_one_packet_can_be_withdrawn_separately(self):
        first,one=self.result("auxpow")
        second,two=self.result()
        first_message=self.handoff(first,"rpc",FACT)
        second_message=self.handoff(second,"rpc",FACT)
        for event,job in ((first_message,first),(second_message,second)):
            with store.database(self.f.path) as db:
                self.assertEqual({key for _,key,_ in org_review_links.links(db,[event])},{job})
        self.withdraw(one)
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[first_message,second_message]),{first_message})
        self.withdraw(two)
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[first_message,second_message]),{first_message,second_message})

    def test_explicit_lesson_influence_is_transitive_but_recall_alone_is_not(self):
        job,source=self.result()
        context=self.reviewed(job)
        with store.database(self.f.path,write=True) as db:
            after=db.execute("SELECT max(id) FROM org_notes").fetchone()[0]
            lesson=self.note(db,LESSON,lesson=True)
            org_perspective.link_results(db,context,dict(quality=q.vote(job)),after,None,lesson,None)
            derivative=self.note(db,NOTE)
            independent=self.note(db,"Print a different checklist.")
            # Historical explicit lesson provenance, not implicit ambient recall.
            org_knowledge.depends_on(db,derivative,[lesson])
        self.withdraw(source)
        self.f.restart()
        self.assertFalse(self.active(LESSON))
        self.assertFalse(self.active(NOTE))
        self.assertTrue(self.active("Print a different checklist."))
