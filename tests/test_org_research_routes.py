"""A managed session cannot escape its research contract by changing tools."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_sessions, org_evidence, org_growth, org_research, org_reviews, org_sessions
from studio import org_store as store
from tests import test_org_quality as q, test_org_research_scope as scopes
from tests.test_org_reviews import assess, packet, submit


class RoutedAssignment(TestCase):
    def setUp(self):
        self.group = group = scopes.IndependentReview()
        self.addCleanup(group.doCleanups)
        group.setUp()
        self.f = group.f

    def test_owner_version_is_required_even_when_worker_chooses_another_kind(self):
        f = self.f
        receipt = f.owner_action("research_scope",member_id=q.AUTHOR,decision="assign",trial_rule=None,title=q.TASK["title"],
                                 brief=q.BRIEF,criterion=q.CRITERION,subjects=scopes.NAMES)
        for i,kind in enumerate(("review","browser","check")):
            with self.subTest(kind=kind):
                f.restart()
                self.group.host()
                f.ask(q.AUTHOR,"Please handle the assignment.")
                task = dict(scopes.RED,kind=kind,helpers=0,scope_id=0,scope_revision=0)
                if i:
                    task.update(title="Fresh title",brief=q.BRIEF.upper()+"!")
                self.assertTrue(f.tick(after=5,task=task))
                self.assertEqual(f.sent[-1]["research_assignment"]["scope_id"],receipt["scope_id"])
                self.assertIsNone(cloud_sessions._claim(f.swarm,lambda:f.now+1))
                with store.database(f.path) as db:
                    self.assertEqual(org_sessions.reserved(db,f.now),0)
                    self.assertEqual(org_research.board(db)[0]["scope_revision"],1)
                    self.assertEqual(scopes.count(db),0)
                    self.assertIsNone(org_reviews._proof(db,q.AUTHOR))


class SourceIdentity(TestCase):
    def setUp(self):
        self.f = f = q.Quality()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def write(self):
        store.init(self.f.path,q.NOW+5)
        return store.database(self.f.path,write=True)

    def reviewed(self,db,page=q.PAGES[0],name="Red"):
        targets = [dict(q.TARGETS[0],subject=name),*q.TARGETS[1:]]
        evidence = [dict(q.EVIDENCE[0],quote=q.EVIDENCE[0]["quote"].replace("Red",name)),*q.EVIDENCE[1:]]
        result = q.REPORT.replace(q.PAGES[0],page).replace("Red",name)
        history = q.observed(result,pages=[page,*q.PAGES[1:]],targets=targets,helper="")
        job = self.f.launch(db,choice=dict(q.TASK,targets=targets,helpers=0),
                            assignment=dict(required=[name,*scopes.NAMES[1:]]))
        self.f.finish(db,job,history=history)
        self.assertEqual(self.f.review(db,q.vote(job,evidence=evidence)),"met")
        return job

    def private(self,db,subject="Red",answer="v12 was listed.",*,suffix=""):
        task = dict(scopes.RED,kind="review",helpers=0,title="Review the caption.",
                    brief="Inspect the caption for a version.",verify="Quote the version in the caption.",
                    targets=[dict(q.TARGETS[0],subject=subject,test="Is a version listed?")])
        line = f"{subject} {answer}"
        job = self.f.launch(db,choice=task)
        self.f.finish(db,job,"[1 yes] "+line+suffix,helpers=0)
        vote = q.vote(job,evidence=[dict(target=1,disposition="yes",quote=line)])
        self.assertEqual(self.f.review(db,vote),"met")
        return job

    def advance(self,db,cycle):
        now=q.NOW+30+cycle*store.DAY*3
        boss=self.f.boss
        db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(now,boss))
        context=packet(db,boss,now)
        submit(db,boss,now,context,[assess(r,"advance" if r["id"]==q.AUTHOR and r["milestone"] else "continue")
                                    for r in context["review_cycle"]["reports"]])

    def standing(self,db):
        return scopes.count(db),org_reviews.level(db,q.AUTHOR),org_growth.baseline(db,store.member(db,q.AUTHOR))[0]

    def test_restyled_reviews_do_not_raise_experience_level_or_effort(self):
        for n,answer in enumerate(("v12 was listed.","**v12** was listed.","`v12` was listed.",
                                   "“v12” was listed.","**v13** was listed.")):
            with self.subTest(answer=answer),self.write() as db:
                self.private(db,answer=answer)
                self.advance(db,n)
            with self.write() as db:
                self.assertEqual(self.standing(db),(2,2,2) if n==4 else (1,1,1))

    def test_citation_labels_preserve_distinct_inline_versions_and_paths(self):
        page="https://red.example/guide"
        for expected,line in ((1,f"v12 was listed. {page}"),(1,f"v12 was listed. [manual]({page})"),
                              (1,f'v12 was listed. [manual]({page} "See also")'),
                              (1,f"v12 was listed. <{page}>"),(1,f"v12 was listed. **{page}**"),
                              (2,f"[v13]({page}) was listed."),(2,f"v13 was listed. {page}"),
                              (3,"v13 was listed. https://red.example/__guide__")):
            with self.subTest(line=line),self.write() as db:
                self.private(db,answer=line)
                self.assertEqual(scopes.count(db),expected)

    def test_distinct_assignment_values_survive_formatting(self):
        for a,b in (("-0.25","0.25"),("> 0.25","0.25"),("- 0.25","+ 0.25"),("+ .25",".25"),("v1.23","v12.3"),
                    ("C++","C#"),("get_block_hash","getblockhash"),("2*3*4","234")):
            with self.subTest(a=a):
                self.assertNotEqual(org_evidence.text_key(a),org_evidence.text_key(b))
                self.assertEqual(org_evidence.text_key(a),org_evidence.text_key(f"**{a}**"))
        for marker in ("-","+",">"):
            self.assertEqual(org_evidence.text_key(f"{marker} **0.25**"),f"{marker} 0.25")

    def test_unordered_lists_are_the_same_owner_contract(self):
        with self.write() as db:
            q.assigned(db)
        for marker in ("- ","+ ","* "):
            with self.subTest(marker=marker),self.write() as db:
                task=dict(scopes.RED,kind="review",helpers=0,title="Recheck notes",
                          brief=marker+q.BRIEF.replace(". Include",".\n"+marker+"Include"),
                          verify=marker+q.CRITERION)
                with self.assertRaises(store.Conflict):
                    self.f.launch(db,choice=task)
                self.assertEqual(org_sessions.reserved(db,q.NOW),0)
                self.assertEqual(org_research.board(db)[0]["subjects"],scopes.NAMES)
                self.assertEqual(self.standing(db),(0,0,0))

    def test_numbered_subgroups_cannot_replace_the_four_subject_assignment(self):
        with self.write() as db:
            scope=q.assigned(db)
        for first,second in (("1. ","2. "),("1) ","    2) "),("(1) ","  (2) "),
                             ("1. ","   1.1. "),("> 1. ","  > 1.2) "),("**1.** ","  + ")):
            brief=first+q.BRIEF.replace(". Include",".\n"+second+"Include")
            with self.subTest(first=first,second=second),self.write() as db:
                with self.assertRaises(store.Conflict):
                    self.f.launch(db,choice=dict(scopes.RED,kind="review",title="Notes",helpers=0,
                                                 brief=brief,verify=first+q.CRITERION))
                self.assertEqual(org_sessions.reserved(db,q.NOW),0)
                self.assertEqual(org_research.board(db)[0]["subjects"],scopes.NAMES)
                self.assertEqual(self.standing(db),(0,0,0))
        with self.write() as db:
            job=self.f.launch(db,choice=dict(q.TASK,**scope),prior=self.f.offer(db,q.AUTHOR))
            self.f.finish(db,job)
            self.assertEqual(self.f.review(db,q.vote(job)),"met")
            self.assertEqual(scopes.count(db),1)

    def test_numbered_copy_before_a_quantity_still_needs_the_owner_scope(self):
        title="RPC comparison"
        first="4 public clients need an RPC compatibility check."
        last="Give the version of each."
        with self.write() as db:
            scopes.owner(db,"assign",trial_rule=None,title=q.TASK["title"],brief=first+" "+last,
                         criterion=q.CRITERION,subjects=scopes.NAMES)
        for prefix in ("1) ","1. ","(1) ","1.2) ","> 1) ","## ","* "):
            with self.subTest(prefix=prefix),self.write() as db:
                task=dict(scopes.RED,title=title,kind="review",helpers=0,
                          brief=prefix+first+"\n2) "+last,verify="1) "+q.CRITERION)
                with self.assertRaises(store.Conflict):
                    self.f.launch(db,choice=task)
                self.assertEqual(org_sessions.reserved(db,q.NOW),0)
                self.assertEqual(self.standing(db),(0,0,0))
        with self.write() as db:
            self.assertEqual(org_research.board(db)[0]["subjects"],scopes.NAMES)
            self.private(db)
            self.assertEqual(scopes.count(db),1)

    def test_ordered_line_numbers_keep_numeric_operands(self):
        compare=org_evidence.assignment_key
        values=["4 clients","3 clients","0.25 seconds",".25 seconds","0.50 seconds",
                "+ 0.25 seconds","- 0.25 seconds","> 0.25 seconds","1.2.4 release","1.2.3 release"]
        for marker in ("1. ","(1) ","1) ","1.1) ","> 1) ","### ","* "):
            for value in values:
                with self.subTest(marker=marker,value=value):
                    self.assertEqual(compare(marker+value),compare(value))
        self.assertEqual(len({compare(v)[0] for v in values}),len(values))

    def test_assignment_keys_preserve_quantities_and_case_sensitive_pages(self):
        compare=org_evidence.assignment_key
        for first,second in (("1.2 seconds","1.3 seconds"),("- **0.25**","+ **0.25**"),
                             ("v1.2.3 release","v1.2.4 release"),("C++","C#"),
                             ("2*3*4","234"),("https://red.example/Page","https://red.example/page")):
            self.assertNotEqual(compare(first),compare(second))
        self.assertEqual(compare("1. Compare v2.1.\n  1.1) Record -0.25."),
                         compare("Compare v2.1. Record -0.25."))
        self.assertEqual(org_evidence.text_key("- **v12** was listed."),"v12 was listed")

    def test_detached_citations_are_a_set_but_linked_findings_and_editions_matter(self):
        a,b="https://red.example/guide","https://manual.example/notes"
        for n,(tail,expected) in enumerate(((f"[guide]({a}) [notes]({b})",1),
                                            (f"[notes]({b}) [guide]({a})",1),
                                            (f"[1]({a}) [2]({b})",1),
                                            (f"[1]({a})[2]({b})",1),
                                            (f"{b} [guide]({a})",1),
                                            (f"[guide]({a}) [notes]({b}?edition=3)",2))):
            with self.subTest(tail=tail),self.write() as db:
                self.private(db,answer=f"v12 was listed. {tail}")
                self.advance(db,n)
                self.assertEqual(self.standing(db),(expected,expected,expected))
        for version,expected in (("v12.3",3),("v12.4",4)):
            with self.write() as db:
                self.private(db,answer=f"[{version}]({a}) was listed. [notes]({b}) [guide]({a})")
                self.assertEqual(scopes.count(db),expected)

    def test_citation_blocks_are_independent_of_caption_order_and_grouping(self):
        a,b="https://red.example/guide(main)","https://manual.example/notes"
        one,two=f"[guide]({a})",f"[notes]({b})"
        for i,tail in enumerate((f". ({one}, {two})",f". ({two}, {one})",f". ({two};{one}).",
                                 f". ([1]({b}) · [2]({a}))",f". [{one} | {two}]",f". <{a}> ({two})",
                                 f". ({two} and {one})",f" ({one}, {two}).",f". {b} {a}",
                                 f". [{one}, {b}]",f". [{b}, {one}]",f". [<{b}>, {one}]",
                                 f". （{a}、<{b}>）",f". （<{a}>、{b}）",f". （{b}、{a}）",
                                 f". [{a},{b}]",f". ({b};{a})",f". （{a}，{b}）")):
            with self.subTest(tail=tail),self.write() as db:
                self.private(db,answer="v12 was listed"+tail)
                self.advance(db,i)
                self.assertEqual(self.standing(db),(1,1,1))
        for expected,body in enumerate((f"v12 was listed. ({one}, [notes]({b}?edition=2))",
                                        f"v12 was listed. [{b}?edition=3, {one}]",
                                        f"v12 was listed. ([guide](https://red.example/guide(test)), {two})",
                                        f"v12 recorded ([-0.5]({a}), [ms]({b})).",
                                        f"v12 recorded ([+0.5]({a}), [ms]({b}))."),2):
            with self.subTest(body=body),self.write() as db:
                self.private(db,answer=body)
                self.assertEqual(scopes.count(db),expected)

    def test_mixed_reference_groups_in_full_width_punctuation(self):
        a,b="https://red.example/guide","https://manual.example/notes"
        for expected,line in ((1,f"已列出版本 12。（[指南]({a})，{b}）"),
                              (1,f"已列出版本 12。（{b}，[指南]({a})）"),
                              (2,f"已列出版本 12。（{b}?edition=2，[指南]({a})）"),
                              (3,f"バージョン12を確認しました。【[手引き]({a})、{b}】"),
                              (3,f"バージョン12を確認しました。【{b}、[手引き]({a})】")):
            with self.subTest(line=line),self.write() as db:
                self.private(db,answer=line)
                self.assertEqual(scopes.count(db),expected)

    def test_bare_lists_keep_page_parameters_and_embedded_destinations(self):
        a="https://red.example/guide(main)?items=1,2;3&target=https://manual.example/one"
        b="https://manual.example/notes"
        for joiner in (",","，",";","；","、"):
            with self.subTest(joiner=joiner):
                self.assertEqual(org_evidence._parts(f"Answer. ({a}{joiner}{b})"),("Answer.",{a,b}))
        url=f"https://manual.example/items?refs={a},{b}"
        self.assertEqual(org_evidence._parts(f"Answer. [list]({url})"),("Answer.",{url}))

    def test_v4_partial_copy_loses_its_award_and_keeps_the_original_vote(self):
        with self.write() as db:
            brief="4 clients need a compatibility check. Give each version."
            scopes.owner(db,"assign",trial_rule=None,title=q.TASK["title"],brief=brief,
                         criterion=q.CRITERION,subjects=scopes.NAMES)
            with patch.object(org_research,"reserved",return_value=False):
                job=self.f.launch(db,choice=dict(scopes.RED,kind="review",title="RPC notes",helpers=0,
                    brief="1) 4 clients need a compatibility check.\n2) Give each version.",verify=q.CRITERION))
            self.f.finish(db,job,q.RESULT.splitlines()[0],helpers=0)
            self.assertEqual(self.f.review(db,q.vote(job,evidence=q.EVIDENCE[:1])),"met")
            self.advance(db,0)
            self.assertEqual(self.standing(db),(1,1,1))
            audit="""SELECT s.answer,p.credit,p.observed,q.status FROM org_sessions s
                     JOIN org_task_provenance p ON p.job=s.id JOIN org_quality q ON q.job=s.id"""
            original=db.execute(audit).fetchall()
            db.execute("DROP INDEX org_review_digest_v5")
            db.execute("CREATE INDEX org_review_digest_v4 ON org_review_keys(digest) WHERE digest!=''")
        for _ in range(2):
            with self.write() as db:
                self.assertEqual(self.standing(db),(0,0,0))
                self.assertTrue(org_evidence.route_held(db,job))
                self.assertIsNone(org_reviews._proof(db,q.AUTHOR))
                self.assertEqual(db.execute(audit).fetchall(),original)

    def test_v3_group_and_partial_scope_are_held_without_rewriting_receipts(self):
        a,b="https://red.example/guide","https://manual.example/notes"
        # Older comparisons left the group's captions in the finding
        # and left list numbers in the assignment fields.
        with self.write() as db,patch.object(org_evidence,"_detached",lambda text,refs:len(text)):
            for n,tail in enumerate((f"([guide]({a}), [notes]({b}))",f"([notes]({b}), [guide]({a}))")):
                self.private(db,answer=f"v12 was listed. {tail}")
                self.advance(db,n)
            self.private(db,answer=f"v13 was listed. {tail}")
            q.assigned(db)
            with patch.object(org_evidence,"assignment_key",org_evidence.text_key):
                partial=self.f.launch(db,choice=dict(scopes.RED,kind="review",helpers=0,
                    brief="1. "+q.BRIEF,verify="1. "+q.CRITERION))
            self.f.finish(db,partial,q.RESULT.splitlines()[0],helpers=0)
            self.assertEqual(self.f.review(db,q.vote(partial,evidence=q.EVIDENCE[:1])),"met")
            self.assertEqual(self.standing(db),(4,2,2))
            audit="""SELECT job,answer,credit,observed FROM org_task_provenance
                     JOIN org_sessions ON id=job ORDER BY job"""
            rows=db.execute(audit).fetchall()
            db.execute("DROP INDEX org_review_digest_v5")
            db.execute("CREATE INDEX org_review_digest_v3 ON org_review_keys(digest) WHERE digest!=''")
        for _ in range(2):
            with self.write() as db:
                self.assertEqual(self.standing(db),(2,1,1))
                self.assertEqual(db.execute(audit).fetchall(),rows)
                self.assertEqual([r[0] for r in db.execute(
                    "SELECT job FROM org_review_keys WHERE held ORDER BY job")],[2,partial])
        with self.write() as db:
            self.private(db,answer=f"v13 was listed. {a} {b}")
            self.assertEqual(scopes.count(db),2)

    def test_v2_citation_replay_retires_only_the_extra_award(self):
        a,b="https://red.example/guide","https://manual.example/notes"
        with self.write() as db,patch.object(org_evidence,"_detached",lambda text,refs:len(text)):
            for n,tail in enumerate((f"[guide]({a}) [notes]({b})",f"[notes]({b}) [guide]({a})")):
                self.private(db,answer=f"v12 was listed. {tail}")
                self.advance(db,n)
            self.assertEqual(self.standing(db),(2,2,2))
            audit="SELECT job,answer,credit FROM org_task_provenance JOIN org_sessions ON id=job ORDER BY job"
            rows=db.execute(audit).fetchall()
            db.execute("DROP INDEX org_review_digest_v5")
            db.execute("CREATE INDEX org_review_digest_v2 ON org_review_keys(digest) WHERE digest!=''")
        for _ in range(2):
            with self.write() as db:
                self.assertEqual(self.standing(db),(1,1,1))
                self.assertEqual(db.execute(audit).fetchall(),rows)
        with self.write() as db:
            self.private(db,answer=f"v12 was listed. {b} {a}")
            self.assertEqual(scopes.count(db),1)

    def test_restyling_the_contract_cannot_shorten_an_owner_assignment(self):
        with self.write() as db:
            q.assigned(db)
        names="Red, Blue, Green and Amber"
        for fields in (dict(verify=q.CRITERION.replace(names,f"**{names}**")),
                       dict(verify=f"“{q.CRITERION}”"),dict(title=f"**{q.TASK['title']}**",
                            brief=q.BRIEF.replace("four","**four**"))):
            with self.subTest(fields=fields),self.write() as db:
                task=dict(scopes.RED,kind="review",helpers=0,title="Recheck notes")|fields
                with self.assertRaises(store.Conflict):
                    self.f.launch(db,choice=task)
                self.assertEqual(org_sessions.reserved(db,q.NOW),0)
                self.assertEqual(self.standing(db),(0,0,0))
                self.assertEqual(org_research.board(db)[0]["subjects"],scopes.NAMES)
        with self.write() as db:
            self.private(db,answer="**v12** was listed.")
            self.assertEqual(scopes.count(db),1)

    def test_existing_styled_awards_are_reindexed_once_without_rewriting_history(self):
        # Reproduce the old presentation comparison and the already indexed database.
        with self.write() as db,patch.object(org_evidence,"_presentation",lambda text:text):
            for n,answer in enumerate(("**v12** was listed.","`v12` was listed.")):
                self.private(db,answer=answer)
                self.advance(db,n)
            self.assertEqual(self.standing(db),(2,2,2))
            q.assigned(db)
            job=self.f.launch(db,choice=dict(scopes.RED,kind="review",helpers=0,title="Notes",verify=f"“{q.CRITERION}”"))
            self.f.finish(db,job,q.RESULT.splitlines()[0],helpers=0)
            self.assertEqual(self.f.review(db,q.vote(job,evidence=q.EVIDENCE[:1])),"met")
            self.assertEqual(scopes.count(db),3)
            audit="SELECT job,credit FROM org_task_provenance ORDER BY job"
            rows=db.execute(audit).fetchall()
            db.execute("DROP INDEX org_review_digest_v5")
            db.execute("CREATE INDEX org_review_digest ON org_review_keys(digest) WHERE digest!=''")
        for _ in range(2):
            with self.write() as db:
                self.assertEqual(self.standing(db),(1,1,1))
                self.assertEqual(db.execute(audit).fetchall(),rows)
                self.assertTrue(org_evidence.route_held(db,job))
        with self.write() as db:
            self.private(db)
            self.assertEqual(scopes.count(db),1)

    def test_completed_scope_cannot_be_reused_as_private_review(self):
        with self.write() as db:
            self.reviewed(db)
            self.assertFalse(org_research.board(db))
        with self.write() as db:
            for targets in (q.TARGETS[:1], q.TARGETS):
                with self.assertRaises(store.Conflict):
                    self.f.launch(db,choice=dict(q.TASK,kind="review",targets=targets))
            self.assertEqual(scopes.count(db),1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],1)

    def test_active_scope_preserves_unrelated_review_and_unscored_work(self):
        with self.write() as db:
            q.assigned(db)
            self.private(db)
            job = self.f.launch(db,choice=dict(q.TASK,kind="review",verify="",targets=[],helpers=0))
            self.f.finish(db,job,"Routine context",helpers=0)
        with self.write() as db:
            self.assertEqual(scopes.count(db),1)
            self.assertEqual(org_research.board(db)[0]["subjects"],scopes.NAMES)
            self.reviewed(db)
            self.assertEqual(scopes.count(db),2)

    def test_review_punctuation_and_format_do_not_destroy_meaningful_numbers(self):
        for expected,subject,value,suffix in ((1,"Red","v1.23 is at -0.2.","."),
                                              (1,"(Red)","v1.23 IS at -0.2","!"),
                                              (2,"Red","v1.23 is at 0.2.",""),
                                              (3,"Red","v12.3 is at 0.2.","")):
            with self.subTest(value=value),self.write() as db:
                self.private(db,subject,value,suffix=suffix)
                self.assertEqual(scopes.count(db),expected)

    def test_url_aliases_and_subject_wrappers_preserve_distinct_versions(self):
        urls=[(1,"Red","/~dev/guide"), (1,"(Red)","/%7Edev/%67uide"),
              (1,"**Red**","/cache/../~dev/./guide"), (1,"Red","/%2E/~dev/manual/%2e./guide"),
              (2,"Red","/~dev%2fguide"), (2,"Red","/~dev%2Fguide"), (3,"Red","/~dev/guide?v=2")]
        for expected,subject,path in urls:
            with self.subTest(path=path),self.write() as db:
                self.reviewed(db,"https://red.example"+path,subject)
                self.assertEqual(scopes.count(db),expected)
        self.assertNotEqual(org_evidence.subject_key("Red (A)"),org_evidence.subject_key("Red (B)"))
        with self.assertRaises(ValueError):
            org_research.subjects(["Red","(ＲＥＤ)"])

    def test_underscore_emphasis_is_not_a_new_observation_even_after_upgrade(self):
        with self.write() as db,patch.object(org_evidence,"subject_key",org_evidence.key):
            self.reviewed(db)
            repeated=self.reviewed(db,name="__Red__")
            self.assertEqual(scopes.count(db),2)
            db.execute("DROP INDEX org_review_digest_v5")
            db.execute("CREATE INDEX org_review_digest ON org_review_keys(digest) WHERE digest!=''")
        with self.write() as db:
            self.assertEqual(scopes.count(db),1)
            self.assertTrue(org_evidence.route_held(db,repeated))
            self.reviewed(db,name="_Red_")
            self.assertEqual(scopes.count(db),1)
            self.reviewed(db,name="R_ed")
            self.assertEqual(scopes.count(db),2)
            self.reviewed(db,name="__Red__",page=q.PAGES[0]+"?edition=2")
            self.assertEqual(scopes.count(db),3)
        with self.assertRaises(ValueError):
            org_research.subjects(["Red","(__Red__)"])
        self.assertEqual(org_evidence.subject_key("__rpc_get_block__"),"rpc_get_block")
        self.assertEqual(org_evidence.subject_key("__rpc_get_block"),"__rpc_get_block")

    def test_changed_task_metadata_still_cannot_recredit_the_same_findings(self):
        with self.write() as db:
            self.reviewed(db)
        with self.write() as db:
            task=dict(q.TASK,kind="review",helpers=0,title="Review notes",brief="Check the client notes.",
                      verify="Quote each recorded observation.")
            job=self.f.launch(db,choice=task)
            self.f.finish(db,job,q.REPORT+".",helpers=0)
            self.assertEqual(self.f.review(db,q.vote(job)),"met")
            self.assertEqual(scopes.count(db),1)

    def test_reworded_public_excerpt_in_a_local_review_needs_an_independent_source(self):
        with self.write() as db:
            self.reviewed(db)
        with self.write() as db:
            self.private(db,answer="v12 emitted a block hash. https://red.example/__old/../%67uide")
            self.assertEqual(scopes.count(db),1)
            self.private(db,answer="v12 emitted a block hash. https://red.example/guide?edition=2")
            self.assertEqual(scopes.count(db),2)

    def test_prior_private_and_encoded_receipts_remain_effective_after_upgrade(self):
        with self.write() as db:
            local=self.private(db)
            page=self.reviewed(db,"https://red.example/%67uide")
            # Previous private keys hashed the full result. Page keys used
            # the escaped path, even for unreserved characters.
            row=db.execute("""SELECT targets,answer FROM org_task_tests JOIN org_sessions ON id=job
                              WHERE id=?""",(local,)).fetchone()
            old=org_evidence._digest([json.loads(row[0]),org_evidence.key(row[1]),[]])
            db.execute("UPDATE org_task_provenance SET credit=? WHERE job=?",(old,local))
            prior=org_evidence._digest(["red",("red.example",443,"/%67uide",[])])
            current=org_evidence._digest(["red",org_evidence._page(q.PAGES[0])])
            db.execute("UPDATE org_research_claims SET observation=? WHERE job=? AND observation=?",
                       (prior,page,current))
            db.execute("DROP TABLE org_review_keys")
        for _ in range(2):
            with self.write() as db:
                self.assertEqual(scopes.count(db),2)
                self.assertEqual(db.execute("SELECT credit FROM org_task_provenance WHERE job=?",
                                            (local,)).fetchone()[0],old)
                self.assertEqual(db.execute("SELECT count(*) FROM org_research_claims WHERE job=?",
                                            (page,)).fetchone()[0],5)
        with self.write() as db:
            self.private(db,suffix="!")
            self.reviewed(db)
            self.assertEqual(scopes.count(db),2)

    def test_earlier_unsupported_review_is_auditable_but_cannot_support_promotion(self):
        with self.write() as db:
            q.assigned(db)
            # The earlier build did not enforce research on alternate routes.
            with patch.object(org_research,"reserved",return_value=False):
                job=self.f.launch(db,choice=dict(scopes.RED,kind="review",helpers=0))
            self.f.finish(db,job,q.RESULT.splitlines()[0],helpers=0)
            self.assertEqual(self.f.review(db,q.vote(job,evidence=q.EVIDENCE[:1])),"met")
            scopes.Scope.promote(self,db)
            self.assertEqual(org_reviews.level(db,q.AUTHOR),1)
            db.execute("DROP TABLE org_review_keys")
        for _ in range(2):
            with self.write() as db:
                self.assertEqual((scopes.count(db),org_reviews.level(db,q.AUTHOR)),(0,0))
                self.assertIsNone(org_reviews._proof(db,q.AUTHOR))
                card,=org_sessions.cards(db,q.NOW+10)
                self.assertEqual(card["quality"]["status"],"unscored")
                self.assertEqual(db.execute("SELECT count(*) FROM org_milestones WHERE kind='verified'").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT status FROM org_quality WHERE job=?",(job,)).fetchone()[0],"met")
                self.assertEqual(org_research.board(db)[0]["subjects"],scopes.NAMES)
