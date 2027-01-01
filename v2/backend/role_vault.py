import re

import numpy as np

from . import financial, journal_search as journal, research
from .alternatives import blocked, sector_issuers


_RECEIPT = re.compile(re.escape(financial.FILING) + r"\d{14}")
_SENTENCE = re.compile(r"(?:[!?。]|\.(?!\d)|\n)+")
_LINK = re.compile(r"영향|의존|필요|유발|초래|이어지|이어졌|에 따라|때문|탓에|인해|면서|부담|요구|좌우|병목")
_RESOURCE = re.compile(r"([가-힣A-Za-z]{2,})\s*(?:수요|공급|확보|소비|비용|사용량|투자|부족)")
_OBJECT = re.compile(r"([가-힣A-Za-z]{2,})(?:을|를)\s*(?:연결|통합|결합|묶)")
_NUMBER = re.compile(r"\d+(?:\.\d+)*")
_LIMIT = re.compile(r"한계|제약|불가능|불충분|부족|실패|반박|미달|어렵|어려웠|쉽지 않|되지 않|할 수 없")
_DECLINE = re.compile(r"하락|둔화|감소|위축|축소|급락|악화|줄었|떨어졌")
_GROWTH = re.compile(r"상승|증가|확대|회복|개선|늘었|올랐")
_NEGATED = re.compile(r"(?:이|가|은|는|을|를)?\s*(?:없|아니|해소|극복|하지 않)")
ROLES = ("PINPOINT", "ANCHOR", "BRIDGE", "COUNTERWEIGHT")


def _filing(row, article, issuers):
    if not _RECEIPT.fullmatch(row["url"]):
        return None
    issuer = row["title"].partition(" ")[0]
    if research.issuer_mentioned(issuer, article):
        return f"언급 기업 {issuer}의 공시"
    if issuer in issuers:
        return f"{issuers[issuer]} 업종 비교용 {issuer} 공시"
    return None


def _counter(sentence, opposite):
    for strength, pattern in ((2, _LIMIT), (1, opposite)):
        for match in pattern.finditer(sentence):
            if not _NEGATED.match(sentence, match.end()):
                return strength
    return 0


def _evidence(text, focus, terms, opposite, rss):
    evidence = {}
    parts = _SENTENCE.split(text)
    if rss and not text.endswith(("다", "요")):
        parts.pop()
    for part in parts:
        sentence = part.strip()
        objects = _OBJECT.findall(sentence)
        if _LINK.search(sentence):
            objects.extend(word for word in _RESOURCE.findall(sentence)
                           if not word.endswith(("은", "는")) and research.nouns(word) == [word])
        counter = _counter(sentence, opposite)
        if not (objects or counter) or not focus & journal.literal(sentence):
            continue
        if journal.literal(" ".join(objects)) - terms:
            evidence.setdefault("BRIDGE", (2, f"개념 간 연결 후보: {sentence}"))
        if counter > evidence.get("COUNTERWEIGHT", (0, ""))[0]:
            evidence["COUNTERWEIGHT"] = (counter, f"전제 대조 후보: {sentence}")
    return evidence


def _anchors(candidates):
    if not candidates:
        return []
    window = sorted(candidates, key=lambda item: (-item[0], item[1]["id"]))[:journal.WINDOW]
    weights, rows = zip(*window)
    matrix = np.stack([v if isinstance(v, np.ndarray) else np.frombuffer(v, dtype="<f4")
                       for v in (row["vector"] for row in rows)], dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    np.divide(matrix, norms, out=matrix, where=norms > 0)
    dates = np.array([row["day"] for row in rows])
    fixes = np.array([bool(journal.CORRECTION.search(row["title"])) for row in rows])
    prior = np.array(weights, dtype=float) * (1 + fixes)
    rank = journal.reverse_rank(matrix, dates, fixes, prior / prior.sum())
    return [rows[i] for i in np.argsort(-rank * prior, kind="stable")]


def select(query, rows, scores):
    result = {row["id"]: dict(roles=[], selected=None, reason="관련 근거 부족") for row in rows}
    query = re.split(r"[|｜]|\s+[-–—]\s+", query, maxsplit=1)[0]
    words = journal.literal(query)
    if not words:
        return result
    focus = {word for word in words if journal.concepts(word)} or words
    numbers = set(_NUMBER.findall(query))
    article = dict(title=query, text="")
    issuers = sector_issuers(article)
    terms = journal.terms(query)
    opposite = _GROWTH if _DECLINE.search(query) else _DECLINE
    anchors = []
    pools = {role: [] for role in ROLES}
    for row in rows:
        key = row["id"]
        text = row["excerpt"].strip()
        if not text or scores[key] <= 0:
            continue
        if row["provider"] != "OpenDART":
            passage = (row["title"] + " " + text).lower()
            if not any(word in passage for word in focus):
                continue
        if blocked(row["url"], ()) or research.mirror(row["url"]):
            result[key]["reason"] = "사용할 수 없는 출처"
            continue
        if row["provider"] == "OpenDART":
            filing = _filing(row, article, issuers)
            if not filing:
                continue
            evidence = {"PINPOINT": (2, f"{filing}: {text}")}
        else:
            shared = words & journal.literal(row["title"])
            if not (focus & shared or focus & journal.literal(text)):
                continue
            overlap = len(shared) + len(numbers.intersection(_NUMBER.findall(row["title"])))
            event = focus & shared and overlap >= min(2, len(words) + len(numbers))
            if event and row["day"]:
                anchors.append((float(scores[key]) * overlap, row))
            evidence = _evidence(text, focus | shared if event else focus, terms, opposite,
                                 row["provider"].endswith("RSS"))
        for role, (strength, reason) in evidence.items():
            pools[role].append((strength, row, reason))
    for pool in pools.values():
        pool.sort(key=lambda item: (-item[0], -scores[item[1]["id"]], item[1]["id"]))
    pools["ANCHOR"] = [(2, row, f"질의어 일치·시간 방향 중심성 후보: {row['title']}")
                       for row in _anchors(anchors)]

    used_urls, used_text = set(), set()

    def available(row):
        return row["url"] not in used_urls and row["excerpt"].strip() not in used_text

    for role, pool in pools.items():
        for _, row, reason in pool:
            record = result[row["id"]]
            record["roles"].append(role)
            record["reason"] = reason

    def choose(role):
        for _, row, reason in pools[role]:
            if available(row):
                result[row["id"]].update(selected=role, reason=reason)
                used_urls.add(row["url"])
                used_text.add(row["excerpt"].strip())
                break

    choose("PINPOINT")
    choose("ANCHOR")

    def priority(role):
        strengths = [s for s, row, _ in pools[role] if available(row)]
        return (-strengths[0], strengths.count(strengths[0])) if strengths else (0, 0)

    for role in sorted(("BRIDGE", "COUNTERWEIGHT"), key=priority):
        choose(role)
    return result
