"""Topic lookup can reject unrelated tool manifests before full verification."""
from contextlib import closing
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import agent_tools as tools, agent_wasm as wasm
from tests.test_agent_tools import copy_tool


class TopicVerification(TestCase):
    def setUp(self):
        self.db=self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory=sqlite3.Row
        tools.install(self.db)
        self.enterContext(patch.object(wasm,"run",side_effect=AssertionError("No tool execution")))
        self.keys=[self.add(i,("Quartzneedle Café" if i==0 else "Pinebranch prioritytag" if i==1 else "Pinebranch")+f" {i}")
                   for i in range(24)]
        self.db.commit()

    def add(self, i, name, *, actor="maker", shared=False, approved=False):
        ident=f"{i:032x}"
        spec=dict(copy_tool(), name=name, purpose="Review calibration materials.",
                  source=copy_tool()["source"]+"\n;;"+" calibration fixture "*600,
                  tests=[dict(input=f"item{j}",output=f"item{j}") for j in range(6)])
        manifest=tools._manifest(spec)
        digest=wasm.digest(manifest)
        self.db.execute("INSERT INTO agent_tools VALUES(?,?,?,1,?)",(ident,actor,name,int(shared)))
        # Synthetic local ledger: no guest executes, and a shared card needs
        # the exact independent receipt and approval even in this fixture.
        validation=wasm.canonical(dict(ok=True,module_sha256="fictional-module"))
        receipt="review-"+ident if approved else ""
        self.db.execute("""INSERT INTO agent_tool_versions
            (tool,version,parent,manifest,digest,origin,created,validation,state,reviewer,evidence)
            VALUES(?,1,0,?,?,'authored',?,?,?,?,?)""",
            (ident,wasm.canonical(manifest),digest,i,validation,"approved" if shared else "private",
             "checker" if shared else "",receipt))
        if approved:
            result=dict(ok=True,digest=digest,module_sha256="fictional-module",total=2,passed=2)
            proof=wasm.digest(result)
            self.db.execute("INSERT INTO agent_tool_runs VALUES(?,?,?,1,'review','','[]',?,?,?)",
                            (receipt,"checker",ident,wasm.canonical(result),proof,i))
            self.db.execute("""INSERT INTO agent_tool_decisions
                (tool,version,actor,decision,reason,digest,evidence,fallback,created)
                VALUES(?,1,'checker','approve','Synthetic fixture.',?,?,0,?)""",(ident,digest,proof,i))
        return ident

    def read(self, query, *, actor="maker", reader_metadata=True, shared_only=False):
        before=self.db.total_changes
        with patch.object(tools,"_verified",wraps=tools._verified) as verified:
            cards=tools.discover(self.db,actor,query,shared_only=shared_only,now=99,reader_metadata=reader_metadata)
        self.assertEqual(self.db.total_changes,before)
        return cards,verified.call_count

    def test_sparse_topic_avoids_full_manifest_validation(self):
        self.db.execute("PRAGMA query_only=ON")
        for reader_metadata in (True,False):
            options=dict(reader_metadata=reader_metadata)
            all_cards,checks=self.read("",**options)
            self.assertEqual(checks,24)
            self.assertEqual(len(all_cards),24)
            one=[c for c in all_cards if c["id"]==self.keys[0]]
            with self.subTest(reader_metadata=reader_metadata,query="rare"):
                self.assertEqual(self.read("quartzneedle",**options),(one,1))
            with self.subTest(reader_metadata=reader_metadata,query="absent"):
                self.assertEqual(self.read("missingtopiczz",**options),([],0))
            dense=[c for c in all_cards if c["id"]!=self.keys[0]]
            with self.subTest(reader_metadata=reader_metadata,query="dense"):
                self.assertEqual(self.read("pinebranch",**options),(dense,23))

    def test_exact_scoring_scope_and_invalid_matches(self):
        good=self.add(24,"Quartzneedle shared",actor="other",shared=True,approved=True)
        no_proof=self.add(25,"Quartzneedle unapproved",actor="other",shared=True)
        foreign=self.add(26,"Quartzneedle private",actor="other")
        invalid=[]
        for i,topic,defect in ((27,"Quartzneedle","digest"),(28,"Pinebranch","digest"),
                              (29,"Quartzneedle","shape"),(30,"Pinebranch","shape"),
                              (31,"Quartzneedle","json"),(32,"Pinebranch","json"),
                              (33,"Quartzneedle","name"),(34,"Pinebranch","name"),
                              (35,"Quartzneedle","purpose"),(36,"Pinebranch","purpose")):
            ident=self.add(i,f"{topic} invalid {i}");invalid.append(ident)
            if defect=="digest":
                self.db.execute("UPDATE agent_tool_versions SET digest='bad' WHERE tool=?",(ident,))
            else:
                manifest=wasm.canonical({"name":"wrong","purpose":topic}) if defect=="shape" else "{" if defect=="json" else None
                if manifest is None:
                    decoded=json.loads(self.db.execute("SELECT manifest FROM agent_tool_versions WHERE tool=?",(ident,)).fetchone()[0])
                    decoded["name" if defect=="name" else "purpose"]="Different name" if defect=="name" else 123
                    manifest=wasm.canonical(decoded)
                # For valid JSON, preserve the exact new digest so the shape
                # or identity guard itself must reject this matching candidate.
                digest=wasm.digest(json.loads(manifest)) if defect!="json" else "bad"
                self.db.execute("UPDATE agent_tool_versions SET manifest=?,digest=? WHERE tool=?",(manifest,digest,ident))
        self.db.execute("PRAGMA query_only=ON")
        for reader_metadata in (True,False):
            options=dict(reader_metadata=reader_metadata)
            all_cards,_=self.read("",**options)
            expected=[good,*reversed(self.keys)]
            self.assertEqual([c["id"] for c in all_cards],expected)
            self.assertTrue(all(c["id"] not in [no_proof,foreign,*invalid] for c in all_cards))
            self.assertTrue(all_cards[0]["shared"])
            one=[c for c in all_cards if c["id"]==self.keys[0]]
            dense=[c for c in all_cards if c["id"] in self.keys[1:]]
            ranked=sorted(dense,key=lambda c:c["id"]!=self.keys[1])
            for query,wanted in (("quartzneedle",[all_cards[0],*one]),("CAFE\u0301",one),
                                  (self.keys[0],one),("pinebranch",dense),("pinebranch prioritytag",ranked),
                                  ("missingtopiczz",[])):
                with self.subTest(query=query,reader_metadata=reader_metadata):
                    self.assertEqual(self.read(query,**options)[0],wanted)
            self.assertEqual(self.read("quartzneedle",shared_only=True,**options)[0],[all_cards[0]])
            self.assertEqual(self.read("quartzneedle",actor="reader",**options)[0],[all_cards[0]])

    def test_invalid_key_never_decodes_manifest(self):
        deep="["*20000+"0"+"]"*20000
        for ident,version in (("invalid-key",1),("f"*32,2**31)):
            self.db.execute("INSERT INTO agent_tools VALUES(?,?,?, ?,0)",
                            (ident,"maker",f"Invalid key {version}",version))
            self.db.execute("""INSERT INTO agent_tool_versions
                (tool,version,parent,manifest,digest,origin,created,validation,state)
                VALUES(?,?,0,?,'bad','authored',99,'{}','private')""",(ident,version,deep))
        self.db.execute("PRAGMA query_only=ON")
        original=json.loads
        def guarded(raw,*args,**kwargs):
            # Invalid version keys have always short-circuited before JSON
            # decoding, regardless of the runtime's recursion limit.
            self.assertNotEqual(raw,deep,"Invalid tool key reached the JSON decoder.")
            return original(raw,*args,**kwargs)
        for query in ("","Invalid key","missingtopiczz"):
            expected=list(reversed(self.keys)) if not query else []
            with self.subTest(query=query):
                with patch.object(tools.json,"loads",side_effect=guarded):
                    cards,_=self.read(query,reader_metadata=False)
                self.assertEqual([c["id"] for c in cards],expected)
                cards,_=self.read(query,reader_metadata=False)
                self.assertEqual([c["id"] for c in cards],expected)
