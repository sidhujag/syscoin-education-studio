"""Pure HTTP-date parser regression with fictional headers and a fixed clock."""
import ast
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "studio" / "model.py"
tree = ast.parse(source.read_text())
helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "retry_after")
namespace = {"timezone": timezone, "parsedate_to_datetime": parsedate_to_datetime, "time": time, "math": math}
exec(compile(ast.Module(body=[helper], type_ignores=[]), str(source), "exec"), namespace)
retry_after = namespace["retry_after"]


class RetryAfterDateTest(unittest.TestCase):
    @unittest.skipUnless(hasattr(time, "tzset"), "requires timezone switching")
    def test_http_dates_are_utc_in_any_local_timezone(self):
        now = datetime(2030, 12, 31, 23, 59, tzinfo=timezone.utc).timestamp()
        previous = os.environ.get("TZ")
        try:
            for zone in ("UTC0", "EST5", "NPT-5:45", "NZST-12"):
                os.environ["TZ"] = zone
                time.tzset()
                for date in ("Wed, 01 Jan 2031 00:00:00 GMT",
                             "Wednesday, 01-Jan-31 00:00:00 GMT",
                             "Wed Jan  1 00:00:00 2031"):
                    with self.subTest(zone=zone, date=date), patch.object(time, "time", return_value=now):
                        self.assertEqual(retry_after({"retry-after": date}), 60)
                for text, expected in (("Tue Dec 31 23:58:00 2030", 0), ("42", 42), ("not a date", None)):
                    with self.subTest(zone=zone, text=text), patch.object(time, "time", return_value=now):
                        self.assertEqual(retry_after({"Retry-After": text}), expected)
        finally:
            if previous is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = previous
            time.tzset()


if __name__ == "__main__":
    unittest.main()
