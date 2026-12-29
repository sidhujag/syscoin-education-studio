"""Studio preserves reports. Neither an owner nor a work draft starts a calculator."""

from unittest import TestCase
from unittest.mock import patch

from studio import cloud_profiles, org_work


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
        self.assertEqual((spec["kind"],spec["body"],spec["ok"]),("brief","Verified result",None))
        self.assertFalse({"input_data","output","chart"} & spec.keys())

    def test_native_profiles_describe_the_exact_regression_without_dispatch(self):
        paths={"cpp":"src/test/studio_regression.cpp","go":"studio_regression_test.go",
               "rust":"tests/studio_regression.rs","typescript":"tests/studio_regression.test.ts"}
        with patch("subprocess.Popen",side_effect=AssertionError("started a process")):
            for target,path in paths.items():
                for module in ("","client/core"):
                    profile=cloud_profiles.parse(dict(profile=target,module=module,snapshot="profile_v3"))
                    result=cloud_profiles.guidance(profile)
                    self.assertEqual(result["test_pattern"],f"{module}/{path}" if module else path)
                    self.assertIn("base and head",result["guidance"])
