"""The two stores: lookup tables in Redis, the graph in Neo4j. Read only."""
from __future__ import annotations

import json
import zlib
from functools import lru_cache

import redis
from neo4j import GraphDatabase

from . import settings

_NAMES_INDEX = "idx:names"


def bucket(prefix: str, key: str) -> str:
    return f"{prefix}:{zlib.crc32(key.encode()) % settings.BUCKETS}"


@lru_cache(maxsize=1)
def lookup() -> redis.Redis:
    return redis.Redis.from_url(settings.REDIS_URL, password=settings.REDIS_PASSWORD, decode_responses=True)


@lru_cache(maxsize=1)
def graph():
    return GraphDatabase.driver(settings.NEO4J_URL, auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD))


def table(prefix: str, keys: list[str]) -> dict:
    """Many keys from one bucketed table in a single round trip. Missing keys are left out."""
    keys = list(dict.fromkeys(k for k in keys if k))
    if not keys:
        return {}
    pipe = lookup().pipeline(transaction=False)
    for k in keys:
        pipe.hget(bucket(prefix, k), k)
    return {k: json.loads(v) for k, v in zip(keys, pipe.execute(), strict=True) if v}


def ensure_name_index() -> None:
    """The misspelling index over drug and brand names. Built once, in memory, from the stored hashes."""
    r = lookup()
    try:
        r.execute_command("FT.INFO", _NAMES_INDEX)
    except redis.ResponseError:
        r.execute_command("FT.CREATE", _NAMES_INDEX, "ON", "HASH", "PREFIX", "1", "n:", "STOPWORDS", "0", "SCHEMA",
                          "t", "TEXT", "NOSTEM", "r", "TAG", "a", "NUMERIC", "SORTABLE")


def close_names(word: str, limit: int = 5, distance: int = 2) -> list[dict]:
    """Drug and brand names within `distance` letters of `word` (at most 3): the nearest first, then the most written about."""
    safe = "".join(ch for ch in word if ch.isalnum())
    if len(safe) < 5:
        return []
    out = []
    for query in ("%" * d + safe + "%" * d for d in range(1, min(distance, 3) + 1)):
        try:
            res = lookup().execute_command("FT.SEARCH", _NAMES_INDEX, query, "SORTBY", "a", "DESC", "LIMIT", "0", str(limit))
        except redis.ResponseError:
            return out
        for i in range(1, len(res), 2):
            row = dict(zip(res[i + 1][::2], res[i + 1][1::2], strict=True))
            out.append({"name": row.get("t"), "concept_id": row.get("c"), "concept": row.get("n"), "as": row.get("r"),
                        "articles": int(row.get("a", 0))})
        if out:
            break
    return out


_CARD = """
MATCH (c:Concept) WHERE c.id IN $ids
OPTIONAL MATCH (b:Brand)-[:BRAND_OF]->(c)
OPTIONAL MATCH (b)-[:INDICATED_FOR]->(i:Concept)
WITH c, collect(DISTINCT i.id) AS indicated
OPTIONAL MATCH (c)-[s:STUDIED_WITH]->(d:Concept)
WITH c, indicated, collect(DISTINCT [d.id, s.articles]) AS studied
OPTIONAL MATCH (c)-[:CALLED]->(n:Name)<-[sf:STANDS_FOR]-(a:Abbreviation)
WITH c, indicated, studied, collect(DISTINCT [a.short, sf.articles, a.articles, n.norm]) AS shorts
RETURN c {.id, .name, .kind, .definition, .categories, .registry_numbers, .also_called, .us_brand_names,
          .eu_brand_names, .drug_actions, .articles, .articles_as_substance} AS card, indicated, studied, shorts
"""


def cards(ids: list[str]) -> dict[str, dict]:
    ids = list(dict.fromkeys(i for i in ids if i))
    if not ids:
        return {}
    out = {}
    with graph().session() as s:
        for rec in s.run(_CARD, ids=ids):
            card = dict(rec["card"])
            card["indicated_for"] = set(rec["indicated"])
            studied = sorted((x for x in rec["studied"] if x[0]), key=lambda x: -(x[1] or 0))
            card["studied_with"] = {x[0] for x in studied}
            card["studied_most"] = {x[0] for x in studied[:5]}       # the diseases it is written about most
            card["short_forms"] = [x for x in rec["shorts"] if x[0]]
            out[card["id"]] = card
    return out


def narrower(concept_id: str, depth: int = 2, limit: int = 25) -> list[str]:
    q = (f"MATCH (d:Concept)-[:BROADER*1..{int(depth)}]->(c:Concept {{id: $id}}) "
         "RETURN DISTINCT d.name AS name, d.articles AS n ORDER BY n DESC LIMIT $limit")
    with graph().session() as s:
        return [r["name"] for r in s.run(q, id=concept_id, limit=limit)]


_AROUND = """
MATCH (c:Concept) WHERE c.id IN $ids
RETURN c.id AS id,
  [(d:Concept)-[:BROADER]->(c) | [d.id, d.name, d.articles, d.also_called]] AS narrower,
  [(c)-[:BROADER]->(b:Concept) | [b.id, b.name, b.articles, b.also_called]] AS broader,
  [(c)-[:SEE_ALSO]-(s:Concept) | [s.id, s.name, s.articles, s.also_called]] AS see_also,
  [(c)-[r:STUDIED_WITH]->(d:Concept) | [d.id, d.name, r.articles, d.also_called]] AS studied_with,
  [(c)<-[:BRAND_OF]-(:Brand)-[:INDICATED_FOR]->(i:Concept) | [i.id, i.name, i.articles, i.also_called]] AS indicated_for,
  [(c)-[:HAS_ACTION]->(a:Concept) | [a.id, a.name, a.articles, a.also_called]] AS actions
"""


def around(ids: list[str]) -> dict[str, dict]:
    """What sits next to each concept in the graph: {id: {relation: [(id, name, articles, other names), ...]}}, most written first.
    For "studied_with" the number is the articles that are about both."""
    out = {}
    if not ids:
        return out
    with graph().session() as s:
        for rec in s.run(_AROUND, ids=list(dict.fromkeys(ids))):
            out[rec["id"]] = {
                key: sorted({x[0]: (x[0], x[1], x[2] or 0, x[3] or []) for x in rec[key] if x[0] and x[1]}.values(), key=lambda x: -x[2])
                for key in ("narrower", "broader", "see_also", "studied_with", "indicated_for", "actions")}
    return out


def members(concept_id: str, limit: int = 25) -> list[str]:
    """Substances whose recorded action is this class ("Janus Kinase Inhibitors" -> baricitinib, ...)."""
    q = ("MATCH (m:Concept)-[:HAS_ACTION]->(c:Concept {id: $id}) "
         "RETURN m.name AS name, m.articles_as_substance AS n ORDER BY n DESC LIMIT $limit")
    with graph().session() as s:
        return [r["name"] for r in s.run(q, id=concept_id, limit=limit)]


def health() -> dict:
    meta = lookup().get("meta")
    with graph().session() as s:
        n = s.run("MATCH (c:Concept) RETURN count(c) AS n").single()["n"]
    return {"lookup": json.loads(meta) if meta else None, "graph_concepts": n}
