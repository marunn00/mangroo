"""Offline behavior of the getme-lens ports. No DNS and no live fetch."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import sys
import unittest
from pathlib import Path
from urllib.parse import quote

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.ports.getme_factcheck import check, map_verdict  # noqa: E402
from mangroo.ports.getme_research import (  # noqa: E402
    DEMO,
    Run,
    card,
    counter_query,
    ingest,
    page,
    prepare,
    related,
    research,
    safe_url,
    wiki,
    wikipedia,
)
from mangroo.ports.getme_text import route, trim, words  # noqa: E402

_ENV_KEYS = ("BRAVE_API_KEY", "LLM_API_KEY", "GETME_WIKI")
_NEXT = ["역사", "사회", "과학", "경제", "문화", "환경", "기술"]


def _no_dns(*_args, **_kwargs):
    raise AssertionError("DNS")


def _db():
    db = sqlite3.connect(":memory:", isolation_level=None)
    prepare(db)
    return db


class _Chat:
    def __init__(self, db, payload):
        self.db = db
        self.payload = payload
        self.calls = 0

    def chat(self, instruction, data, parse):
        self.calls += 1
        if self.payload is None:
            return None
        return parse(self.payload)


class GetmeVerbatimPorts(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = {key: os.environ.pop(key, None) for key in _ENV_KEYS}
        self._dns = socket.getaddrinfo
        socket.getaddrinfo = _no_dns

    def tearDown(self) -> None:
        socket.getaddrinfo = self._dns
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_words_strip_particles_endings_and_duplicates(self) -> None:
        text = "태양광 발전은 환경에서 보호를 한다. 보호를 해요"
        self.assertEqual(words(text), ["태양광", "발전", "환경", "보호"])
        self.assertEqual(words("물가"), [])
        self.assertEqual(words("물가는"), ["물가"])
        self.assertEqual(words("A" * 40), ["A" * 30])

    def test_trim_collapses_space_and_cuts_on_a_sentence(self) -> None:
        self.assertEqual(trim("  한  문장.\n다음  "), "한 문장. 다음")
        sentence = "가나다라마바사아자차. "
        raw = sentence * ((2800 // len(sentence.encode())) + 3)
        trimmed = trim(raw)
        self.assertGreater(len(" ".join(raw.split()).encode()), 2800)
        self.assertTrue(trimmed.endswith("가나다라마바사아자차."))
        self.assertLessEqual(len(trimmed.encode()), 2800)
        self.assertLess(len(trimmed.encode()), len(" ".join(raw.split()).encode()))

    def test_page_keeps_article_and_rejects_unsafe_url(self) -> None:
        html = (
            "<html><script>alert(1)</script><article>본문 문장입니다. "
            "<b>이어서</b></article><footer>바닥</footer></html>"
        )
        seen = []

        def fetcher(url, timeout=5, headers=None):
            seen.append(url)
            return 200, html.encode(), {}

        text = page("https://ko.wikipedia.org/wiki/A", fetcher=fetcher)
        self.assertEqual(text, "본문 문장입니다. 이어서")
        self.assertEqual(seen, ["https://ko.wikipedia.org/wiki/A"])

        def boom(*_args, **_kwargs):
            raise AssertionError("fetch")

        with self.assertRaises(ValueError):
            page("http://127.0.0.1/secret", fetcher=boom)
        with self.assertRaises(ValueError):
            page("https://namu.wiki/w/a", fetcher=boom)
        run = Run(_db(), online=True, fetcher=boom)
        self.assertIsNone(ingest(run, "http://127.0.0.1/secret"))
        self.assertEqual(ingest(run, "  한  문장. "), "한 문장.")

    def test_check_forces_uncertain_without_evidence_ids(self) -> None:
        db = _db()
        db.execute("INSERT INTO notes VALUES(?,?,?)", ("주장", "독자 메모", "https://example.com/n"))
        source = {"snippet": "근거 문장", "url": "https://ko.wikipedia.org/wiki/A"}
        missing = _Chat(db, {"checks": [{"verdict": "사실", "ids": [9]}]})
        row = check(missing, ["주장"], [source])[0]
        self.assertEqual(row["verdict"], "불확실")
        self.assertEqual(row["sources"], [])
        self.assertEqual(row["feedback"], [{"note": "독자 메모", "url": "https://example.com/n"}])
        self.assertEqual(map_verdict(row["verdict"], []), "UNVERIFIABLE")

        kept = _Chat(db, {"checks": [{"verdict": "사실", "ids": [0]}]})
        row = check(kept, ["주장"], [source])[0]
        self.assertEqual(row["verdict"], "사실")
        self.assertEqual(row["sources"], [source])
        self.assertEqual(map_verdict("사실", [0]), "VERIFIED")
        self.assertEqual(map_verdict("대체로 사실", [0]), "VERIFIED")
        self.assertEqual(map_verdict("반박됨", [0]), "CONFLICT")
        self.assertEqual(map_verdict("사실", None), "UNVERIFIABLE")
        self.assertEqual(map_verdict("반박됨", []), "UNVERIFIABLE")
        self.assertEqual(map_verdict("불확실", [0]), "UNVERIFIABLE")

        silent = _Chat(db, None)
        row = check(silent, ["근거 문장"], [source])[0]
        self.assertEqual(silent.calls, 1)
        self.assertEqual(row["verdict"], "불확실")
        self.assertEqual(row["sources"], [source])

        def refuse(*_args):
            raise AssertionError("chat")

        empty = type("Run", (), {"db": db, "chat": staticmethod(refuse)})()
        row = check(empty, ["주장"], [])[0]
        self.assertEqual(row["verdict"], "불확실")
        self.assertEqual(row["sources"], [])

    def test_counter_query_wiki_and_safe_url(self) -> None:
        self.assertEqual(counter_query("태양광"), "태양광 한계 반론")
        self.assertEqual(wiki("태양광"), "https://ko.wikipedia.org/wiki/" + quote("태양광", safe=""))
        self.assertEqual(safe_url(wiki("태양광")), wiki("태양광"))
        self.assertEqual(safe_url("http://127.0.0.1/a"), "")
        self.assertEqual(safe_url("javascript:alert(1)"), "")
        self.assertEqual(safe_url("https://user:pw@ko.wikipedia.org/wiki/A"), "")
        self.assertEqual(safe_url("https://namu.wiki/w/a"), "")
        self.assertEqual(safe_url("https://ko.namu.wiki/w/a"), "")
        for host in ("naver.com", "news.naver.com.", "news。naver.com", "127.1",
                     "r.jina.ai/https://naver.com", "r.jina.ai/http://10.0.0.1"):
            self.assertEqual(safe_url("https://" + host), "", host)
        items = related({"queries": ["태양광", "발전"], "entities": ["발전"]}, [])
        self.assertEqual(items[-1]["title"], "태양광 한계 반론")
        self.assertEqual(items[-1]["perspective"], "other")
        self.assertTrue(items[-1]["url"].startswith("https://www.google.com/search?"))

    def test_wikipedia_offline_and_redirect_stay_inside_the_gate(self) -> None:
        run = Run(_db(), online=False, fetcher=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("fetch")))
        self.assertEqual(wikipedia(run, "태양광", exact=True), [])

        payload = {
            "query": {
                "pages": [
                    {"title": "태양광", "extract": "햇빛을 이용한다. " * 30},
                    {"title": "빈"},
                ]
            }
        }
        seen = []

        def fetcher(url, timeout=5, headers=None):
            seen.append((url, headers))
            return 200, json.dumps(payload).encode(), {}

        run = Run(_db(), online=True, fetcher=fetcher)
        rows = wikipedia(run, "태양광", exact=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], wiki("태양광"))
        self.assertLessEqual(len(rows[0]["snippet"]), 180)
        self.assertIn("titles=", seen[0][0])
        self.assertIn("ko.wikipedia.org", seen[0][0])
        self.assertIn("User-Agent", seen[0][1])

        def redirect(url, timeout=5, headers=None):
            seen.append(url)
            return 302, b"", {"Location": "https://en.namu.wiki/w/x"}

        seen.clear()
        run = Run(_db(), online=True, fetcher=redirect)
        self.assertEqual(wikipedia(run, "태양광"), [])
        self.assertTrue(seen)
        self.assertTrue(all("namu.wiki" not in url for url in seen))

    def test_research_dedups_urls_and_drops_unsafe_brave_rows(self) -> None:
        seen = {}

        def fetcher(url, timeout=5, headers=None):
            if "wikipedia.org" in url:
                body = {"query": {"pages": [{"title": "태양광", "extract": "햇빛을 전기로 바꾼다."}]}}
                return 200, json.dumps(body).encode(), {}
            seen["token"] = (headers or {}).get("X-Subscription-Token")
            body = {
                "web": {
                    "results": [
                        {
                            "title": "공개 검색",
                            "url": "https://ko.wikipedia.org/wiki/BraveRow",
                            "description": "<b>같은</b> 문서",
                        },
                        {"title": "사설", "url": "http://127.0.0.1/secret", "description": "숨김"},
                        {"title": "나무", "url": "https://namu.wiki/w/a", "description": "금지"},
                    ]
                }
            }
            return 200, json.dumps(body).encode(), {}

        os.environ["BRAVE_API_KEY"] = "test-token"
        try:
            run = Run(_db(), online=True, fetcher=fetcher)
            rows = research(run, {"queries": ["태양광", "발전"], "entities": []})
        finally:
            os.environ.pop("BRAVE_API_KEY", None)
        self.assertEqual(seen["token"], "test-token")
        self.assertEqual([row["title"] for row in rows], ["태양광", "공개 검색"])
        self.assertEqual(rows[1]["snippet"], "같은 문서")
        self.assertTrue(all("127.0.0.1" not in row["url"] and "namu.wiki" not in row["url"] for row in rows))

    def test_card_is_lazy_and_drops_visited_terms(self) -> None:
        calls = []

        def fetcher(*_args, **_kwargs):
            calls.append("fetch")
            raise AssertionError("fetch")

        db = _db()
        db.execute("INSERT INTO visits VALUES(?)", ("역사",))
        out = card(db, "태양광", ["역사", "메뚜기"], online=False, fetcher=fetcher)
        self.assertEqual(calls, [])
        self.assertTrue(out["snippet"].startswith("예시 설명:"))
        self.assertEqual(out["url"], wiki("태양광"))
        self.assertTrue(out["tip"].startswith("일상에 관심이 있다면"))
        visited = {name for name, in db.execute("SELECT name FROM visits")}
        self.assertIn("태양광", visited)
        self.assertIn("역사", visited)
        pool = ["역사", "메뚜기", *DEMO, *_NEXT]
        allowed = [term for term in dict.fromkeys(pool) if term not in visited][:8]
        self.assertEqual(len(out["entities"]), 5)
        self.assertTrue(set(out["entities"]).issubset(allowed))
        self.assertTrue(set(out["entities"]).isdisjoint(visited))

    def test_route_fallback_uses_particle_words(self) -> None:
        class Silent:
            def chat(self, instruction, data, parse):
                return None

        profile = {
            "interest": "",
            "recent": [],
            "depth": "보통",
            "tone": "다정하게",
            "style": "",
            "disputes": 0,
        }
        obj = route(Silent(), "발전은 환경에서 자란다. 둘째 문장이다.", profile)
        self.assertEqual(obj["entities"][:2], ["발전", "환경"])
        self.assertEqual(obj["type"], "뉴스")
        self.assertNotIn("한다", obj["entities"])

    def test_port_sources_do_not_spawn_or_open_urls(self) -> None:
        root = Path(__file__).resolve().parents[1] / "src" / "mangroo" / "ports"
        banned = ("subprocess", "Popen", "urlopen", "getaddrinfo")
        for path in sorted(root.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for word in banned:
                self.assertNotIn(word, text, f"{path.name} contains {word}")


if __name__ == "__main__":
    unittest.main()
