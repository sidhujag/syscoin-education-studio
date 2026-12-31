"""Signed status reuses only its own stable current application snapshot."""
from unittest import TestCase

from studio import agent_arrival as wire, agent_peers, org_arrivals
from tests.native_pg_metrics import trace_statements
from tests.peer_workspace import peer_workspace


class StatusApplication(TestCase):
    def test_read_only_status_reuses_exact_application_without_changing_reply(self):
        with peer_workspace() as team:
            actor=team.agents[0]
            request=wire._request(actor,"status",{},invitation="")
            # An actual ordinary signed Board read advances the server serial.
            # The old valid status packet must retain its exact recovery floor.
            agent_peers.Client(actor,team.transport).sync()
            with team.db() as db:
                self.assertTrue(db.repeatable_snapshot)
                self.assertFalse(db.write)
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                floor=db.execute("SELECT serial FROM org_arrivals WHERE reference=%s",
                                 (request["reference"],)).fetchone()[0]
                self.assertGreater(floor,request["serial"])
                with trace_statements() as read:
                    receipt=org_arrivals.exchange(db,team.now,request)
            fields=wire._verify(request["workspace"],b"reply",receipt)
            self.assertEqual((fields["state"],fields["member"],fields["serial_floor"]),
                             ("placed",team.members[0],floor))
            self.assertIn("starter",fields["result"])
            with team.db(write=True) as db:
                self.assertFalse(db.repeatable_snapshot)
                with trace_statements() as wrote:
                    repeated=org_arrivals.exchange(db,team.now,request)
            self.assertEqual(repeated,receipt)
            self.assertEqual(read.count("SELECT * FROM org_arrivals WHERE reference=%s"),1)
            self.assertEqual(wrote.count("SELECT * FROM org_arrivals WHERE reference=%s FOR UPDATE"),1)
            reread="SELECT * FROM org_arrivals WHERE id=%s"
            self.assertEqual(wrote.count(reread),1)
            self.assertEqual(read.count(reread),0,"Read-only status repeated its exact application lookup.")
