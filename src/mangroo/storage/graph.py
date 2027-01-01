"""Claim graph: SUPERSEDED_BY flows old→new, personalized PageRank, MaxSim, 2-hop blind spots."""

from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from mangroo.config import MERGE_COSINE_THRESHOLD

_AXES = ("primary_source", "delta", "domain_match", "correction_risk")


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _token_set(tokens: list[str]) -> set[str]:
    return {token for token in tokens if token}


def _binary_cosine(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / math.sqrt(len(left) * len(right))


def maxsim(query_tokens: list[str], members: list[list[str]]) -> float:
    """Binary token-set cosine. Score is the best member, never the mean of the cluster."""
    query = _token_set(query_tokens)
    if not members:
        return 0.0
    return max(_binary_cosine(query, _token_set(member)) for member in members)


def cluster_by_maxsim(
    token_sets: list[list[str]],
    threshold: float = MERGE_COSINE_THRESHOLD,
) -> list[list[int]]:
    """Greedy groups. A token set joins the first cluster whose best member clears the threshold."""
    groups: list[list[int]] = []
    members: list[list[list[str]]] = []
    for index, tokens in enumerate(token_sets):
        placed = False
        for group_index, group_members in enumerate(members):
            if maxsim(tokens, group_members) >= threshold:
                groups[group_index].append(index)
                group_members.append(list(tokens))
                placed = True
                break
        if not placed:
            groups.append([index])
            members.append([list(tokens)])
    return groups


def calibrate_match(axes: dict[str, float], weights: dict[str, float] | None = None) -> dict[str, Any]:
    """Weighted 4-axis match in 0..100. Equal weights by default. Raising one axis cannot lower the score."""
    used = (
        {name: 1.0 for name in _AXES}
        if weights is None
        else {name: float(weights.get(name, 1.0)) for name in _AXES}
    )
    clamped = {name: min(1.0, max(0.0, float(axes.get(name, 0.0)))) for name in _AXES}
    denom = sum(used.values())
    if denom <= 0:
        pct = 0
    else:
        pct = round(100.0 * sum(used[name] * clamped[name] for name in _AXES) / denom)
    return {"axes": clamped, "weights": used, "calibrated_pct": pct}


class ClaimGraph:
    """SQLite claim graph on a file path. A private :memory: DB is invisible to a second connection."""

    def __init__(self, db_path: str | Path | sqlite3.Connection) -> None:
        self._shared = isinstance(db_path, sqlite3.Connection)
        if self._shared:
            self._conn = db_path
            self._init_schema()
            return
        if str(db_path) == ":memory:":
            raise ValueError("ClaimGraph requires a file path so a second connection can see the same edges")
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._init_schema()

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def close(self) -> None:
        if not self._shared:
            self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS entities (
                entity_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                attrs_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS claim_edges (
                edge_id TEXT PRIMARY KEY,
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                weight REAL NOT NULL DEFAULT 1,
                valid_at TEXT,
                ingested_at TEXT
            );
            CREATE TABLE IF NOT EXISTS concept_hops(
                origin TEXT, destination TEXT, hop INTEGER, PRIMARY KEY(origin,destination));
            CREATE TABLE IF NOT EXISTS user_read_log (
                read_id INTEGER PRIMARY KEY,
                user_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                format TEXT NOT NULL DEFAULT '',
                read_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS feedback_pairs (
                pair_id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                positive_id TEXT NOT NULL,
                negative_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def add_entity(self, entity_id: str, kind: str, name: str, attrs: dict[str, Any] | None = None) -> None:
        self._conn.execute(
            """
            INSERT INTO entities(entity_id, kind, name, attrs_json) VALUES (?, ?, ?, ?)
            ON CONFLICT(entity_id) DO UPDATE SET
                kind=excluded.kind, name=excluded.name, attrs_json=excluded.attrs_json
            """,
            (entity_id, kind, name, json.dumps(attrs or {}, ensure_ascii=False, sort_keys=True)),
        )
        self._conn.commit()

    def add_edge(
        self,
        src_id: str,
        dst_id: str,
        rel: str,
        *,
        weight: float = 1.0,
        valid_at: str | None = None,
        edge_id: str | None = None,
    ) -> str:
        stored_id = edge_id or f"{rel}:{src_id}:{dst_id}"
        self._conn.execute(
            """
            INSERT INTO claim_edges(edge_id, src_id, dst_id, rel, weight, valid_at, ingested_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(edge_id) DO UPDATE SET
                src_id=excluded.src_id, dst_id=excluded.dst_id, rel=excluded.rel,
                weight=excluded.weight, valid_at=excluded.valid_at, ingested_at=excluded.ingested_at
            """,
            (stored_id, src_id, dst_id, rel, float(weight), valid_at, _utc_now()),
        )
        self._conn.execute("DELETE FROM concept_hops")
        self._conn.commit()
        return stored_id

    def link_supersession(self, old_id: str, new_id: str) -> str:
        """Store SUPERSEDED_BY as old → new. The reverse edge is not written."""
        return self.add_edge(old_id, new_id, "SUPERSEDED_BY")

    def personalized_pagerank(
        self,
        seeds: dict[str, float],
        *,
        alpha: float = 0.85,
        iters: int = 20,
    ) -> dict[str, float]:
        # alpha=0.85: standard teleport so a leaf cannot trap the walk.
        # iters=20: a claim graph under 50 nodes settles; the loop is bounded.
        rows = list(self._conn.execute("SELECT src_id, dst_id, rel, weight FROM claim_edges"))
        outgoing: dict[str, list[tuple[str, float]]] = {}
        heads: set[str] = set()
        for src_id, dst_id, rel, weight in rows:
            outgoing.setdefault(src_id, []).append((dst_id, float(weight)))
            outgoing.setdefault(dst_id, [])
            if rel == "SUPERSEDED_BY":
                heads.add(dst_id)
        # A superseded head with no out-edge is not a dangling leaf: a leaf would
        # dump mass back to the seed and the stale filing would outrank the amendment.
        for head in heads:
            if not any(weight > 0 for _, weight in outgoing.get(head, [])):
                outgoing[head] = [(head, 1.0)]
        total = float(sum(seeds.values())) or 1.0
        nodes = set(outgoing) | set(seeds)
        seed_dist = {node: float(seeds.get(node, 0.0)) / total for node in nodes}
        rank = dict(seed_dist)
        for _ in range(iters):
            nxt = {node: (1.0 - alpha) * seed_dist[node] for node in nodes}
            dangling = 0.0
            for src in nodes:
                arcs = [(dst, weight) for dst, weight in outgoing.get(src, []) if weight > 0]
                mass = rank.get(src, 0.0)
                if not arcs:
                    dangling += mass
                    continue
                share = sum(weight for _, weight in arcs)
                for dst, weight in arcs:
                    nxt[dst] += alpha * mass * (weight / share)
            for node, portion in seed_dist.items():
                nxt[node] += alpha * dangling * portion
            rank = nxt
        return rank

    def find_concept_bridge(self, entity_a: str, entity_b: str, max_hops: int = 3,
                            *, allowed: set[str] | None = None) -> list[str]:
        edges = defaultdict(set)
        for a, b, rel in self.conn.execute("SELECT src_id,dst_id,rel FROM claim_edges"):
            if rel == "SUPERSEDED_BY":
                continue
            if allowed is not None and (a not in allowed or (b not in allowed and rel != "MENTIONS")):
                continue
            edges[a].add(b)
            edges[b].add(a)
        if entity_a not in edges or entity_b not in edges:
            return []
        queue = deque([[entity_a]])
        seen = {entity_a}
        while queue:
            path = queue.popleft()
            if path[-1] == entity_b:
                return path
            if len(path) > max_hops:
                continue
            for node in sorted(edges[path[-1]] - seen):
                seen.add(node)
                queue.append(path + [node])
        return []

    def rank_by_unfamiliarity(self, lens_clusters: list[list[str]], hop_level: int,
                              *, seeds: set[str] | None = None) -> list[dict]:
        if hop_level not in (0, 1, 2):
            raise ValueError("Invalid hop level")
        tokens = defaultdict(set)
        neighbors = defaultdict(set)
        members = defaultdict(set)
        for a, b, rel in self.conn.execute("SELECT src_id,dst_id,rel FROM claim_edges"):
            if rel == "MENTIONS":
                tokens[a].add(b.removeprefix("concept:"))
                members[b].add(a)
            elif rel != "SUPERSEDED_BY":
                neighbors[a].add(b)
                neighbors[b].add(a)
        if seeds is None:
            seeds = {event for cluster in lens_clusters for term in cluster
                     for event in members["concept:" + term.removeprefix("concept:")]}
        distance = dict.fromkeys(seeds, 0)
        layer = set(seeds)
        if self._shared and self.conn.execute("SELECT 1 FROM concept_hops LIMIT 1").fetchone():
            for node, hop in self.conn.execute("""
                SELECT destination,min(hop) FROM concept_hops
                WHERE origin IN (SELECT value FROM json_each(?)) AND hop<=? GROUP BY destination
            """, (json.dumps(sorted(seeds)), hop_level)):
                distance.setdefault(node, hop)
            layer.clear()
        for hop in range(1, hop_level + 1):
            if not layer:
                break
            following = set()
            for node in layer:
                following.update(neighbors[node])
                for token in tokens[node]:
                    following.update(members["concept:" + token])
            layer = following - distance.keys()
            distance.update(dict.fromkeys(layer, hop))
        ranks = [{"event_id": node, "hop": hop, "maxsim": maxsim(list(tokens[node]), lens_clusters)}
                 for node, hop in distance.items()]
        return sorted(ranks, key=lambda r: (-r["hop"], r["maxsim"], r["event_id"]))

    def blindspots(self, seed_ids: list[str], read_event_ids: set[str]) -> list[str]:
        """Node ids at directed distance exactly 2 that the reader has not opened."""
        outgoing: dict[str, list[str]] = {}
        for src_id, dst_id in self._conn.execute("SELECT src_id, dst_id FROM claim_edges"):
            outgoing.setdefault(src_id, []).append(dst_id)
        seen = set(seed_ids)
        frontier = list(seed_ids)
        dist2: list[str] = []
        for hop in (1, 2):
            nxt_frontier: list[str] = []
            for src in frontier:
                for dst in outgoing.get(src, []):
                    if dst in seen:
                        continue
                    seen.add(dst)
                    nxt_frontier.append(dst)
            frontier = nxt_frontier
            if hop == 2:
                dist2 = nxt_frontier
        return [node for node in dist2 if node not in read_event_ids]
