"""Studio and the worker must use the same wire formats without loading a workspace."""
from pathlib import Path
import subprocess
import sys
from unittest import TestCase

from studio import client_botsinbox, client_invites, client_mail, client_peer_numeric, client_roster
from studio import cloud_email_invites, cloud_identity, org_botsinbox, org_compute, org_email_invites, org_formation
from studio import client_agentmail as org_mail, org_peer_compute, org_roster, org_team_plan


class SharedContracts(TestCase):
    def test_studio_uses_the_client_formats(self):
        self.assertIs(cloud_identity._email, client_invites._email)
        self.assertIs(cloud_email_invites._message, client_invites._message)
        self.assertIs(org_email_invites.Delivery, client_invites.Delivery)
        self.assertIs(org_email_invites.orientation_note, client_invites.orientation_note)
        self.assertIs(org_mail.MailError, client_mail.MailError)
        self.assertIs(org_botsinbox._received, client_botsinbox._received)
        self.assertIs(org_roster._name_key, client_roster._name_key)
        self.assertIs(org_formation._schema, client_roster.placement_schema)
        self.assertIs(org_team_plan.schema, client_roster.department_schema)
        self.assertIs(org_compute.numeric.output, client_peer_numeric.output)
        self.assertIs(org_peer_compute.numeric.program, client_peer_numeric.program)
        self.assertIs(org_peer_compute.numeric.output, client_peer_numeric.output)

    def test_address_for_delivery_retains_case_while_sign_in_normalizes_it(self):
        address = "Team+Example@EXAMPLE.invalid"
        self.assertEqual(org_email_invites.normalize(address), "Team+Example@example.invalid")
        self.assertEqual(cloud_identity._email(address), "team+example@example.invalid")

    def test_standalone_validation_uses_no_server_or_installed_packages(self):
        # Run in a clean interpreter. The suite already loaded the workspace code.
        check = """
import sys
sys.path.insert(0, sys.argv[1])
from studio import client_botsinbox, client_invites, client_peer_numeric, client_roster
assert client_invites.orientation_note("Revise el informe.") == "Revise el informe."
assert client_botsinbox._received({}, {"account_id":"demo", "handle":"a@example.invalid"})
assert client_peer_numeric.program("print(0.125)") == "print(0.125)"
assert client_roster._label("Alpha", "role", 60) == "Alpha"
unexpected = [name for name in sys.modules if name.startswith(("studio.org_", "studio.cloud_"))]
assert not unexpected, unexpected
"""
        result = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", check,
                                 str(Path(__file__).resolve().parents[1])], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
