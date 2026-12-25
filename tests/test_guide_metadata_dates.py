"""Passive educational guide-date projection; no service or workspace access."""
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

from studio import org_guides, org_library_view


class GuideMetadataDates(TestCase):
    now = int(datetime(2026, 12, 24, 1, tzinfo=timezone.utc).timestamp())

    def projections(self, checked):
        row = dict(position=7, title="Educational reference", url="https://example.invalid/reference",
                   summary="A synthetic public note.", example="", version="2.1")
        if checked is not None:
            row["checked"] = checked
        catalogue = {}
        # The date projection receives an already-validated public card.
        # This does not exercise URL checks, retrieval, permissions or any database.
        card = {key: row[key] for key in ("title", "url", "summary", "example")}
        with patch.object(org_guides.org_guide_catalog, "sources", return_value=[row]), \
                patch.object(org_guides, "_card", return_value=card), \
                patch.object(org_library_view.library, "reference_key", return_value="starter:synthetic"):
            official = list(org_guides._official(self.now, catalog=catalogue))
            visible = list(org_library_view._guides(None, self.now, None, None))
        if official:
            self.assertEqual(catalogue, {7: official[0]})
        else:
            self.assertEqual(catalogue, {})
        return official, visible

    def test_exact_utc_day_preserves_known_version_and_timestamp(self):
        official, visible = self.projections("2026-12-24")
        self.assertEqual((official[0]["checked"], official[0]["version"]), ("2026-12-24", "2.1"))
        self.assertEqual((visible[0]["checked"], visible[0]["version"], visible[0]["timestamp"]),
                         ("2026-12-24", "2.1", int(datetime(2026, 12, 24, tzinfo=timezone.utc).timestamp())))

    def test_missing_and_future_date_remain_unknown(self):
        for checked in (None, "", "unknown", "2026-12-25"):
            with self.subTest(checked=checked):
                official, visible = self.projections(checked)
                self.assertEqual((official[0]["checked"], official[0]["version"]), ("unknown", "unknown"))
                self.assertEqual((visible[0]["checked"], visible[0]["version"], visible[0]["timestamp"]),
                                 ("", "unknown", 0))

    def test_alternate_iso_formats_do_not_invent_an_exact_checked_day(self):
        for checked in ("2026-W51", "2026-W51-6", "20261219"):
            with self.subTest(checked=checked):
                official, visible = self.projections(checked)
                self.assertEqual((official[0]["checked"], official[0]["version"]), ("unknown", "unknown"))
                self.assertEqual((visible[0]["checked"], visible[0]["version"], visible[0]["timestamp"]),
                                 ("", "unknown", 0))

    def test_unparseable_date_retains_existing_omission(self):
        self.assertEqual(self.projections("not a date"), ([], []))
