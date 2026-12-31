"""Invocation-local source reuse, with exact authority and lexical boundaries."""
from dataclasses import replace
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import re

from studio import agent_arrival, agent_cloud, agent_discovery, agent_hiring, agent_online, agent_synthesis
from studio.agent import Agent


class ManagedAudience(TestCase):
    def test_exact_terms_once_per_current_host_audience(self):
        directory=Path(self.enterContext(TemporaryDirectory())).resolve()
        fleet=agent_cloud.Fleet(directory,token_bytes(32))
        parent=Agent.create(fleet.slot("parent"),"Synthetic coordinator")
        origin="https://synthetic.invalid"
        with parent.store(write=True) as db:
            agent_arrival.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,serial=10,id=1,
                state='placed',origin=?,member='parent'""",("a"*64,"b"*32,origin))
        cfg=agent_hiring.Settings(parent="parent",origin=origin,max_agents=99,
            grants=tuple(dict(route=f"llama:route{i}",calls=500,port=8080) for i in range(100)))
        people=[(f"operation-{i}",dict(name=f"Fictional agent {i}",role="Verifier",region="Global",
            qualifications="Compare a result.",introduction="I can check the report.")) for i in range(99)]
        rows=agent_hiring._reserve_many(parent,cfg,people,lambda:True)
        explicit=["parent",rows[1]["slot"]]
        args=SimpleNamespace(pending=[],mail=True,mail_tools=False,participate=0)
        terms=agent_hiring._terms(cfg)
        expected={key:None for key in explicit}
        with parent.store(write=True) as db:
            for i,row in enumerate(rows):
                # Synthetic current and retired placements, in the actual
                # local registry created by the ordinary reservation path.
                state="placed" if i%5 else "draft"
                stamp=terms if i%7 else "retired"
                db.execute("UPDATE operator_hires SET state=?,terms=? WHERE operation=?",
                    (state,stamp,row["operation"]))
            for row in agent_hiring._slots(db):
                if row["state"]=="placed" and row["slot"] not in explicit and row["terms"]==terms:
                    expected[row["slot"]]=dict(row)
        def audience(host):
            with patch.object(agent_hiring,"_terms",wraps=agent_hiring._terms) as digest:
                result,current=agent_online._members(fleet,args,explicit,host)
                actual={k:None if v is None else dict(v) for k,v in result.items()}
                return actual,current,digest.call_count
        self.assertEqual(audience(cfg),(expected,cfg,1))
        changed=replace(cfg,memory=True)
        self.assertEqual(audience(changed),({key:None for key in explicit},changed,1))
        empty=replace(cfg,grants=())
        self.assertEqual(audience(empty),({key:None for key in explicit},empty,1))
        with patch.object(agent_hiring,"_terms",side_effect=ValueError("Unavailable")):
            result,current=agent_online._members(fleet,args,explicit,cfg)
            self.assertIsNone(current)
            self.assertEqual(result,{key:None for key in explicit})
        with parent.store(write=True) as db:
            db.execute("UPDATE operator_hires SET state='draft'")
        self.assertEqual(audience(cfg),({key:None for key in explicit},cfg,0))


def previous_positions(reader,text):
    """The prior exact independent per-slice lexical boundary predicate."""
    ranges=[]
    for pair in (*reader.get("forms",()),*reader.get("opaque",())):
        left,right=(agent_synthesis._literal(text,t) for t in pair)
        if left is None or right is None:
            return
        pattern=re.escape(left)
        if reader["bounded"] and agent_synthesis._field(left):
            pattern=r"(?<![\w.\-\x80-\U0010ffff])"+pattern
        hit=re.search(pattern,text)
        if not hit:
            return
        if left and agent_synthesis.cuts_key(text,hit.start(),reader):
            return
        stop=text.find(right,hit.end()) if right else len(text)
        if stop<=hit.end():
            return
        ranges.append((hit.start(),hit.end(),stop,stop+len(right)))
    return ranges


def compiled_reader(count):
    program=[]
    for index in range(count):
        if index:
            program.append("|")
        program.append((f"f{index}[","]"))
    manifest=dict(contract=dict(input="string",output="string"),
        source=agent_synthesis._compile(program,field=True))
    assert len(manifest["source"].encode())<=24576
    return agent_synthesis.reader(manifest)


class LearnedBoundaries(TestCase):
    def test_current_compiled_fields_reuse_one_identifier_view(self):
        for count in (1,8,12):
            with self.subTest(fields=count):
                reader=compiled_reader(count)
                record="café punctuation ’ α "*900+" ".join(f"f{i}[value{i}]" for i in range(count))
                expected=previous_positions(reader,record)
                self.assertEqual(len(expected),count)
                actual=agent_synthesis.syntax
                calls=[]
                def traced(text,*,identifiers=False):
                    if identifiers:
                        calls.append(len(text))
                    return actual(text,identifiers=identifiers)
                with patch.object(agent_synthesis,"syntax",side_effect=traced):
                    self.assertEqual(agent_synthesis.positions(reader,record),expected)
                self.assertEqual(calls,[len(record)])
        reader=compiled_reader(1)
        with patch.object(agent_synthesis,"syntax",wraps=agent_synthesis.syntax) as syntax:
            self.assertEqual(agent_synthesis.positions(reader,"f0[value]"),[(0,3,8,9)])
            self.assertFalse(any(c.kwargs.get("identifiers") for c in syntax.call_args_list))

    def test_current_projection_and_source_offsets_match_independent_slice_checks(self):
        for count in (1,8,12):
            reader=compiled_reader(count)
            card={"reader":reader}
            for i in range(12):
                values=["café","b'c","c-d","إسم","e\u0301","中国"]
                good=" ".join(f"f{j}[{values[(i+j)%len(values)]}{i}]" for j in range(count))
                for record in (good,"leading β "+good,good+" f0[duplicate]",
                    good.replace("f0[","prefixf0[",1),good.replace("]","",1),
                    good.replace("f0[","f0[[",1),""):
                    expected=previous_positions(reader,record)
                    self.assertEqual(agent_synthesis.positions(reader,record),expected)
                    for scoped in (False,True):
                        with patch.object(agent_synthesis,"positions",side_effect=previous_positions):
                            before=agent_discovery.projection(card,record,scoped=scoped)
                        self.assertEqual(agent_discovery.projection(card,record,scoped=scoped),before)
