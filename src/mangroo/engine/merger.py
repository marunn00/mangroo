"""Rule-first + FTS5/Vector RRF pre-filtered event merger."""

from __future__ import annotations

from typing import Any

from mangroo.collectors.normalizer import _nouns
from mangroo.config import MERGE_COSINE_THRESHOLD
from mangroo.storage.hybrid_index import HybridIndex, cosine_similarity, embed_text
from mangroo.storage.ledger import BiTemporalLedger


class EventMerger:
    """Merge incoming canonical documents via deterministic rules first, then FTS5+Vec RRF."""

    def __init__(
        self,
        ledger: BiTemporalLedger,
        index: HybridIndex,
        *,
        cosine_threshold: float = MERGE_COSINE_THRESHOLD,
    ) -> None:
        self.ledger = ledger
        self.index = index
        self.cosine_threshold = cosine_threshold

    def decide_target(self, doc: dict[str, Any]) -> tuple[str, bool, str, float]:
        """Determine canonical event_id, whether merged into an existing event, reason, and similarity."""
        rcept_no = doc.get("rcept_no")
        if rcept_no:
            existing_doc = self.ledger.find_doc_by_rcept_no(str(rcept_no))
            if existing_doc:
                return str(existing_doc["event_id"]), True, "rule:rcept_no", 1.0

        source = str(doc.get("source") or "")
        proposed_event_id = str(doc["event_id"])
        if source in ("dart", "koneps"):
            existing_ev = self.ledger.get_event(proposed_event_id)
            if existing_ev:
                return proposed_event_id, True, f"rule:{source}_canonical_key", 1.0
            return proposed_event_id, False, f"new:{source}_canonical_key", 0.0

        url = str(doc.get("url") or "")
        if url:
            existing_url = self.ledger.find_doc_by_url(url)
            if existing_url:
                return str(existing_url["event_id"]), True, "rule:url", 1.0

        query_text = f"{doc.get('title', '')} {doc.get('summary', '')}"
        title_words = set(_nouns(doc.get("title", "").casefold()))
        hits = self.index.search_rrf(query_text, limit=5)
        best_event_id: str | None = None
        best_sim = 0.0
        doc_vec = embed_text(query_text, dim=self.index.dim) if hits else []
        for hit in hits:
            cand = self.ledger.get_event(hit["event_id"])
            if not cand:
                continue
            # Never allow secondary RSS rehashes to overwrite or supersede primary disclosures.
            if source == "rss" and cand["source"] in ("dart", "koneps"):
                continue
            # A vector hit may belong to an old revision, not today's headline.
            other_words = set(_nouns(cand["title"].casefold()))
            if not title_words.intersection(other_words):
                continue
            if len(title_words & other_words) < self.cosine_threshold * min(len(title_words), len(other_words)):
                continue
            ev_vec = embed_text(f"{cand['title']} {cand['summary']}", dim=self.index.dim)
            sim = cosine_similarity(doc_vec, ev_vec)
            if sim >= self.cosine_threshold and sim > best_sim:
                best_sim = sim
                best_event_id = str(hit["event_id"])
        if best_event_id is not None:
            return best_event_id, True, "rrf_vec_merge", round(best_sim, 4)

        return proposed_event_id, False, "new:distinct_event", 0.0

    def merge_and_ingest(
        self,
        doc: dict[str, Any],
        *,
        ingested_at: str | None = None,
        in_transaction: bool = False,
    ) -> dict[str, Any]:
        """Resolve event identity, ingest into bi-temporal ledger, and update hybrid index."""
        target_event_id, merged, reason, similarity = self.decide_target(doc)
        enriched = dict(doc)
        enriched["event_id"] = target_event_id
        folded = self.ledger.ingest_document(enriched, ingested_at=ingested_at, in_transaction=in_transaction)
        self.index.index_document(
            doc_id=str(enriched["doc_id"]),
            event_id=target_event_id,
            title=str(enriched["title"]),
            summary=str(enriched.get("summary") or enriched["title"]),
            body_text=str(enriched.get("raw_text") or enriched.get("summary") or ""),
            in_transaction=in_transaction,
        )
        return {
            "doc_id": str(enriched["doc_id"]),
            "event_id": target_event_id,
            "merged": merged,
            "reason": reason,
            "similarity": similarity,
            "revision_count": folded["revision_count"],
            "folded": folded,
        }
