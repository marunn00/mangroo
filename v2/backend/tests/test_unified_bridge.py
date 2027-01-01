import hashlib
import io
import json
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from v2.backend import api, hydrate, refresh_snapshot, synthesize, unified_bridge as bridge


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(synthesize, "RUNTIME", self.tmp))
        self.enterContext(patch.object(api, "ROOT", self.tmp))
        self.origin = "http://127.0.0.1"
        self.client = TestClient(api.app, base_url=self.origin, client=("127.0.0.1", 1234))

    def test_stream_to_cache_and_lore(self):
        text = '김대표는 “사업에 찬성합니다”라고 말했다. 김대표는 “사업에 반대합니다”라고 말했다.'
        with patch.object(api, "research", side_effect=lambda a, related: ([a], [])), \
                patch.object(synthesize, "generate", side_effect=RuntimeError):
            events = list(api.stream(text))
        item = json.loads(events[-1].split("data: ")[1])
        self.assertEqual([r["change"] for r in item["statements"]], ["CONSISTENT", "SHIFT"])
        self.assertEqual(api.cached(item["id"])["statements"], item["statements"])
        url = "/api/v2/reading/" + item["id"]
        self.assertEqual(self.client.get(url, headers={"origin":"https://example.org"}).status_code, 403)
        self.assertEqual(self.client.get(url+"?scope=read_only").json()["sources"], [])
        entry = self.client.get(url).json()["sources"][0]
        memory = self.tmp/"memory"
        memory.mkdir()
        (memory/"my_manual.md").write_text("- 비공개 설명\n")
        (memory/"redlines.md").write_text("- 사업\n")
        (memory/"reader_profile.md").write_text("- read_scope: read_only\n")
        log = memory/"read_log.md"
        def write(**fields):
            raw = "- " + json.dumps(entry | dict(read_at="2026-12-31", exposure_kind="event") | fields)
            log.write_text(raw)
            result = self.client.get(url).json()
            self.assertEqual(log.read_text(), raw)
            self.assertEqual(result["manual_entries"], 1)
            self.assertTrue(result["redline"])
            self.assertNotIn("비공개", json.dumps(result, ensure_ascii=False))
            return result["sources"]
        self.assertFalse(write(version="earlier"))
        self.assertFalse(write(exposure_kind="claim", claim_id="only-one"))
        self.assertTrue(write()[0]["read"])
        self.assertFalse(self.client.get(url+"?scope=frontier").json()["sources"])
        log.write_text("")
        self.assertFalse(self.client.get(url).json()["sources"])

    def test_memory_rejects_links(self):
        root = self.tmp/"memory"
        root.mkdir()
        (root/"redlines.md").symlink_to(self.tmp/"elsewhere")
        with self.assertRaises(OSError):
            bridge.reading({"sources":[]}, root, "all")

    def test_public_spans_and_tampered_cache(self):
        book = json.loads(refresh_snapshot.SNAP.read_bytes())
        for data in book["analyses"] + book["claim_examples"]:
            self.assertTrue(bridge.attach(data)["cams"])
        saved = bridge.attach(book["analyses"][0])
        ref = saved["claims"][0]["citations"][0]
        self.assertEqual(saved["cams"][0]["quote_sha256"], hashlib.sha256(ref["quote"].encode()).hexdigest())
        saved["cams"][0]["quote_sha256"] = "0"*64
        with synthesize.db() as conn:
            conn.execute("INSERT INTO v2_1 VALUES(?,?,0)", (saved["id"], json.dumps(saved)))
        self.assertIsNone(api.cached(saved["id"]))
        self.assertEqual(self.client.get("/api/v2/library/read/"+saved["id"]).status_code, 409)
        del saved["cams"]
        saved["sources"][0]["provenance"] = {}
        with self.assertRaises(bridge.ChunkProvenanceError):
            bridge.attach(saved)

    def test_atomic_publish(self):
        path = self.tmp/"public.json"
        data = json.loads(refresh_snapshot.SNAP.read_bytes())
        with patch.object(refresh_snapshot, "SNAP", path):
            refresh_snapshot.publish(data)
            before = path.read_bytes()
            self.assertEqual(json.loads(before), data)
            with patch.object(refresh_snapshot.os, "replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    refresh_snapshot.publish(data)
            with self.assertRaises(ValueError):
                refresh_snapshot.publish(dict(data, extra="가"*200000))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(self.tmp.iterdir()), [path])

    def test_hwpx_live_and_oversized(self):
        url = "https://example.org/notice.hwpx?version=1"
        def archive(body):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("Contents/section0.xml", "<doc><p>"+body+"</p></doc>")
            return buf.getvalue()
        with patch.object(hydrate, "_get", return_value=(url, archive("입찰 본문"))):
            self.assertEqual(hydrate.hydrate(url)["text"], "입찰 본문")
        with patch.object(hydrate, "_get", return_value=(url, archive(" "*21_000_000))) as fetch:
            with self.assertRaises(hydrate.Rejected) as error:
                hydrate.hydrate(url)
            self.assertEqual(error.exception.code, "hwpx")
            self.assertEqual(fetch.call_count, 1)

    def test_pinned_dns_and_redirect(self):
        ip = "93.184.216.34"
        public = (0,0,0,"",(ip,443))
        private = (0,0,0,"",("127.0.0.1",443))
        url = "https://example.org/a"
        with patch.object(hydrate.socket, "getaddrinfo", return_value=[public]) as dns, \
                patch.object(hydrate.urllib3, "HTTPSConnectionPool") as pool:
            request = pool.return_value.urlopen
            reply = MagicMock(status=200)
            request.return_value = reply
            reply.get_redirect_location.return_value = None
            reply.read.return_value = b"page"
            self.assertEqual(hydrate._get(url, time.monotonic()+5), (url,b"page"))
            self.assertEqual(pool.call_args.args, (ip,443))
            self.assertEqual(pool.call_args.kwargs["assert_hostname"], "example.org")
            self.assertEqual(pool.call_args.kwargs["server_hostname"], "example.org")
            self.assertEqual(request.call_args.kwargs["headers"]["Host"], "example.org")
            self.assertFalse(request.call_args.kwargs["redirect"])
            reply.get_redirect_location.return_value = True
            for host in ("n.news.naver.com", "namu.wiki.", "mirror.example", "collector.com.tr", "internal.example"):
                reply.headers = {"Location":"https://"+host+"/"}
                dns.side_effect = [[public],[public,private]]
                lookups = dns.call_count
                before = request.call_count
                with self.assertRaises(hydrate.Rejected):
                    hydrate._get(url,time.monotonic()+5)
                self.assertEqual(request.call_count, before+1)
                self.assertEqual(dns.call_count-lookups, 2 if host == "internal.example" else 1)
