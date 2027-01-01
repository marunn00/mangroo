"""Claim check from getme-lens factcheck.py. Missing evidence ids stay uncertain."""

from __future__ import annotations

from mangroo.ports.getme_text import clip

VERDICTS = ("사실", "대체로 사실", "불확실", "반박됨")

# Four Korean labels collapse onto the three MANGROO verdicts. No evidence id can confirm.
_MANGROO = {
    "사실": "VERIFIED",
    "대체로 사실": "VERIFIED",
    "반박됨": "CONFLICT",
    "불확실": "UNVERIFIABLE",
    "VERIFIED": "VERIFIED",
    "CONFLICT": "CONFLICT",
    "UNVERIFIABLE": "UNVERIFIABLE",
}


def map_verdict(verdict, ids) -> str:
    """Return VERIFIED, CONFLICT, or UNVERIFIABLE. Empty ids are always UNVERIFIABLE."""
    if isinstance(ids, (str, bytes)) or ids is None:
        return "UNVERIFIABLE"
    try:
        present = any(True for _ in ids)
    except TypeError:
        return "UNVERIFIABLE"
    if not present:
        return "UNVERIFIABLE"
    return _MANGROO.get(verdict, "UNVERIFIABLE")


def check(run, claims, sources):
    def parse(data):
        checks = data["checks"]
        if len(checks) != len(claims):
            raise ValueError
        results = []
        for row in checks:
            verdict = row["verdict"]
            if verdict not in VERDICTS:
                raise ValueError
            ids = [
                i
                for i in row["ids"]
                if type(i) is int and 0 <= i < len(evidence) and evidence[i].strip()
            ]
            results.append((verdict if ids else "불확실", ids))
        return results

    evidence = [clip(s["snippet"], 210) for s in sources[:4]]
    checks = None
    if evidence:
        checks = run.chat(
            "근거만으로 주장 순서대로 checks 배열 반환. verdict(사실/대체로 사실/불확실/반박됨),"
            " ids(직접 근거 번호, 0부터). 부족하면 불확실.",
            dict(claims=claims, evidence=evidence),
            parse,
        )
    result = []
    for index, claim in enumerate(claims):
        if checks:
            verdict, ids = checks[index]
        else:
            ids = [j for j, source in enumerate(sources) if claim in source["snippet"]]
            verdict = "불확실"
        notes = run.db.execute("SELECT note,url FROM notes WHERE claim=?", (claim,))
        result.append(
            dict(
                claim=claim,
                verdict=verdict,
                sources=[sources[j] for j in ids],
                feedback=[dict(note=n, url=u) for n, u in notes],
            )
        )
    return result
