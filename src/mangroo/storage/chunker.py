"""Parent-child structural chunking with CAMS offsets into one canonical string."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from functools import cache
from typing import Any
from urllib.parse import urlsplit

# A shorter parent is too thin to answer a search, so it merges with the neighboring non-atomic paragraph.
MIN_PARENT_CHARS = 220
# A longer parent is too coarse for sentence search, so it splits on sentence boundaries.
# Atomic tables and clauses stay whole even if they exceed 900, because cutting a table row
# or a 제N조 article drops the condition that makes the sentence true.
MAX_PARENT_CHARS = 900

_PROFILES = frozenset({"filing_table", "rfp_clause", "news_article", "wiki_summary"})
_CLAUSE_RE = re.compile(r"^\s*제\d+조(?:의\d+)?")
_SENTENCE_END_RE = re.compile(r"[.!?。]")
_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_URL_RE = re.compile(r"^https?://\S+$")
_TIERS = frozenset({"T1", "T2", "T3", "T4"})
_META_FIELDS = (
    "doc_id",
    "source_id",
    "source_name",
    "source_url",
    "authority_tier",
    "published_at",
    "ingested_at",
    "event_id",
)
_OPTIONAL_FIELDS = ("issue_tracker_id", "topic_axis")
_PROVENANCE_FIELDS = (
    *_META_FIELDS,
    "facets",
    "parent_chunk_id",
    "char_start",
    "char_end",
    "evidence_quote",
    "quote_sha256",
    "span_verified",
)


class ChunkProvenanceError(ValueError):
    """A citation chunk has no proof that its quote is an unmodified source span."""


def parent_chunk_id(doc_id: str, local_parent_id: str) -> str:
    """Stable parent id. A parent chunk's provenance uses this value as itself."""
    return f"{doc_id}:{local_parent_id}"


def validate_provenance(provenance: dict, text: str) -> dict:
    """Reject any proof that is not an unmodified slice of text.

    text is not canonicalized, trimmed, or otherwise rewritten here. The quote and
    its SHA-256 have to match text[char_start:char_end] exactly, and span_verified
    has to be True. Anything older or edited without that proof fails closed.
    """
    if not isinstance(text, str):
        raise ChunkProvenanceError("text must be a string")
    validate_citation(provenance)
    if text[provenance["char_start"]:provenance["char_end"]] != provenance["evidence_quote"]:
        raise ChunkProvenanceError("evidence quote does not match the text span")
    return provenance


@cache
def _facet_codes():
    from mangroo.collectors.registry import load_taxonomy
    taxonomy = load_taxonomy()
    return {field: frozenset(taxonomy[field]) for field in ("domains", "desks", "geos")}


def _validated_facets(value):
    if not isinstance(value, dict) or not value.get("domain"):
        raise ChunkProvenanceError("missing domain facet")
    taxonomy = _facet_codes()
    for field, group in (("domain", "domains"), ("desk", "desks"), ("geo", "geos")):
        codes = value.get(field, [])
        if (not isinstance(codes, list) or any(not isinstance(c, str) or c not in taxonomy[group] for c in codes)
                or len(set(codes)) != len(codes)):
            raise ChunkProvenanceError(f"invalid {field} facet")
    desks = value.get("desk", [])
    if len(desks) > 3 or any(code.split(".")[0] not in value["domain"] for code in desks):
        raise ChunkProvenanceError("desk outside domain")
    weights = value.get("weights", {})
    if not isinstance(weights, dict) or any(k not in desks or type(w) not in (int, float)
                                           or not 0 <= w < float("inf") for k, w in weights.items()):
        raise ChunkProvenanceError("invalid desk weights")
    return value


def validate_citation(provenance: dict) -> dict:
    if not isinstance(provenance, dict):
        raise ChunkProvenanceError("provenance must be an object")
    allowed = set(_PROVENANCE_FIELDS) | set(_OPTIONAL_FIELDS)
    unknown = set(provenance) - allowed
    if unknown:
        raise ChunkProvenanceError("invalid provenance fields")
    for key in _PROVENANCE_FIELDS:
        if key not in provenance:
            raise ChunkProvenanceError(f"missing {key}")
    fields = {key: _plain_string(provenance[key], key) for key in _META_FIELDS}
    _validated_facets(provenance["facets"])
    _check_citation_values(fields)
    full_parent_id = _plain_string(provenance["parent_chunk_id"], "parent_chunk_id")
    prefix = fields["doc_id"] + ":"
    if not full_parent_id.startswith(prefix) or full_parent_id == prefix:
        raise ChunkProvenanceError("invalid parent_chunk_id")
    if provenance["span_verified"] is not True:
        raise ChunkProvenanceError("span_verified must be true")
    start = provenance["char_start"]
    end = provenance["char_end"]
    if type(start) is not int or type(end) is not int or start < 0 or end <= start:
        raise ChunkProvenanceError("invalid span")
    quote = provenance["evidence_quote"]
    if not isinstance(quote, str) or len(quote) != end - start or not quote.strip():
        raise ChunkProvenanceError("invalid evidence_quote")
    digest = hashlib.sha256(quote.encode("utf-8")).hexdigest()
    stored_hash = provenance["quote_sha256"]
    if not isinstance(stored_hash, str) or _SHA256_RE.fullmatch(stored_hash) is None or stored_hash != digest:
        raise ChunkProvenanceError("quote hash does not match the text span")
    for key in _OPTIONAL_FIELDS:
        if key not in provenance:
            continue
        _plain_string(provenance[key], key)
    return provenance


def chunk_document(text: str, *, meta: dict) -> dict:
    """Split one document into parent blocks and sentence spans.

    Offsets are CAMS indexes into the returned canonical string.
    search_text carries a zero-token structural header and is not part of the span.
    Every parent and child carries nested provenance for that same coordinate text.
    """
    citation = _citation_fields(meta)
    if not isinstance(text, str) or not text.strip():
        raise ChunkProvenanceError("missing evidence text")
    info = meta
    canonical = text
    profile = str(info.get("chunk_profile") or "news_article")
    if profile not in _PROFILES:
        profile = "news_article"
    blocks = _recursive_blocks(canonical, profile) if profile in {"news_article", "wiki_summary"} else []
    if not blocks:
        blocks = _apply_length(canonical, _structure_split(canonical, profile))
    parents: list[dict[str, Any]] = []
    sentences: list[dict[str, Any]] = []
    for block in blocks:
        local_parent_id = f"p{len(parents):04d}"
        parent_text = canonical[block["start"] : block["end"]]
        parents.append(
            {
                "parent_id": local_parent_id,
                "text": parent_text,
                "char_start": block["start"],
                "char_end": block["end"],
                "atomic": block["atomic"],
                "provenance": _provenance(citation, canonical, local_parent_id, block["start"], block["end"]),
            }
        )
        header_cells = _header_cells(parent_text) if block["kind"] == "table" else []
        for start, end, sentence in _sentence_spans(canonical, block):
            sentences.append(
                {
                    "sentence_id": f"s{len(sentences):04d}",
                    "parent_id": local_parent_id,
                    "text": sentence,
                    "search_text": _search_text(info, block["kind"], sentence, header_cells),
                    "char_start": start,
                    "char_end": end,
                    "provenance": _provenance(citation, canonical, local_parent_id, start, end),
                }
            )
    return {"canonical": canonical, "parents": parents, "sentences": sentences}


def _citation_fields(meta: dict) -> dict[str, Any]:
    if not isinstance(meta, dict):
        raise ChunkProvenanceError("metadata must be an object")
    if any(key in meta for key in ("provenance", "char_start", "char_end", "parent_chunk_id",
                                    "evidence_quote", "quote_sha256", "span_verified")):
        raise ChunkProvenanceError("chunk evidence must be derived from source text")
    fields = {key: _plain_string(meta[key], key) if key in meta else _missing(key) for key in _META_FIELDS}
    fields["facets"] = _validated_facets(meta.get("facets"))
    _check_citation_values(fields)
    for key in _OPTIONAL_FIELDS:
        if key not in meta:
            continue
        fields[key] = _plain_string(meta[key], key)
    return fields


def _missing(key: str) -> str:
    raise ChunkProvenanceError(f"missing {key}")


def _plain_string(value: object, key: str) -> str:
    if isinstance(value, str) and value.strip() != "" and value == value.strip():
        return value
    raise ChunkProvenanceError(f"invalid {key}")


def _check_citation_values(fields: dict[str, str]) -> None:
    if fields["authority_tier"] not in _TIERS:
        raise ChunkProvenanceError("invalid authority_tier")
    try:
        url = urlsplit(fields["source_url"])
        if not url.hostname or url.username is not None or _URL_RE.fullmatch(fields["source_url"]) is None:
            raise ValueError
    except ValueError as error:
        raise ChunkProvenanceError("invalid source_url") from error
    for key in ("published_at", "ingested_at"):
        if _DATETIME_RE.fullmatch(fields[key]) is None:
            raise ChunkProvenanceError(f"invalid {key}")
        try:
            datetime.fromisoformat(fields[key].replace("Z", "+00:00"))
        except ValueError as error:
            raise ChunkProvenanceError(f"invalid {key}") from error


def _provenance(citation: dict[str, Any], canonical: str, local_parent_id: str, start: int, end: int) -> dict:
    provenance: dict[str, Any] = {
        **citation,
        "parent_chunk_id": parent_chunk_id(citation["doc_id"], local_parent_id),
        "char_start": start,
        "char_end": end,
        "evidence_quote": "",
        "quote_sha256": "",
        "span_verified": True,
    }
    if type(start) is int and type(end) is int and 0 <= start < end <= len(canonical):
        quote = canonical[start:end]
        provenance["evidence_quote"] = quote
        provenance["quote_sha256"] = hashlib.sha256(quote.encode("utf-8")).hexdigest()
    return validate_provenance(provenance, canonical)


def _recursive_blocks(canonical: str, profile: str) -> list[dict[str, Any]]:
    try:
        from chonkie import RecursiveChunker

        splitter = RecursiveChunker(tokenizer="character", chunk_size=MAX_PARENT_CHARS)
        kind = "wiki" if profile == "wiki_summary" else "para"
        blocks = []
        cursor = 0
        for chunk in splitter.chunk(canonical):
            start, end = chunk.start_index, chunk.end_index
            if not cursor <= start < end <= len(canonical):
                return []
            if canonical[cursor:start].strip() or canonical[start:end] != chunk.text:
                return []
            if chunk.text.strip():
                blocks.append({"start": start, "end": end, "atomic": False, "kind": kind})
            cursor = end
        return [] if canonical[cursor:].strip() else _merge_short_blocks(blocks)
    except Exception:
        return []


def _structure_split(canonical: str, profile: str) -> list[dict[str, Any]]:
    lines = _lines(canonical)
    blocks: list[dict[str, Any]] = []
    index = 0
    total = len(lines)
    while index < total:
        content = _visible(lines[index][2])
        if content.strip() == "":
            index += 1
            continue
        if _is_table_line(content):
            end_index = index + 1
            while end_index < total and _is_table_line(_visible(lines[end_index][2])):
                end_index += 1
            blocks.append(_block(canonical, lines, index, end_index, atomic=True, kind="table"))
            index = end_index
            continue
        if _CLAUSE_RE.match(content):
            end_index = index + 1
            while end_index < total and not _CLAUSE_RE.match(_visible(lines[end_index][2])):
                end_index += 1
            blocks.append(_block(canonical, lines, index, end_index, atomic=True, kind="clause"))
            index = end_index
            continue
        end_index = index + 1
        while end_index < total:
            nxt = _visible(lines[end_index][2])
            if nxt.strip() == "" or _is_table_line(nxt) or _CLAUSE_RE.match(nxt):
                break
            end_index += 1
        kind = "wiki" if profile == "wiki_summary" else "para"
        blocks.append(_block(canonical, lines, index, end_index, atomic=False, kind=kind))
        index = end_index
    return [block for block in blocks if block["end"] > block["start"]]


def _lines(canonical: str) -> list[tuple[int, int, str]]:
    rows: list[tuple[int, int, str]] = []
    cursor = 0
    for raw in canonical.splitlines(keepends=True):
        rows.append((cursor, cursor + len(raw), raw))
        cursor += len(raw)
    return rows


def _visible(raw: str) -> str:
    return raw.rstrip("\r\n")


def _is_table_line(content: str) -> bool:
    stripped = content.strip()
    if stripped.count("|") < 2:
        return False
    return stripped.startswith("|") or stripped.endswith("|")


def _block(
    canonical: str,
    lines: list[tuple[int, int, str]],
    start_index: int,
    end_index: int,
    *,
    atomic: bool,
    kind: str,
) -> dict[str, Any]:
    start = lines[start_index][0]
    end = lines[end_index - 1][1]
    while end > start and canonical[end - 1] in " \t\r\n":
        end -= 1
    while start < end and canonical[start] in " \t":
        start += 1
    return {"start": start, "end": end, "atomic": atomic, "kind": kind}


def _apply_length(canonical: str, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _merge_short_blocks(_split_long_blocks(canonical, blocks))


def _split_long_blocks(canonical: str, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sized: list[dict[str, Any]] = []
    for block in blocks:
        if block["atomic"] or block["end"] - block["start"] <= MAX_PARENT_CHARS:
            sized.append(block)
            continue
        sized.extend(_split_long_paragraph(canonical, block))
    return sized


def _split_long_paragraph(canonical: str, block: dict[str, Any]) -> list[dict[str, Any]]:
    spans = _prose_spans(canonical, block["start"], block["end"])
    if len(spans) <= 1:
        return [block]
    groups: list[tuple[int, int]] = []
    group_start, group_end = spans[0][0], spans[0][1]
    for sent_start, sent_end, _sentence in spans[1:]:
        if sent_end - group_start <= MAX_PARENT_CHARS:
            group_end = sent_end
            continue
        groups.append((group_start, group_end))
        group_start, group_end = sent_start, sent_end
    groups.append((group_start, group_end))
    pieces: list[dict[str, Any]] = []
    for piece_start, piece_end in groups:
        piece = {"start": piece_start, "end": piece_end, "atomic": False, "kind": block["kind"]}
        nested = _prose_spans(canonical, piece_start, piece_end)
        if piece_end - piece_start > MAX_PARENT_CHARS and len(nested) > 1:
            pieces.extend(_split_long_paragraph(canonical, piece))
        else:
            pieces.append(piece)
    return pieces


def _merge_short_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    index = 0
    while index < len(blocks):
        block = dict(blocks[index])
        index += 1
        if block["atomic"]:
            merged.append(block)
            continue
        while index < len(blocks) and not blocks[index]["atomic"]:
            if block["end"] - block["start"] >= MIN_PARENT_CHARS:
                break
            nxt = blocks[index]
            if nxt["end"] - block["start"] > MAX_PARENT_CHARS:
                break
            block["end"] = nxt["end"]
            block["kind"] = "para"
            index += 1
        if (
            block["end"] - block["start"] < MIN_PARENT_CHARS
            and merged
            and not merged[-1]["atomic"]
            and block["end"] - merged[-1]["start"] <= MAX_PARENT_CHARS
        ):
            merged[-1]["end"] = block["end"]
            continue
        merged.append(block)
    return merged


def _sentence_spans(canonical: str, block: dict[str, Any]) -> list[tuple[int, int, str]]:
    if block["kind"] == "table":
        return _row_spans(canonical, block["start"], block["end"])
    return _prose_spans(canonical, block["start"], block["end"])


def _row_spans(canonical: str, start: int, end: int) -> list[tuple[int, int, str]]:
    chunk = canonical[start:end]
    spans: list[tuple[int, int, str]] = []
    cursor = 0
    for raw in chunk.splitlines(keepends=True):
        body = _visible(raw)
        if body.strip():
            spans.append((start + cursor, start + cursor + len(body), body))
        cursor += len(raw)
    return spans


def _prose_spans(canonical: str, start: int, end: int) -> list[tuple[int, int, str]]:
    chunk = canonical[start:end]
    spans: list[tuple[int, int, str]] = []
    origin = 0
    index = 0
    limit = len(chunk)
    while index < limit:
        if not _is_sentence_boundary(chunk, index):
            index += 1
            continue
        finish = index + 1
        while finish < limit and chunk[finish] in "\"'”’)]」":
            finish += 1
        _append_trimmed(spans, chunk, start, origin, finish)
        origin = finish
        index = finish
    if origin < limit:
        _append_trimmed(spans, chunk, start, origin, limit)
    return spans


def _is_sentence_boundary(chunk: str, index: int) -> bool:
    char = chunk[index]
    if _SENTENCE_END_RE.fullmatch(char) is None:
        return False
    if char != "." or index == 0 or index + 1 >= len(chunk):
        return True
    return not (chunk[index - 1].isdigit() and chunk[index + 1].isdigit())


def _append_trimmed(
    spans: list[tuple[int, int, str]],
    chunk: str,
    base: int,
    origin: int,
    finish: int,
) -> None:
    left = origin
    right = finish
    while left < right and chunk[left].isspace():
        left += 1
    while right > left and chunk[right - 1].isspace():
        right -= 1
    if left < right:
        spans.append((base + left, base + right, chunk[left:right]))


def _search_text(meta: dict, kind: str, sentence: str, header_cells: list[str]) -> str:
    prefix = _structural_prefix(meta)
    if kind != "table" or not header_cells or _is_separator_row(sentence):
        return prefix + sentence
    if _cells(sentence) == header_cells:
        return prefix + sentence
    joined = " ".join(cell for cell in header_cells if cell)
    if not joined:
        return prefix + sentence
    return f"{prefix}{joined} {sentence}"


def _structural_prefix(meta: dict) -> str:
    company = str(meta.get("company") or "")
    doc_type = str(meta.get("doc_type") or "")
    date = str(meta.get("date") or "")
    section = str(meta.get("section") or "")
    return f"[{company} | {doc_type} | {date} | {section}] "


def _header_cells(table_text: str) -> list[str]:
    for row in table_text.splitlines():
        if row.strip() and not _is_separator_row(row):
            return _cells(row)
    return []


def _cells(row: str) -> list[str]:
    stripped = row.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator_row(row: str) -> bool:
    cells = [cell.replace(" ", "") for cell in _cells(row)]
    usable = [cell for cell in cells if cell]
    if not usable:
        return False
    return all(_SEPARATOR_CELL_RE.fullmatch(cell) or set(cell) <= set("-:") for cell in usable)
