"""Unified extraction contract: T1 filings, balanced debate, T4 rumors, cache, export."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService  # noqa: E402
from mangroo.config import DEFAULT_DB_PATH, DEFAULT_LENSES_DIR  # noqa: E402
from mangroo.engine.lens_runner import (  # noqa: E402
    EXTRACT_PROMPT_DELTA,
    ModelNeutralAdapter,
    estimate_tokens,
    lens_cache_hash,
    load_lens,
)
from mangroo.engine.lens_runner import safe_fetch_bytes as live_fetch  # noqa: E402
from mangroo.engine import lens_runner  # noqa: E402
from mangroo.models import extract_unified, extract_valid, project_public_extract, resolve_extract  # noqa: E402
from mangroo.storage.ledger import BiTemporalLedger  # noqa: E402
from mangroo.storage.shadow_decay import (  # noqa: E402
    HALF_LIFE_DAYS,
    apply_shadow_hibernation,
    compute_strength,
)

DART_TEXT = "한빛반도체는 투자금액 1,200억원을 공시한다. 이사회가 승인하였다. 접수번호 20261218000111."
DEBATE_TEXT = "일부는 지지하고 호재라 하고 일부는 반대하고 악재라 한다."
RUMOR_TEXT = "카더라 소문인데 가즈아 떡상 FOMO. 지지와 반대가 동시에 있다."
POSITIVE_TEXT = "시장은 호재라며 지지한다."
NEGATIVE_TEXT = "시장은 악재라며 반대한다."
EXTRACT_KEYS = {
    "provenance_hops",
    "stance_gate",
    "stance_polarity",
    "neutral_bucket",
    "framing_axis",
    "hidden_premise",
    "stakeholders",
    "omissions",
    "half_life",
    "polarity_x",
    "intensity_y",
    "pragmatic_warning",
}


def _doc(doc_id: str, source: str, event_id: str, title: str, text: str, *, rcept: str | None = None) -> dict:
    return {
        "doc_id": doc_id,
        "source": source,
        "external_id": doc_id,
        "rcept_no": rcept,
        "event_id": event_id,
        "event_seq": "1",
        "title": title,
        "summary": text,
        "raw_text": text + " EVIDENCE_NOT_FOR_EXPORT",
        "url": "https://example.com/" + doc_id,
        "is_correction": False,
        "published_at": "2026-12-18T00:00:00Z",
        "facts": {},
        "meta": {},
    }


class UnifiedExtractContract(unittest.TestCase):
    def test_prompt_increment_stays_under_120_tokens(self) -> None:
        self.assertLess(estimate_tokens(EXTRACT_PROMPT_DELTA), 120)

    def test_dart_t1_is_primary_fact_and_ignores_invented_model_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "t1.sqlite3")
            try:
                doc = _doc(
                    "dart-t1",
                    "dart",
                    "dart:t1",
                    "한빛반도체 신규시설투자",
                    DART_TEXT,
                    rcept="20261218000111",
                )
                ledger.ingest_document(doc, ingested_at="2026-12-18T01:00:00Z")
                event = ledger.get_event("dart:t1")
                assert event is not None
                stored = event["meta"]["extract"]
                revision = ledger.get_event_history("dart:t1")[0]["meta"]["extract"]
                canonical = json.loads(
                    ledger.conn.execute(
                        "SELECT meta_json FROM canonical_docs WHERE doc_id = ?",
                        ("dart-t1",),
                    ).fetchone()["meta_json"]
                )["extract"]
                for row in (stored, revision, canonical):
                    self.assertEqual(row["provenance_hops"], 0)
                    self.assertEqual(row["stance_gate"], "factual_only")
                    self.assertEqual(row["stance_polarity"], "none")
                    self.assertEqual(row["neutral_bucket"], "primary_fact")
                    self.assertEqual(row["framing_axis"], "economic")
                    self.assertEqual(row["half_life"], "years")
                    self.assertEqual(row["hidden_premise"], "")
                    self.assertEqual(row["stakeholders"]["gain"], [])
                    self.assertEqual(row["stakeholders"]["risk"], [])
                    self.assertEqual(row["stakeholders"]["decision_maker"], ["이사회"])
                    self.assertEqual(row["omissions"], [])
                    self.assertEqual(row["polarity_x"], 0)
                    self.assertEqual(row["pragmatic_warning"], "")

                self.assertAlmostEqual(
                    compute_strength(HALF_LIFE_DAYS["years"], half_life=stored["half_life"]),
                    0.5,
                    places=4,
                )
                self.assertLess(compute_strength(5, kind="ongoing"), compute_strength(5, kind="event"))
                self.assertEqual(
                    compute_strength(5, kind="ongoing"),
                    compute_strength(5, kind="ongoing", half_life=None),
                )
                self.assertLess(
                    compute_strength(3, half_life="hours"),
                    compute_strength(3, half_life="years"),
                )

                ledger.conn.execute("UPDATE events_current SET meta_json = '{}' WHERE event_id = ?", ("dart:t1",))
                ledger.conn.execute("UPDATE event_revisions SET meta_json = '{}' WHERE event_id = ?", ("dart:t1",))
                ledger.conn.execute("UPDATE canonical_docs SET meta_json = '{}' WHERE event_id = ?", ("dart:t1",))
                bare = ledger.get_event("dart:t1")
                assert bare is not None
                self.assertNotIn("extract", bare["meta"])
                fallback = resolve_extract(bare)
                self.assertEqual(fallback["provenance_hops"], 0)
                self.assertEqual(fallback["stance_gate"], "factual_only")

                adapter = ModelNeutralAdapter(ledger, api_key="test-key", api_base="https://example.invalid/v1")
                lens = load_lens("semi_sales", lenses_dir=DEFAULT_LENSES_DIR)
                calls = {"n": 0}
                invented = {
                    "brief": "모델 요약",
                    "hidden_premise": "이사회가 승인하였다",
                    "stakeholders": {"gain": "한빛반도체", "risk": "투자금액", "decision_maker": "이사회"},
                    "stance_gate": "has_stance",
                    "stance_polarity": "support",
                }

                def fake_fetch(url: str, **kwargs: object) -> bytes:
                    calls["n"] += 1
                    body = {"choices": [{"message": {"content": json.dumps(invented, ensure_ascii=False)}}]}
                    return json.dumps(body).encode("utf-8")

                original = lens_runner.safe_fetch_bytes
                lens_runner.safe_fetch_bytes = fake_fetch
                try:
                    brief = adapter.summarize_event(bare, lens, day_key="2026-12-22")
                finally:
                    lens_runner.safe_fetch_bytes = original
                self.assertEqual(calls["n"], 1)
                self.assertEqual(brief["brief"], "모델 요약")
                self.assertEqual(brief["extract"]["stance_gate"], "factual_only")
                self.assertEqual(brief["extract"]["stance_polarity"], "none")
                self.assertEqual(brief["extract"]["hidden_premise"], "")
                self.assertEqual(brief["extract"]["stakeholders"]["gain"], [])
            finally:
                ledger.close()

    def test_source_gate_arrays_validation_projection_and_decay(self) -> None:
        risk_probe = extract_unified("시장 리스크는 높다", source="rss")
        self.assertEqual(risk_probe["stakeholders"]["risk"], [])
        named = extract_unified("리스크 주체는 한빛반도체", source="rss")
        self.assertEqual(named["stakeholders"]["risk"], ["한빛반도체"])

        quoted = extract_unified("공시 원문에 주주 반대 의견이 적혀 있다. 투자금액 10억원.", source="dart")
        self.assertEqual(quoted["provenance_hops"], 0)
        self.assertEqual(quoted["stance_gate"], "factual_only")
        self.assertEqual(quoted["stance_polarity"], "none")
        self.assertEqual(quoted["neutral_bucket"], "primary_fact")
        self.assertEqual(quoted["polarity_x"], 0)

        factcheck = "팩트체크 결과 온라인 소문은 사실이 아니다."
        checked = extract_unified(factcheck, source="rss")
        self.assertEqual(checked["provenance_hops"], 2)
        self.assertEqual(checked["pragmatic_warning"], "")
        self.assertNotEqual(checked["stance_gate"], "noise")
        self.assertEqual(extract_unified("실적 설명회", source="ir")["provenance_hops"], 1)
        self.assertEqual(extract_unified(factcheck, source="news")["provenance_hops"], 2)

        with tempfile.TemporaryDirectory() as td:
            service = MangrooService(db_path=Path(td) / "xray.sqlite3")
            try:
                pasted = service.xray({"text": DART_TEXT, "source": "dart", "title": "DART 원문"})
                self.assertNotEqual(pasted["extract"]["provenance_hops"], 0)
                news = service.xray({"text": "산업부 정책을 보도했다.", "source": "dart"})
                self.assertEqual(news["extract"]["provenance_hops"], 2)
                self.assertEqual(news["extract"]["pragmatic_warning"], "")
                rumor = service.xray({"text": RUMOR_TEXT, "source": "dart"})
                self.assertEqual(rumor["extract"]["provenance_hops"], 3)
                self.assertEqual(rumor["extract"]["stance_gate"], "noise")
                self.assertTrue(rumor["extract"]["pragmatic_warning"])
            finally:
                service.close()

        sample = extract_unified(DART_TEXT, source="dart")
        poisoned = dict(sample)
        poisoned["polarity_x"] = float("nan")
        self.assertFalse(extract_valid(poisoned))
        mismatched = dict(sample)
        mismatched["neutral_bucket"] = "directional"
        self.assertFalse(extract_valid(mismatched))
        extra = dict(sample)
        extra["body_text"] = "ONLY_RAW_BODY"
        self.assertFalse(extract_valid(extra))

        stored = extract_unified("다만 ONLY_RAW_PREMISE 이다. 이사회가 승인하였다.", source="dart")
        self.assertIn("ONLY_RAW_PREMISE", stored["hidden_premise"])
        public = project_public_extract(stored, "투자금액 10억원을 공시한다.", source="dart", title="공시")
        self.assertNotIn("ONLY_RAW_PREMISE", json.dumps(public, ensure_ascii=False))
        self.assertNotIn("body_text", public)
        self.assertEqual(public["provenance_hops"], 0)
        self.assertEqual(public["stance_gate"], "factual_only")
        self.assertEqual(public["stakeholders"]["decision_maker"], [])

        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "fade.sqlite3")
            try:
                old = _doc("dart-old", "dart", "dart:old", "오래된 공시", DART_TEXT, rcept="20260101000001")
                old["published_at"] = "2026-01-01T00:00:00Z"
                ledger.ingest_document(old, ingested_at="2026-01-01T00:00:00Z")
                fresh = _doc("rumor-new", "rumor_xray", "rumor:new", "짧은 소문", RUMOR_TEXT)
                fresh["published_at"] = "2026-05-01T00:00:00Z"
                ledger.ingest_document(fresh, ingested_at="2026-05-01T00:00:00Z")
                hibernated = apply_shadow_hibernation(ledger, now_iso="2026-05-11T00:00:00Z")
                self.assertIn("dart:old", hibernated)
                self.assertNotIn("rumor:new", hibernated)
                shadow = ledger.get_event("dart:old")
                assert shadow is not None
                self.assertEqual(shadow["status"], "shadow")
                self.assertEqual(
                    shadow["meta"]["memory_strength"],
                    compute_strength(shadow["meta"]["idle_days"], kind="event", half_life="years"),
                )
                self.assertNotEqual(
                    shadow["meta"]["memory_strength"],
                    compute_strength(shadow["meta"]["idle_days"], kind="ongoing"),
                )
            finally:
                ledger.close()

    def test_balanced_debate_is_non_noise_zero_x_high_y(self) -> None:
        row = extract_unified(DEBATE_TEXT, source="rss", title="찬반 토론")
        self.assertEqual(row["stance_gate"], "has_stance")
        self.assertEqual(row["stance_polarity"], "mixed")
        self.assertEqual(row["neutral_bucket"], "contested_core")
        self.assertNotEqual(row["neutral_bucket"], "low_signal_noise")
        self.assertEqual(row["polarity_x"], 0)
        self.assertGreaterEqual(row["intensity_y"], 0.8)
        fact = extract_unified(DART_TEXT, source="dart", title="공시")
        noise = extract_unified(RUMOR_TEXT, source="rumor_xray", title="소문")
        self.assertNotEqual(
            (fact["neutral_bucket"], fact["intensity_y"]),
            (noise["neutral_bucket"], noise["intensity_y"]),
        )
        self.assertEqual(fact["polarity_x"], 0)
        self.assertEqual(noise["polarity_x"], 0)
        self.assertGreater(fact["intensity_y"], noise["intensity_y"])

    def test_t4_rumor_has_warning_omissions_and_skips_polarity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            service = MangrooService(db_path=Path(td) / "rumor.sqlite3")
            try:
                service.ledger.ingest_document(
                    _doc("rumor-1", "rumor_xray", "rumor:1", "커뮤니티 소문", RUMOR_TEXT),
                    ingested_at="2026-12-18T02:00:00Z",
                )
                xray = service.xray({"text": RUMOR_TEXT, "source": "rumor_xray", "title": "커뮤니티 소문"})
                extract = xray["extract"]
                self.assertEqual(set(EXTRACT_KEYS), set(extract))
                self.assertEqual(extract["provenance_hops"], 3)
                self.assertEqual(extract["stance_gate"], "noise")
                self.assertEqual(extract["stance_polarity"], "none")
                self.assertEqual(extract["neutral_bucket"], "low_signal_noise")
                self.assertEqual(extract["half_life"], "hours")
                self.assertTrue(extract["pragmatic_warning"])
                self.assertTrue(extract["omissions"])
                self.assertIn("1차 근거 문서 없음", extract["omissions"])
                self.assertEqual(xray["status"], "ok")
                self.assertIn("warnings", xray)
                self.assertTrue(xray["fenced"])
                self.assertIsInstance(xray["duplicate_pct"], int)
            finally:
                service.close()

    def test_positive_versus_negative_runs_only_after_the_gate(self) -> None:
        positive = extract_unified(POSITIVE_TEXT, source="rss")
        negative = extract_unified(NEGATIVE_TEXT, source="rss")
        factual = extract_unified(DART_TEXT, source="dart")
        gated = extract_unified(RUMOR_TEXT, source="rumor_xray")
        self.assertEqual(positive["stance_gate"], "has_stance")
        self.assertEqual(positive["stance_polarity"], "support")
        self.assertGreater(positive["polarity_x"], 0)
        self.assertEqual(negative["stance_gate"], "has_stance")
        self.assertEqual(negative["stance_polarity"], "oppose")
        self.assertLess(negative["polarity_x"], 0)
        self.assertEqual(factual["stance_polarity"], "none")
        self.assertEqual(gated["stance_gate"], "noise")
        self.assertEqual(gated["stance_polarity"], "none")
        self.assertIn("지지", RUMOR_TEXT)
        self.assertIn("반대", RUMOR_TEXT)

    def test_cache_and_parse_failure_do_not_call_the_provider_again(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger = BiTemporalLedger(Path(td) / "cache.sqlite3")
            try:
                adapter = ModelNeutralAdapter(ledger, api_key="test-key", api_base="https://example.invalid/v1")
                lens = load_lens("semi_sales", lenses_dir=DEFAULT_LENSES_DIR)
                event = {
                    "event_id": "evt-cache",
                    "rcept_no": "20261218000111",
                    "title": "캐시",
                    "summary": DART_TEXT,
                    "body_text": DART_TEXT,
                    "source": "dart",
                }
                calls = {"n": 0}

                def fake_fetch(url: str, **kwargs: object) -> bytes:
                    calls["n"] += 1
                    body = {"choices": [{"message": {"content": "한 줄 요약"}}]}
                    return json.dumps(body).encode("utf-8")

                original = lens_runner.safe_fetch_bytes
                lens_runner.safe_fetch_bytes = fake_fetch
                try:
                    first = adapter.summarize_event(event, lens, day_key="2026-12-22")
                    second = adapter.summarize_event(event, lens, day_key="2026-12-22")
                    broken = {
                        "event_id": "evt-broken",
                        "rcept_no": "20261218000112",
                        "title": "깨진 JSON",
                        "summary": DART_TEXT,
                        "body_text": DART_TEXT,
                        "source": "dart",
                    }

                    def bad_fetch(url: str, **kwargs: object) -> bytes:
                        calls["n"] += 1
                        body = {"choices": [{"message": {"content": "{not-json"}}]}
                        return json.dumps(body).encode("utf-8")

                    lens_runner.safe_fetch_bytes = bad_fetch
                    failed = adapter.summarize_event(broken, lens, day_key="2026-12-22")
                finally:
                    lens_runner.safe_fetch_bytes = original

                self.assertEqual(calls["n"], 2)
                self.assertEqual(first["brief"], "한 줄 요약")
                self.assertEqual(second["brief"], first["brief"])
                self.assertEqual(second["extract"]["provenance_hops"], 0)
                self.assertEqual(failed["brief"], "{not-json")
                self.assertEqual(failed["extract"]["stance_gate"], "factual_only")

                legacy_body = "옛 본문"
                legacy = {
                    "event_id": "evt-legacy",
                    "rcept_no": "20261218000113",
                    "title": "옛 캐시",
                    "summary": legacy_body,
                    "body_text": legacy_body,
                    "source": "dart",
                }
                digest = hashlib.sha256(legacy_body.encode("utf-8")).hexdigest()
                ledger.put_llm_cache(
                    "evt-legacy",
                    "20261218000113",
                    lens_cache_hash(lens),
                    digest,
                    {"mode": "live_llm", "degraded": False, "brief": "옛 요약", "reason": None},
                )
                lens_runner.safe_fetch_bytes = fake_fetch
                try:
                    before = calls["n"]
                    cached = adapter.summarize_event(legacy, lens, day_key="2026-12-22")
                finally:
                    lens_runner.safe_fetch_bytes = original
                self.assertEqual(calls["n"], before)
                self.assertEqual(cached["brief"], "옛 요약")
                self.assertEqual(cached["extract"]["provenance_hops"], 0)
                self.assertIs(live_fetch, lens_runner.safe_fetch_bytes)
            finally:
                ledger.close()

    def test_exporter_writes_fixture_db_without_provider_or_secret(self) -> None:
        self.assertTrue(str(DEFAULT_DB_PATH))
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "fixture.sqlite3"
            out_path = Path(td) / "live_snapshot.json"
            self.assertNotEqual(db_path.resolve(), Path(DEFAULT_DB_PATH).resolve())
            service = MangrooService(db_path=db_path)
            try:
                service.ledger.ingest_document(
                    _doc("dart-t1", "dart", "dart:t1", "한빛반도체 신규시설투자", DART_TEXT, rcept="20261218000111"),
                    ingested_at="2026-12-18T01:00:00Z",
                )
                service.ledger.ingest_document(
                    _doc("debate-1", "rss", "rss:debate", "찬반 토론", DEBATE_TEXT),
                    ingested_at="2026-12-18T03:00:00Z",
                )
                service.ledger.ingest_document(
                    _doc("rumor-1", "rumor_xray", "rumor:1", "커뮤니티 소문", RUMOR_TEXT),
                    ingested_at="2026-12-18T02:00:00Z",
                )
            finally:
                service.close()

            env = os.environ.copy()
            env["LLM_API_KEY"] = "offline-test-sentinel"
            env["LLM_API_BASE"] = "http://127.0.0.1:9"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(APP_ROOT / "scripts" / "export_snapshot.py"),
                    "--db",
                    str(db_path),
                    "--out",
                    str(out_path),
                ],
                cwd=APP_ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = out_path.read_text(encoding="utf-8")
            payload = json.loads(text)
            self.assertNotIn("EVIDENCE_NOT_FOR_EXPORT", json.dumps(payload["briefing"], ensure_ascii=False))
            self.assertNotIn("EVIDENCE_NOT_FOR_EXPORT", json.dumps(payload["stances"], ensure_ascii=False))
            self.assertNotIn("sk-", text)
            self.assertNotIn("\"body_text\"", text)
            self.assertNotIn("fenced_body", text)
            self.assertNotIn("/" + "Users/", text)
            self.assertEqual(payload["event_count"], 3)
            self.assertIn("dossiers", payload)
            self.assertIn("reading", payload)
            self.assertIn("traces", payload)
            labels = {"긍정·호재", "우려·반대", "중립·공시"}
            self.assertEqual(set(payload["stances"]["counts"]), labels)
            for row in payload["stances"]["items"]:
                self.assertIn(row["label"], labels)
                self.assertEqual(set(EXTRACT_KEYS), set(row["extract"]))
            by_id = {item["event_id"]: item for item in payload["briefing"]["items"]}
            self.assertEqual(by_id["dart:t1"]["extract"]["provenance_hops"], 0)
            self.assertEqual(by_id["dart:t1"]["extract"]["half_life"], "years")
            self.assertEqual(by_id["rss:debate"]["extract"]["stance_polarity"], "mixed")
            self.assertEqual(by_id["rss:debate"]["extract"]["polarity_x"], 0)
            self.assertGreaterEqual(by_id["rss:debate"]["extract"]["intensity_y"], 0.8)
            self.assertEqual(by_id["rumor:1"]["extract"]["pragmatic_warning"] != "", True)
            self.assertTrue(by_id["rumor:1"]["extract"]["omissions"])
            for item in payload["briefing"]["items"]:
                self.assertIn("brief", item)
                self.assertIn("source", item)
                self.assertIn("title", item)
                self.assertEqual(set(EXTRACT_KEYS), set(item["extract"]))

            service = MangrooService(db_path=db_path)
            try:
                with mock.patch("mangroo.engine.lens_runner.safe_fetch_bytes", side_effect=AssertionError("provider")):
                    spec = importlib.util.spec_from_file_location(
                        "export_snapshot_under_test",
                        APP_ROOT / "scripts" / "export_snapshot.py",
                    )
                    assert spec is not None and spec.loader is not None
                    exporter = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(exporter)
                    again = exporter.build_snapshot(service)
                self.assertEqual(again["briefing"]["items"][0]["extract"]["half_life"] in {"hours", "weeks", "months", "years"}, True)
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
