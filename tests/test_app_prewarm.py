"""Finite local Find preload, independent of the worker's private memory and tools."""
from contextvars import ContextVar
from hashlib import sha256
from struct import pack
from threading import Event, current_thread
from unittest import TestCase
from unittest.mock import patch

from studio import app_semantics as sem, org_multilingual, org_semantic


_context = ContextVar("test_context", default="")
_query = "Track my shipment"


def profiles(n, prefix="a"):
    return [dict(app=f"{prefix}{i}", revision="1", title=f"Parcel {prefix}{i}", description="Public listing.",
                 arguments={"unused": "private"}, inputSchema={"description": "private"}) for i in range(n)]


class Local(org_multilingual.Multilingual):
    def __init__(self):
        self.entered, self.resume = Event(), Event()
        self.resume.set()
        self.background, self.foreground, self.queries = [], [], []
        self.fail = False

    def encode(self, texts, *, query=False):
        if current_thread().name == "studio-app-warm":
            self.background.append((query, texts, _context.get()))
            self.entered.set()
            if not self.resume.wait(3) or self.fail:
                raise RuntimeError("mock encoder unavailable")
        elif query:
            self.queries.extend(texts)
        else:
            self.foreground.append(texts)
        return [(self.tag, pack("<384f", *([1/384**.5]*384)))] * len(texts)


class Prewarm(TestCase):
    def setUp(self):
        self.local = Local()
        self.index = org_semantic.Index(self.local)
        self.enterContext(patch.dict(sem._VECTORS, clear=True))
        self.enterContext(patch.object(sem, "_STOP", Event()))
        self.enterContext(patch.object(sem, "_WORKER", None))
        self.addCleanup(self.drain)

    def drain(self):
        self.local.resume.set()
        if sem._WORKER:
            sem._WORKER.join(3)
            self.assertFalse(sem._WORKER.is_alive())
        self.assertFalse(sem._PENDING)

    def prepare(self, rows, *, query=_query, preload=True, **opts):
        progress = {}
        result = sem.prepare(rows, query, self.index, preload=preload, progress=progress, **opts)
        return bool(result), progress

    def test_one_pass_no_request_data_or_cached_queries(self):
        rows = profiles(35)
        token = _context.set("private")
        try:
            self.assertEqual(self.prepare(rows), (False, {"warming": True}))
        finally:
            _context.reset(token)
        self.drain()
        self.assertEqual([len(batch) for batch in self.local.foreground], [16])
        self.assertEqual([len(batch) for _, batch, _ in self.local.background], [8, 8, 3])
        self.assertFalse(any(q or ctx for q, _, ctx in self.local.background))
        self.assertNotIn("private", str(self.local.background))
        self.assertNotIn(_query, str(self.local.background))
        for _ in range(2):
            self.assertEqual(self.prepare(rows), (True, {}))
        self.assertEqual(self.local.queries, [_query, _query])
        self.assertNotIn(sha256(_query.encode()).digest(), sem._VECTORS)
        self.assertEqual(len(sem._VECTORS), len(rows))
        vector = self.index.query(_query)
        self.assertEqual(self.prepare(rows, vector=vector), (True, {}))
        self.assertEqual(len(self.local.queries), 3)

    def test_no_duplicate_job_no_unrelated_queued_request(self):
        rows = profiles(40)
        self.local.resume.clear()
        self.assertEqual(self.prepare(rows), (False, {"warming": True}))
        self.assertTrue(self.local.entered.wait(2))
        worker = sem._WORKER
        self.assertEqual(self.prepare(rows[20:]), (False, {"warming": True}))
        self.assertEqual(self.prepare(profiles(30, "other")), (False, {"partial": True}))
        self.assertEqual(self.prepare(rows[:2]), (True, {}))
        self.assertIs(sem._WORKER, worker)
        self.drain()
        self.assertEqual(sum(len(batch) for _, batch, _ in self.local.background), 24)
        self.assertNotIn("other", str(self.local.background))

    def test_nonapp_rows_first_and_never_carried_into_background(self):
        guides = [dict(title=f"Guide {i}", description="Reference") for i in range(36)]
        notes = [dict(title="Person", description="Role"),
                 dict(app="x", revision="1", title="Receipt", summary="Saved result")]
        rows = profiles(18) + guides + notes
        self.assertEqual(self.prepare(rows), (False, {"warming": True}))
        self.drain()
        self.assertEqual(len(self.local.foreground[0]), 24)
        self.assertTrue(all(t.startswith("Guide") for t in self.local.foreground[0]))
        self.assertTrue(all(t.startswith("Parcel") for _, batch, _ in self.local.background for t in batch))
        self.assertEqual(self.prepare(rows), (True, {}))
        self.assertEqual(len(self.local.foreground[1]), 14)

    def test_warm_guides_do_not_expand_the_app_budget(self):
        guides = [dict(title=f"Guide {i}") for i in range(24)]
        self.assertEqual(self.prepare(guides), (True, {}))
        self.assertEqual(self.prepare(guides + profiles(25)), (False, {"warming": True}))
        self.drain()
        self.assertEqual([len(batch) for batch in self.local.foreground], [24, 16])
        self.assertEqual([len(batch) for _, batch, _ in self.local.background], [8, 1])

    def test_ordinary_hints_no_partial_status_and_no_preload(self):
        rows = profiles(25)
        self.assertEqual(self.prepare(rows, preload=False), (False, {}))
        self.assertEqual(len(self.local.foreground[0]), 16)
        self.assertIsNone(sem._WORKER)
        self.assertEqual(self.prepare(rows, preload=False), (True, {}))

    def test_guides_have_partial_status_and_no_background(self):
        rows = [dict(title=f"Guide {i}") for i in range(30)]
        self.assertEqual(self.prepare(rows), (False, {"partial": True}))
        self.assertIsNone(sem._WORKER)
        self.assertEqual(self.prepare(rows), (True, {}))

    def test_exact_invalid_and_over_capacity_are_idle(self):
        rows = profiles(40)
        for text in ("Parcel a3", " ", "?", "x"*161):
            self.assertEqual(self.prepare(rows, query=text), (False, {}))
        with patch.object(sem, "_CAPACITY", 39):
            self.assertEqual(self.prepare(rows), (False, {}))
            self.assertEqual(sem.warm(rows, self.index), 0)
        self.assertFalse(self.local.foreground or self.local.background or sem._WORKER)

    def test_job_stops_at_record_limit(self):
        with patch.object(sem, "_PRELOAD", 9):
            self.assertEqual(self.prepare(profiles(80)), (False, {"warming": True}))
            self.drain()
        self.assertEqual([len(batch) for _, batch, _ in self.local.background], [8, 1])

    def test_job_stops_at_time_limit_and_is_recoverable(self):
        with patch.object(sem, "monotonic", side_effect=[0, 0, sem._SECONDS+1]):
            self.assertEqual(self.prepare(profiles(40)), (False, {"warming": True}))
            self.drain()
        self.assertEqual(len(self.local.background), 1)
        self.assertEqual(self.prepare(profiles(40)), (True, {}))

    def test_failed_thread_start_and_model_are_recoverable(self):
        rows = profiles(50)
        with patch.object(sem.Thread, "start", side_effect=RuntimeError()):
            self.assertEqual(self.prepare(rows), (False, {"partial": True}))
        self.assertIsNone(sem._WORKER)
        self.local.fail = True
        self.assertEqual(self.prepare(rows), (False, {"warming": True}))
        self.drain()
        self.local.fail = False
        self.assertEqual(self.prepare(rows), (False, {"warming": True}))
        self.drain()
        self.assertEqual(self.prepare(rows), (True, {}))

    def test_unavailable_thread_constructor_does_not_leave_a_job_pending(self):
        rows = profiles(34)
        with patch.object(sem, "Thread", side_effect=RuntimeError()):
            self.assertEqual(self.prepare(rows), (False, {"partial": True}))
        self.assertFalse(sem._PENDING)
        self.assertEqual(self.prepare(rows), (False, {"warming": True}))
        self.drain()
        self.assertEqual(self.prepare(rows), (True, {}))
