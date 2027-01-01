import json
import unittest

from v2.backend import refresh_snapshot as refresh


class PublicExamples(unittest.TestCase):
    def test_tables_without_photos_keep_existing_media(self):
        article = dict(image="cover", photos=[dict(url="cover")])
        tables = [{"rows": [["2027"]]}]
        result = refresh.with_photos(dict(article=article, sources=[article]), dict(tables=tables))
        for row in (result["article"], result["sources"][0]):
            self.assertEqual(row, dict(article, tables=tables))

    def test_public_examples_have_exact_original_citations(self):
        for data in json.loads(refresh.SNAP.read_text())["analyses"]:
            self.assertEqual(data.get("citation_version"), 1)
            for claim in data["claims"]:
                original = claim["citations"][0]
                self.assertEqual((original["source_index"], original["role"]), (1, "original"))
                self.assertEqual(original["quote"], claim["text"])
                for citation in claim["citations"]:
                    source = data["sources"][citation["source_index"] - 1]
                    self.assertEqual(source["url"], citation["url"])
                    self.assertEqual(source[citation["field"]][citation["start"]:citation["end"]], citation["quote"])
                self.assertFalse(claim["evidence_indices"])

    def test_unrelated_forecast_does_not_join_grok_sources(self):
        data = next(a for a in json.loads(refresh.SNAP.read_text())["analyses"] if "그록" in a["article"]["title"])
        forecast = dict(data["alternatives"][0], role="past_prediction_receipt", title="물가 전망",
                        url="https://example.org/rates", text="기준금리 3% 동결 전망을 공개했다.")
        result = refresh.upgrade_public(dict(data, alternatives=[*data["alternatives"], forecast]))
        urls = [s["url"] for s in result["sources"]]
        self.assertNotIn(forecast["url"], urls)
        self.assertTrue(result["alternatives"])
        for row in result["alternatives"]:
            self.assertEqual(urls.count(row["url"]), 1)
            self.assertNotIn("금리", row["title"])
        self.assertEqual(result["viz"]["source_audit"]["kpi"]["independent"],
                         data["viz"]["source_audit"]["kpi"]["independent"])
