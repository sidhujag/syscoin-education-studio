"""Native owner-board work remains bounded by current cases, not retained old history."""
import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from studio import org_cases, org_store as store, org_team_board
from studio.pg_org import Database
from tests import seeded_roster, test_org_cases as cases
from tests.native_pg_metrics import plan_blocks, index_exists, is_pure_read
from tests.native_pg_fixture import reopen_workspace

NOW=1_800_000_000
START=NOW//store.DAY*store.DAY
OLD=START-2*store.DAY
COUNT=12_000
INDEX='org_case_answered_day'
PREFIX='https://github.com/fixture-studio/project/issues/'

def add(db,at,number,answered):
    url=PREFIX+str(number)
    r=org_cases.act(db,at,dict(cases.BRIEF,action='case_create',url=url,due_at=at+store.DAY))
    if answered:
        r=org_cases.act(db,at,dict(r,action='case_update',operation='draft',draft=cases.ANSWER,evidence=cases.EVIDENCE))
        r=org_cases.act(db,at,dict(r,action='case_update',operation='verify',approved=True,url=url,reply_url=url+f'#issuecomment-{number+100000}',observed=cases.ANSWER))
    return r['case_id']

def board(db,**kwargs):
    return org_team_board.read(db,NOW,day_start=START,day_end=START+store.DAY,**kwargs)

def lane(page,name):
    return next(row for row in page['lanes'] if row['id']==name)

def analyze(path):
    with store.database(path,write=True) as db:
        for table in ('org_cases','org_case_threads','org_case_sources','org_case_history'):
            db.execute('ANALYZE '+table)

def archive_clone(path,exemplar):
    # Synthetic retained archive, cloned from genuine fixture state. No external
    # request and no claim of 12k actual owner lifecycle transactions.
    with store.database(path,write=True) as db:
        original=dict(db.execute('SELECT * FROM org_cases WHERE id=%s',(exemplar,)).fetchone())
        thread=dict(db.execute('SELECT * FROM org_case_threads WHERE case_id=%s',(exemplar,)).fetchone())
        sources=[dict(r) for r in db.execute('SELECT source,thread,url,kind,created_at FROM org_case_sources WHERE thread=%s ORDER BY ordinal',(thread['thread'],))]
        history=[dict(r) for r in db.execute('SELECT * FROM org_case_history WHERE case_id=%s ORDER BY revision',(exemplar,))]
        assert original['status']=='answered' and original['answered_at']==OLD
        assert thread['status']=='answered' and thread['answered_at']==OLD
        assert [r['kind'] for r in sources]==['question','reply']
        assert [r['operation'] for r in history]==['create','draft','verify']
        ids=[r[0] for r in db.execute("""INSERT INTO org_cases(
            revision,lead_id,title,criteria,next_action,due_at,call_budget,remaining_calls,status,
            decision,evidence,draft,citation,created_at,updated_at,answered_at)
            SELECT revision,lead_id,title,criteria,next_action,due_at,call_budget,remaining_calls,status,
            decision,evidence,draft,citation,created_at,updated_at,answered_at
            FROM org_cases CROSS JOIN generate_series(1,%s) WHERE id=%s RETURNING id""",(COUNT,exemplar))]
        assert len(ids)==COUNT and len(set(ids))==COUNT
        threads,ss,hh=[],[],[]
        for ident in ids:
            number=1_000_000+ident
            url=PREFIX+str(number)
            key='github:fixture-studio/project#'+str(number)
            reply=url+f'#issuecomment-{number+100000}'
            reply_key=key+f'#issuecomment-{number+100000}'
            threads.append((key,ident,url,thread['status'],reply,thread['created_at'],thread['answered_at']))
            def changed(value):
                if isinstance(value,str):
                    return {thread['reply_url']:reply,thread['url']:url,thread['thread']:key}.get(value,value)
                if isinstance(value,list):return [changed(v) for v in value]
                if isinstance(value,dict):return {k:changed(v) for k,v in value.items()}
                return value
            for source in sources:
                is_reply=source['kind']=='reply'
                ss.append((reply_key if is_reply else key,key,reply if is_reply else url,source['kind'],source['created_at']))
            for old in history:
                details=changed(json.loads(old['details']))
                assert details['id']==exemplar
                details['id']=ident
                hh.append((ident,old['revision'],old['operation'],changed(old['note']),changed(old['evidence']),old['at'],old['lead_id'],old['status'],'',store.compact(details)))
        db.executemany('INSERT INTO org_case_threads(thread,case_id,url,status,reply_url,created_at,answered_at) VALUES(%s,%s,%s,%s,%s,%s,%s)',threads)
        db.executemany('INSERT INTO org_case_sources(source,thread,url,kind,created_at) VALUES(%s,%s,%s,%s,%s)',ss)
        db.executemany('INSERT INTO org_case_history(case_id,revision,operation,note,evidence,at,lead_id,status,request_id,details) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',hh)
        assert db.execute("""SELECT count(*) FROM org_cases c JOIN org_members m ON m.id=c.lead_id
            WHERE c.id=ANY(%s::bigint[]) AND c.status='answered' AND c.answered_at=%s
              AND m.active=1 AND EXISTS(SELECT 1 FROM org_case_threads t WHERE t.case_id=c.id
                AND t.status='answered' AND t.answered_at=c.answered_at
                AND (SELECT count(*) FROM org_case_sources s WHERE s.thread=t.thread)=2)
              AND (SELECT count(*) FROM org_case_history h WHERE h.case_id=c.id)=3
              AND EXISTS(SELECT 1 FROM org_case_threads t JOIN org_case_history h ON h.case_id=c.id
                WHERE t.case_id=c.id AND h.operation='create' AND h.evidence=t.url)
              AND EXISTS(SELECT 1 FROM org_case_threads t JOIN org_case_history h ON h.case_id=c.id
                WHERE t.case_id=c.id AND h.operation='verify' AND h.evidence=t.reply_url)""",(ids,OLD)).fetchone()[0]==COUNT
    return ids

def capture(path):
    original=Database.stream
    plans=[]
    @contextmanager
    def measured(db,query,params=None):
        if isinstance(query,str) and 'FROM org_cases c JOIN org_members m ON m.id=c.lead_id' in query:
            assert is_pure_read(query)
            raw=db.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+query,params).fetchone()[0]
            plans.append(raw[0]['Plan'])
        with original(db,query,params) as rows:yield rows
    with store.database(path) as db,patch.object(Database,'stream',measured):
        assert db.execute('SHOW transaction_read_only').fetchone()[0]=='on'
        assert db.execute('SHOW transaction_isolation').fetchone()[0]=='repeatable read'
        page=board(db)
        ready=lane(page,'ready');done=lane(page,'done')
        assert ready['before'] and done['before']
        rest_ready=board(db,lane='ready',before=ready['before'])
        rest_done=board(db,lane='done',before=done['before'])
    assert len(plans)==3
    return [page,rest_ready,rest_done],plans

class OwnerCaseScale(unittest.TestCase):
    def test_owner_case_board_retained_history(self):
        path=seeded_roster.init(self,OLD-1)
        with store.database(path,write=True) as db:
            old=add(db,OLD,1,True)
            ready={f'case:{add(db,NOW,i,False)}' for i in range(10,14)}
            done={f'case:{add(db,NOW,i,True)}' for i in range(20,24)}
        with store.database(path,write=True) as db:
            # Clear HOT chains from the fixture's draft and answer updates.
            # An older snapshot could otherwise delay use of the rebuilt index.
            db.execute('CLUSTER org_cases USING org_cases_pkey')
        analyze(path)
        baseline,bp=capture(path)
        for name,wanted,tail in [('ready',ready,baseline[1]),('done',done,baseline[2])]:
            a,b=lane(baseline[0],name),lane(tail,name)
            self.assertEqual((a['count'],b['count'],b['offset'],b['before']),(4,4,3,''))
            self.assertEqual({i['key'] for i in a['items']+b['items']},wanted)
        ids=archive_clone(path,old)
        self.assertEqual(len(ids),COUNT)
        analyze(path)
        indexed,ip=capture(path)
        self.assertEqual(indexed,baseline)
        with store.database(path) as db:
            self.assertTrue(index_exists(db,INDEX))
        for small,large in zip(bp,ip):
            self.assertLessEqual(plan_blocks(large),2*plan_blocks(small)+32)
        # Real negative control: the old unindexed query still returns exactly
        # the same cards, but revisits the entire retained answered archive.
        with store.database(path,write=True) as db:
            db.execute('DROP INDEX '+INDEX)
        analyze(path)
        dropped,dp=capture(path)
        self.assertEqual(dropped,baseline)
        for route in (0,2):
            self.assertGreater(plan_blocks(dp[route]),4*plan_blocks(ip[route]))
        # A cold current native workspace must repair the missing index itself.
        revision=path.revision()
        reopened=reopen_workspace(self,path)
        self.assertEqual(reopened.record_namespace,path.record_namespace)
        self.assertEqual(reopened.revision(),revision)
        with store.database(reopened) as db:
            self.assertTrue(index_exists(db,INDEX))
            oid=db.execute("SELECT to_regclass(%s)::oid",(INDEX,)).fetchone()[0]
        analyze(reopened)
        restored,rp=capture(reopened)
        # Reopening the already repaired current workspace must not issue DDL.
        original=Database.execute
        statements=[]
        def recorded(db,query,params=None):
            if isinstance(query,str) and "CREATE INDEX" in query and INDEX in query:
                statements.append(query)
            return original(db,query,params)
        with patch.object(Database,"execute",recorded):
            again=reopen_workspace(self,reopened)
        self.assertEqual(statements,[])
        self.assertEqual(again.record_namespace,path.record_namespace)
        self.assertEqual(again.revision(),revision)
        with store.database(again) as db:
            self.assertEqual(db.execute("SELECT to_regclass(%s)::oid",(INDEX,)).fetchone()[0],oid)
        self.assertEqual(capture(again)[0],baseline)
        self.assertEqual(restored,baseline)
        for small,large in zip(bp,rp):
            self.assertLessEqual(plan_blocks(large),2*plan_blocks(small)+32)
