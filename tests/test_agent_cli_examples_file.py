"""An explicit examples file must represent a learning assignment, never absence."""
from contextlib import nullcontext,redirect_stderr,redirect_stdout
from io import StringIO
import json
import os
from unittest import TestCase,skipUnless
from unittest.mock import patch

from studio import agent_cli,agent_cloud,agent_models
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks


EXAMPLES=[dict(input='first pkg[zip]',output='zip'),dict(input='second pkg[test]',output='test')]


class Cases:
    def setUp(self):
        PersonChecks.setUp(self)
        self.a=Agent.create(self.location('worker'),'Synthetic learner')
        self.model=self.enterContext(patch.object(agent_models,'complete',side_effect=AssertionError('Goal admission must not run inference')))
        self.addCleanup(self.model.assert_not_called)
        self.file=self.root/'example pairs.json'

    def location(self,name): return PersonChecks.location(self,name)

    def command(self,*args,code=0):
        out,err=StringIO(),StringIO()
        backend=['--db',str(self.location('worker'))] if self.fleet is None else ['--cloud','worker']
        deploy=nullcontext() if self.fleet is None else patch.object(agent_cloud,'deployment',return_value=nullcontext(self.fleet))
        with deploy,redirect_stdout(out),redirect_stderr(err):
            status=agent_cli.main(Agent,[*backend,*args])
        result=json.loads((err if status==2 else out).getvalue())
        self.assertEqual(status,code,(result,self.goals() if status!=code else []))
        return result

    def submit(self,*extra,code=0):
        return self.command('goal','Which package failed?','--text','Failed package pkg[core].',
                            '--examples',str(self.file),*extra,code=code)

    def goals(self):
        with self.a.store() as db:
            return [tuple(r) for r in db.execute('SELECT id,phase,state,arguments FROM goals ORDER BY rowid')]

    def test_explicit_null_file_is_not_a_normal_goal_and_corrected_file_retries_once(self):
        self.file.write_text('null\n',encoding='utf-8')
        for extra in ((),('--tool','manual-tool')):
            with self.subTest(extra=extra):
                error=self.submit(*extra,code=2)
                self.assertEqual(error['state'],'error')
                self.assertIn('two to five',error['reason'])
                self.assertEqual(self.goals(),[])
        self.file.write_text(json.dumps(EXAMPLES),encoding='utf-8')
        goal=self.submit()['goal']
        items=self.goals()
        self.assertEqual(len(items),1,items)
        item=items[0]
        self.assertEqual(item[:3],(goal,'learn','ready'))
        self.assertEqual(json.loads(item[3]),dict(input=None,examples=EXAMPLES))

    def test_other_invalid_example_files_still_reject_without_creating_goals(self):
        for content in ('','[]','{}','false','42','"label"',json.dumps(EXAMPLES[:1]),json.dumps(EXAMPLES*2)):
            with self.subTest(content=content):
                self.file.write_text(content,encoding='utf-8')
                self.assertEqual(self.submit(code=2)['state'],'error')
                self.assertEqual(self.goals(),[])
        self.file.write_text(json.dumps(EXAMPLES),encoding='utf-8')
        self.assertEqual(self.submit('--tool','manual-tool',code=2)['state'],'error')
        self.assertEqual(self.goals(),[])

    def test_omitted_file_and_optional_sdk_examples_still_create_ordinary_goal(self):
        first=self.command('goal','Ordinary question','--text','Build passed.')['goal']
        second=self.a.goal('Other question',text='Build passed.',examples=None)
        self.assertEqual([r[:3] for r in self.goals()],[(first,'answer','ready'),(second,'answer','ready')])


class Native(Cases,TestCase): postgres=False


@skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Requires disposable PostgreSQL')
class Postgres(Cases,TestCase): postgres=True
