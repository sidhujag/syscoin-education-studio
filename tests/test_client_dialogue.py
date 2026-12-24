"""The personal worker and Studio apply one set of dialogue rules."""
from pathlib import Path
import subprocess
import sys
from unittest import TestCase

from studio import client_dialogue as client, org_arrival_context, org_arrival_mail
from studio import org_chat, org_conversation, org_delivery, org_meet_history, org_meet_memory
from studio import org_peer_dialogue, org_personal, org_public_support, org_store, org_worklog


class Dialogue(TestCase):
    def test_cold_worker_loads_and_checks_inputs_without_studio(self):
        # Use a clean process so imports by prior server tests cannot mask dependencies.
        run = subprocess.run([sys.executable, "-B", "-c", """
import sys
class NoServer:
    def find_spec(self, name, *args):
        if name.startswith(("studio.org_", "studio.cloud_", "studio.pg_")):
            raise AssertionError(name)
sys.meta_path.insert(0, NoServer())
from studio import agent_arrival, agent_arrival_mail, agent_mail_context, agent_resource_turn, agent_resources
from studio import client_dialogue as client
person = dict(name="Fran", role="Support", region="West", introduction="I can help.", qualifications="Reader")
assert agent_arrival.profile(person) == person
assert client.task_key("peer:27") == ("peer", 27)
assert client._direct_cursor([dict(source="origin", can_reply=True)])
assert client.mail_text("See Project #7; ask name@example.test.", 1200)
"""], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_server_aliases_share_the_original_checks(self):
        for server, shared in (
                (org_store.clean, client.clean), (org_store.integer, client.integer),
                (org_store.TextLengthError, client.TextLengthError),
                (org_public_support._PHONE, client._PHONE),
                (org_chat.ID, client.MEMBER_ID), (org_delivery.REFERENCE, client.REFERENCE),
                (org_meet_memory._PRIVATE, client._TAKEAWAY_PRIVATE),
                (org_meet_memory._DOMAIN, client._DOMAIN), (org_meet_memory._SOURCE_FILE, client._SOURCE_FILE),
                (org_meet_memory.safe_body, client.safe_body), (org_meet_history._PRIVATE, client._HISTORY_PRIVATE),
                (org_meet_history._safe, client._safe), (org_personal._PRIVATE, client._LABEL_PRIVATE),
                (org_personal._text, client.account_label), (org_conversation.confidential, client.confidential),
                (org_peer_dialogue._TECHNICAL, client._TECHNICAL),
                (org_peer_dialogue.reference_confidential, client.reference_confidential),
                (org_worklog._KEY, client._KEY), (org_worklog._parse, client.task_key),
                (org_arrival_mail._text, client.mail_text), (org_arrival_mail._direct_cursor, client._direct_cursor)):
            self.assertIs(server, shared)

    def test_shared_validators_reject_invalid_authority_and_credential_fields(self):
        self.assertRaises(ValueError, client.task_key, "work:0")
        self.assertRaises(ValueError, client.task_key, "peer:9223372036854775808")
        self.assertRaises(ValueError, client.integer, True, 1, 10, "count")
        self.assertRaises(ValueError, client.mail_text, "A join1_ invitation", 1200)
