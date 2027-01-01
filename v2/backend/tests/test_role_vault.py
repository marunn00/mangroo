import unittest

import numpy as np

from v2.backend import financial
from v2.backend.role_vault import select


def row(key, title, excerpt, *, provider="기관 RSS", url=None, scale=1):
    vector = np.zeros(384, dtype="<f4")
    vector[0] = scale
    return dict(id=key, title=title, excerpt=excerpt, provider=provider,
                url=url or f"https://example.org/news/{key}", day=f"2025-01-{key:02}",
                vector=vector.tobytes())


class RoleVaultTest(unittest.TestCase):
    def test_time_graph_uses_cosine_and_query_not_vector_size(self):
        rows = [row(i, "해솔 조선소", f"해솔 조선소가 {i}호선을 진수했다.", scale=6 if i == 2 else 2)
                for i in (1, 2, 3)]
        rows.append(row(4, "농장 파종", "지역 농장이 파종을 시작했다."))
        scores = {1: .8, 2: .8, 3: .8, 4: .99}
        result = select("해솔 조선소 진수", rows, scores)
        self.assertEqual(result[3]["selected"], "ANCHOR")
        self.assertEqual(result[4]["roles"], [])
        self.assertEqual(select("농장 파종", rows, scores)[3]["roles"], [])
        self.assertEqual(result, select("해솔 조선소 진수", rows[::-1], scores))

    def test_same_day_successors_are_not_rewarded_for_larger_norm(self):
        rows = [row(i, "해솔 조선소", f"해솔 조선소가 {i}호선을 진수했다.", scale=6 if i == 2 else 2)
                for i in (1, 2, 3)]
        rows[2]["day"] = rows[1]["day"]
        result = select("해솔 조선소", rows, {1: .85, 2: .84, 3: .86})
        self.assertEqual(result[3]["selected"], "ANCHOR")

    def test_int8_and_fp32_share_the_normalized_graph(self):
        rows = [row(i, "해솔 조선소", f"해솔 조선소가 {i}호선을 진수했다.") for i in (1, 2, 3)]
        rows[2]["day"] = rows[1]["day"]
        scores = {1: .88, 2: .84, 3: .86}
        expected = select("해솔 조선소", rows, scores)
        self.assertEqual(expected[3]["selected"], "ANCHOR")
        for record, scale in zip(rows, (60, 127, 30)):
            record["vector"] = np.frombuffer(record["vector"], dtype="<f4").astype(np.int8) * scale
        self.assertEqual(select("해솔 조선소", rows, scores), expected)

    def test_concept_expansion_alone_never_supports_another_topic(self):
        rows = [row(1, "전기차 운송", "전기차 수출이 늘면서 선박 수요가 증가했다. 전기차 생산은 감소했다.")]
        self.assertEqual(select("배터리 표준 개정", rows, {1: .98})[1]["roles"], [])

    def test_event_precedes_topic_and_does_not_get_spent_on_bridge(self):
        rows = [row(1, "태양광 패널 인증 개편", "태양광 패널 인증이 바뀌면서 실험실 수요가 증가했다."),
                row(2, "장치 연동", "태양광 패널은 발전소와 가정용 배전반을 연결한다."),
                row(3, "태양광 신규 사업", "태양광 기업이 새 직원을 뽑는다."),
                row(4, "설치 현황", "태양광 판매량은 감소했다."),
                row(5, "검사 오류", "태양광 패널은 흐린 날 출력 측정에 실패했다.")]
        result = select("태양광 패널 인증 개편", rows, {1: .93, 2: .6, 3: .98, 4: .85, 5: .7})
        self.assertEqual(result[1]["selected"], "ANCHOR")
        self.assertEqual(result[2]["selected"], "BRIDGE")
        self.assertNotIn("ANCHOR", result[3]["roles"])
        self.assertEqual(result[5]["selected"], "COUNTERWEIGHT")

    def test_shared_mechanism_does_not_displace_only_explicit_limit(self):
        rows = [row(1, "운영 현황", "풍력 설비가 늘면서 정비사 수요가 늘었다. 풍력 설비는 안전 시험에 실패했다."),
                row(2, "수출입", "풍력 설비를 수출하면서 선박 수요가 늘었다.")]
        result = select("풍력 설비", rows, {1: .95, 2: .8})
        self.assertEqual(result[1]["selected"], "COUNTERWEIGHT")
        self.assertEqual(result[2]["selected"], "BRIDGE")

    def test_only_related_primary_filing_qualifies(self):
        receipt = financial.FILING + "20250101000001"
        text = "매출 20억 원, 영업이익 2억 원"
        rows = [row(1, "해솔조선 실적", text),
                row(2, "해솔조선 연결 실적", text, provider="OpenDART", url=receipt),
                row(3, "새봄농장 실적", text, provider="OpenDART", url=receipt[:-1]+"2"),
                row(4, "해솔조선 실적", text, provider="OpenDART")]
        result = select("해솔조선 매출", rows, {1: .91, 2: .6, 3: .8, 4: .99})
        self.assertEqual(result[2]["selected"], "PINPOINT")
        self.assertEqual([key for key, info in result.items() if info["selected"]], [2])
        for key in (1, 3, 4):
            self.assertNotIn("PINPOINT", result[key]["roles"])

    def test_connections_and_limits_require_local_evidence(self):
        rows = [row(1, "물류", "화물선이 늘면서 항만 수요가 늘었다."),
                row(2, "운항 시험", "화물선은 시험 운항 중 두 차례 접안에 실패했다."),
                row(3, "화물선", "화물선이 입항했다. 과수원은 인력 부족으로 수확에 실패했다."),
                row(4, "화물선", "화물선 운항에는 제약이 없다."),
                row(5, "화물선", "화물선과 항만을 소개했다.")]
        result = select("화물선 운항 확대", rows, {i: .5 + i / 20 for i in range(1, 6)})
        self.assertEqual(result[1]["selected"], "BRIDGE")
        self.assertEqual(result[2]["selected"], "COUNTERWEIGHT")
        for i in (1, 2):
            self.assertIn(rows[i-1]["excerpt"][:-1], result[i]["reason"])
        for i in (3, 4, 5):
            self.assertFalse(set(result[i]["roles"]) & {"BRIDGE", "COUNTERWEIGHT"})

    def test_resource_modifier_cannot_be_a_subject_or_conjunction(self):
        rows = [row(1, "운송", "화물선 운임은 비용 부담이 커지면서 변동했다."),
                row(2, "운송", "화물선 운항에 날씨 변화와 공급 차질이 영향을 줬다."),
                row(3, "운송", "화물선 업체는 비용 압박에 영향을 받았다.")]
        result = select("화물선 운항", rows, {1: .9, 2: .8, 3: .7})
        for info in result.values():
            self.assertNotIn("BRIDGE", info["roles"])

    def test_rss_tail_cannot_supply_a_missing_relation(self):
        tail = "화물선 운항이 늘면서 항만 수요에 미치는 영"
        rows = [row(1, "물류", "운항이 재개됐다. " + tail),
                row(2, "운송", "화물선 운항이 늘면서 선원 수요가 늘었다. " + tail)]
        result = select("화물선 운항", rows, {1: .95, 2: .7})
        self.assertEqual(result[1]["roles"], [])
        self.assertEqual(result[2]["selected"], "BRIDGE")
        self.assertNotIn(tail, result[2]["reason"])

    def test_duplicate_document_keeps_ids_but_cannot_fill_another_role(self):
        rows = [row(1, "철도", "철도 연장에 따라 자갈 수요가 증가했다."),
                row(2, "철도", "철도 운행이 감소했다.", url="https://example.org/news/1"),
                row(3, "철도", "철도 연장에 따라 자갈 수요가 증가했다.")]
        result = select("철도 연장", rows, {1: .9, 2: .8, 3: .7})
        self.assertEqual(set(result), {1, 2, 3})
        self.assertIn("COUNTERWEIGHT", result[2]["roles"])
        self.assertEqual(sum(info["selected"] is not None for info in result.values()), 1)

    def test_no_source_support_abstains(self):
        rows = [row(1, "조선소", ""), row(2, "농업", "작황이 악화됐다.")]
        result = select("조선소", rows, {1: .9, 2: .99})
        for info in result.values():
            self.assertEqual(set(info), {"roles", "selected", "reason"})
            self.assertEqual(info["roles"], [])
            self.assertIsNone(info["selected"])
            self.assertIsInstance(info["reason"], str)
        self.assertEqual(select("조선소", [], {}), {})

    def test_raw_records_cannot_bypass_source_restrictions(self):
        urls = ("https://mirror.example.org/a", "ftp://example.org/b", "https://news.naver.com/c")
        rows = [row(i, "풍력 설비", "풍력 설비가 늘면서 정비사 수요가 증가했다. 풍력 설비 시험에 실패했다.",
                    url=url) for i, url in enumerate(urls, 1)]
        result = select("풍력 설비", rows, {1: .9, 2: .8, 3: .7})
        self.assertEqual(set(result), {1, 2, 3})
        for info in result.values():
            self.assertEqual(info["roles"], [])
            self.assertIsNone(info["selected"])
