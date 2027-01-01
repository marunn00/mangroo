"""Source registry schema, banned domains, and the offline health breaker."""

from __future__ import annotations

import copy
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.collectors.registry import (  # noqa: E402
    SourceHealth,
    load_registry,
    validate_registry,
)

_SOURCE_IDS = (
    "dart_filings",
    "koneps_pre_spec",
    "koneps_bid",
    "koneps_award",
    "korea_policy_briefing",
    "ministry_rss",
    "gdelt_doc",
    "guardian_world",
    "geeknews",
    "wiki_rest",
    "wikidata",
    "yna_politics", "yna_economy", "yna_industry", "yna_international",
    "aitimes_kr", "openai_news", "deepmind_blog", "huggingface_blog", "hn_algolia",
)
_BANNED_IDS = ("naver_search", "namuwiki_crawl")


def _host(url: str) -> str:
    authority = url.split("://", 1)[1].split("/", 1)[0]
    return authority.split(":", 1)[0].lower()


class TestSourceRegistry(unittest.TestCase):
    def test_registry_ids_timeout_and_banned_domains(self) -> None:
        data = load_registry()
        ids = [item["id"] for item in data["sources"]]
        banned_ids = [item["id"] for item in data["banned_sources"]]
        domains = [domain for item in data["banned_sources"] for domain in item["domains"]]
        self.assertCountEqual(ids, [*_SOURCE_IDS, "bok_press_rss", "easylaw_notice_rss", "bok_research_rss"])
        self.assertEqual(banned_ids, list(_BANNED_IDS))
        self.assertTrue(set(banned_ids).isdisjoint(ids))
        self.assertTrue(all(item["timeout_sec"] == 5 for item in data["sources"]))
        for item in data["sources"]:
            host = _host(item["url"])
            for domain in domains:
                self.assertFalse(host == domain or host.endswith("." + domain))
                self.assertNotIn(domain, item["url"].lower())

    def test_validate_registry_accepts_file(self) -> None:
        validate_registry(load_registry())

    def test_enabled_banned_host_raises(self) -> None:
        for host in ("openapi.naver.com", "namu.wiki"):
            data = copy.deepcopy(load_registry())
            data["sources"][0]["enabled"] = True
            data["sources"][0]["url"] = f"https://{host}/blocked"
            with self.assertRaises(ValueError):
                validate_registry(data)

    def test_bad_timeout_or_tier_raises(self) -> None:
        slow = copy.deepcopy(load_registry())
        slow["sources"][0]["timeout_sec"] = 30
        with self.assertRaises(ValueError):
            validate_registry(slow)
        tier = copy.deepcopy(load_registry())
        tier["sources"][0]["authority_tier"] = "T9"
        with self.assertRaises(ValueError):
            validate_registry(tier)

    def test_breaker_probe_is_one_shot_and_clocked(self) -> None:
        t0 = "2026-04-01T00:00:00+00:00"
        t1 = "2026-04-01T01:00:00+00:00"
        t2 = "2026-04-01T02:00:00+00:00"
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "health.sqlite3"
            health = SourceHealth(db_path)
            check = sqlite3.connect(db_path)
            try:
                mode = check.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(mode, "wal")
                check.close()
                for _ in range(2):
                    health.record_result(
                        "dart_filings", ok=False, latency_ms=10, valid_yield=0, now=t0
                    )
                self.assertTrue(
                    health.is_available("dart_filings", now_iso=t0, cadence_sec=3600)
                )
                health.record_result(
                    "dart_filings", ok=False, latency_ms=10, valid_yield=0, now=t0
                )
                self.assertFalse(
                    health.is_available("dart_filings", now_iso=t0, cadence_sec=3600)
                )
                self.assertTrue(
                    health.is_available("dart_filings", now_iso=t1, cadence_sec=3600)
                )
                self.assertFalse(
                    health.is_available("dart_filings", now_iso=t1, cadence_sec=3600)
                )
                health.record_result(
                    "dart_filings", ok=False, latency_ms=10, valid_yield=0, now=t1
                )
                self.assertFalse(
                    health.is_available("dart_filings", now_iso=t1, cadence_sec=3600)
                )
                self.assertFalse(
                    health.is_available("dart_filings", now_iso="2026-04-01T01:59:59+00:00", cadence_sec=3600)
                )
                before = health.get("dart_filings")["bayesian_trust"]
                self.assertTrue(
                    health.is_available("dart_filings", now_iso=t2, cadence_sec=3600)
                )
                self.assertFalse(
                    health.is_available("dart_filings", now_iso=t2, cadence_sec=3600)
                )
                health.record_result(
                    "dart_filings", ok=True, latency_ms=20, valid_yield=1, now=t2
                )
                row = health.get("dart_filings")
                self.assertEqual(row["consecutive_failures"], 0)
                self.assertGreater(row["bayesian_trust"], before)
                self.assertIsNone(row["cooldown_started"])
                self.assertTrue(
                    health.is_available("dart_filings", now_iso=t2, cadence_sec=3600)
                )
            finally:
                health.close()

    def test_registry_does_not_use_the_network(self) -> None:
        def _blocked(*_args, **_kwargs):
            raise AssertionError("network used")

        orig_open = urllib.request.urlopen
        orig_dns = socket.getaddrinfo
        urllib.request.urlopen = _blocked
        socket.getaddrinfo = _blocked
        try:
            validate_registry(load_registry())
        finally:
            urllib.request.urlopen = orig_open
            socket.getaddrinfo = orig_dns

    def test_validate_sources_script_exits_zero(self) -> None:
        script = APP_ROOT / "scripts" / "validate_sources.py"
        proc = subprocess.run(
            [sys.executable, str(script)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("OK", proc.stdout)
        self.assertIn("23 sources", proc.stdout)

    def test_memory_database_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            SourceHealth(":memory:")


if __name__ == "__main__":
    unittest.main()
