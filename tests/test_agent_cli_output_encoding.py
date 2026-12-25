"""JSON CLI output must not turn a successful personal restore into a failure."""
from contextlib import nullcontext,redirect_stderr,redirect_stdout
from io import BytesIO,TextIOWrapper
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import TestCase,skipUnless
from unittest.mock import patch

from studio import agent_cli,agent_cloud,agent_models
from studio.agent import Agent
from tests.test_agent_cli_person import PersonChecks

ROOT=Path(__file__).resolve().parents[1]
NAME='Résumé 👩‍💻'


class Cases:
    def setUp(self):
        PersonChecks.setUp(self)
        source=Agent.create(self.location('source'),NAME)
        self.archive=self.root/'portable.json'
        source.export(self.archive)
        self.person=source.inspect(person_only=True)['person']
        self.model=self.enterContext(patch.object(agent_models,'complete',side_effect=AssertionError('Restore never dispatches inference')))
        self.addCleanup(self.model.assert_not_called)

    def location(self,name):return PersonChecks.location(self,name)

    def command(self,slot,*args,encoding):
        rawout,rawerr=BytesIO(),BytesIO()
        out=TextIOWrapper(rawout,encoding=encoding,errors='strict',write_through=True)
        err=TextIOWrapper(rawerr,encoding=encoding,errors='strict',write_through=True)
        backend=['--db',str(self.location(slot))] if self.fleet is None else ['--cloud',slot]
        deploy=nullcontext() if self.fleet is None else patch.object(agent_cloud,'deployment',return_value=nullcontext(self.fleet))
        try:
            with deploy,redirect_stdout(out),redirect_stderr(err):
                try:status=agent_cli.main(Agent,[*backend,*args])
                except UnicodeEncodeError as exc:
                    # The original operation has already committed; include
                    # this concrete distinction in any baseline failure.
                    observed=Agent(self.location(slot)).inspect()
                    self.fail(f'CLI encoding failed after committed operation: {exc}; person={observed["person"]!r}; goals={[(g["id"],g["state"]) for g in observed["goals"]]!r}')
            return status,rawout.getvalue(),rawerr.getvalue()
        finally:
            out.detach();err.detach()

    def check(self,encoding,*,literal=False):
        status,out,err=self.command('restored-'+encoding,'restore',str(self.archive),encoding=encoding)
        self.assertEqual(status,0)
        self.assertEqual(err,b'')
        self.assertEqual(json.loads(out.decode(encoding)),self.person)
        self.assertEqual(Agent(self.location('restored-'+encoding)).inspect(person_only=True)['person'],self.person)
        if literal: self.assertIn(self.person['name'].encode(encoding),out)
        else:self.assertTrue(out.isascii())
        # Reopening the already existing slot must remain ordinary output,
        # not a second restore or mutation.
        status,out,err=self.command('restored-'+encoding,'inspect',encoding=encoding)
        self.assertEqual((status,err),(0,b''))
        self.assertEqual(json.loads(out.decode(encoding))['person'],self.person)

    def test_unicode_archive_restore_with_restricted_output(self):
        self.check('ascii')

    def test_normal_utf8_output_remains_literal_and_exact(self):
        self.check('utf-8',literal=True)


    def test_encodable_non_utf8_output_stays_literal(self):
        source=Agent.create(self.location('latin-source'),'Résumé')
        self.archive=self.root/'latin-portable.json'
        source.export(self.archive)
        self.person=source.inspect(person_only=True)['person']
        self.check('latin-1',literal=True)

    def test_restricted_error_output_is_also_exact_json(self):
        with patch.object(agent_cli, '_dispatch', side_effect=ValueError(NAME)):
            status,out,err=self.command('source','inspect',encoding='ascii')
        self.assertEqual((status,out),(2,b''))
        self.assertTrue(err.isascii())
        self.assertEqual(json.loads(err),dict(state='error',reason=NAME))

    def test_restricted_output_preserves_exact_completed_local_receipt(self):
        source=Agent(self.location('source'))
        goal=source.goal('Synthetic question',text='Synthetic evidence.',local_only=True)
        with patch.object(agent_models,'complete',return_value=(NAME,(4,2))) as fake:
            status,out,err=self.command('source','run','--goal',goal,encoding='ascii')
            fake.assert_called_once()
        self.assertEqual((status,err),(0,b''));self.assertTrue(out.isascii())
        received=json.loads(out)
        self.assertEqual((received['state'],received['text'],received['receipt']['cost_micros']),('completed',NAME,0))
        with source.store() as db:
            row,=db.execute("SELECT usage_ref,state,dispatches,cost FROM agent_model_runs")
            self.assertEqual(tuple(row),(received['receipt']['usage_ref'],'completed',1,0))
        status,out,err=self.command('source','run','--goal',goal,encoding='ascii')
        self.assertEqual((status,err,json.loads(out)),(0,b'',received))
        self.model.assert_not_called()


class Local(Cases,TestCase):
    postgres=False

    def test_native_cli_restore_with_legacy_ascii_pipe(self):
        path=self.location('native-ascii')
        env=dict(os.environ,PYTHONIOENCODING='ascii:strict',PYTHONDONTWRITEBYTECODE='1')
        command=[sys.executable,'-B','-m','studio.agent','--db',str(path),'restore',str(self.archive)]
        proc=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,timeout=30)
        committed=Agent(path).inspect(person_only=True)['person']
        self.assertEqual(committed,self.person)
        self.assertEqual(proc.returncode,0,(proc.stderr,committed))
        self.assertEqual(proc.stderr,b'')
        self.assertTrue(proc.stdout.isascii())
        self.assertEqual(json.loads(proc.stdout),self.person)


@skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Uses disposable PostgreSQL')
class PG(Cases,TestCase): postgres=True
