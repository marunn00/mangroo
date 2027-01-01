import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

from v2.backend import dispatch


class TestDispatch(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "v2.sqlite3"
        database = patch.object(dispatch, "_database", return_value=self.path)
        database.start()
        self.addCleanup(database.stop)
        self.article = dict(id="a", title="가상전자 반도체 공장 투자 계획", text="투자액은 2조원",
                            published_at="2024-01-01", url="https://www.hankyung.com/article/1")

    def test_only_new_signals_from_newer_related_headlines(self):
        def fetch(cmd, **kwargs):
            if "hankyung.com" not in cmd[-1]:
                raise TimeoutExpired(cmd, 5)
            items = [
                ("가상전자 반도체 공장 착공", "1?utm_source=rss", "02"),
                ("가상전자 반도체 공장 착공", "2", "01"),
                ("가상전자 반도체 공장 착공", "3", "bad"),
                ("가상전자 반도체 공장 전망", "4", "02"),
                ("가상전자 반도체 투자액 2조원", "5", "02"),
                ("타사 반도체 신제품 출시", "6", "02"),
                ("가상전자 반도체 공장 착공", "7", "02"),
                ("가상전자, 반도체 공장 착공!", "8", "02"),
            ]
            xml = "".join(f"<item><title>{title}</title><link>https://www.hankyung.com/article/{key}</link>"
                          f"<pubDate>{day} Jan 2024 09:00:00 +0900</pubDate></item>" for title, key, day in items)
            return CompletedProcess(cmd, 0, f"<rss><channel>{xml}</channel></rss>".encode())

        with patch.object(dispatch.subprocess, "run", side_effect=fetch):
            result = dispatch.collect([self.article])
        self.assertEqual(result["checked"], ["한국경제"])
        self.assertEqual(set(result["failed"]), set(dispatch.FEEDS) - {"한국경제"})
        item, = result["items"]
        self.assertEqual(item["article_id"], "a")
        self.assertEqual(item["url"], "https://www.hankyung.com/article/7")
        self.assertIn("후속 후보", item["reason"])
        self.assertIn("착공", item["reason"])

    def test_recovered_item_survives_three_newer_seen_matches(self):
        titles = ["가상전자 반도체 신제품 출시", "가상전자 반도체 수출 승인",
                  "가상전자 반도체 공급계약 체결", "가상전자 반도체 공장 착공"]
        items = "".join(
            f"<item><title>{title}</title><link>https://www.hankyung.com/article/{day}</link>"
            f"<pubDate>0{day} Jan 2024 09:00:00 +0900</pubDate></item>"
            for day, title in zip(range(5, 1, -1), titles))
        feed = CompletedProcess([], 0, f"<rss><channel>{items}</channel></rss>".encode())
        with patch.object(dispatch.subprocess, "run", return_value=feed):
            matches = dispatch.collect([self.article])["items"]
        unseen = [row["title"] for row in matches if not dispatch.duplicate(row, matches[:3])]
        self.assertEqual(unseen, ["가상전자 반도체 공장 착공"])

    def test_duplicate_across_days_preserves_distinct_disclosure_links(self):
        prior = [dict(title="가상전자 반도체 공장 착공", url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1")]
        item = dict(title="가상전자 반도체 공장 착공 [종합]", url="https://example.com/news")
        self.assertTrue(dispatch.duplicate(item, prior))
        self.assertFalse(dispatch.duplicate(dict(title="가상전자 사업보고서", url=prior[0]["url"][:-1]+"2"), prior))

    def test_offline_disclosure_from_public_channels_only(self):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("CREATE TABLE historical_corpus(url,title,published_at,domain,channel)")
            for channel in ("dart", "hn"):
                conn.execute("INSERT INTO historical_corpus VALUES(?,?,?,?,?)",
                             (f"https://example.com/{channel}", "가상전자 사업보고서", "2024-03-01", "example.com", channel))
            conn.commit()
        with patch.object(dispatch.subprocess, "run", side_effect=OSError):
            result = dispatch.collect([self.article])
        self.assertEqual([row["url"] for row in result["items"]], ["https://example.com/dart"])
