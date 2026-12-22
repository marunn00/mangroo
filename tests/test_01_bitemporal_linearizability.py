"""Test 1: Bi-temporal out-of-order/concurrent linearizability, as_of time-travel, and FadeMem."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.dart import collect_dart  # noqa: E402
from mangroo.config import DEFAULT_FIXTURES_DIR  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402
from mangroo.storage.shadow_decay import (  # noqa: E402
    apply_shadow_hibernation,
    compute_strength,
    rehydrate_on_correction,
)


class TestBiTemporalLinearizability(unittest.TestCase):
    def setUp(self) -> None:
        receipt = collect_dart(offline=True, fixture_path=DEFAULT_FIXTURES_DIR / "dart_out_of_order.json")
        self.assertEqual(receipt.status, "ok")
        pair = [d for d in receipt.items if d["meta"]["corp_code"] == "00126380"]
        self.assertEqual(len(pair), 2)
        # Fixture intentionally places correction B before original A.
        self.rev_b, self.rev_a = pair[0], pair[1]
        self.assertEqual(self.rev_b["rcept_no"], "20261220000412")
        self.assertTrue(self.rev_b["is_correction"])
        self.assertEqual(self.rev_a["rcept_no"], "20261218000105")
        self.assertFalse(self.rev_a["is_correction"])

    @staticmethod
    def _canonical_view(row: dict) -> dict:
        return {k: v for k, v in row.items() if k not in ("ingested_at", "updated_at")}

    def test_out_of_order_convergence_and_as_of_time_travel(self) -> None:
        """[B, A] and [A, B] must converge to identical final state, history, and as_of snapshots."""
        with tempfile.TemporaryDirectory() as td:
            db_ba = BiTemporalLedger(Path(td) / "ba.sqlite3")
            db_ab = BiTemporalLedger(Path(td) / "ab.sqlite3")
            try:
                self.assertEqual(db_ba.journal_mode(), "wal")

                db_ba.ingest_document(self.rev_b, ingested_at="2026-12-20T10:00:00Z")
                db_ba.ingest_document(self.rev_a, ingested_at="2026-12-20T10:05:00Z")

                db_ab.ingest_document(self.rev_a, ingested_at="2026-12-18T08:20:00Z")
                db_ab.ingest_document(self.rev_b, ingested_at="2026-12-20T09:35:00Z")

                ev_id = self.rev_a["event_id"]
                cur_ba = db_ba.get_event(ev_id)
                cur_ab = db_ab.get_event(ev_id)
                hist_ba = db_ba.get_event_history(ev_id)
                hist_ab = db_ab.get_event_history(ev_id)

                self.assertIsNotNone(cur_ba)
                self.assertIsNotNone(cur_ab)
                assert cur_ba is not None and cur_ab is not None
                self.assertEqual(self._canonical_view(cur_ba), self._canonical_view(cur_ab))
                self.assertEqual(
                    [self._canonical_view(r) for r in hist_ba],
                    [self._canonical_view(r) for r in hist_ab],
                )
                self.assertEqual(cur_ba["latest_seq"], "20261220000412")
                self.assertEqual(cur_ba["facts"]["amount"], "1,450억원")

                # Bi-temporal chain invariants
                self.assertEqual(len(hist_ba), 2)
                self.assertEqual(hist_ba[0]["event_seq"], "20261218000105")
                self.assertEqual(hist_ba[0]["superseded_by"], hist_ba[1]["revision_id"])
                self.assertEqual(hist_ba[0]["invalid_at"], "2026-12-20T09:30:00Z")
                self.assertIsNone(hist_ba[1]["superseded_by"])
                self.assertIsNone(hist_ba[1]["invalid_at"])

                # Transaction-time (as_of) on db_ab and valid-time (valid_as_of) on db_ba
                snap_tx_before = db_ab.get_event_as_of(ev_id, "2026-12-19T12:00:00Z")
                snap_tx_after = db_ab.get_event_as_of(ev_id, "2026-12-21T00:00:00Z")
                snap_valid_before = db_ba.get_event_as_of(ev_id, valid_as_of_iso="2026-12-19T12:00:00Z")
                self.assertIsNotNone(snap_tx_before)
                self.assertIsNotNone(snap_tx_after)
                self.assertIsNotNone(snap_valid_before)
                assert snap_tx_before is not None and snap_tx_after is not None and snap_valid_before is not None
                self.assertEqual(snap_tx_before["event_seq"], "20261218000105")
                self.assertEqual(snap_tx_before["facts"]["amount"], "1,200억원")
                self.assertEqual(snap_tx_after["event_seq"], "20261220000412")
                self.assertEqual(snap_tx_after["facts"]["amount"], "1,450억원")
                self.assertEqual(snap_valid_before["event_seq"], "20261218000105")
                # db_ba did not ingest anything until 12/20, so tx-time as_of=12/19 must be None
                self.assertIsNone(db_ba.get_event_as_of(ev_id, "2026-12-19T12:00:00Z"))
            finally:
                db_ba.close()
                db_ab.close()

    def test_bitemporal_retroactive_valid_at_vs_future_ingested_at(self) -> None:
        """When correction has past valid_at (12/18) and future ingested_at (12/20), as_of=12/19 returns original and as_of=12/21 returns correction."""
        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "retro.sqlite3")
            try:
                orig = dict(self.rev_a)
                orig["published_at"] = "2026-12-18T08:15:00Z"

                retro_corr = dict(self.rev_b)
                # Retroactive effective date (12/18), but system only ingested it on 12/20
                retro_corr["published_at"] = "2026-12-18T09:00:00Z"

                ledger.ingest_document(orig, ingested_at="2026-12-18T08:20:00Z")
                ledger.ingest_document(retro_corr, ingested_at="2026-12-20T09:35:00Z")

                ev_id = orig["event_id"]

                # On 12/19, correction had not been observed yet -> must return original disclosure
                snap_1219 = ledger.get_event_as_of(ev_id, "2026-12-19T00:00:00Z")
                self.assertIsNotNone(snap_1219)
                assert snap_1219 is not None
                self.assertEqual(snap_1219["event_seq"], "20261218000105")
                self.assertEqual(snap_1219["facts"]["amount"], "1,200억원")
                self.assertEqual(snap_1219["status"], "active")
                self.assertIsNone(snap_1219["superseded_by"])

                # On 12/21, correction is known -> must return corrected state
                snap_1221 = ledger.get_event_as_of(ev_id, "2026-12-21T00:00:00Z")
                self.assertIsNotNone(snap_1221)
                assert snap_1221 is not None
                self.assertEqual(snap_1221["event_seq"], "20261220000412")
                self.assertEqual(snap_1221["facts"]["amount"], "1,450억원")

                # Combining tx-time 12/21 with valid_as_of 12/18 08:30 narrows back to original
                snap_combo = ledger.get_event_as_of(
                    ev_id,
                    "2026-12-21T00:00:00Z",
                    valid_as_of_iso="2026-12-18T08:30:00Z",
                )
                self.assertIsNotNone(snap_combo)
                assert snap_combo is not None
                self.assertEqual(snap_combo["event_seq"], "20261218000105")
            finally:
                ledger.close()

    def test_concurrent_arrival_linearizable_without_deadlock(self) -> None:
        """Concurrent threads writing original and correction into one WAL DB must converge cleanly."""
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "concurrent.sqlite3"
            ledger = BiTemporalLedger(db_path)
            errors: list[Exception] = []
            barrier = threading.Barrier(4)

            def _worker(doc: dict) -> None:
                try:
                    barrier.wait(timeout=5)
                    for _ in range(3):
                        ledger.ingest_document(doc)
                except Exception as exc:
                    errors.append(exc)

            threads = [
                threading.Thread(target=_worker, args=(self.rev_b,)),
                threading.Thread(target=_worker, args=(self.rev_a,)),
                threading.Thread(target=_worker, args=(self.rev_b,)),
                threading.Thread(target=_worker, args=(self.rev_a,)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            try:
                self.assertEqual(errors, [])
                cur = ledger.get_event(self.rev_a["event_id"])
                hist = ledger.get_event_history(self.rev_a["event_id"])
                self.assertIsNotNone(cur)
                assert cur is not None
                self.assertEqual(cur["latest_seq"], "20261220000412")
                self.assertEqual(len(hist), 2)
                self.assertEqual(hist[0]["superseded_by"], hist[1]["revision_id"])
            finally:
                ledger.close()

    def test_fademem_decay_shadow_hibernation_and_rehydration(self) -> None:
        """Ongoing decays faster than event; 90-day idle hibernates to shadow; correction rehydrates."""
        s_ongoing = compute_strength(5.0, kind="ongoing")
        s_event = compute_strength(5.0, kind="event")
        self.assertLess(s_ongoing, s_event)

        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "shadow.sqlite3")
            try:
                ledger.ingest_document(self.rev_a, ingested_at="2026-12-18T08:20:00Z")
                hibernated = apply_shadow_hibernation(ledger, now_iso="2027-04-01T00:00:00Z")
                self.assertIn(self.rev_a["event_id"], hibernated)
                shadow_ev = ledger.get_event(self.rev_a["event_id"])
                self.assertIsNotNone(shadow_ev)
                assert shadow_ev is not None
                self.assertEqual(shadow_ev["status"], "shadow")

                # Direct rehydration helper or arriving correction restores active status
                self.assertTrue(rehydrate_on_correction(ledger, self.rev_a["event_id"], now_iso="2027-04-02T00:00:00Z"))
                woke = ledger.get_event(self.rev_a["event_id"])
                assert woke is not None
                self.assertEqual(woke["status"], "active")

                # Re-hibernate and test automatic wake-up when correction disclosure is ingested
                apply_shadow_hibernation(ledger, now_iso="2027-04-03T00:00:00Z")
                self.assertEqual(ledger.get_event(self.rev_a["event_id"])["status"], "shadow")  # type: ignore[index]
                ledger.ingest_document(self.rev_b, ingested_at="2027-04-04T00:00:00Z")
                rehydrated_ev = ledger.get_event(self.rev_a["event_id"])
                assert rehydrated_ev is not None
                self.assertEqual(rehydrated_ev["status"], "active")
                self.assertIn("rehydrated_at", rehydrated_ev["meta"])
            finally:
                ledger.close()


if __name__ == "__main__":
    unittest.main()
