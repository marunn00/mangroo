"""Universal article card: three parts, local cache, and public samples."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
for folder in (SRC_DIR, SCRIPTS):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))


from export_snapshot import build_snapshot, write_snapshot  # noqa: E402
from mangroo.api.server import MangrooService, create_app, create_stdlib_server  # noqa: E402
from mangroo.engine.article_analyzer import analyze_article, parse_explicit_dates, sample_analyses, sample_inputs  # noqa: E402
from mangroo.ports.getme_text import trim  # noqa: E402
from mangroo.security import sanitize_untrusted_text  # noqa: E402
from mangroo.storage.analysis_store import AnalysisStore  # noqa: E402
from mangroo.storage.chunker import chunk_document  # noqa: E402


def _doc(event_id: str, doc_id: str, title: str, body: str, *, correction: bool = False, seq: str = "1") -> dict:
    return {
        "doc_id": doc_id,
        "source": "dart",
        "external_id": doc_id,
        "rcept_no": doc_id,
        "event_id": event_id,
        "event_seq": seq,
        "title": title,
        "summary": title,
        "raw_text": body,
        "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcept_no={doc_id}",
        "is_correction": correction,
        "published_at": "2024-03-20T09:00:00Z" if correction else "2024-03-15T09:00:00Z",
        "facts": {},
    }


class ArticlePackTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("mangroo.engine.article_analyzer.search_wikipedia_live", return_value=[]))

    def test_dates_keep_partial_precision_and_sentences(self) -> None:
        text = "2024년 3월과 2024-03-15과 2024.3.5과 2024년 2분기와 2024년 상반기와 2024년만 있다."
        rows = parse_explicit_dates(text)
        found = {row["precision"]: row for row in rows}
        whens = {row["when"] for row in rows}
        self.assertEqual(found["month"]["when"], "2024-03")
        self.assertNotIn("2024-03-01", whens)
        self.assertIn("2024-03-15", whens)
        self.assertIn("2024-03-05", whens)
        self.assertEqual(found["quarter"]["when"], "2024-Q2")
        self.assertEqual(found["half"]["when"], "2024-H1")
        self.assertEqual(found["year"]["when"], "2024")
        card = analyze_article(text="2024년 1월 2일 첫 문장이다. 2024년 3월 둘째 문장이다.")
        order = [row["when"] for row in card["chronology"] if row["origin"] == "in_text"]
        self.assertEqual(order, sorted(order))
        self.assertTrue(all(row["sentence"] for row in card["chronology"]))

    def test_digest_uses_full_sanitized_text(self) -> None:
        tail = "꼬리표고유문장입니다. "
        body = ("앞부분 문장입니다. " * 500) + tail
        sanitized = sanitize_untrusted_text(body)
        card = analyze_article(text=body)
        self.assertEqual(card["content_sha256"], hashlib.sha256(sanitized.encode("utf-8")).hexdigest())
        shortened = trim(sanitized)
        self.assertNotEqual(shortened, sanitized)
        self.assertNotEqual(card["content_sha256"], hashlib.sha256(shortened.encode("utf-8")).hexdigest())
        self.assertNotIn(tail.strip(), json.dumps(card, ensure_ascii=False))

    def test_user_text_is_not_evidence_and_vector_span_must_match(self) -> None:
        lone = analyze_article(text="한빛반도체는 투자금액을 1,450억원으로 정정한다고 적혀 있다. 둘째 문장이다. 셋째 문장이다.")
        self.assertTrue(lone["claim_checks"])
        self.assertTrue(all(row["verdict"] == "UNVERIFIABLE" for row in lone["claim_checks"]))
        self.assertTrue(all(row["evidence_spans"] == [] for row in lone["claim_checks"]))

        quote = "원장에만 있는 확인 문장이다."
        parsed = chunk_document(f"앞 문장입니다. {quote} 꼬리", meta={
            "doc_id": "doc", "event_id": "evt", "source_id": "dart", "source_name": "공시",
            "source_url": "https://example.com/ok", "authority_tier": "T1",
            "published_at": "2024-03-15T09:00:00Z", "ingested_at": "2024-03-15T09:30:00Z",
            "facets": {"domain": ["CORP"]},
        })
        canonical = parsed["canonical"]
        proof = next(s["provenance"] for s in parsed["sentences"] if s["text"] == quote)

        class Store:
            def search(self, query: str, top_k: int = 5) -> list[dict]:
                del query, top_k
                return [
                    {
                        "sentence": quote,
                        "char_start": 0,
                        "char_end": len(quote),
                        "canonical": "서로 다른 본문",
                        "chunk_id": "bad",
                        "provenance": {"source_url": "https://example.com/bad"},
                    },
                    {
                        "sentence": quote,
                        "char_start": canonical.index(quote),
                        "char_end": canonical.index(quote) + len(quote),
                        "canonical": canonical,
                        "chunk_id": "doc:p0000",
                        "provenance": proof,
                    },
                ]

        class Service:
            vector_store = Store()

        user = f"{quote} 다른 설명 문장이다. 마지막 문장이다."
        card = analyze_article(text=user, service=Service())
        matched = card["claim_checks"][0]
        self.assertEqual(matched["verdict"], "VERIFIED")
        self.assertEqual(len(matched["evidence_spans"]), 1)
        span = matched["evidence_spans"][0]
        self.assertEqual(canonical[span["char_start"] : span["char_end"]], span["quote"])
        self.assertEqual(span["source_url"], "https://example.com/ok")
        denied = analyze_article(text=f"거짓 주장이다: {quote}", service=Service())
        self.assertEqual(denied["claim_checks"][0]["verdict"], "UNVERIFIABLE")

    def test_long_article_cannot_cite_itself(self):
        with tempfile.TemporaryDirectory() as td:
            service = MangrooService(db_path=Path(td) / "ledger.sqlite3")
            try:
                body = "한빛반도체는 투자금액을 공시했다. " + "투자 조건은 확정되지 않았다. " * 100
                service.ledger.ingest_document(_doc("evt-long", "long", "한빛반도체 투자", body),
                                               ingested_at="2024-03-15T09:30:00Z")
                result = service.analyze({"text":body})
                self.assertTrue(result["claim_checks"])
                self.assertTrue(all(c["verdict"] == "UNVERIFIABLE" for c in result["claim_checks"]))
            finally:
                service.close()

    def test_ledger_corroboration_conflict_and_correction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            service = MangrooService(db_path=Path(td) / "ledger.sqlite3", memory_dir=Path(td) / "memory")
            try:
                event_id = "evt-hanbit"
                service.ledger.ingest_document(
                    _doc(event_id, "d1", "한빛반도체 투자", "한빛반도체는 투자금액을 1,200억원으로 공시했다."),
                    ingested_at="2024-03-15T09:30:00Z",
                )
                service.ledger.ingest_document(
                    _doc(
                        event_id,
                        "d2",
                        "[기재정정]한빛반도체 투자",
                        "한빛반도체는 투자금액을 1,450억원으로 정정했다.",
                        correction=True,
                        seq="2",
                    ),
                    ingested_at="2024-03-20T09:30:00Z",
                )
                card = analyze_article(
                    text="보도에는 한빛반도체는 투자금액을 1,200억원으로 공시했다. 뒤 문장이다. 끝 문장이다.",
                    service=service,
                )
                first = card["claim_checks"][0]
                self.assertEqual(first["verdict"], "CONFLICT")
                self.assertTrue(first["evidence_spans"])
                self.assertTrue(any(row.get("label") == "[기재정정 Δ]" for row in card["chronology"]))
                self.assertNotIn("valid_at", json.dumps(card["chronology"], ensure_ascii=False))
                linked = card["related_reading"]["vault_related"]
                self.assertTrue(linked)
                self.assertTrue(linked[0]["mba_keywords"])
                self.assertTrue(all(item["url"].startswith("https://") for item in linked[0]["mba_keywords"]))
            finally:
                service.close()

    def test_related_slots_wiki_and_samples(self) -> None:
        with patch("mangroo.engine.storm_bridge.storm_ready", return_value=False):
            card = analyze_article(text=sample_inputs()[0]["text"])
        counters = card["related_reading"]["counter_perspectives"]
        self.assertEqual(len(counters), 4)
        self.assertTrue(all("한계 반론" in row["query"] for row in counters))
        self.assertTrue(all(row["search_slot"] and row["url"].startswith("https://www.google.com/search?") for row in counters))
        self.assertEqual(card["related_reading"]["storm_topic"]["storm_available"], False)
        wikis = card["related_reading"]["wiki_cards"]
        self.assertTrue(wikis)
        self.assertTrue(all(row["url"].startswith("https://") and row["offline"] for row in wikis))
        samples = sample_analyses()
        self.assertEqual([row["sample_id"] for row in samples], ["correction", "policy", "ai_hype"])
        again = sample_analyses()
        self.assertEqual(samples, again)
        for row in samples:
            self.assertIsNone(row["input"]["event_id"])
            self.assertTrue(row["analysis"]["input"]["paragraphs"])
            self.assertIn(len(row["analysis"]["claim_checks"]), range(1, 5))
            claims = [item["claim"] for item in row["analysis"]["claim_checks"]]
            self.assertEqual(len(claims), len(set(claims)))
            resubmitted = analyze_article(text=row["input"]["text"])
            self.assertEqual(resubmitted["content_sha256"], row["analysis"]["content_sha256"])

    def test_live_upgrade_preserves_notes_and_only_charges_once(self) -> None:
        text = "기업은 설비 투자를 내년에 두 배로 확대할 계획이다."
        answer = {"id": 0, "nuance_summary": "내년도 계획으로, 집행액이 확정됐다는 뜻은 아닙니다.",
                  "hidden_premise": "", "omissions": ["비교 기준 연도의 집행액"]}
        response = SimpleNamespace(error=None, text=json.dumps({"choices": [
            {"message": {"content": json.dumps({"claims": [answer]})}}
        ]}))
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"GEMINI_API_KEY": "test"}, clear=True), \
             patch("mangroo.engine.storm_bridge.post_json", return_value=response) as send:
            service = MangrooService(db_path=Path(temp) / "ledger.sqlite3")
            try:
                offline = service.analyze({"text": text, "live": False})
                service.analyses.set_note(offline["content_sha256"], text, "비교 기준 확인", undo=False)
                send.assert_not_called()
                result = service.analyze({"text": text})
                self.assertEqual(result["model_status"], "ok")
                self.assertEqual(result["claim_checks"][0]["nuance_summary"], answer["nuance_summary"])
                self.assertEqual(result["claim_checks"][0]["hitl_note"], "비교 기준 확인")
                self.assertTrue(service.analyze({"text": text})["cached"])
                self.assertEqual(service.health()["llm_calls_used"], 1)
                send.assert_called_once()
            finally:
                service.close()

    def test_model_echo_is_not_a_premise(self) -> None:
        text = "정부는 다음 달부터 신청을 받는다고 발표했다."
        answer = {"id": 0, "nuance_summary": "접수일은 아직 미정입니다.", "hidden_premise": text, "omissions": []}
        response = SimpleNamespace(error=None, text=json.dumps({"choices": [
            {"message": {"content": json.dumps({"claims": [answer]})}}
        ]}))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}, clear=True), \
             patch("mangroo.engine.storm_bridge.post_json", return_value=response):
            service = MangrooService(db_path=":memory:")
            try:
                result = service.analyze({"text": text})
                self.assertEqual(result["model_status"], "invalid_response")
                self.assertEqual(result["claim_checks"][0]["hidden_premise"], "")
                self.assertNotEqual(result["claim_checks"][0]["nuance_summary"], answer["nuance_summary"])
            finally:
                service.close()

    def test_cache_notes_and_restart_are_fast(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = AnalysisStore(root / "analyses.sqlite3", root / "analyses")
            text = "캐시 확인 문장입니다. 둘째 문장입니다. 셋째 문장입니다."
            try:
                first = analyze_article(text=text, store=store)
                self.assertFalse(first["cached"])
                started = time.perf_counter()
                second = analyze_article(text=text, store=store)
                self.assertLess(time.perf_counter() - started, 0.01)
                self.assertTrue(second["cached"])
                self.assertEqual(second["content_sha256"], first["content_sha256"])
                claim = first["claim_checks"][0]["claim"]
                noted = store.set_note(first["content_sha256"], claim, "다시 볼 것", undo=False)
                self.assertEqual(noted["claim_checks"][0]["hitl_note"], "다시 볼 것")
                self.assertTrue((root / "analyses" / f"{first['slug']}.md").is_file())
                self.assertFalse(list((root / "analyses").glob("*.tmp")))
            finally:
                store.close()
            reopened = AnalysisStore(root / "analyses.sqlite3", root / "analyses")
            try:
                self.assertEqual(reopened.journal_mode(), "wal")
                kept = reopened.get(first["content_sha256"])
                assert kept is not None
                self.assertEqual(kept["claim_checks"][0]["hitl_note"], "다시 볼 것")
                reopened.set_note(first["content_sha256"], claim, "수정한 메모", undo=False)
                restored = reopened.set_note(first["content_sha256"], claim, "", undo=True)
                self.assertEqual(restored["claim_checks"][0]["hitl_note"], "다시 볼 것")
                self.assertIn("다시 볼 것", (root / "analyses" / f"{first['slug']}.md").read_text())
                reopened.set_note(first["content_sha256"], claim, "", undo=False, clear=True)
                reopened.set_note(first["content_sha256"], claim, "새 메모", undo=False)
                cleared = reopened.set_note(first["content_sha256"], claim, "", undo=True)
                self.assertEqual(cleared["claim_checks"][0]["hitl_note"], "")
            finally:
                reopened.close()

    def test_http_both_stacks_are_local_and_snapshot_hides_notes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            service = MangrooService(db_path=root / "api.sqlite3", memory_dir=root / "memory")
            text = "로컬 분석 문장입니다. 둘째 로컬 문장입니다. 셋째 로컬 문장입니다."
            try:
                server = create_stdlib_server(service, host="127.0.0.1", port=0)
                port = server.server_address[1]
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{port}"

                def ask(method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict, str]:
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    merged = {"Content-Type": "application/json"}
                    if headers:
                        merged.update(headers)
                    request = urllib.request.Request(base + path, data=data, method=method, headers=merged)
                    try:
                        with urllib.request.urlopen(request, timeout=5) as response:
                            raw = response.read().decode("utf-8")
                            return response.status, json.loads(raw), response.headers.get("Cache-Control", "")
                    except urllib.error.HTTPError as exc:
                        with exc:
                            raw = exc.read().decode("utf-8")
                            return exc.code, json.loads(raw), exc.headers.get("Cache-Control", "")

                blocked, _payload, _cache = ask("POST", "/api/analyze", {"text": text}, {"Origin": "http://evil.example", "Host": f"127.0.0.1:{port}"})
                self.assertEqual(blocked, 403)
                status, card, cache = ask("POST", "/api/analyze", {"text": text})
                self.assertEqual(status, 200, card)
                self.assertEqual(cache, "no-store")
                self.assertNotIn("body_text", card)
                claim = card["claim_checks"][0]["claim"]
                saved, noted, _cache = ask(
                    "POST",
                    "/api/analyze/note",
                    {"content_sha256": card["content_sha256"], "claim": claim, "note": "개인 메모", "op": "save"},
                )
                self.assertEqual(saved, 200, noted)
                self.assertEqual(noted["hitl_note"], "개인 메모")
                listed, rows, _cache = ask("GET", "/api/analyses")
                self.assertEqual(listed, 200)
                self.assertEqual(rows["items"][0]["claims"][0]["hitl_note"], "개인 메모")

                before = service.analyses.conn.execute("SELECT COUNT(*) FROM analyzed_articles").fetchone()[0]
                snapshot = build_snapshot(service, max_events=5)
                after = service.analyses.conn.execute("SELECT COUNT(*) FROM analyzed_articles").fetchone()[0]
                self.assertEqual(before, after)
                blob = json.dumps(snapshot, ensure_ascii=False)
                self.assertNotIn("개인 메모", blob)
                self.assertEqual([row["sample_id"] for row in snapshot["sample_analyses"]], ["correction", "policy", "ai_hype"])
                body = {key: value for key, value in snapshot.items() if key != "snapshot_sha256"}
                digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                self.assertEqual(snapshot["snapshot_sha256"], digest)
                dest = root / "snap.json"
                write_snapshot(snapshot, dest)
                self.assertTrue(dest.is_file())

                api = create_app(service)
                if api is service:
                    return
                from fastapi.testclient import TestClient
                app = TestClient(api, client=("127.0.0.1", 50000))
                denied = app.post("/api/analyze", json={"text": text}, headers={"Origin": "http://evil.example", "Host": "127.0.0.1"})
                self.assertEqual(denied.status_code, 403)
                allowed = app.post("/api/analyze", json={"text": text}, headers={"Host": "127.0.0.1"})
                self.assertEqual(allowed.status_code, 200, allowed.text)
                self.assertEqual(allowed.headers.get("cache-control"), "no-store")
                undone = app.post(
                    "/api/analyze/note",
                    json={"content_sha256": card["content_sha256"], "claim": claim, "op": "undo"},
                    headers={"Host": "127.0.0.1"},
                )
                self.assertEqual(undone.status_code, 200, undone.text)
                self.assertEqual(undone.json()["hitl_note"], "")
            finally:
                server.shutdown()
                server.server_close()
                service.close()

    def test_url_fallback_stays_inside_policy(self) -> None:
        calls: list[str] = []

        def fetcher(url: str, timeout: float = 5, headers: dict | None = None) -> bytes:
            del timeout, headers
            calls.append(url)
            if "r.jina.ai" in url:
                return ("본문 " * 40).encode()
            return b"<html><body><p>short</p></body></html>"

        card = analyze_article(url="https://example.com/story", live=True, fetcher=fetcher)
        self.assertTrue(any("r.jina.ai" in url for url in calls))
        self.assertGreaterEqual(len(card["claim_checks"][0]["claim"]), 8)
        calls.clear()

        def long_fetcher(url: str, timeout: float = 5, headers: dict | None = None) -> bytes:
            del timeout, headers
            calls.append(url)
            paragraph = "<p>" + ("충분한 본문 문장입니다. " * 20) + "</p>"
            return f"<html><body>{paragraph}</body></html>".encode()

        analyze_article(url="https://example.com/long", live=True, fetcher=long_fetcher)
        self.assertFalse(any("r.jina.ai" in url for url in calls))
        with self.assertRaises(Exception):
            analyze_article(url="http://127.0.0.1/secret", live=True, fetcher=fetcher)
        with self.assertRaises(Exception):
            analyze_article(url="https://news.naver.com/article/1", live=True, fetcher=fetcher)


if __name__ == "__main__":
    unittest.main()
