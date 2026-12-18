"""Host lease cleanup in an isolated process with a synthetic local API."""
from unittest import TestCase
from unittest.mock import patch

from ops.meet import lease


class HostLease(TestCase):
    def test_leave_only_active_slotted_guests(self):
        calls=[]
        def request(token,path,post=False):
            if post:
                calls.append(path)
                return {}
            self.assertIn("states=post_processing",path)
            self.assertIn("states=leaving",path)
            states=["joining","joined_recording_permission_denied","staged","post_processing",
                    "leaving","ready","ended","data_deleted","fatal_error"]
            return dict(results=[dict(id=f"bot_{i}",state=s) for i,s in enumerate(states)])
        with patch.object(lease,"request",side_effect=request):
            lease.depart("fixture")
        self.assertEqual(calls,["/bot_0/leave","/bot_1/leave","/bot_2/leave"])

    def test_idle_maintenance_only_for_same_unreleased_guest(self):
        pages=[{},{"bot_1":"leaving"},{"bot_2":"joining"},{"bot_2":"leaving"},{}]
        with patch.object(lease,"occupied",side_effect=pages), patch.object(lease.subprocess,"run") as run:
            prior=set()
            for n in range(5):
                prior=lease.recover("fixture",prior)
                self.assertEqual(run.call_count,int(n>=3))
            self.assertEqual(prior,set())
            argv=run.call_args.args[0]
            self.assertEqual(argv[-2:],["manage.py",lease.RECOVER])
            self.assertNotIn("fixture",argv)
            self.assertNotIn("bot_2",argv)

    def test_down_service_never_releases_capacity(self):
        with patch.object(lease,"request",side_effect=OSError), patch.object(lease.subprocess,"run") as run:
            self.assertEqual(lease.recover("fixture",{"bot_1"}),{"bot_1"})
            run.assert_not_called()
