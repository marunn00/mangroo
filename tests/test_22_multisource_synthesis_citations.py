"""Cited issue synthesis, statement changes, and both HTTP servers."""

import hashlib
import json
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mangroo.api.server import FASTAPI_AVAILABLE, MangrooService, create_app, create_stdlib_server
from mangroo.engine.synthesizer import require_citations, synthesize_issue


def _prov(**extra):
    base = {
        "issue_tracker_id": "issue:a",
        "facets": {"domain": ["CORP"]},
        "event_id": "e1",
        "doc_id": "doc-current",
        "evidence_quote": "투자 금액은 1,450억 원이다.",
        "authority_tier": "T1",
        "source_url": "https://dart.fss.or.kr/a",
        "source_name": "OpenDART",
        "span_verified": True,
        "published_at": "2026-12-20T00:00:00Z",
    }
    base.update(extra)
    base.update(source_id="test", parent_chunk_id=base["doc_id"] + ":p0000",
                ingested_at=base["published_at"], char_start=0, char_end=len(base["evidence_quote"]),
                quote_sha256=hashlib.sha256(base["evidence_quote"].encode()).hexdigest())
    return base


def _chunk(chunk_id="c1", **extra):
    return {"chunk_id": chunk_id, "provenance": _prov(**extra)}


class SynthesisCitations(unittest.TestCase):
    def test_extractive_sections_keep_real_citations(self):
        issue = {
            "issue_tracker_id": "issue:a",
            "chunks": [
                _chunk("c-sum"),
                _chunk("c-fight", evidence_quote="수출통제는 핵심 쟁점이다.", authority_tier="T2",
                       source_url="https://www.korea.kr/b", source_name="정책브리핑", published_at="2026-12-21T00:00:00Z"),
                _chunk("c-who", evidence_quote="업계는 허가 단축을 요청했다.",
                       authority_tier="T3", source_url="https://example.org/c", source_name="보도",
                       published_at="2026-12-22T00:00:00Z"),
                _chunk("c-next", evidence_quote="이후 심사 기간 단축이 전망된다.",
                       authority_tier="T1", source_name="OpenDART", published_at="2026-12-23T00:00:00Z"),
            ],
        }
        result = synthesize_issue(issue)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            [section["heading"] for section in result["sections"]],
            ["핵심 요약", "핵심 쟁점", "이해관계자 반응", "시사점"],
        )
        sentences = [sentence for section in result["sections"] for sentence in section["sentences"]]
        self.assertEqual(len(sentences), 4)
        require_citations(result)
        for sentence in sentences:
            self.assertRegex(sentence["citation"], r"^\[T[1-4]-[1-9][0-9]*\]$")
            self.assertIn(sentence["text"], sentence["provenance"]["evidence_quote"])
            self.assertTrue(sentence["provenance"]["span_verified"] is True)
            self.assertTrue(sentence["provenance"]["source_name"].strip())
            self.assertNotIn("<", sentence["text"])

    def test_rejects_unverified_uncited_and_markup(self):
        missing = synthesize_issue({"issue_tracker_id": "issue:a", "chunks": [_chunk(span_verified=False)]})
        self.assertEqual(missing["status"], "rejected")
        self.assertEqual(missing["reason"], "no_verified_chunks")
        self.assertFalse(any(section["sentences"] for section in missing["sections"]))
        unnamed = synthesize_issue({"issue_tracker_id": "issue:a", "chunks": [_chunk(source_name="  ")]})
        self.assertEqual(unnamed["status"], "rejected")
        altered = _chunk()
        altered["provenance"]["evidence_quote"] = "조작 문장"
        self.assertEqual(synthesize_issue({"issue_tracker_id":"issue:a","chunks":[altered]})["status"], "rejected")
        poisoned = synthesize_issue({
            "issue_tracker_id": "issue:a",
            "chunks": [_chunk(evidence_quote='[기재정정] 금액은 1,450억 원이다. <script>alert(1)</script> [T9-9]')],
        })
        sentence = poisoned["sections"][0]["sentences"][0]
        self.assertEqual(sentence["citation"], "[T1-1]")
        self.assertNotIn("<", sentence["text"])
        self.assertNotIn("[T9-9]", sentence["text"])
        self.assertIn("[기재정정]", sentence["text"])
        self.assertIn("1,450억", sentence["text"])
        with self.assertRaises(ValueError):
            require_citations({"sections": [{"sentences": [{"text": "근거 없는 문장.", "citation": "", "chunk_id": "c"}]}]})

    def test_read_only_hides_older_doc_and_recomputes_shift(self):
        secret = "미열람 이전 개정 비공개 근거입니다."
        current = "현재 문서는 허가를 지지한다."
        service = MangrooService(db_path=":memory:")
        self.addCleanup(service.close)
        service._read_current_docs = lambda: {"e1": "doc-current"}
        service.views.issues = lambda issue_id="": [{
            "issue_tracker_id": "issue:a",
            "title": "현재 제목",
            "summary": [secret, current],
            "timeline": [
                {"event_id": "e1", "title": "옛 제목", "published_at": "2026-01-01T00:00:00Z", "delta": secret, "chunk_ids": ["old"]},
                {"event_id": "e1", "title": "현재 제목", "published_at": "2026-02-01T00:00:00Z", "delta": current, "chunk_ids": ["new"]},
            ],
            "authority_distribution": {"T1": 2},
            "chunk_ids": ["old", "new"],
            "chunks": [
                _chunk("old", doc_id="doc-old", evidence_quote=secret, published_at="2026-01-01T00:00:00Z"),
                _chunk("new", evidence_quote=current, published_at="2026-02-01T00:00:00Z"),
            ],
        }]
        service.views.statements = lambda speaker="": [
            {"speaker": "김담당", "org_role": "과장", "statement_quote": secret, "stance_polarity": "oppose",
             "spoken_at": "2026-01-01T00:00:00Z", "chunk_id": "old", "source_url": "https://dart.fss.or.kr/a",
             "authority_tier": "T1", "change": "SHIFT", "provenance": _prov(doc_id="doc-old", evidence_quote=secret)},
            {"speaker": "김담당", "org_role": "과장", "statement_quote": current, "stance_polarity": "support",
             "spoken_at": "2026-02-01T00:00:00Z", "chunk_id": "new", "source_url": "https://dart.fss.or.kr/a",
             "authority_tier": "T1", "change": "SHIFT", "provenance": _prov(evidence_quote=current)},
        ]
        hidden = json.dumps(service.issues(scope="read_only"), ensure_ascii=False)
        self.assertNotIn("비공개", hidden)
        self.assertNotIn("옛 제목", hidden)
        self.assertIn(current, hidden)
        shown = service.statements(scope="read_only")["statements"]
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0]["change"], "CONSISTENT")
        self.assertNotIn(secret, json.dumps(shown, ensure_ascii=False))
        both = service.statements(scope="all")["statements"]
        self.assertEqual([row["change"] for row in both], ["CONSISTENT", "SHIFT"])

    def test_both_servers_list_issues_and_statements(self):
        service = MangrooService(db_path=":memory:")
        self.addCleanup(service.close)
        server = create_stdlib_server(service, host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def get(path):
            with urllib.request.urlopen(base + path, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        status, issues = get("/api/issues")
        self.assertEqual(status, 200)
        self.assertEqual(issues["issues"], [])
        status, detail = get("/api/issues?" + urllib.parse.urlencode({"issue_tracker_id": "missing"}))
        self.assertEqual(detail["count"], 0)
        with self.assertRaises(urllib.error.HTTPError) as missing:
            get("/api/issues/missing")
        self.assertEqual(missing.exception.code, 404)
        missing.exception.close()
        status, statements = get("/api/statements?speaker=")
        self.assertEqual(statements["statements"], [])
        code, _ = get("/api/briefing?limit=1")
        self.assertEqual(code, 200)
        app = create_app(service)
        if FASTAPI_AVAILABLE and app is not service:
            paths = {getattr(route, "path", "") for route in app.routes}
            self.assertIn("/api/issues", paths)
            self.assertIn("/api/issues/{issue_tracker_id:path}", paths)
            self.assertIn("/api/statements", paths)

    def test_app_switches_without_fake_citations(self):
        html = (ROOT / "app.html").read_text(encoding="utf-8")
        self.assertIn("이슈 트래커", html)
        self.assertIn("발언록", html)
        self.assertIn("data-cite", html)
        self.assertIn("citationFocus", html)
        self.assertNotIn("GOLDEN_ISSUES", html)
        self.assertNotIn("GOLDEN_STATEMENTS", html)
        self.assertNotIn("HANBIT_PROVENANCE", html)
        self.assertNotIn("[T1-1]", html)


if __name__ == "__main__":
    unittest.main()
