"""Signed local actions may precede the agent's own first outward words."""
from tests.local_result_fixture import local_status
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail as mail, agent_inference as ai, agent_local, agent_models
from studio import agent_reminders, agent_store
from studio.agent import Agent
from tests import test_agent_mail_memory_accounting as group, test_agent_owner_unified as owner
from tests.borrowed_fixture import setup_fixture


class MailLocalResult(TestCase):
    def timer(self,valid):
        return dict(id="later",name="schedule_reminder",arguments=dict(
            at=agent_local.now()+120 if valid else 1,reason="Private reminder about the north gate."))

    def test_direct_reply_can_follow_a_refused_timer_and_successful_note(self):
        f=setup_fixture(self,owner.OwnerUnified())
        f.hide_anchor=True
        f.agent.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))
        def model(route,prompt,**kw):
            data=json.loads(prompt)
            self.assertNotIn("local_history",data)
            if f.model.call_count==1:
                self.assertNotIn("previous_local_results",data)
                note=dict(id="pad",name="write_notepad",arguments=dict(text="Private scratch"))
                return agent_models.NativeTurn("",(self.timer(False),note)),(30,8)
            results=local_status(data["previous_local_results"])
            self.assertEqual(results,dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True)))
            reply="Scheduled." if results["schedule_reminder"]["ok"] else "I could not schedule that."
            return agent_models.NativeTurn(reply),(30,8)
        f.model.side_effect=model
        def wake():
            return mail.idle(Agent(f.agent.path),f.send,mail_tools=True)
        self.assertEqual(wake(),"ready")
        self.assertFalse(f.delivered)
        f.model.assert_called_once()
        self.assertEqual(wake(),"completed")
        self.assertEqual([m["text"] for m in f.delivered],["I could not schedule that."])
        self.assertEqual(f.model.call_count,2)
        with f.agent.store() as db:
            self.assertFalse(agent_reminders.pending(db))
            self.assertEqual(db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()[0],
                             "Private scratch")
        self.assertNotIn("Private scratch",str(f.requests))
        self.assertNotIn("previous_local_results",str(f.requests))

    def test_reflection_does_not_end_a_local_result_turn(self):
        f=setup_fixture(self,owner.OwnerUnified())
        f.agent.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))
        def model(route,prompt,**kw):
            if f.model.call_count==1:
                fields=dict(topic="Calibration",insight="Check the calibration record before quoting it.",
                            summary="",importance="normal",feeling="",performance=None,replaces=0,used=[])
                props=next(t["parameters"]["properties"] for t in kw["functions"] if t["name"]=="remember_reflection")
                thought=dict(id="idea",name="remember_reflection",arguments={k:fields[k] for k in props})
                return agent_models.NativeTurn("",(self.timer(False),thought)),(30,8)
            self.assertEqual(local_status(json.loads(prompt)["previous_local_results"]),dict(schedule_reminder=dict(ok=False)))
            return agent_models.NativeTurn("I could not schedule that."),(30,8)
        f.model.side_effect=model
        self.assertEqual(mail.idle(f.agent,f.send,mail_tools=True),"ready")
        self.assertFalse(f.delivered)
        self.assertEqual(mail.idle(Agent(f.agent.path),f.send,mail_tools=True),"completed")
        self.assertEqual(f.model.call_count,2)
        self.assertEqual([m["text"] for m in f.delivered],["I could not schedule that."])
        self.assertNotIn("calibration record",str(f.requests))
        self.assertTrue(any("calibration record" in row["insight"]
                            for row in Agent(f.agent.path).reflections("Calibration")))

    def test_group_result_waits_for_peer_capacity_without_replaying_the_action(self):
        f=setup_fixture(self,group.LocalHistoryAccounting())
        f.ask()
        msg=f.queue[0]
        msg["sender"]="colleague"
        msg.pop("source")
        msg["source"]=agent_store.digest([f.reference,f.member,1,msg])
        with f.a.store(write=True) as db:
            ai.grant(db,f.a.actor,route=f.route,key_env="FIXTURE_MODEL_KEY",private=True,calls=4,
                     peer_calls=1,input_rate=2,output_rate=4,budget_micros=100000)
        f.a.continuation(dict(route=f.route,effort="low",steps=4,budget_micros=30000))
        def model(route,prompt,**kw):
            data=json.loads(prompt)
            self.assertNotIn("local_history",data)
            self.assertEqual(data["sender"]["id"],msg["sender"])
            if provider.call_count==1:
                return agent_models.NativeTurn("",self.timer(True)),(30,8)
            results=local_status(data["previous_local_results"])
            self.assertEqual(results,dict(schedule_reminder=dict(ok=True)))
            return agent_models.NativeTurn("Checked." if results["schedule_reminder"]["ok"] else "Not yet."),(30,8)
        with patch.object(agent_models,"complete",side_effect=model) as provider,patch.object(
                agent_local,"now",return_value=1800000000) as now:
            self.assertEqual(f.wake(),"ready")
            with f.a.store() as db:
                scheduled,=agent_reminders.pending(db)
            self.assertEqual(f.wake(),"held")
            provider.assert_called_once()
            self.assertFalse(f.delivered)
            now.return_value+=86400
            self.assertEqual(f.wake(),"delivered")
            self.assertEqual(provider.call_count,2)
        self.assertEqual(f.requests.count("deliver"),1)
        with f.a.store() as db:
            self.assertEqual(agent_reminders.pending(db),[scheduled])
            self.assertEqual([row[0] for row in db.execute("SELECT peer_reply FROM agent_model_runs")],[1,1])

    def test_local_result_after_worklog_keeps_signed_page_and_read_allowance(self):
        for changed in (False,True):
            with self.subTest(changed=changed):
                f=setup_fixture(self,owner.OwnerUnified())
                f.hide_anchor=True
                f.agent.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))
                lookup=dict(action="worklog")
                page=dict(items=[f.rows[1]],before=0)
                def model(route,prompt,**kw):
                    data=json.loads(prompt)
                    if f.model.call_count==1:
                        read=dict(id="list",name="read_worklog",arguments=dict(selector=""))
                        return agent_models.NativeTurn("",read),(30,8)
                    self.assertEqual(data["lookup"],lookup)
                    self.assertNotIn("local_history",data)
                    if f.model.call_count==2:
                        return agent_models.NativeTurn("",self.timer(True)),(30,8)
                    self.assertEqual(local_status(data["previous_local_results"]),dict(schedule_reminder=dict(ok=True)))
                    return agent_models.NativeTurn("I set it."),(30,8)
                f.model.side_effect=model
                def wake():
                    return mail.idle(Agent(f.agent.path),f.send,mail_tools=True)
                self.assertEqual(wake(),"ready")
                self.assertEqual(wake(),"ready")
                self.assertFalse(f.delivered)
                retired=mail.run_one(Agent(f.agent.path),f.send,mail_tools=False,decide=True)
                self.assertEqual(retired["state"],"held")
                self.assertEqual(f.model.call_count,2)
                if changed:
                    f.rows[1]["text"]="Updated after the reminder."
                    self.assertEqual(wake(),"held")
                    self.assertFalse(f.delivered)
                    self.assertEqual(f.model.call_count,2)
                else:
                    self.assertEqual(wake(),"completed")
                    sent,=[r["data"] for r in f.requests if r["action"]=="deliver"]
                    self.assertEqual(sent["check"],agent_store.digest([f.msg["source"],lookup,page]))
                    self.assertEqual(sent["body"],"I set it.")
                    self.assertEqual(f.model.call_count,3)
                with f.agent.store() as db:
                    self.assertEqual(len(agent_reminders.pending(db)),1)

    def test_peer_action_credit_waits_for_ack_and_survives_restart_and_export(self):
        from studio import cloud_usage
        for valid in (False,True):
            with self.subTest(valid=valid):
                f=setup_fixture(self,group.LocalHistoryAccounting())
                f.ask(mode="lost-after")
                msg=f.queue[0]
                msg["sender"]="colleague"
                msg.pop("source")
                msg["source"]=agent_store.digest([f.reference,f.member,1,msg])
                f.a.continuation(dict(route=f.route,effort="low",steps=4,budget_micros=30000))
                outcome=dict(schedule_reminder=dict(ok=valid))
                def model(route,prompt,**kw):
                    usage=cloud_usage.Usage((8,2),{},cost_micros=10)
                    if provider.call_count==1:
                        return agent_models.NativeTurn("",self.timer(valid)),usage
                    self.assertEqual(local_status(json.loads(prompt)["previous_local_results"]),outcome)
                    return agent_models.NativeTurn("Checked."),usage
                with patch.object(agent_models,"complete",side_effect=model) as provider:
                    self.assertEqual(f.wake(),"ready")
                    with self.assertRaises(TimeoutError):
                        f.wake()
                    self.assertEqual(f.stats(),{f.route:(1,0,2,20,0,0)})
                    self.assertEqual(f.wake(),"idle")
                    self.assertEqual((provider.call_count,len(f.delivered),f.requests.count("deliver")),(2,1,1))
                cold=Agent(f.a.path)
                with cold.store() as db:
                    root,=db.execute("SELECT request_id FROM agent_model_runs WHERE request_id GLOB 'mail-choose:*'").fetchone()
                    self.assertEqual(local_status(ai.receipt(db,cold.actor,root)["local_results"]),outcome)
                path=f.root/"backup"
                cold.export(path)
                restored=Agent.restore(f.root/"restored",path)
                with restored.store(write=True) as db:
                    f.grant(db,restored.actor,f.route)
                expected={f.route:(1,1,2,20,1,1)}
                self.assertEqual((f.stats(cold),f.stats(restored)),(expected,expected))
