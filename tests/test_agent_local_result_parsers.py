"""The provider's completed native response identifies local attempts, never prose."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_models, client_anthropic, client_provider, model
from studio.agent_decisions import native_function
from tests import provider_fixtures as http


class LocalResultParsers(TestCase):
    def setUp(self):
        string=dict(type="string")
        self.tools=(
            native_function("schedule_reminder","Schedule",dict(at=dict(type="integer"),reason=string)),
            native_function("cancel_reminder","Cancel",dict(id=string)),
            native_function("write_notepad","Write",dict(text=string)),
            native_function("listen","Acknowledge",{}),
            native_function("remember_reflection","Remember",dict(topic=string)),
            native_function("manage_observations","Choose",dict(discard=dict(type="array",items=string))))
        self.clients={
            "anthropic":self.enterContext(patch.object(agent_models,"HTTPSConnection")).return_value,
            "llama":self.enterContext(patch.object(agent_models,"HTTPConnection")).return_value,
            "openai":self.enterContext(patch.object(client_provider,"HTTPSConnection")).return_value}

    def parse(self,provider,text,calls,*,unfinished=False):
        client=self.clients[provider]
        name=next(iter(client_anthropic._MODELS)) if provider=="anthropic" else "fixture"
        data=dict(model=name,usage=http.USAGE)
        if provider=="anthropic":
            blocks=[dict(type="text",text=text)] if text else []
            blocks.extend(dict(type="tool_use",id=k,name=k,input=args) for k,args in calls)
            stop="max_tokens" if unfinished else "tool_use" if calls else "end_turn"
            data.update(type="message",role="assistant",stop_reason=stop,content=blocks)
        elif provider=="llama":
            message=dict(role="assistant",content=text or None,reasoning_content="Private reasoning")
            if calls:
                message["tool_calls"]=[dict(type="function",id=k,function=dict(name=k,arguments=json.dumps(args)))
                                       for k,args in calls]
            stop="length" if unfinished else "tool_calls" if calls else "stop"
            data.update(choices=[dict(finish_reason=stop,message=message)],usage=dict(prompt_tokens=125,completion_tokens=34))
        else:
            def message(phase,words):
                return dict(type="message",role="assistant",status="completed",phase=phase,
                            content=[dict(type="output_text",text=words)])
            output=[message("commentary","Checking now.")]
            if text:
                output.append(message("final_answer",text))
            output.extend(dict(type="function_call",status="incomplete" if unfinished else "completed",
                               call_id=k,name=k,arguments=json.dumps(args)) for k,args in calls)
            data.update(status="completed",output=output)
        client.getresponse.return_value=http.reply(data)
        turn,usage=agent_models.complete(provider+":"+name,"Private request",functions=self.tools,
                                      key="" if provider=="llama" else "synthetic-placeholder",effort="low",port=8080)
        self.assertEqual(usage,(125,34))
        return turn

    def test_private_results_survive_both_wire_and_worker_validation(self):
        timer=("schedule_reminder",dict(at=1800000060,reason="Check progress"))
        note=("write_notepad",dict(text="New draft"))
        bad=("schedule_reminder",dict(reason="Invalid source must not persist"))
        cancel=("cancel_reminder",dict(id=47))
        invalid=("write_notepad",dict(text=4))
        listen=("listen",{})
        for provider in self.clients:
            for text in ("","I'll check."):
                for calls,valid,rejected in (
                    ([timer,note],[timer,note],()),([bad,note],[note],(bad[0],)),
                    ([bad,listen],[listen],(bad[0],)),([bad],[],(bad[0],)),
                    ([cancel,invalid],[],(cancel[0],invalid[0]))):
                    with self.subTest(provider=provider,text=text,calls=calls):
                        turn=self.parse(provider,text,calls)
                        self.assertEqual((turn.text,turn.rejected),(text,rejected))
                        self.assertNotIn("Invalid source",str(turn))
                        actual=turn.call if isinstance(turn.call,tuple) else (turn.call,) if turn.call else ()
                        self.assertEqual([(c["name"],c["arguments"]) for c in actual],valid)
                        again=agent_models.native_turn(turn.text,turn.call,self.tools,rejected=turn.rejected)
                        self.assertEqual(again,turn)

    def test_only_completed_offered_local_effects_can_report_rejection_without_words(self):
        for provider in self.clients:
            with self.subTest(provider=provider):
                self.assertEqual(self.parse(provider,"Finished.",[]),agent_models.NativeTurn("Finished."))
                with self.assertRaises(model.StepError):
                    self.parse(provider,"Checking.",[("write_notepad",dict(text="Draft"))],unfinished=True)
                for name in ("unknown","remember_reflection","manage_observations","listen"):
                    with self.assertRaises(model.StepError):
                        self.parse(provider,"",[(name,dict(unknown=0))])
        call=dict(id="n",name="write_notepad",arguments=dict(text="Draft"))
        for rejected in (("unknown",),("listen",),("write_notepad",),("cancel_reminder",)*2,(None,)):
            with self.subTest(rejected=rejected),self.assertRaises(ValueError):
                agent_models.native_turn("Checking.",call,self.tools,rejected=rejected)
