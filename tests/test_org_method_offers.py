"""Check historical guide offer pins without any hosted model dispatch."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase

from studio import org_quality, org_sessions, org_store as store
from tests import test_org_method_cases as cases, test_org_quality as q


QUESTION = "Which baseline is available for this check?"
CLAIM = "The approved baseline is Word counts, guide #1 revision 1."
SKIP = dict(kind="",title="",brief="",helpers=0,cents=0,verify="",targets=[],effort="")


class MethodOffers(TestCase):
    def setUp(self):
        self.m = cases.Methods()
        self.addCleanup(self.m.doCleanups)
        self.m.setUp()
