"""Prior private source scope and exact dialogue reads, not model prompts."""
from unittest import TestCase
from studio import cloud_tools, org_continuity, org_lineage, org_review_links, org_spoken, org_store as store
from tests.historical_workspace_fixture import History
from tests import seeded_roster

ACTOR="coordinator"
OLD="My favorite Orchid color is vermilion."
NEW="My favorite Orchid color is lavender."
QUESTION="Which Orchid color do I prefer?"

class ActiveHistory(TestCase):
    def setUp(self):
        self.f=History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def bury(self,body=OLD,*,actor=ACTOR,own=False,job=None):
        # Neither head nor tail samples or a transient prompt window can supply this middle row.
        with store.database(self.f.path,write=True) as db:
            def filler(n,at):
                for i in range(n):
                    store.event(db,at,"owner","message","Earlier",f"Did you see example {i}?",peer=actor)
            filler(16,self.f.now-400)
            if own:
                key=store.event(db,self.f.now-350,actor,"owner_update","Reply",body,peer="owner")
            else:
                key=store.event(db,self.f.now-350,"owner","message","Earlier",body,peer=actor)
            if job:
                org_review_links.bind(db,key,{job})
            if own:
                for i in range(8):
                    store.event(db,self.f.now-305,actor,"owner_update","Other",f"Example {i} checked.",peer="owner")
            filler(90,self.f.now-300)
            return key


    def speak(self,body=OLD,*,channel="Studio call"):
        f=self.f
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            who=store.member(db,ACTOR)
            call=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                VALUES(?,?,?,?,?,?,'ended',1,'') RETURNING *""",(channel,ACTOR,channel,who["sector"],f.now-5,f.now+10)).fetchone()
            lines=[dict(id="part_01",role="user",text=body,to=900,**{"from":0})]
            org_spoken.write(db,call,who,lines,f.now)
            org_spoken.write(db,call,who,lines,f.now)
            return db.execute("SELECT note FROM org_spoken WHERE call=?",(call["id"],)).fetchone()[0]


    def test_references_do_not_change_the_audience(self):
        key=self.bury(actor="engineering")
        meet=self.speak(channel="Meet")
        dm=self.f.ask(ACTOR,QUESTION)
        private=dict(messages=[dict(id=dm,sender="owner",kind="message",body=QUESTION)])
        with store.database(self.f.path) as db:
            def search(query,context):
                return cloud_tools.search(db,store.member(db,ACTOR),query,None,org_lineage.Inputs(),
                                          [],self.f.now,context=context)
            for query in (f"@dialogue:dm:{key}",f"@dialogue:voice:{meet}","@dialogue:dm:broken"):
                self.assertEqual(search(query,private).get("dialogue"),[])
            for context in (None,{},dict(private,simulation=True),dict(private,group_request={"posts":[1]}),
                            dict(private,voice_request=dict(source="Meet",note=meet))):
                self.assertEqual(search("@dialogue",context),{"matches":[]})


    def test_middle_fact_retrieval_excludes_foreign_actor(self):
        key=self.bury()
        self.bury(NEW,actor="engineering")
        seeded_roster.init(self.f.path,self.f.now)
        with store.database(self.f.path) as db:
            rows,_=org_continuity.context(db,ACTOR,self.f.now,QUESTION)
            self.assertNotIn(NEW,str(rows))
            self.assertLessEqual(len(store.compact(rows).encode()),1400)
            self.assertEqual(rows,[dict(text=OLD,ref=f"dm:{key}",kind="fact",speaker="owner",
                                        at="2027-01-15 07:54:10 UTC")])

    def test_exact_lookup_keeps_original_speaker(self):
        key=self.bury(own=True)
        with store.database(self.f.path) as db:
            row,=org_continuity.lookup(db,ACTOR,self.f.now,f"@dialogue:dm:{key}")[0]
            self.assertEqual((row["speaker"],row["text"]),("you",OLD))

    def test_historical_spoken_fact_and_typed_correction(self):
        key=self.speak()
        with store.database(self.f.path,write=True) as db:
            newer=store.event(db,self.f.now-1,"owner","message","Changed",NEW,peer=ACTOR)
        with store.database(self.f.path) as db:
            rows,_=org_continuity.context(db,ACTOR,self.f.now,QUESTION)
            self.assertNotIn(OLD,str(rows))
            self.assertEqual(rows[0]["text"],NEW)
            current,prior=org_continuity.lookup(db,ACTOR,self.f.now,f"@dialogue:voice:{key}")[0]
            self.assertEqual((current["ref"],current["speaker"]),(f"dm:{newer}","owner"))
            self.assertEqual((prior["text"],prior["kind"],prior["replaced_by"]),(OLD,"historical",current["ref"]))
