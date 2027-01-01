"""Viz aggregates: arithmetic, sankey DAG, lift, byline, snapshot, endpoints."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
for entry in (APP_ROOT, SRC_DIR):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from mangroo.api.server import MangrooService, create_app, create_stdlib_server  # noqa: E402
from mangroo.collectors.registry import load_registry  # noqa: E402
from mangroo.config import DEFAULT_LENSES_DIR  # noqa: E402
from mangroo.storage.ledger import utc_now_iso  # noqa: E402
from mangroo.storage.analytics_views import (  # noqa: E402
    cached_overview,
    build_keyword_mba,
    build_relation_sankey,
    build_source_reporter_audit,
    build_swimlane_timeline,
    build_warning_and_pnl,
)

_SPEC = importlib.util.spec_from_file_location("export_snapshot", APP_ROOT / "scripts" / "export_snapshot.py")
_EXPORTER = importlib.util.module_from_spec(_SPEC)
assert _SPEC is not None and _SPEC.loader is not None
_SPEC.loader.exec_module(_EXPORTER)

NOW = "2026-06-15T12:00:00Z"
_MARKER = "RAW_ARTICLE_MARKER"
_READ = "SECRET_READ_TOKEN"


def _doc(**overrides) -> dict:
    base = {
        "doc_id": "doc-base",
        "source": "dart",
        "event_id": "evt-base",
        "event_seq": "1",
        "title": "Alpha filing",
        "summary": "Alpha filing",
        "raw_text": f"{_MARKER} alpha body",
        "url": "https://example.com/alpha",
        "published_at": NOW,
        "meta": {"source_facets": {"domain": "CORP", "default_desk": "CORP.SEMI", "geo": "KR"}},
    }
    base.update(overrides)
    meta = dict(base.get("meta") or {})
    if "meta" in overrides:
        meta.update(overrides["meta"])
        base["meta"] = meta
    return base


class VizAnalyticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.service = MangrooService(
            db_path=root / "ledger.sqlite3",
            lenses_dir=DEFAULT_LENSES_DIR,
            memory_dir=root / "memory",
        )
        self.conn = self.service.ledger.conn
        self._seed()

    def tearDown(self) -> None:
        self.service.close()
        self._tmp.cleanup()

    def _ingest(self, **overrides) -> None:
        self.service.ledger.ingest_document(_doc(**overrides), ingested_at=NOW)

    def _seed(self) -> None:
        self._ingest(
            doc_id="doc-old",
            event_id="evt-rev",
            event_seq="1",
            title="Alpha old",
            summary="alpha one",
            url="https://example.com/rev",
        )
        self._ingest(
            doc_id="doc-new",
            event_id="evt-rev",
            event_seq="2",
            title="Alpha new",
            summary="alpha two",
            url="https://example.com/rev",
        )
        self._ingest(
            doc_id="doc-fix",
            event_id="evt-fix",
            title="Alpha fix",
            summary="alpha fix",
            url="https://example.com/fix",
            is_correction=True,
        )
        self._ingest(
            doc_id="doc-noise",
            source="community",
            event_id="evt-noise",
            title="Rumor note",
            summary="가즈아",
            raw_text=f"{_MARKER} 가즈아",
            url="https://example.com/noise",
            meta={"source_facets": {"domain": "SOC", "default_desk": "SOC.CITY", "geo": "KR"}},
        )
        self._ingest(
            doc_id="doc-dir",
            source="guardian",
            event_id="evt-dir",
            title="Support note",
            summary="지지",
            raw_text=f"{_MARKER} 지지",
            url="https://example.com/dir",
            meta={"source_facets": {"domain": "POL", "default_desk": "POL.DIPL", "geo": "GLOBAL"}},
        )
        self._ingest(
            doc_id="doc-stake",
            event_id="evt-stake",
            title="Alpha stake",
            summary="수혜자는 삼성전자 기획재정부",
            raw_text=f"{_MARKER} 수혜자는 삼성전자 기획재정부",
            url="https://example.com/stake",
            meta={"byline": "김기자", "source_facets": {"domain": "CORP", "default_desk": "CORP.SEMI", "geo": "KR"}},
        )
        titles = ("반도체 수출", "반도체 수출", "반도체 금리", "환율 전망")
        for index, title in enumerate(titles, start=1):
            self._ingest(
                doc_id=f"doc-ko-{index}",
                event_id=f"evt-ko-{index}",
                title=title,
                summary=title,
                raw_text=f"{_MARKER} {title}",
                url=f"https://example.com/ko/{index}",
                meta={"source_facets": {"domain": "ECO", "default_desk": "ECO.MKT", "geo": "KR"}},
            )

    def test_waterfall_domain_and_blindspots(self) -> None:
        pnl = build_warning_and_pnl(self.conn, 30, now=NOW)
        values = {item["label"]: item["value"] for item in pnl["waterfall"]}
        self.assertEqual(list(values), ["inflow", "dedup", "noise", "primary", "correction"])
        subtotal = values["inflow"] + values["dedup"] + values["noise"]
        self.assertEqual([s["label"] for s in pnl["waterfall"] if s["subtotal"]], ["primary"])
        self.assertEqual(values["inflow"], self.conn.execute(
            "SELECT COUNT(*) FROM canonical_docs WHERE ingested_at >= ?", ("2026-05-16T12:00:00+00:00",)
        ).fetchone()[0])
        self.assertLessEqual(values["primary"] + values["correction"], subtotal)
        self.assertEqual(pnl["corrections"], values["correction"])
        self.assertGreaterEqual(values["correction"], 1)
        self.assertLess(values["dedup"], 0)
        self.assertLess(values["noise"], 0)
        current = self.conn.execute(
            "SELECT COUNT(*) FROM events_current WHERE ingested_at >= ?",
            ("2026-05-16T12:00:00+00:00",),
        ).fetchone()[0]
        self.assertEqual(subtotal, current + values["noise"])
        self.assertEqual(sum(row["count"] for row in pnl["domains"]), current)
        self.assertEqual([row["code"] for row in pnl["domains"]], ["CORP", "POL", "AI", "ECO", "LAW", "SOC"])
        for row in pnl["breakdown"]:
            self.assertEqual(row["periods"]["30d"]["count"], next(item["count"] for item in pnl["domains"] if item["code"] == row["code"]))
            child_sum = sum(child["periods"]["30d"]["count"] for child in row["children"])
            self.assertEqual(child_sum, row["periods"]["30d"]["count"])
        self.assertIsNone(pnl["blindspots"])
        self.conn.execute(
            "INSERT INTO concept_hops(origin, destination, hop) VALUES (?, ?, 2)",
            ("evt-ko-1", "evt-ko-2"),
        )
        self.conn.commit()
        again = build_warning_and_pnl(self.conn, 30, now=NOW)
        self.assertEqual(again["blindspots"], 1)
        self.conn.execute(
            "INSERT INTO user_read_log(user_id, event_id, format, read_at) VALUES ('local', 'evt-ko-1', ?, ?)",
            (_READ, NOW),
        )
        self.conn.commit()
        private = json.dumps(build_warning_and_pnl(self.conn, 30, now=NOW), ensure_ascii=False)
        self.assertNotIn(_READ, private)
        self.assertNotIn(_MARKER, private)
        self.assertEqual(again["blindspots"], build_warning_and_pnl(self.conn, 30, now=NOW)["blindspots"])

    def test_sankey_is_a_dag_with_stakeholders(self) -> None:
        sankey = build_relation_sankey(self.conn, window_days=30, now=NOW)
        stage = {"src": 0, "l1": 1, "l2": 2, "stake": 3}
        indegree: dict[str, int] = {}
        outgoing: dict[str, list[str]] = {}
        for node in sankey["nodes"]:
            indegree[node["id"]] = 0
            outgoing[node["id"]] = []
            self.assertTrue(node["provenance"])
            self.assertNotIn(_MARKER, json.dumps(node, ensure_ascii=False))
        for link in sankey["links"]:
            self.assertGreater(stage[link["target"].split(":", 1)[0]], stage[link["source"].split(":", 1)[0]])
            self.assertGreater(link["value"], 0)
            outgoing[link["source"]].append(link["target"])
            indegree[link["target"]] = indegree.get(link["target"], 0) + 1
        pending = [node for node, degree in indegree.items() if degree == 0]
        seen = 0
        while pending:
            node = pending.pop()
            seen += 1
            for target in outgoing.get(node, []):
                indegree[target] -= 1
                if indegree[target] == 0:
                    pending.append(target)
        self.assertEqual(seen, len(indegree))
        self.assertTrue(any(node["id"].startswith("stake:gain:") for node in sankey["nodes"]))
        self.assertTrue(any(node["id"].startswith("stake:decision_maker:") for node in sankey["nodes"]))

    def test_lift_byline_and_timeline_diff(self) -> None:
        result = build_keyword_mba(self.conn, "반도체", top_k=12, window_days=30, now=NOW)
        related = {row["keyword"]: row for row in result["related"]}
        self.assertEqual(set(related), {"수출"})
        self.assertEqual(related["수출"]["support"], 0.5)
        self.assertEqual(related["수출"]["confidence"], round(2 / 3, 6))
        self.assertEqual(related["수출"]["reverse_confidence"], 1.0)
        self.assertEqual(related["수출"]["lift"], round(4 / 3, 6))
        self.assertIn("evt-ko-1", related["수출"]["event_ids"])
        self.assertTrue(related["수출"]["events"])
        self.assertIsNone(result["wiki"]["extract"])
        self.assertIsNone(result["wiki"]["url"])
        self.assertNotIn("wikipedia.org", json.dumps(result["wiki"], ensure_ascii=False))
        self.assertNotIn(_MARKER, json.dumps(result, ensure_ascii=False))
        audit = build_source_reporter_audit(self.conn, now=NOW)
        bylines = {(row["byline"], row["byline_type"]) for row in audit["rows"]}
        self.assertIn(("김기자", "reporter"), bylines)
        self.assertIn(("OpenDART 공시 목록", "institution"), bylines)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS source_health (
                source_id TEXT PRIMARY KEY,
                last_ok_at TEXT,
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                avg_latency_ms REAL NOT NULL DEFAULT 0,
                bayesian_trust REAL NOT NULL DEFAULT 0.5,
                valid_yield REAL NOT NULL DEFAULT 0,
                n_ok INTEGER NOT NULL DEFAULT 0,
                n_fail INTEGER NOT NULL DEFAULT 0,
                cooldown_started TEXT,
                probe_open INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self.conn.execute(
            "INSERT INTO source_health(source_id, consecutive_failures, cooldown_started) VALUES ('dart', 6, ?)",
            (NOW,),
        )
        self.conn.execute(
            "INSERT INTO source_health(source_id, consecutive_failures, last_ok_at) VALUES ('koneps_bid', 5, ?)",
            ("2026-06-01T00:00:00Z",),
        )
        self.conn.commit()
        feeds = {
            str(source["id"]): source.get("url")
            for source in load_registry().get("sources") or []
            if isinstance(source, dict) and source.get("id")
        }
        degraded = build_source_reporter_audit(self.conn, now=NOW)
        dart_rows = [row for row in degraded["rows"] if row["source_id"] == "dart_filings"]
        self.assertTrue(dart_rows)
        self.assertTrue(all(row["status"] == "degraded" for row in dart_rows))
        self.assertTrue(all(row["inspect_url"] == feeds.get("dart_filings") for row in dart_rows))
        self.assertTrue(all("example.com" not in (row["inspect_url"] or "") for row in dart_rows))
        idle = next(row for row in degraded["rows"] if row["source_id"] == "koneps_bid")
        self.assertEqual(idle["status"], "degraded")
        self.assertEqual(idle["count"], 0)
        self.assertEqual(idle["event_ids"], [])
        self.assertEqual(idle["references"], [])
        self.assertEqual(idle["inspect_url"], feeds.get("koneps_bid"))
        self.assertEqual(idle["last_seen"], "2026-06-01T00:00:00Z")
        timeline = build_swimlane_timeline(self.conn)
        revised = next(item for item in timeline["items"] if item["event_id"] == "evt-rev")
        self.assertEqual(len(revised["diff"]), 3)
        self.assertTrue(any(piece for piece in revised["diff"]))
        self.assertIn(revised["lane"], {"disclosure", "policy", "press", "statement"})
        self.assertNotIn(_MARKER, json.dumps(timeline, ensure_ascii=False))

    def test_snapshot_roundtrip_and_endpoints(self) -> None:
        payload = _EXPORTER.build_snapshot(self.service, max_events=20, now=NOW)
        self.assertIn("mba_index", payload["viz_views"])
        self.assertNotIn("profile", payload)
        text = json.dumps(payload, ensure_ascii=False)
        viz_text = json.dumps(payload["viz_views"], ensure_ascii=False)
        self.assertNotIn(_MARKER, viz_text)
        self.assertNotIn(_READ, text)
        self.assertIsNone(payload["viz_views"]["warning_pnl"]["blindspots"])
        _EXPORTER.assert_public(text)
        self.conn.execute(
            "INSERT INTO concept_hops(origin, destination, hop) VALUES (?, ?, 2)",
            ("evt-ko-1", "evt-ko-2"),
        )
        self.conn.commit()
        local = build_warning_and_pnl(self.conn, 30, now=NOW)
        public = _EXPORTER.build_snapshot(self.service, max_events=20, now=NOW)
        self.assertEqual(local["blindspots"], 1)
        self.assertIsNone(public["viz_views"]["warning_pnl"]["blindspots"])
        empty = MangrooService(
            db_path=Path(self._tmp.name) / "other.sqlite3",
            lenses_dir=DEFAULT_LENSES_DIR,
            memory_dir=Path(self._tmp.name) / "other-memory",
        )
        try:
            seeded = cached_overview(self.conn, 30, None, now=NOW)
            blank = cached_overview(empty.ledger.conn, 30, None, now=NOW)
        finally:
            empty.close()
        self.assertGreater(
            seeded["warning_pnl"]["waterfall"][0]["value"],
            blank["warning_pnl"]["waterfall"][0]["value"],
        )
        self.assertNotIn("body_text", payload["viz_views"]["warning_pnl"])
        dest = Path(self._tmp.name) / "snap.json"
        _EXPORTER.write_snapshot(payload, dest)
        parsed = json.loads(dest.read_text(encoding="utf-8"))
        body = {key: value for key, value in parsed.items() if key != "snapshot_sha256"}
        import hashlib
        digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(parsed["snapshot_sha256"], digest)
        self.assertEqual(parsed["viz_views"]["mba_index"]["반도체"]["related"][0]["keyword"], "수출")
        self.assertNotEqual(dest, APP_ROOT / "assets" / "live_snapshot.json")

        with self.assertRaises(ValueError):
            self.service.viz_overview("0", "")
        with self.assertRaises(ValueError):
            self.service.viz_overview("30", "NOPE")
        with self.assertRaises(ValueError):
            self.service.viz_keyword("")
        first = self.service.viz_overview("30", "")
        started = time.perf_counter()
        second = self.service.viz_overview("30", "")
        self.assertLess(time.perf_counter() - started, 0.03)
        self.assertEqual(first["viz_views"]["warning_pnl"]["corrections"], second["viz_views"]["warning_pnl"]["corrections"])
        self.service.ledger.ingest_document(
            _doc(doc_id="doc-late", event_id="evt-late", title="Late alpha", url="https://example.com/late"),
            ingested_at=utc_now_iso(),
        )
        third = self.service.viz_overview("30", "")

        def _covered(view: dict) -> int:
            rows = {item["label"]: item["value"] for item in view["warning_pnl"]["waterfall"]}
            return rows["inflow"]

        self.assertGreater(_covered(third["viz_views"]), _covered(first["viz_views"]))

        server = create_stdlib_server(self.service, host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            overview = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/viz/overview?window=30").read())
            self.assertEqual(overview["status"], "ok")
            self.assertIn("warning_pnl", overview["viz_views"])
            self.assertNotIn("mba_index", overview["viz_views"])
            keyword = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/viz/keyword?q=%EB%B0%98%EB%8F%84%EC%B2%B4").read())
            self.assertEqual(keyword["keyword"], "반도체")
            bad = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/viz/overview?window=0")
        except urllib.error.HTTPError as exc:
            bad = exc
        finally:
            server.shutdown()
        self.assertEqual(getattr(bad, "code", None) or getattr(bad, "status", None), 400)

        try:
            from fastapi.testclient import TestClient
        except ImportError:
            TestClient = None
        app = create_app(self.service)
        if TestClient is not None and app is not self.service:
            client = TestClient(app)
            response = client.get("/api/viz/overview", params={"window": "30"})
            self.assertEqual(response.status_code, 200)
            denied = client.get("/api/viz/keyword", params={"q": ""})
            self.assertEqual(denied.status_code, 400)


if __name__ == "__main__":
    unittest.main()
