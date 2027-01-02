"""Provider-independent actor-owned files and exact private native result continuation."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_files,agent_inference as ai,agent_iterative,agent_models,agent_store
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_owner_unified import OwnerUnified, ROUTE
from tests.test_agent_iterative import Loops,native_reply


def args(action,**kw):
    return dict(dict(action=action,id="",name="",sha256="",offset=0,text=""),**kw)


class Files(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.a=Agent.create(self.root/"one","One")
        self.b=Agent.create(self.root/"two","Two")

    def physical(self,agent,ident):
        directory=next(agent.path.parent.glob(agent.path.name+".files-*"))
        return directory/ident[5:]

    def test_large_file_read_uses_exact_utf8_ranges_and_actor_scope(self):
        body='station "Ａ🚀"\\\n'*16000
        first=self.a.file("create",name="inventory.json",text=body)
        self.assertEqual(first["sha256"],hashlib.sha256(body.encode()).hexdigest())
        self.assertEqual(first["bytes"],len(body.encode()))
        self.assertEqual(self.physical(self.a,first["id"]).read_bytes(),body.encode())
        self.assertEqual(Agent(self.a.path).file("list"),dict(files=[first],cursor=""))
        self.assertEqual(self.b.file("list"),dict(files=[],cursor=""))
        with self.assertRaises(ValueError):
            self.b.file("read",id=first["id"],sha256=first["sha256"])
        pieces=[]
        offset=0
        while offset<first["bytes"]:
            page=Agent(self.a.path).file("read",id=first["id"],sha256=first["sha256"],offset=offset)
            self.assertLessEqual(len(agent_store.encode(page).encode()),agent_files.READ_BYTES)
            self.assertEqual(page["offset"],offset)
            self.assertGreater(page["next_offset"],offset)
            pieces.append(page["text"])
            offset=page["next_offset"]
        self.assertEqual("".join(pieces),body)
        with self.a.store() as db:
            self.assertNotIn(body[:100],str(list(db.execute("SELECT * FROM actor_files"))))
        archive=self.root/"archive"
        self.a.export(archive)
        self.assertNotIn(body[:100],archive.read_text())
        self.assertEqual(Agent.restore(self.root/"restored",archive).file("list"),dict(files=[],cursor=""))

    def test_opaque_binary_uses_same_namespace_without_model_text(self):
        body=b"%PDF-1.7\\x00\\xff"+bytes(range(256))*100
        with self.a.store(write=True) as db:
            item=agent_files.put_bytes(db,self.a.actor,name="document.pdf",mime="application/pdf",
                raw=body,operation="signed-download")
        self.assertEqual(item["encoding"],"binary")
        self.assertEqual(item["sha256"],hashlib.sha256(body).hexdigest())
        self.assertEqual(Agent(self.a.path).file("list")["files"],[item])
        with self.a.store() as db:
            self.assertEqual(agent_files.read_bytes(db,self.a.actor,item["id"],item["sha256"],7,100),body[7:107])
        with self.b.store() as db:
            with self.assertRaises(ValueError):
                agent_files.read_bytes(db,self.b.actor,item["id"],item["sha256"],0,100)
        with self.assertRaises(ValueError):
            self.a.file("read",id=item["id"],sha256=item["sha256"])

    def test_import_replay_refuses_missing_or_changed_committed_file(self):
        body=b"Document bytes."
        for state in ("changed","missing"):
            with self.subTest(state=state):
                def put(db):
                    return agent_files.put_bytes(db,self.a.actor,name="document.pdf",mime="application/pdf",
                        raw=body,operation=state)
                with self.a.store(write=True) as db:
                    item=put(db)
                    self.assertEqual(put(db),item)
                path=self.physical(self.a,item["id"])
                if state=="changed":
                    path.write_bytes(b"Modified bytes.")
                else:
                    path.unlink()
                with self.assertRaises((ValueError,OSError)):
                    with self.a.store(write=True) as db:
                        put(db)
                if state=="changed":
                    self.assertEqual(path.read_bytes(),b"Modified bytes.")
                else:
                    self.assertFalse(path.exists())
                self.assertIn(item,self.a.file("list")["files"])

    def test_search_large_unicode_casefold_across_chunks_and_pages(self):
        prefix="x"*65533+"é"
        body=prefix+"Straße"+"z"*180000+"\n"+" · STRASSE🚀"*200+"\nLast Straße"
        item=self.a.file("create",name="large.txt",text=body)
        raw=body.encode()
        expected=[]
        start=0
        for text in ("Straße",*["STRASSE"]*200,"Straße"):
            a=raw.index(text.encode(),start);b=a+len(text.encode())
            expected.append((a,b,text));start=b
        cursor=0;found=[]
        while cursor<item["bytes"]:
            page=Agent(self.a.path).file("search",id=item["id"],sha256=item["sha256"],offset=cursor,text="strasse")
            self.assertLessEqual(len(agent_store.encode(page).encode()),agent_files.READ_BYTES)
            self.assertGreater(page["next_offset"],cursor)
            for match in page["matches"]:
                a,b=match["offset"],match["end"]
                self.assertEqual(raw[a:b].decode(),match["text"])
                self.assertEqual(match["excerpt_end"],b)
                ctx=Agent(self.a.path).file("read",id=item["id"],sha256=item["sha256"],offset=match["context_offset"])
                self.assertLessEqual(match["context_offset"],a)
                self.assertEqual(raw[ctx["offset"]:ctx["next_offset"]].decode(),ctx["text"])
                found.append((a,b,match["text"]))
            cursor=page["next_offset"]
        self.assertEqual(found,expected)
        self.assertGreater(len(found),100)
        # Exact character boundaries; partial casefold expansion is not a
        # different occurrence of one original source character.
        page=self.a.file("search",id=item["id"],sha256=item["sha256"],offset=65535,text="ß")
        self.assertEqual(page["matches"][0]["text"],"ß")
        with self.assertRaises(ValueError):
            self.a.file("search",id=item["id"],sha256=item["sha256"],offset=65534,text="strasse")

    def test_search_exact_revision_scope_missing_tampered_and_uncommitted_suffix(self):
        item=self.a.file("create",name="report.txt",text="Original report.")
        def search(agent,selected=item,query="report"):
            return agent.file("search",id=selected["id"],sha256=selected["sha256"],text=query)
        self.assertEqual(search(self.a)["matches"][0]["text"],"report")
        with self.assertRaises(ValueError):
            search(self.b)
        with self.assertRaises(ValueError):
            search(self.a,query="")
        class Crash(BaseException): pass
        with self.assertRaises(Crash):
            with self.a.store(write=True) as db:
                agent_files.run(db,self.a.actor,args("append",id=item["id"],sha256=item["sha256"],
                    offset=item["bytes"],text=" Uncommitted match."),operation="pending")
                raise Crash()
        self.assertEqual(search(Agent(self.a.path),query="Uncommitted")["matches"],[])
        updated=self.a.file("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text=" New match.")
        with self.assertRaises(ValueError):
            search(self.a)
        self.assertEqual(search(self.a,updated,"match")["matches"][0]["text"],"match")
        path=self.physical(self.a,item["id"])
        path.write_bytes(b"X"*updated["bytes"])
        with self.assertRaises(ValueError):
            search(self.a,updated)
        path.unlink()
        with self.assertRaises((ValueError,OSError)):
            search(self.a,updated)

    def test_search_actual_openai_strict_wire_and_zero_offset(self):
        from unittest.mock import MagicMock
        from studio import client_provider
        from tests import strict_schema
        item=self.a.file("create",name="report.txt",text="Road report.")
        values=args("search",id=item["id"],sha256=item["sha256"],text="REPORT")
        with self.a.store() as db:
            functions=agent_files.contract(db,self.a.actor)
        body=dict(status="completed",output=[dict(type="function_call",call_id="search-1",
            name=agent_files.NAME,arguments=json.dumps(values),status="completed")],
            usage=dict(input_tokens=31,output_tokens=5,cost_micros=7))
        connection=self.enterContext(patch.object(client_provider,"HTTPSConnection"))
        reply=MagicMock(status=200,headers={})
        reply.read.return_value=json.dumps(body).encode()
        connection.return_value.getresponse.return_value.__enter__.return_value=reply
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Stay offline.")))
        turn,usage=agent_models.complete("openai:test","Find the report.",effort="low",
            key="synthetic-credential",accounts=True,functions=functions)
        packet=json.loads(connection.return_value.request.call_args.kwargs["body"])
        tool,=packet["tools"]
        self.assertTrue(tool["strict"])
        strict_schema.check(tool["parameters"])
        self.assertEqual(set(tool["parameters"]["required"]),set(values))
        self.assertIn("search",tool["parameters"]["properties"]["action"]["enum"])
        self.assertIn("literal case-insensitive, no provider",tool["description"])
        self.assertNotIn("semantic",tool["parameters"]["properties"]["action"]["enum"])
        self.assertFalse(packet["store"])
        self.assertEqual(turn.call["arguments"],values)
        self.assertEqual(turn.call["arguments"]["offset"],0)
        self.assertEqual(usage.cost_micros,7)
        with self.a.store(write=True) as db:
            result=agent_files.run(db,self.a.actor,turn.call["arguments"],operation="wire-search")
        self.assertEqual(result["matches"][0]["text"],"report")
        with self.a.store(write=True) as db,self.assertRaises(ValueError):
            agent_files.run(db,self.a.actor,dict(values,offset=False),operation="invalid")
        # The actual closed native file schema has no nullable/implicit offset.
        # Missing, null and bool are separate invalid calls; integer zero above
        # remains exact through the real provider adapter.
        for invalid in ({k:v for k,v in values.items() if k!="offset"},
                        dict(values,offset=None),dict(values,offset=False)):
            body["output"][0]["arguments"]=json.dumps(invalid)
            reply.read.return_value=json.dumps(body).encode()
            rejected,charge=agent_models.complete("openai:test","Find the report.",effort="low",
                key="synthetic-credential",accounts=True,functions=functions)
            self.assertIsNone(rejected.call)
            self.assertEqual(tuple(rejected.rejected),(agent_files.NAME,))
            self.assertEqual(charge.cost_micros,7)
            with self.a.store(write=True) as db,self.assertRaises(ValueError):
                agent_files.run(db,self.a.actor,invalid,operation="invalid")

    def test_search_long_match_returns_exact_range_and_bounded_excerpt(self):
        match="🚀"*3000
        item=self.a.file("create",name="large.txt",text="Before "+match+" After")
        page=self.a.file("search",id=item["id"],sha256=item["sha256"],text=match)
        self.assertLessEqual(len(agent_store.encode(page).encode()),agent_files.READ_BYTES)
        found,=page["matches"]
        self.assertEqual((found["offset"],found["end"]),(7,7+len(match.encode())))
        self.assertEqual(found["excerpt_end"],7+len(found["text"].encode()))
        self.assertTrue(match.startswith(found["text"]))
        self.assertLess(found["excerpt_end"],found["end"])
        self.assertEqual(page["next_offset"],item["bytes"])

    def test_complete_local_backup_restores_file_bytes_and_append_without_studio(self):
        import shutil
        original=self.a.file("create",name="notes.txt",text="Original notes.")
        backup=self.root/"backup"
        backup.mkdir()
        shutil.copy2(self.a.path,backup/self.a.path.name)
        directory=next(self.a.path.parent.glob(self.a.path.name+".files-*"))
        shutil.copytree(directory,backup/directory.name)
        restored=Agent(backup/self.a.path.name)
        self.assertEqual(restored.file("list")["files"],[original])
        self.assertEqual(restored.file("read",id=original["id"],sha256=original["sha256"])["text"],"Original notes.")
        after=restored.file("append",id=original["id"],sha256=original["sha256"],offset=original["bytes"],text=" Restored.")
        self.assertEqual(restored.file("read",id=after["id"],sha256=after["sha256"])["text"],"Original notes. Restored.")
        self.assertEqual(self.a.file("read",id=original["id"],sha256=original["sha256"])["text"],"Original notes.")

    def test_interrupted_append_recovers_committed_prefix_once(self):
        original=self.a.file("create",name="report.txt",text="First.")
        values=args("append",id=original["id"],sha256=original["sha256"],offset=original["bytes"],text=" Second.")
        class Crash(BaseException): pass
        with self.assertRaises(Crash):
            with self.a.store(write=True) as db:
                agent_files.run(db,self.a.actor,values,operation="one")
                raise Crash()
        path=self.physical(self.a,original["id"])
        self.assertEqual(path.read_text(),"First. Second.")
        cold=Agent(self.a.path)
        self.assertEqual(cold.file("read",id=original["id"],sha256=original["sha256"])["text"],"First.")
        with cold.store(write=True) as db:
            updated=agent_files.run(db,cold.actor,values,operation="one")
        self.assertEqual(path.read_text(),"First. Second.")
        self.assertEqual(updated["bytes"],len(path.read_bytes()))
        with self.assertRaises(ValueError):
            cold.file("append",id=original["id"],sha256=original["sha256"],offset=original["bytes"],text=" Duplicate.")
        self.assertEqual(path.read_text(),"First. Second.")

    def test_path_alias_and_changed_file_refused(self):
        with self.assertRaises(ValueError):
            self.a.file("create",name="../outside",text="No.")
        item=self.a.file("create",name="file.txt",text="Original.")
        path=self.physical(self.a,item["id"])
        other=self.root/"outside"
        other.write_text("Outside")
        path.unlink()
        path.symlink_to(other)
        with self.assertRaises((ValueError,OSError)):
            self.a.file("read",id=item["id"],sha256=item["sha256"])
        self.assertEqual(other.read_text(),"Outside")
        path.unlink()
        path.write_text("Changed!!")
        path.chmod(0o600)
        with self.assertRaises(ValueError):
            self.a.file("read",id=item["id"],sha256=item["sha256"])


class FileWork(Loops):
    def test_native_file_search_reads_only_selected_excerpt(self):
        prefix="Unrelated private content. "*4000
        item=self.a.file("create",name="large.txt",text=prefix+"\nDistant selected report.\nOther content.")
        goal=self.goal(steps=5)
        references=[]
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertIn(agent_files.NAME,{f["name"] for f in kw["functions"]})
            self.assertNotIn(prefix[:300],prompt)
            local=body.get("previous_local_results",{}).get(agent_files.NAME)
            if not references:
                value=args("search",id=item["id"],sha256=item["sha256"],text="selected REPORT")
            else:
                result=local["result"]
                match,=result["matches"]
                self.assertEqual(match["offset"],len((prefix+"\nDistant ").encode()))
                self.assertEqual(match["text"],"selected report")
                self.assertLessEqual(len(agent_store.encode(result).encode()),agent_files.READ_BYTES)
                return native_reply("answer","Found "+item["id"]+" at "+str(match["offset"]))
            references.append(value)
            return agent_models.native_turn("",dict(id="file-search",name=agent_files.NAME,arguments=value),kw["functions"]),(30,8)
        self.provider.side_effect=model
        result=self.a.run(goal=goal,steps=5)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(self.provider.call_count,2)

    def test_materialize_older_exact_large_tool_result_without_copying_it_to_model(self):
        from tests.test_agent_tools import module
        from tests.test_agent_iterative import method_inputs
        tool=self.a.author(dict(name="shorten",purpose="Drop the final ASCII character.",
            contract=dict(input="string",output="string"),
            source=module("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (i32.sub (local.get 0) (i32.const 1))"),
            tests=[dict(input="red",output="re"),dict(input="blue",output="blu")]),objective="Shorten")
        self.assertTrue(tool["ok"],tool)
        raw=json.dumps(["Station %04d"%i for i in range(235)],separators=(",",":"))+"\\n"
        goal=self.goal(args=raw,steps=9)
        source=f"work:{goal}:1"
        seen=[]
        def choose(route,prompt,**kw):
            body=json.loads(prompt)
            n=self.provider.call_count
            if n<=3:
                sources=method_inputs(body,"shorten")
                return self.response(sources[("input","result:1","result:3")[n-1]])
            if n==4:
                self.assertNotIn("result:1",[v["source"] for v in body["observations"]])
                call=dict(id="materialize",name=agent_files.NAME,
                    arguments=args("create",name="inventory.json",id=source))
                self.assertNotIn(raw[:-1],str(call))
                return agent_models.native_turn("",call,kw["functions"]),(30,8)
            result=body["previous_local_results"][agent_files.NAME]["result"]
            self.assertEqual(result["source"],source)
            self.assertEqual(result["sha256"],hashlib.sha256(raw[:-1].encode()).hexdigest())
            self.assertNotIn(raw[:-1],str(result))
            seen.append(result)
            return native_reply("answer","Saved "+result["id"])
        self.provider.side_effect=choose
        result=self.a.run(goal=goal,steps=9)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(self.provider.call_count,5)
        item,=seen
        self.assertEqual(Agent(self.path).file("read",id=item["id"],sha256=item["sha256"])["text"],raw[:-1])
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],3)
        other=Agent.create(self.path.parent/"other-file-actor","Other")
        with self.assertRaises(ValueError):
            other.file("create",name="unauthorized.json",id=source)
        self.assertEqual(other.file("list"),dict(files=[],cursor=""))

    def test_native_file_create_append_read_cold_resume(self):
        secret="Private draft content."
        goal=self.goal(steps=6)
        references=[]
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertIn(agent_files.NAME,{f["name"] for f in kw["functions"]})
            local=body.get("previous_local_results",{}).get(agent_files.NAME)
            if not references:
                value=args("create",name="draft.txt",text=secret)
            elif len(references)==1:
                item=local["result"]
                self.assertEqual(item,references[0])
                self.assertNotIn(secret,prompt)
                value=args("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text=" Second.")
            elif len(references)==2:
                item=local["result"]
                self.assertEqual(item,references[1])
                self.assertNotIn(secret,prompt)
                value=args("read",id=item["id"],sha256=item["sha256"])
            else:
                self.assertEqual(local["result"]["text"],secret+" Second.")
                return native_reply("answer","Saved "+references[-1]["id"])
            return agent_models.native_turn("",dict(id="file-"+str(len(references)),name=agent_files.NAME,arguments=value),kw["functions"]),(30,8)
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        references.extend(self.a.file("list")["files"])
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                self.a.run(goal=goal,steps=1)
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
        self.assertEqual(self.provider.call_count,2)
        references.extend(self.a.file("list")["files"])
        self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
        references.extend(self.a.file("list")["files"])
        result=Agent(self.path).run(goal=goal,steps=1)
        self.assertEqual(result["state"],"completed",result)
        self.assertIn(references[0]["id"],result["text"])
        self.assertNotIn(secret,result["text"])
        self.assertEqual(self.provider.call_count,4)
        current=references[-1]
        self.assertEqual(self.a.file("read",id=current["id"],sha256=current["sha256"])["text"],secret+" Second.")
        self.assertEqual(Agent(self.path).run(goal=goal),result)
        self.assertEqual(self.provider.call_count,4)


class FileMail(TestCase):
    def test_signed_private_owner_file_result_is_not_outbound_body(self):
        from studio import agent_arrival_mail as mail
        f=setup_fixture(self,OwnerUnified())
        f.agent.memory(enabled=False)
        f.hide_anchor=True
        f.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0))
        private="Private report content 999."
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertIn(agent_files.NAME,{f["name"] for f in kw["functions"]})
            if f.model.call_count==1:
                return agent_models.native_turn("",dict(id="draft",name=agent_files.NAME,
                    arguments=args("create",name="report.txt",text=private)),kw["functions"]),(30,8)
            item=body["previous_local_results"][agent_files.NAME]["result"]
            self.assertEqual(item["bytes"],len(private.encode()))
            self.assertNotIn(private,prompt)
            return agent_models.NativeTurn("Saved "+item["id"]),(30,8)
        f.model.side_effect=model
        self.assertEqual(mail.idle(Agent(f.agent.path),f.send,mail_tools=True),"ready")
        self.assertFalse(f.delivered)
        self.assertEqual(mail.idle(Agent(f.agent.path),f.send,mail_tools=True),"completed")
        self.assertEqual(f.model.call_count,2)
        self.assertNotIn(private,str(f.requests))
        self.assertNotIn(private,str(f.delivered))
        item,=f.agent.file("list")["files"]
        self.assertIn(item["id"],f.delivered[0]["text"])
        self.assertEqual(f.agent.file("read",id=item["id"],sha256=item["sha256"])["text"],private)


class FileLive(Files):
    def test_live_and_meet_same_file_receipt_never_append_twice(self):
        from studio import agent_live
        for context in ("private","meet"):
            with self.subTest(context=context):
                request="call-"+context
                with self.a.store(write=True) as db:
                    db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                        VALUES(?,?, 'live','private',100,'completed')""",(self.a.actor,request))
                grant=agent_live.Grant("","","",context,"ticket",self.a,self.a,SimpleNamespace(live_route="llama:local-native"),{})
                with patch.object(agent_live.Grant,"current",return_value=True),patch.object(agent_live.Grant,"observer_current",return_value=True),patch.object(agent_live,"_row",return_value=dict(request=request,state="open",session="open")),patch.object(agent_live,"_private_keys",return_value=()):
                    self.assertEqual([tool["name"] for tool in grant.file_tools()],[agent_files.NAME])
                    first=grant.live_tool(agent_files.NAME,"new",json.dumps(args("create",name="live.txt",text="First")))["result"]
                    append=args("append",id=first["id"],sha256=first["sha256"],offset=first["bytes"],text=" Second")
                    second=grant.live_tool(agent_files.NAME,"append",json.dumps(append))["result"]
                    self.assertEqual(grant.live_tool(agent_files.NAME,"append",json.dumps(append))["result"],second)
                    self.assertIn("error",grant.live_tool(agent_files.NAME,"append",json.dumps(dict(append,text="Other")))["result"])
                    self.assertEqual(self.a.file("read",id=second["id"],sha256=second["sha256"])["text"],"First Second")
                    with patch.object(agent_live.Grant,"observer_current",return_value=False):
                        self.assertIsNone(grant.live_tool(agent_files.NAME,"denied",json.dumps(args("create",name="denied.txt",text="Denied"))))
        self.assertEqual(len(self.a.file("list")["files"]),2)

class IterativeLocalOutcome(FileWork):
    def test_selected_local_result_survives_a_later_decision_without_a_local_effect(self):
        self.a.memory(enabled=False)
        marker="Private two-step inventory IVORY-813527.txt"
        words="Private contents must not be injected OCEAN-325978."
        item=self.a.file("create",name=marker,text=words)
        goal=self.goal(steps=4)
        observed=[]
        def model(route,prompt,**kw):
            packet=json.loads(prompt)
            n=self.provider.call_count
            self.assertNotIn(words,prompt)
            if n==1:
                self.assertNotIn(item["id"],prompt)
                call=dict(id="list-once",name=agent_files.NAME,arguments=args("list"))
                return agent_models.native_turn("",call,kw["functions"]),(30,8)
            visible=all(part in prompt for part in (marker,item["id"],item["sha256"]))
            observed.append(visible)
            if n==2:
                self.assertEqual(packet["previous_local_results"][agent_files.NAME]["result"]["files"],[item])
                self.assertTrue(visible)
                return native_reply("reconsider","Consider the next step without making another local call.")
            self.assertEqual(n,3)
            print("ITERATIVE_LOCAL_OUTCOME",observed,"bytes",len(prompt.encode()),flush=True)
            self.assertLessEqual(len(prompt.encode()),64000)
            return native_reply("answer","Inventory available." if visible else "Inventory unavailable.")
        self.provider.side_effect=model
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        self.assertEqual(Agent(self.path).run(goal=goal,steps=1)["state"],"ready")
        result=Agent(self.path).run(goal=goal,steps=1)
        self.assertEqual(observed,[True,True])
        self.assertEqual((result["state"],result["text"]),("completed","Inventory available."))
        self.assertEqual(self.provider.call_count,3)
        self.assertEqual(Agent(self.path).run(goal=goal),result)
        self.assertEqual(self.provider.call_count,3)
        with self.a.store() as db:
            from studio import agent_inference,agent_local_effects
            keys=[r[0] for r in db.execute("SELECT request_id FROM agent_model_runs WHERE state='completed' AND kind='ordinary' ORDER BY rowid")]
            self.assertEqual(len(keys),3)
            first=agent_inference.receipt(db,self.a.actor,keys[0])
            self.assertEqual(first["local_results"]["local_file"]["result"]["files"],[item])
            self.assertLessEqual(len(agent_store.encode(first["local_results"]["local_file"]["result"]).encode()),agent_files.READ_BYTES)
            self.assertFalse(agent_inference.receipt(db,self.a.actor,keys[1]).get("local_results"))
        self.assertEqual(self.a.file("list")["files"],[item])


class IterativePublicLocalOutcome(TestCase):
    def test_public_scope_does_not_receive_previous_private_selected_file(self):
        from tests.test_agent_public_scope import PublicScope
        f=PublicScope("test_model_originates_and_submits_exact_public_asset_without_private_context")
        self.addCleanup(f.doCleanups)
        f.setUp()
        # The extra local list is a real additional decision, not a free
        # checkpoint. Keep the existing public scope flow's remaining room.
        f.goal=f.new_goal(steps=8)
        marker="Private scope inventory IVORY-615098.txt"
        words="Private selected file contents OCEAN-927158."
        item=f.staff.file("create",name=marker,text=words)
        prior=[]
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            if not prior:
                prior.append(True)
                self.assertNotIn(item["id"],prompt)
                call=dict(id="private-list",name=agent_files.NAME,arguments=args("list"))
                return agent_models.native_turn("",call,kw["functions"]),(30,8)
            if not f.seen:
                self.assertEqual(packet["previous_local_results"][agent_files.NAME]["result"]["files"],[item])
            # Precisely the original two public turns; neither private metadata
            # nor selected file contents may enter their input or tool contract.
            if len(f.seen) in (1,2):
                material=prompt+kw["instructions"]+json.dumps(kw["functions"])
                for private in (marker,item["id"],item["sha256"],words):
                    self.assertNotIn(private,material)
                self.assertNotIn("local_file",{tool["name"] for tool in kw["functions"]})
            return f.choose(route,prompt,**kw)
        f.model.side_effect=choose
        result=f.staff.run(goal=f.goal)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(result.get("text"),"Original private objective answered; public draft submitted for founder review.")
        self.assertEqual(f.model.call_count,5)
        f.provider.assert_called_once()
        self.assertEqual(f.client.status()["candidate"]["state"],"pending")
        self.assertEqual(f.staff.file("list")["files"],[item])
        print("ITERATIVE_PUBLIC_LOCAL_OUTCOME","private_list_preserved","public_turns",2,"calls",f.model.call_count,flush=True)
