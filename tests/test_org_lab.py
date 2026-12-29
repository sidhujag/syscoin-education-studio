"""Studio preserves reports. Neither an owner nor a work draft starts a calculator."""

from unittest import TestCase
from unittest.mock import patch

from studio import org_work


class CalculationBoundary(TestCase):
    def test_old_drafts_do_not_start_a_process_or_produce_work(self):
        with patch("subprocess.Popen", side_effect=AssertionError("started a process")):
            for kind in ("program", "chart"):
                for data in (None, {"items": [2,3]}):
                    with self.subTest(kind=kind, data=data), self.assertRaisesRegex(ValueError, "Unknown work type"):
                        org_work.prepare(dict(kind=kind, title="Total", body="Compare observations",
                            code="return sum(data['items'])", fixture='{"items":[7,9]}', revision_of=0), data)

    def test_service_receipts_remain_plain_briefs(self):
        spec=org_work.prepare(dict(kind="brief", title="Service receipt", body="Verified result",
                                   revision_of=0, code=""),None)
        self.assertEqual((spec["kind"],spec["output"],spec["input_data"],spec["ok"]),("brief","","",None))

    def test_sourced_chart_points_remain_data(self):
        labels=["Team A","Team B"]
        self.assertEqual(org_work.chart(dict(labels=labels,values=[1,2])),
                         dict(type="bars",labels=labels,values=[1,2],unit=""))
        for invalid in ([1],[True,2],["return 1",2],[float("nan"),2]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                org_work.chart(dict(labels=labels,values=invalid))
