"""Profile, facets, verifier evidence ids, wiki dedupe, and public snapshot."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
for entry in (APP_ROOT, SRC_DIR):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from mangroo.api.server import MangrooService, create_stdlib_server  # noqa: E402
from mangroo.collectors.http_gate import GateResponse  # noqa: E402
from mangroo.collectors.registry import load_taxonomy  # noqa: E402
from mangroo.collectors import wiki as wiki_module  # noqa: E402
from mangroo.collectors.wiki import clear_term_cache, lookup_term  # noqa: E402
from mangroo.config import DEFAULT_LENSES_DIR, FETCH_TIMEOUT_SEC  # noqa: E402
from mangroo.engine.lens_runner import load_lens, score_event_for_lens  # noqa: E402
from mangroo.engine.verifier import FIREVerifier  # noqa: E402
from mangroo.models import extract_valid, secondary_framings, stamp_document_extract  # noqa: E402
from mangroo.storage.chunker import ChunkProvenanceError  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger, document_facets  # noqa: E402
from mangroo.storage.reader_profile import compress_profile_300b, validate_profile  # noqa: E402
from mangroo.storage.vector_store import HybridChunkStore, _check_inheritance  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("export_snapshot", APP_ROOT / "scripts" / "export_snapshot.py")
_EXPORTER = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_EXPORTER)
build_snapshot = _EXPORTER.build_snapshot
write_snapshot = _EXPORTER.write_snapshot


def _wiki_fetcher(url: str, timeout: float = 0, headers: dict | None = None):
    del timeout, headers
    if "page/summary" not in url:
        raise AssertionError(url)
    body = json.dumps(
        {
            "title": "반도체",
            "extract": "반도체는 [[집적회로]]와 [[웨이퍼]]를 다룬다.",
            "description": "전자 부품",
            "content_urls": {"desktop": {"page": "https://ko.wikipedia.org/wiki/반도체"}},
        },
        ensure_ascii=False,
    ).encode("utf-8")
    return GateResponse(url, 200, body, body.decode("utf-8"), "utf-8", False, False, None)


def _event_doc(seq: str, title: str, text: str, *, published: str) -> dict:
    return {
        "doc_id": f"doc-order-{seq}",
        "source": "rss",
        "event_id": "evt-order",
        "event_seq": seq,
        "title": title,
        "summary": title,
        "raw_text": text,
        "url": "https://example.com/order",
        "published_at": published,
        "meta": {"source_id": "ministry_rss"},
    }


def _doc() -> dict:
    return {
        "doc_id": "doc-25",
        "source": "dart",
        "event_id": "evt-25",
        "event_seq": "1",
        "title": "반도체 수출통제",
        "summary": "한국 반도체",
        "raw_text": "반도체 수출통제 공시",
        "url": "https://example.com/filing",
        "published_at": "2026-12-20T00:00:00Z",
        "meta": {},
    }


class TestUnifiedProfileFacets(unittest.TestCase):
    def test_time_cues_and_secondary_frames_preserve_extract(self):
        for cue, life in (("[속보]", "hours"), ("분기 전망", "months"), ("장기 구조", "years")):
            meta = stamp_document_extract({"source": "rss", "title": cue, "raw_text": "규제와 투자 금액"})["meta"]
            self.assertEqual(meta["extract"]["half_life"], life)
            self.assertTrue(extract_valid(meta["extract"]))
            self.assertEqual(meta["secondary_framings"], ["economic"])

    def test_document_facets_and_ledger_migration(self) -> None:
        facets = document_facets(
            {
                "source": "rss",
                "title": "반도체 수출통제",
                "raw_text": "미국 수출통제가 반도체에 적용된다.",
                "meta": {"source_facets": {"domain": "CORP", "default_desk": "CORP.SEMI", "geo": "KR"}},
            }
        )
        self.assertEqual(set(facets), {"domain", "desk", "geo", "weights"})
        self.assertIn("CORP", facets["domain"])
        self.assertIn("CORP.SEMI", facets["desk"])
        self.assertTrue(facets["weights"])
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ledger.sqlite3"
            ledger = BiTemporalLedger(path)
            try:
                ledger.ingest_document(_doc(), ingested_at="2026-12-20T00:00:00Z")
                again = BiTemporalLedger(path)
                try:
                    count = again.conn.execute("SELECT COUNT(*) AS n FROM schema_migrations").fetchone()["n"]
                    self.assertEqual(count, 1)
                    rows = again.conn.execute(
                        "SELECT facet_type, code, origin FROM event_facets WHERE event_id = ?",
                        ("evt-25",),
                    ).fetchall()
                    self.assertTrue(rows)
                    self.assertIn("CORP", {row["code"] for row in rows if row["facet_type"] == "domain"})
                    self.assertEqual(again.quick_check(), "ok")
                    again.optimize_fts()
                    stored = again.get_event("evt-25")
                    self.assertIsInstance(stored["meta"]["facets"]["domain"], list)
                    self.assertEqual(stored["meta"]["source_facets"]["domain"], "CORP")
                    replay = again.record_feedback(
                        event_id="evt-25", lens_id="semi_sales", action="pin", client_seq="c-25"
                    )
                    replay2 = again.record_feedback(
                        event_id="evt-25", lens_id="semi_sales", action="pin", client_seq="c-25"
                    )
                    self.assertFalse(replay["idempotent_replay"])
                    self.assertTrue(replay2["idempotent_replay"])
                    self.assertEqual(replay["new_state"], replay2["new_state"])
                finally:
                    again.close()
            finally:
                ledger.close()

    def test_reverse_ingest_keeps_current_facets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "ledger.sqlite3")
            try:
                ledger.ingest_document(
                    _event_doc("2", "반도체 수출", "반도체 수출 계약", published="2026-12-21T00:00:00Z"),
                    ingested_at="2026-12-21T00:00:00Z",
                )
                ledger.ingest_document(
                    _event_doc("1", "보건 공지", "보건 공지", published="2026-12-20T00:00:00Z"),
                    ingested_at="2026-12-22T00:00:00Z",
                )
                rows = ledger.conn.execute(
                    "SELECT code FROM event_facets WHERE event_id = ? AND facet_type = 'desk'",
                    ("evt-order",),
                ).fetchall()
                self.assertIn("CORP.SEMI", {row["code"] for row in rows})
                self.assertNotIn("SOC.HLTH", {row["code"] for row in rows})
            finally:
                ledger.close()

    def test_profile_import_is_one_way_and_compact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            service = MangrooService(db_path=root / "api.sqlite3", lenses_dir=DEFAULT_LENSES_DIR, memory_dir=root / "memory")
            try:
                path = root / "memory" / "reader_profile.md"
                original = path.read_text(encoding="utf-8")
                view = service.profile_view()
                self.assertEqual(view["profile"]["mood"], "paper")
                self.assertLessEqual(len(view["compact"].encode("utf-8")), 300)
                path.write_text(original.replace("mood: paper", "mood: noir"), encoding="utf-8")
                self.assertEqual(service.profile_view()["profile"]["mood"], "noir")
                updated = service.profile_update({"op_id": "op-1", "mood": "cool", "watch_entities": ["삼성전자"]})
                self.assertEqual(updated["profile"]["mood"], "cool")
                self.assertEqual(path.read_text(encoding="utf-8"), original.replace("mood: paper", "mood: noir"))
                replay = service.profile_update({"op_id": "op-1", "mood": "cool", "watch_entities": ["삼성전자"]})
                self.assertTrue(replay["idempotent_replay"])
                self.assertEqual(replay["profile"]["mood"], "cool")
                reset = service.profile_reset(op_id="op-reset")
                self.assertEqual(reset["profile"]["mood"], "paper")
                self.assertIn("noir", path.read_text(encoding="utf-8"))
                bulky = dict(reset["profile"])
                bulky["watch_entities"] = ["엔티티" * 40 for _ in range(10)]
                self.assertLessEqual(len(compress_profile_300b(bulky).encode("utf-8")), 300)
                with self.assertRaises(ValueError):
                    validate_profile({"preferred_domains": ["NOT_A_DOMAIN"]}, partial=True)
                service.profile_update({"op_id": "op-old", "mood": "linen"})
                service.profile_reset(op_id="op-clear")
                replay_reset = service.profile_reset(op_id="op-clear")
                self.assertTrue(replay_reset["idempotent_replay"])
                self.assertEqual(replay_reset["profile"]["mood"], "paper")
                leftover = service.ledger.conn.execute(
                    "SELECT op_id FROM profile_ops ORDER BY op_id"
                ).fetchall()
                self.assertEqual([row["op_id"] for row in leftover], ["op-clear"])
            finally:
                service.close()

    def test_inheritance_requires_domain_facet(self) -> None:
        facets = {"domain": ["CORP"], "desk": ["CORP.SEMI"], "geo": ["KR"], "weights": {"CORP.SEMI": 1.0}}
        parent = {"facets": facets, "char_start": 0, "char_end": 4}
        child = {"facets": facets, "char_start": 0, "char_end": 2}
        _check_inheritance(parent, child, {"facets": facets})
        with self.assertRaises(ChunkProvenanceError):
            _check_inheritance(parent, child, {"facets": {"domain": []}})
        with tempfile.TemporaryDirectory() as td:
            store = HybridChunkStore(str(Path(td) / "chunks.sqlite3"))
            try:
                tables = {row[0] for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                self.assertIn("chunk_facets", tables)
                self.assertEqual(store.quick_check(), "ok")
            finally:
                store.close()

    def test_verifier_requires_evidence_ids_and_keeps_conflict(self) -> None:
        verifier = FIREVerifier()
        quote = "투자금액을 1,450억원으로 정정한다"
        source = "한빛반도체는 평택 후공정 투자금액을 1,450억원으로 정정한다."
        missing = verifier.verify(claim="정정", quotes=[quote], source_texts=[source])
        self.assertEqual(missing.verdict, "UNVERIFIABLE")
        named = verifier.verify(claim="정정", quotes=[quote], source_texts=[source], evidence_ids=["doc-1"])
        self.assertEqual(named.verdict, "VERIFIED")
        conflict = verifier.verify(
            claim="금액",
            quotes=["1,200억원"],
            source_texts=["보도자료는 투자금액을 1,200억원으로 기재했다.", "정정공시는 투자금액을 1,450억원으로 기재했다."],
        )
        self.assertEqual(conflict.verdict, "CONFLICT")
        opposite = verifier.verify(
            claim="왼쪽과 오른쪽",
            quotes=["왼쪽"],
            source_texts=["왼쪽과 오른쪽이 같이 있다."],
            evidence_ids=["doc-1"],
            opposite_slot={"left": "왼쪽", "right": "오른쪽"},
        )
        self.assertEqual(opposite.verdict, "CONFLICT")
        self.assertEqual(secondary_framings("규제와 투자 금액"), ["economic"])
        sample = {
            "provenance_hops": 0,
            "stance_gate": "factual_only",
            "stance_polarity": "none",
            "neutral_bucket": "primary_fact",
            "framing_axis": "sentiment",
            "hidden_premise": "",
            "stakeholders": {"gain": [], "risk": [], "decision_maker": []},
            "omissions": [],
            "half_life": "years",
            "polarity_x": 0.0,
            "intensity_y": 0.2,
            "pragmatic_warning": "",
        }
        self.assertTrue(extract_valid(sample))

    def test_maxsim_hops_and_wiki_dedupe(self) -> None:
        lens = load_lens("semi_sales", lenses_dir=DEFAULT_LENSES_DIR)
        event = {
            "event_id": "evt-next",
            "source": "dart",
            "title": "반도체 수주",
            "summary": "삼성전자",
            "body_text": "반도체 투자 100억원",
            "revision_count": 1,
            "meta": {"facets": {"domain": ["CORP"], "desk": ["CORP.SEMI"], "geo": ["KR"], "weights": {"CORP.SEMI": 1}}},
        }
        plain = score_event_for_lens(event, lens)
        self.assertNotIn("maxsim", plain)
        hopped = score_event_for_lens(
            event,
            lens,
            profile={
                "preferred_domains": ["CORP"],
                "preferred_desks": ["CORP.SEMI"],
                "preferred_geos": ["KR"],
                "watch_entities": ["삼성전자"],
                "unfamiliarity_hop": 2,
                "time_horizon": "years",
                "max_arousal_y": 1,
                "signal_mode": "balanced",
                "goal_lens": "semi_sales",
                "read_scope": "all",
            },
        )
        self.assertTrue(hopped["kept"])
        self.assertEqual(hopped["hop"], 2)
        self.assertEqual(hopped["maxsim"], 0.0)
        linked = score_event_for_lens(
            event,
            lens,
            profile={
                "preferred_domains": ["CORP"],
                "unfamiliarity_hop": 1,
                "read_scope": "all",
                "concept_hops": [{"event_id": "evt-next", "hop": 1, "title": "삼성전자 수주", "summary": "반도체"}],
            },
        )
        self.assertGreater(linked["maxsim"], 0.0)
        unread = score_event_for_lens(
            {**event, "event_id": "evt-unread"},
            lens,
            profile={"read_scope": "frontier", "frontier_event_ids": ["evt-other"], "unfamiliarity_hop": 0},
        )
        self.assertFalse(unread["kept"])
        neighbor = score_event_for_lens(
            {**event, "event_id": "evt-other"},
            lens,
            profile={"read_scope": "frontier", "frontier_event_ids": ["evt-other"], "unfamiliarity_hop": 0},
        )
        self.assertTrue(neighbor["kept"])
        clear_term_cache()
        calls = {"n": 0}

        def fetcher(url, timeout=0, headers=None):
            del timeout, headers
            calls["n"] += 1
            return _wiki_fetcher(url)

        first = lookup_term("반도체", offline=False, fetcher=fetcher)
        second = lookup_term("  반도체  ", offline=False, fetcher=fetcher)
        self.assertEqual(calls["n"], 1)
        self.assertFalse(first["offline"])
        self.assertEqual(first["extract"], second["extract"])
        self.assertEqual([item["term"] for item in first["next"]], ["집적회로", "웨이퍼"])
        self.assertNotIn("공급망", {item["term"] for item in first["next"]})

    def test_http_contracts_and_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            service = MangrooService(db_path=root / "api.sqlite3", lenses_dir=DEFAULT_LENSES_DIR, memory_dir=root / "memory")
            service.ledger.ingest_document(_doc(), ingested_at="2026-12-20T00:00:00Z")
            server = create_stdlib_server(service, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"

            def req(method: str, path: str, body: dict | None = None) -> dict:
                data = json.dumps(body).encode("utf-8") if body is not None else None
                request = urllib.request.Request(base + path, data=data, method=method)
                with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SEC) as response:
                    return json.loads(response.read().decode("utf-8"))

            try:
                brief = req("GET", "/api/briefing")
                self.assertEqual(brief["lens"]["lens_id"], "semi_sales")
                self.assertIn("facets", brief["items"][0])
                self.assertIsInstance(brief["items"][0]["facets"]["domain"], list)
                filtered = req("GET", "/api/briefing?domain=SOC&desk=SOC.HLTH&geo=JP")
                self.assertEqual(filtered["count"], 0)
                facets = req("GET", "/api/facets")
                self.assertIn("taxonomy", facets)
                self.assertIn("counts", facets)
                self.assertIn("CORP", facets["counts"]["domain"])
                clear_term_cache()
                wiki_module.term_fetcher = _wiki_fetcher
                wiki = req("GET", "/api/wiki/" + urllib.parse.quote("반도체"))
                self.assertEqual(wiki["status"], "ok")
                self.assertFalse(wiki["offline"])
                self.assertIn("집적회로", wiki["extract"])
                profile = req("POST", "/api/profile", {"op_id": "http-1", "mood": "linen"})
                self.assertEqual(profile["profile"]["mood"], "linen")
                again = req("POST", "/api/profile", {"op_id": "http-1", "mood": "linen"})
                self.assertTrue(again["idempotent_replay"])
                reset = req("DELETE", "/api/profile?op_id=http-reset")
                self.assertEqual(reset["profile"]["mood"], "paper")
                with service.ledger.conn:
                    service.ledger.conn.execute("UPDATE event_revisions SET summary=?", ("risk-based review",))
                snapshot = build_snapshot(service, max_events=5, live_only=False)
                self.assertEqual(snapshot["events"][0]["revisions"][0]["summary"], "")
                self.assertIn("snapshot_sha256", snapshot)
                self.assertEqual(len(snapshot["snapshot_sha256"]), 64)
                self.assertEqual(snapshot["taxonomy_version"], load_taxonomy()["version"])
                self.assertEqual(snapshot["event_count"], len(snapshot["events"]))
                counted: dict[str, int] = {}
                for item in snapshot["briefing"]["items"]:
                    for field in ("event_id", "doc_id", "source", "title", "valid_at", "brief", "extract", "facets"):
                        self.assertIn(field, item)
                    for code in item["facets"]["domain"]:
                        counted[code] = counted.get(code, 0) + 1
                self.assertEqual(snapshot["domain_counts"], counted)
                self.assertNotIn("profile", snapshot)
                broken = dict(snapshot)
                broken["domain_counts"] = {}
                with self.assertRaises(RuntimeError):
                    write_snapshot(broken, root / "broken.json")
                blob = json.dumps(snapshot, ensure_ascii=False)
                self.assertNotIn("reader_profile", blob)
                dest = root / "live_snapshot.json"
                write_snapshot(snapshot, dest)
                parsed = json.loads(dest.read_text(encoding="utf-8"))
                body = {key: value for key, value in parsed.items() if key != "snapshot_sha256"}
                digest = hashlib.sha256(
                    json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest()
                self.assertEqual(parsed["snapshot_sha256"], digest)
                self.assertIsInstance(parsed["briefing"]["items"][0]["facets"]["domain"], list)
            finally:
                wiki_module.term_fetcher = None
                clear_term_cache()
                server.shutdown()
                server.server_close()
                service.close()


if __name__ == "__main__":
    unittest.main()
