"""STORM dossiers, the article hook, snapshot facts, and the stdlib MCP server."""

from __future__ import annotations

import json
import os
import sys
from urllib.parse import quote
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
for folder in (SRC_DIR, SCRIPTS):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from export_snapshot import build_snapshot  # noqa: E402
from mangroo.api.server import MangrooService, create_stdlib_server  # noqa: E402
from mangroo.engine.article_analyzer import analyze_article  # noqa: E402
from mangroo.engine.storm_bridge import backoff_call, generate, get_report  # noqa: E402
from mangroo.mcp_server import dispatch, tool_names  # noqa: E402
from mangroo.ports import getme_core  # noqa: E402
from mangroo.storage.chunker import validate_provenance  # noqa: E402


def _doc(event_id: str, doc_id: str, title: str, body: str, *, source: str = "rss", url: str, seq: str = "1",
         correction: bool = False, mode: str = "live", when: str = "2024-06-01T00:00:00Z") -> dict:
    return {
        "doc_id": doc_id,
        "source": source,
        "external_id": doc_id,
        "rcept_no": doc_id,
        "event_id": event_id,
        "event_seq": seq,
        "title": title,
        "summary": title,
        "raw_text": body,
        "url": url,
        "is_correction": correction,
        "published_at": when,
        "facts": {"subject": title, "amount": "1,200억원"},
        "meta": {
            "collection_mode": mode,
            "authority_tier": "T1" if source == "dart" else "T3",
            "source_id": source,
            "source_name": "공개원문",
            "facets": {"domain": ["CORP"]},
        },
    }


class StormPackTests(unittest.TestCase):
    def test_quota_exhaustion_preserves_storm_dossier(self):
        from mangroo.engine import storm_bridge as bridge

        service = MangrooService(db_path=":memory:")
        self.addCleanup(service.close)
        cached = {"mode": "storm", "status": "ready", "topic": "그록", "citations": []}
        with patch.object(bridge, "storm_ready", return_value=True), \
             patch.object(bridge, "get_report", return_value=cached), \
             patch.object(bridge, "budget", return_value={"used": bridge.DAILY_CAP}), \
             patch.object(bridge, "_hybrid_evidence") as retrieve, \
             patch.object(bridge, "_persist") as persist:
            result = generate(service, "그록", refresh=True)
        self.assertEqual((result["status"], result["model_status"]), ("cached", "quota"))
        retrieve.assert_not_called()
        persist.assert_not_called()

    def test_storm_maps_runner_urls_without_verifying_paraphrases(self):
        from mangroo.engine import storm_bridge as bridge

        url = "https://example.com/elon-musk-grok"
        self.assertFalse(bridge._private(url))
        self.assertTrue(bridge._private("Authorization: sk-" + "x" * 32))
        evidence = [{"source_url": "https://example.com/seed"}]
        rm = bridge.MangrooHybridRM(evidence)
        rm._query_cache["query"] = [{"source_url": url, "quote": "실제\n인용문입니다."}]
        article = bridge._map_storm_sources("추정한 내용입니다.[2]", {url: 2}, rm, evidence)
        self.assertEqual(evidence[0]["source_url"], url)
        self.assertEqual(article, "추정한 내용입니다.[1]")
        citations = [{"id": 1, **evidence[0]}]
        sections = bridge._ground_storm(article, citations)
        self.assertIn("UNVERIFIABLE", sections[0]["text"])
        self.assertEqual(bridge._match_rate(sections, citations), (1, 3))

    def test_getme_core_keeps_the_port_calls(self) -> None:
        self.assertEqual(getme_core.words("태양광 발전은"), ["태양광", "발전"])
        self.assertIn("한계", getme_core.counter_query("태양광"))
        self.assertEqual(getme_core.map_verdict("사실", [0]), "VERIFIED")
        self.assertTrue(callable(getme_core.profile))

    def test_backoff_tries_twice_then_groq(self) -> None:
        calls = {"n": 0}

        def boom():
            calls["n"] += 1
            exc = RuntimeError("429")
            exc.status_code = 429
            raise exc

        slept = []
        result = backoff_call(boom, fallback=lambda: "groq-ok", sleeper=slept.append, groq_key="present")
        self.assertEqual(result, "groq-ok")
        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(slept), 2)
        self.assertLess(slept[0], slept[1])

    def test_tier0_quotes_files_and_stale_amendment(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            service = MangrooService(db_path=root / "ledger.sqlite3", memory_dir=root / "memory")
            quote = "한빛반도체는 투자금액을 1,200억원으로 공시했다."
            tail = "이 꼬리는 보고서에 그대로 실리면 안 된다. " * 30
            body = f"{quote} 다만 이사회 의결이 조건이다. {tail}"
            try:
                service.ledger.ingest_document(
                    _doc("evt-live", "d1", "한빛반도체 공시", body, source="dart",
                         url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=d1"),
                    ingested_at="2024-06-01T01:00:00Z",
                )
                with patch("mangroo.engine.storm_bridge.storm_ready", return_value=False):
                    report = generate(service, "한빛반도체 공시", event_id="evt-live")
                self.assertEqual(report["mode"], "tier0")
                self.assertEqual(len(report["personas"]), 3)
                self.assertTrue(report["citations"])
                self.assertIn(quote, report["citations"][0]["quote"])
                self.assertIn(report["citations"][0]["quote"], body)
                validate_provenance(report["citations"][0]["provenance"], body)
                self.assertTrue(any("UNVERIFIABLE" in persona["answer"] for persona in report["personas"]))
                self.assertNotIn(tail.strip(), report["markdown"])
                self.assertGreaterEqual(report["cams_match_rate"], 0)
                self.assertLessEqual(report["cams_match_rate"], 1)
                folder = root / "memory" / "dossiers" / report["slug"]
                self.assertEqual(sorted(path.name for path in folder.iterdir()), [
                    "article.md", "citations.json", "conversation.json", "outline.txt", "report.json",
                ])
                self.assertEqual(service.ledger.conn.execute("SELECT 1").fetchone()[0], 1)
                import sqlite3
                cache = sqlite3.connect(root / "memory" / "storm_cache.sqlite")
                try:
                    self.assertEqual(cache.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
                finally:
                    cache.close()
                service.ledger.ingest_document(
                    _doc("evt-live", "d2", "한빛반도체 공시", "한빛반도체는 투자금액을 1,450억원으로 정정했다.",
                         source="dart", url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=d1",
                         seq="2", correction=True, when="2024-06-02T00:00:00Z"),
                    ingested_at="2024-06-02T01:00:00Z",
                )
                cached = get_report(service, report["slug"])
                self.assertIsNotNone(cached)
                self.assertEqual(cached["status"], "STALE_AMENDMENT_AVAILABLE")
                listed = service.list_storm()
                self.assertEqual(listed["budget"]["cap"], 40)
                self.assertEqual(listed["items"][0]["status"], "STALE_AMENDMENT_AVAILABLE")
            finally:
                service.close()

    def test_stdlib_storm_and_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            service = MangrooService(db_path=root / "ledger.sqlite3", memory_dir=root / "memory")
            try:
                service.ledger.ingest_document(
                    _doc("evt-api", "api", "공개 공시", "공개 공시는 원장에 한 문장으로 남았다. 둘째 문장이다. 셋째 문장이다.",
                         source="dart", url="https://example.com/filing"),
                    ingested_at="2024-06-01T01:00:00Z",
                )
                server = create_stdlib_server(service, host="127.0.0.1", port=0)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{server.server_address[1]}"

                def ask(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    request = urllib.request.Request(base + path, data=data, method=method)
                    with urllib.request.urlopen(request, timeout=5) as response:
                        return response.status, json.loads(response.read().decode("utf-8"))

                with patch("mangroo.engine.storm_bridge.storm_ready", return_value=False):
                    status, created = ask("POST", "/api/storm", {"topic": "공개 공시", "event_id": "evt-api"})
                self.assertEqual(status, 200)
                self.assertIn("dossier", created)
                slug = created["dossier"]["slug"]
                status, one = ask("GET", "/api/storm/" + quote(slug))
                self.assertEqual(one["dossier"]["topic"], "공개 공시")
                status, listing = ask("GET", "/api/storm")
                self.assertEqual(listing["items"][0]["slug"], slug)
                self.assertIn("used", listing["budget"])
                self.assertEqual(tool_names(), [
                    "briefing", "analyze_article", "storm_list", "storm_get", "storm_generate", "wiki_term",
                ])
                self.assertIsNone(dispatch(service, {"jsonrpc": "2.0", "method": "notifications/initialized"}))
                tools = dispatch(service, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                self.assertEqual(len(tools["result"]["tools"]), 6)
                called = dispatch(service, {
                    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "storm_get", "arguments": {"slug": slug}},
                })
                self.assertIn(slug, called["result"]["content"][0]["text"])
            finally:
                server.shutdown()
                server.server_close()
                service.close()

    def test_exa_is_two_public_title_queries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            service = MangrooService(db_path=Path(td) / "ledger.sqlite3", memory_dir=Path(td) / "memory")
            secret = "SECRETPHRASE본문전용"
            title = "한빛반도체 공시"
            try:
                service.ledger.ingest_document(
                    _doc("evt-exa", "exa", title, f"{title} 문장이다. {secret} 는 검색어가 아니다. 끝 문장이다.",
                         url="https://example.com/exa"),
                    ingested_at="2024-06-01T01:00:00Z",
                )
                seen = []

                def post_json(url, payload, *, headers, timeout=5):
                    seen.append((url, payload, headers, timeout))
                    return type("Resp", (), {
                        "error": None,
                        "text": json.dumps({"results": [{"title": "외부", "url": "https://example.com/out"}]}),
                    })()

                import mangroo.collectors.http_gate as gate
                previous = getattr(gate, "post_json", None)
                gate.post_json = post_json
                old = os.environ.get("EXA_API_KEY")
                os.environ["EXA_API_KEY"] = "test-key"
                try:
                    quiet = analyze_article(text=f"{title} 문장이다. {secret}. 끝.", service=service, live=False)
                    self.assertEqual(quiet["related_reading"]["exa"], [])
                    self.assertEqual(seen, [])
                    with patch("mangroo.engine.article_analyzer.search_wikipedia_live", return_value=[]):
                        live = analyze_article(text=f"{title} 문장이다. {secret}. 끝.", service=service, live=True)
                finally:
                    if previous is None:
                        del gate.post_json
                    else:
                        gate.post_json = previous
                    if old is None:
                        os.environ.pop("EXA_API_KEY", None)
                    else:
                        os.environ["EXA_API_KEY"] = old
                self.assertEqual(len(seen), 2)
                self.assertTrue(all(call[0] == "https://api.exa.ai/search" for call in seen))
                self.assertEqual({call[1]["numResults"] for call in seen}, {3, 5})
                self.assertTrue(all(secret not in call[1]["query"] for call in seen))
                self.assertEqual(seen[0][3], 5)
                self.assertEqual(seen[0][2]["x-api-key"], "test-key")
                self.assertEqual(live["related_reading"]["external_sources"][0]["url"], "https://example.com/out")
                self.assertEqual(live["related_reading"]["exa"][0]["url"], "https://example.com/out")
                self.assertEqual(live["related_reading"]["counter_perspectives"][-1]["url"], "https://example.com/out")
                self.assertIsInstance(live["related_reading"]["storm_topic"]["storm_available"], bool)
            finally:
                service.close()

    def test_live_snapshot_skips_wiki_other_urls_and_uses_cached_topics(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            service = MangrooService(db_path=root / "ledger.sqlite3", memory_dir=root / "memory")
            try:
                service.ledger.ingest_document(
                    _doc("evt-news", "news", "첫째 기사", "첫째 기사는 금액 1,200억원을 적었다. 둘째 문장이다. 셋째 문장이다.",
                         url="https://example.com/news", when="2024-05-01T00:00:00Z"),
                    ingested_at="2024-05-01T01:00:00Z",
                )
                service.ledger.ingest_document(
                    _doc("evt-news", "other", "첫째 기사", "다른 주소의 본문이다. 둘째 문장이다. 셋째 문장이다.",
                         url="https://example.com/other", seq="2", when="2024-05-02T00:00:00Z"),
                    ingested_at="2024-05-02T01:00:00Z",
                )
                service.ledger.ingest_document(
                    _doc("evt-wiki", "wiki", "대한민국", "위키 설명이다. 둘째 문장이다. 셋째 문장이다.",
                         source="wiki", url="https://ko.wikipedia.org/wiki/A", when="2024-07-01T00:00:00Z"),
                    ingested_at="2024-07-01T01:00:00Z",
                )
                service.ledger.ingest_document(
                    _doc("evt-fix", "fix", "픽스처 표본", "픽스처 표본 문장이다. 둘째 문장이다. 셋째 문장이다.",
                         url="https://example.com/fixture", mode="fixture", when="2024-08-01T00:00:00Z"),
                    ingested_at="2024-08-01T01:00:00Z",
                )
                payload = build_snapshot(service, max_events=50, live_only=True, include_storm=False)
                ids = [row["event_id"] for row in payload["events"]]
                self.assertIn("evt-news", ids)
                self.assertNotIn("evt-wiki", ids)
                self.assertNotIn("evt-fix", ids)
                revisions = payload["events"][0]["revisions"]
                self.assertTrue(all(row["event_seq"] != 1 for row in revisions) or len(revisions) == 1)
                urls = {row.get("summary") for row in revisions}
                self.assertNotIn("다른 주소의 본문이다. 둘째 문장이다. 셋째 문장이다.", " ".join(urls))
                item = next(row for row in payload["briefing"]["items"] if row["event_id"] == "evt-news")
                self.assertTrue(item["url"].startswith("https://"))
                self.assertIn("bullets", item["facts"])
                self.assertIn("chronology", item["facts"])
                self.assertTrue(any("1,200억원" in bullet["text"] for bullet in item["facts"]["bullets"]))
                self.assertNotIn("픽스처 표본", json.dumps(payload["briefing"], ensure_ascii=False))
            finally:
                service.close()
