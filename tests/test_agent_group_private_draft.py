from unittest import TestCase
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_mail_context as fixture

class GroupPrivateDraft(TestCase):
    def test_withdrawn_private_source_blocks_paid_draft_after_restart(self):
        f=setup_fixture(self,fixture.Context())
        note=f.actor.remember("Retain private Westport evidence.")
        f.actor.memory(enabled=True,profile="I compare options.",core=[note])
        thread,event=f.f.group_question()
        def lose(packet):
            if packet["action"]=="deliver":
                raise TimeoutError
            return f.p.exchange(packet)
        f.model.return_value=fixture.decision("answer","I would compare the evidence.")
        self.assertEqual(f.f.wake(decide=True,send=lose),"check slot")
        self.assertIn("Westport",str(f.model.call_args))
        with f.actor.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(note,))
        f.actor=f.f.a=Agent(f.f.fleet.slot("agent"))
        self.assertEqual(f.f.wake(decide=True),"held")
        self.assertEqual(len(f.f.history(thread)),1)
        self.assertFalse(any("Westport" in str(request) for request in f.p.sent))
        f.model.assert_called_once()
