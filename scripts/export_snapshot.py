#!/usr/bin/env python3
"""Write a public briefing snapshot. No secrets and no home paths."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mangroo.api.server import MangrooService  # noqa: E402
from mangroo.engine.article_analyzer import analyze_article, sample_analyses  # noqa: E402
from mangroo.engine.storm_bridge import budget, snapshot_reports
from mangroo.ports import safe_url
from mangroo.collectors.registry import load_taxonomy  # noqa: E402
from mangroo.config import DEFAULT_DB_PATH, SNAPSHOT_MAX_EVENTS  # noqa: E402
from mangroo.models import project_public_extract  # noqa: E402
from mangroo.storage.analytics_views import build_snapshot_viz, wiki_card  # noqa: E402
from mangroo.storage.ledger import utc_now_iso  # noqa: E402

_PRIVATE_MARKS = ("/" + "Users/", "sk-", "ghp_", "github_pat_", "AKIA", "BEGIN PRIVATE")


def _public_facets(raw) -> dict:
    facets = raw if isinstance(raw, dict) else {}
    weights = facets.get("weights") if isinstance(facets.get("weights"), dict) else {}
    return {
        "domain": [code for code in facets.get("domain") or [] if isinstance(code, str)],
        "desk": [code for code in facets.get("desk") or [] if isinstance(code, str)],
        "geo": [code for code in facets.get("geo") or [] if isinstance(code, str)],
        "weights": {
            str(key): float(value)
            for key, value in weights.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        },
    }


def _public_extract(item: dict, text: str) -> dict:
    return project_public_extract(
        item.get("extract"),
        text,
        source=str(item.get("source") or ""),
        title=str(item.get("title") or ""),
    )


def _public_url(value: object) -> str:
    text = value if isinstance(value, str) else ""
    return safe_url(text) if text.startswith("https://") else ""


def _snapshot_facts(item: dict, service: MangrooService | None, *, live_only: bool) -> dict:
    """Public ledger facts only: bullets, chronology, evidence spans. Not the raw record."""
    raw: dict = {}
    event = None
    event_id = str(item.get("event_id") or "")
    if service is not None and event_id:
        try:
            event = service.ledger.get_event(event_id)
        except Exception:
            event = None
    if event and isinstance(event.get("facts"), dict):
        raw.update(event["facts"])
    brief_facts = item.get("facts") if isinstance(item.get("facts"), dict) else {}
    for key in ("bullets", "chronology", "evidence_spans"):
        if brief_facts.get(key):
            raw[key] = brief_facts[key]
    bullets = []
    for entry in raw.get("bullets") or []:
        if isinstance(entry, str) and entry.strip():
            bullets.append(entry.strip()[:180])
        elif isinstance(entry, dict):
            text = entry.get("text") if isinstance(entry.get("text"), str) else ""
            if text.strip():
                bullets.append(text.strip()[:180])
    if not bullets:
        for key in ("subject", "amount", "condition", "deadline"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                bullets.append({"label": key, "text": value.strip()[:160]})
    chronology = []
    for entry in raw.get("chronology") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("when") or entry.get("date"), str):
            continue
        row = {"when": (entry.get("when") or entry["date"])[:40], "label": str(entry.get("text") or "")[:180]}
        for key in ("label", "event_id"):
            if isinstance(entry.get(key), str) and entry[key].strip():
                row[key] = entry[key][:80]
        chronology.append(row)
    if not chronology and event is not None:
        try:
            history = service.ledger.get_event_history(event["event_id"]) if service is not None else []
        except Exception:
            history = []
        if live_only:
            history = _live_article_history(event, history)
        for row in history or [event]:
            when = str(row.get("valid_at") or "")
            if not when:
                continue
            chronology.append(
                {
                    "when": when[:40],
                    "label": "기재정정" if row.get("is_correction") else "게시",
                    "event_id": str(row.get("event_id") or event.get("event_id") or ""),
                }
            )
    spans = []
    for entry in raw.get("evidence_spans") or []:
        if not isinstance(entry, dict):
            continue
        quote = entry.get("quote") if isinstance(entry.get("quote"), str) else entry.get("evidence_quote")
        if not isinstance(quote, str) or not quote.strip():
            continue
        spans.append(
            {
                "quote": quote.strip()[:300],
                "source_url": _public_url(entry.get("source_url") or item.get("url")),
                "event_id": event_id,
                "char_start": entry.get("char_start"),
                "char_end": entry.get("char_end"),
            }
        )
    return {"bullets": bullets, "chronology": chronology, "evidence_spans": spans}


def _public_item(item: dict, service: MangrooService | None = None, *, live_only: bool = False) -> dict:
    brief = item.get("brief") if isinstance(item.get("brief"), dict) else {}
    line = brief.get("brief") or ""
    event = None
    if service is not None and item.get("event_id"):
        try:
            event = service.ledger.get_event(str(item.get("event_id")))
        except Exception:
            event = None
    url = _public_url(item.get("url")) or _public_url((event or {}).get("url"))
    return {
        "event_id": item.get("event_id"),
        "doc_id": item.get("doc_id"),
        "version": item.get("version"),
        "authority_tier": item.get("authority_tier"),
        "source": item.get("source"),
        "title": item.get("title"),
        "url": url,
        "valid_at": item.get("valid_at"),
        "is_correction": bool(item.get("is_correction")),
        "brief": line,
        "extract": _public_extract(item, line),
        "facts": _snapshot_facts(item, service, live_only=live_only),
        "facets": _public_facets(item.get("facets")),
    }


_DOSSIER_CORPS = ("00126380", "00413046")
_STANCE_LABELS = ("긍정·호재", "우려·반대", "중립·공시")


def _safe_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        return None


def _json_clean(value):
    try:
        text = json.dumps(value, ensure_ascii=False)
    except TypeError:
        return None
    for mark in _PRIVATE_MARKS:
        if mark in text:
            return None
    return value


def _as_dossier(raw):
    if not isinstance(raw, dict):
        return None
    if "dossier" in raw:
        if raw.get("status") != "ok" or not isinstance(raw.get("dossier"), dict):
            return None
        return _json_clean(raw["dossier"])
    if any(key in raw for key in ("corp_code", "name", "segments")):
        return _json_clean(raw)
    return None


def _stance_label(title: str, brief: str) -> str:
    text = f"{title} {brief}"
    if any(tok in text for tok in ("수출", "규제", "인증", "우려", "고시")):
        return "우려·반대"
    if any(tok in text for tok in ("증설", "기재정정", "체결", "낙찰", "상향")):
        return "긍정·호재"
    return "중립·공시"


def _stance_balance(items: list[dict]) -> dict:
    rows = []
    for item in items:
        title = str(item.get("title") or "")
        line = item.get("line") if isinstance(item.get("line"), str) else ""
        brief = item.get("brief") if isinstance(item.get("brief"), str) else line
        label = item.get("label") if item.get("label") in _STANCE_LABELS else _stance_label(title, brief)
        row = {
            "label": label,
            "event_id": item.get("event_id"),
            "title": title,
            "line": brief,
            "extract": _public_extract(item, f"{title}\n{brief}"),
        }
        premise = item.get("premise") if isinstance(item.get("premise"), str) else ""
        if label == "우려·반대":
            row["premise"] = premise or brief
        elif premise:
            row["premise"] = premise
        rows.append(row)
    counts = {label: sum(1 for row in rows if row["label"] == label) for label in _STANCE_LABELS}
    total = len(rows)
    ratios = {label: (round(counts[label] / total, 4) if total else 0.0) for label in _STANCE_LABELS}
    return {"counts": counts, "ratios": ratios, "items": rows}


def _api_balance(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("stance"), dict):
        return None
    stance = raw["stance"]
    counts = stance.get("counts")
    items = stance.get("items")
    if not isinstance(counts, dict) or not isinstance(items, list) or not items:
        return None
    if not any(label in counts for label in _STANCE_LABELS):
        return None
    return _json_clean(_stance_balance(items))


def _reading_view(raw: dict) -> dict | None:
    reading = raw.get("reading") if isinstance(raw.get("reading"), dict) else None
    if reading is None and any(key in raw for key in ("wiki", "youtube", "blog")):
        reading = raw
    if not isinstance(reading, dict):
        return None
    view: dict = {}
    for key in ("wiki", "youtube", "blog", "highlight"):
        if key in reading:
            view[key] = reading[key]
    reasons: list[str] = []
    if isinstance(reading.get("reasons"), list):
        reasons.extend(str(item) for item in reading["reasons"] if item)
    elif isinstance(reading.get("reason"), str) and reading["reason"]:
        reasons.append(reading["reason"])
    for key in ("wiki", "youtube", "blog"):
        block = reading.get(key)
        seq = block if isinstance(block, list) else [block] if isinstance(block, dict) else []
        for item in seq:
            if isinstance(item, dict) and item.get("reason"):
                reasons.append(str(item["reason"]))
    if reasons:
        view["reasons"] = reasons
    return view or None


def _extra_slices(service: MangrooService, public_items: list[dict], *, live_only: bool) -> tuple[list, dict, dict]:
    dossiers: list = []
    reading_out: dict = {}
    api_balance = None
    dossier_fn = getattr(service, "dossier", None)
    if not live_only and callable(dossier_fn):
        for corp in _DOSSIER_CORPS:
            item = _as_dossier(_safe_call(dossier_fn, corp))
            if item is not None:
                dossiers.append(item)
    read_fn = getattr(service, "reading", None)
    if callable(read_fn):
        for item in public_items:
            event_id = str(item.get("event_id") or "")
            if not event_id:
                continue
            raw = _safe_call(read_fn, event_id, lens="semi_sales", depth="실무")
            if not isinstance(raw, dict):
                continue
            view = _reading_view(raw)
            if view is not None:
                clean = _json_clean(view)
                if clean is not None:
                    reading_out[event_id] = clean
            if api_balance is None:
                candidate = _api_balance(raw)
                if candidate and len(candidate.get("items") or []) >= max(1, len(public_items)):
                    api_balance = candidate
    stances = api_balance or _stance_balance(public_items)
    return dossiers, stances, reading_out


def _live_article_history(event: dict, history: list) -> list:
    """Drop fixtures, wiki rows, and non-correction revisions of a different URL."""
    current_url = str(event.get("url") or "")
    kept = []
    for row in history or []:
        if not isinstance(row, dict):
            continue
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        if row.get("source") == "wiki" or meta.get("collection_mode") != "live":
            continue
        row_url = str(row.get("url") or "")
        if not row.get("is_correction") and current_url and row_url and row_url != current_url:
            continue
        kept.append(row)
    return kept


def _snapshot_events(service: MangrooService, *, max_events: int, live_only: bool) -> list:
    if not live_only:
        return service.ledger.list_events(limit=max_events, live_only=False)
    rows = service.ledger.list_events(status="active", limit=-1, live_only=True)
    return [row for row in rows if row.get("source") != "wiki"][:max_events]


def _live_samples(service, reports):
    result = []
    for report in reports:
        citations = report.get("citations") or []
        if not citations:
            continue
        chosen_event = None
        chosen_analysis = None
        seen_eids: set[str] = set()
        for cite in citations:
            eid = str(cite.get("event_id") or "")
            if not eid or eid in seen_eids:
                continue
            seen_eids.add(eid)
            cand_event = service.ledger.get_event(eid)
            if not cand_event:
                continue
            cand_analysis = analyze_article(event_id=eid, service=service, live=False)
            if chosen_analysis is None or len(cand_analysis["claim_checks"]) > len(chosen_analysis["claim_checks"]):
                chosen_event, chosen_analysis = cand_event, cand_analysis
            if cand_analysis["claim_checks"]:
                break
        if chosen_event is None or chosen_analysis is None:
            continue
        service.analyses.save(chosen_analysis)
        result.append({"sample_id": report["slug"], "title": report["topic"],
                       "input": {"text": chosen_event["summary"], "url": chosen_event["url"], "live": False},
                       "analysis": chosen_analysis})
    return result


def build_snapshot(
    service: MangrooService,
    *,
    max_events: int = SNAPSHOT_MAX_EVENTS,
    live_only: bool = False,
    now: str | None = None,
    resolve_wiki: bool = False,
    include_storm: bool = False,
) -> dict:
    events = _snapshot_events(service, max_events=max_events, live_only=live_only)
    timelines = []
    traces = {}
    for event in events:
        history = service.ledger.get_event_history(str(event["event_id"]))
        if live_only:
            history = _live_article_history(event, history)
        timelines.append(
            {
                "event_id": event["event_id"],
                "source": event["source"],
                "title": event["title"],
                "valid_at": event["valid_at"],
                "ingested_at": event["ingested_at"],
                "event_seq": event["latest_seq"],
                "revisions": [
                    {
                        "event_seq": row["event_seq"],
                        "valid_at": row["valid_at"],
                        "invalid_at": row["invalid_at"],
                        "ingested_at": row["ingested_at"],
                        "superseded_by": row["superseded_by"],
                        "is_correction": row["is_correction"],
                        "summary": _json_clean(row["summary"]) or "",
                    }
                    for row in history
                ],
            }
        )
        trace = service.trace_event(str(event["event_id"]))
        if trace:
            traces[str(event["event_id"])] = trace
    limit = min(max_events, 100) if live_only else min(10, max_events)
    briefing = service.briefing(lens_id="semi_sales", limit=limit, live_llm=False, live_only=live_only) if events else {"items": []}
    public_items = [_public_item(item, service, live_only=live_only) for item in briefing.get("items") or []]
    dossiers, stances, reading = _extra_slices(service, public_items, live_only=live_only)
    taxonomy = load_taxonomy()
    domain_counts: dict[str, int] = {}
    for item in public_items:
        for code in item["facets"]["domain"]:
            domain_counts[code] = domain_counts.get(code, 0) + 1
    payload = {
        "generated_at": utc_now_iso(),
        "event_count": len(events),
        "briefing": {"items": public_items},
        "events": timelines,
        "traces": traces,
        "eval": {"status": "미실행"},
        "dossiers": dossiers,
        "stances": stances,
        "reading": reading,
        "taxonomy_version": str(taxonomy.get("version") or ""),
        "domain_counts": domain_counts,
        "sample_analyses": [] if live_only and include_storm else sample_analyses(),
        "viz_views": _compact_viz(build_snapshot_viz(service.ledger.conn, live_only=live_only, now=now)),
    }
    if include_storm:
        payload["storm_dossiers"] = snapshot_reports(service, events)
        payload["storm_budget"] = budget(service)
        if live_only:
            payload["sample_analyses"] = _live_samples(service, payload["storm_dossiers"])
    if resolve_wiki:
        for term, entry in payload["viz_views"]["mba_index"].items():
            try:
                entry["wiki"] = wiki_card(term, service.wiki_term(term))
            except Exception:
                entry["wiki"] = wiki_card(term, {})
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["snapshot_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return payload


def assert_public(text: str) -> None:
    for mark in _PRIVATE_MARKS:
        if mark in text:
            raise RuntimeError("snapshot contains a private marker")


_REQUIRED_ITEM_FIELDS = ("event_id", "doc_id", "source", "title", "valid_at", "brief", "extract", "facets")
_REQUIRED_FACET_FIELDS = ("domain", "desk", "geo", "weights")


def _compact_viz(viz: dict) -> dict:
    """Keep all counts, schemas, and representative provenance while staying under 600KB."""
    def trim(obj: object) -> object:
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if k == "event_ids" and isinstance(v, list) and len(v) > 4:
                    out[k] = v[:4]
                elif k in ("provenance", "references") and isinstance(v, list) and len(v) > 1:
                    out[k] = [trim(item) for item in v[:1]]
                elif k == "events" and isinstance(v, list) and len(v) > 2:
                    out[k] = [trim(item) for item in v[:2]]
                elif k == "claims" and isinstance(v, list) and len(v) > 1:
                    out[k] = [trim(item) for item in v[:1]]
                else:
                    out[k] = trim(v)
            return out
        if isinstance(obj, list):
            return [trim(item) for item in obj]
        return obj

    compacted = trim(viz)
    assert isinstance(compacted, dict)
    timeline = compacted.get("timeline")
    if isinstance(timeline, dict) and isinstance(timeline.get("items"), list) and len(timeline["items"]) > 50:
        timeline["items"] = timeline["items"][:50]
    mba_index = compacted.get("mba_index")
    if isinstance(mba_index, dict):
        for entry in mba_index.values():
            if isinstance(entry, dict) and isinstance(entry.get("related"), list) and len(entry["related"]) > 3:
                entry["related"] = entry["related"][:3]
    sankey = compacted.get("sankey")
    if isinstance(sankey, dict) and isinstance(sankey.get("nodes"), list) and len(sankey["nodes"]) > 60:
        kept_nodes = sankey["nodes"][:60]
        kept_ids = {n.get("id") for n in kept_nodes if isinstance(n, dict)}
        sankey["nodes"] = kept_nodes
        if isinstance(sankey.get("links"), list):
            sankey["links"] = [
                lk for lk in sankey["links"]
                if isinstance(lk, dict) and lk.get("source") in kept_ids and lk.get("target") in kept_ids
            ]
    return compacted


def _reject_private_viz(value: object) -> None:
    banned = {"body_text", "raw_text", "fenced_body", "base_report", "profile", "reader_profile", "summary"}
    if isinstance(value, dict):
        for key, item in value.items():
            if key in banned:
                raise RuntimeError("snapshot viz contains private data")
            _reject_private_viz(item)
        return
    if isinstance(value, list):
        for item in value:
            _reject_private_viz(item)
        return
    if isinstance(value, str) and any(mark in value for mark in _PRIVATE_MARKS):
        raise RuntimeError("snapshot viz contains a private marker")


def _validate_samples(samples: object, reports: list | None = None) -> None:
    if not isinstance(samples, list) or len(samples) != 3:
        raise RuntimeError("snapshot sample_analyses must contain 3 public examples")
    expected = tuple(report["slug"] for report in reports) if reports else ("correction", "policy", "ai_hype")
    if tuple(item.get("sample_id") for item in samples if isinstance(item, dict)) != expected:
        raise RuntimeError("snapshot sample ids are not the public trio")
    banned = {"body_text", "raw_text", "fenced_body", "profile", "reader_profile"}
    for item in samples:
        if not isinstance(item, dict):
            raise RuntimeError("snapshot sample is not an object")
        incoming = item.get("input")
        if not isinstance(incoming, dict) or not str(incoming.get("text") or "").strip():
            raise RuntimeError("snapshot sample is missing resubmit text")
        if incoming.get("event_id") not in (None, ""):
            raise RuntimeError("snapshot sample uses a synthetic event id")
        analysis = item.get("analysis")
        if not isinstance(analysis, dict) or not isinstance(analysis.get("claim_checks"), list):
            raise RuntimeError("snapshot sample is missing analysis")
        if not (analysis.get("input") or {}).get("paragraphs") or len(analysis["claim_checks"]) > 4:
            raise RuntimeError("snapshot sample needs readable text and at most four claims")
        _reject_sample_notes(analysis, banned)


def _reject_sample_notes(value: object, banned: set[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in banned:
                raise RuntimeError("snapshot sample contains private data")
            if key == "hitl_note" and item:
                raise RuntimeError("snapshot sample contains a private note")
            _reject_sample_notes(item, banned)
        return
    if isinstance(value, list):
        for item in value:
            _reject_sample_notes(item, banned)


def _validate_snapshot(payload: dict) -> None:
    if not isinstance(payload, dict):
        raise RuntimeError("snapshot payload is not an object")
    for banned in ("profile", "reader_profile", "compact", "markdown_path"):
        if banned in payload:
            raise RuntimeError("snapshot contains private profile data")
    taxonomy = load_taxonomy()
    if payload.get("taxonomy_version") != str(taxonomy.get("version") or ""):
        raise RuntimeError("taxonomy_version does not match the loaded taxonomy")
    counts = payload.get("domain_counts")
    if not isinstance(counts, dict):
        raise RuntimeError("snapshot missing taxonomy summary")
    events = payload.get("events")
    if not isinstance(events, list) or payload.get("event_count") != len(events):
        raise RuntimeError("event_count does not match events")
    items = (payload.get("briefing") or {}).get("items") if isinstance(payload.get("briefing"), dict) else None
    if not isinstance(items, list):
        raise RuntimeError("snapshot briefing items missing")
    seen: dict[str, int] = {}
    known = taxonomy.get("domains") or {}
    for item in items:
        if not isinstance(item, dict) or any(field not in item for field in _REQUIRED_ITEM_FIELDS):
            raise RuntimeError("snapshot item missing required fields")
        facets = item.get("facets")
        if not isinstance(facets, dict) or any(field not in facets for field in _REQUIRED_FACET_FIELDS):
            raise RuntimeError("snapshot item missing facets")
        for kind in ("domain", "desk", "geo"):
            if not isinstance(facets.get(kind), list):
                raise RuntimeError("snapshot facet is not a list")
        for code in facets["domain"]:
            if not isinstance(code, str) or code not in known:
                raise RuntimeError("snapshot domain is not in the taxonomy")
            seen[code] = seen.get(code, 0) + 1
    if seen != {str(code): int(count) for code, count in counts.items()}:
        raise RuntimeError("domain_counts do not match briefing items")
    viz = payload.get("viz_views")
    if not isinstance(viz, dict):
        raise RuntimeError("snapshot missing viz_views")
    for key in ("warning_pnl", "timeline", "sankey", "mba_hubs", "source_audit", "mba_index"):
        if key not in viz:
            raise RuntimeError(f"snapshot viz_views missing {key}")
    _reject_private_viz(viz)
    if payload.get("storm_dossiers") != [] or payload.get("sample_analyses") != []:
        _validate_samples(payload.get("sample_analyses"), payload.get("storm_dossiers"))
    body = {key: value for key, value in payload.items() if key != "snapshot_sha256"}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if payload.get("snapshot_sha256") != digest:
        raise RuntimeError("snapshot_sha256 mismatch")


def write_snapshot(payload: dict, dest: Path) -> None:
    _validate_snapshot(payload)
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    assert_public(text)
    parsed = json.loads(text)
    _validate_snapshot(parsed)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", encoding="utf-8", delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            reread = json.loads(tmp.read_text(encoding="utf-8"))
            _validate_snapshot(reread)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export a public live_snapshot.json from the ledger")
    ap.add_argument("--db", default=str(DEFAULT_DB_PATH))
    ap.add_argument("--out", default=str(APP_ROOT / "assets" / "live_snapshot.json"))
    args = ap.parse_args(argv)
    service = MangrooService(db_path=Path(args.db))
    try:
        live = bool(service.ledger.list_events(limit=1, live_only=True))
        payload = build_snapshot(
            service,
            live_only=live,
            include_storm=live,
            resolve_wiki=Path(args.db) == DEFAULT_DB_PATH,
        )
        dest = Path(args.out)
        write_snapshot(payload, dest)
    finally:
        service.close()
    print(f"snapshot events={payload['event_count']} -> {dest.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
