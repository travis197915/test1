"""Turn the context corpus into the two stores the service reads.

  dist/neo4j/import/*.csv   the graph, in the layout `neo4j-admin database import` takes
  dist/redis/context.rdb    the lookup tables, written by a local redis-server and saved

Nothing here needs Docker or a network. Run it with the project's Python:
  python build/export_stores.py            # both
  python build/export_stores.py --no-redis # CSVs only

Graph
  (:Concept)  one per MeSH entry: a drug, disease, organism, technique ...
  (:Name)     one per distinct wording of a concept, with the exact forms it is written in
  (:Brand)    a product name, United States (FDA) or Europe (EMA)
  (:Abbreviation), (:Trial)
  (Concept)-[:CALLED]->(Name)            (Concept)-[:BROADER]->(Concept)
  (Brand)-[:BRAND_OF]->(Concept)         (Brand)-[:INDICATED_FOR]->(Concept)
  (Concept)-[:HAS_ACTION]->(Concept)     (Concept)-[:BELONGS_TO]->(Concept)
  (Concept)-[:STUDIED_WITH]->(Concept)   (Concept)-[:SEE_ALSO]->(Concept)
  (Abbreviation)-[:STANDS_FOR]->(Name)   (Trial)-[:STUDIES]->(Concept)

Lookup tables (Redis hashes, bucketed so two million entries stay small)
  x:<bucket>  normalised wording -> the concepts, brands or keywords it names
  w:<bucket>  lower-cased term   -> the exact forms it is written in, with article counts
  ab:<bucket> abbreviation, exact case -> what it stands for
  t:<bucket>  trial name, exact case   -> the substances its articles list
  tl:<bucket> trial name without case, spaces or hyphens -> the same, with the exact name
  tf:<bucket> trial programme (SURMOUNT for SURMOUNT-1 ... -5) -> its trials and substances
  n:<i>       one hash per drug and brand name, for misspelling search
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
import zlib
from collections import defaultdict
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ctx.text import norm, trial_family, trial_key  # noqa: E402
from ctx.variants import spellings  # noqa: E402

CORPUS = Path(os.environ.get("CORPUS_DIR") or Path(__file__).resolve().parents[1] / "corpus")   # the corpus folder
DICTIONARY = CORPUS / "toystack_context_dictionary.jsonl"
EMA = CORPUS / "reference" / "ema_medicines.xlsx"
FORMS, TRIALS = CORPUS / "vocabulary" / "surface_forms.jsonl", CORPUS / "vocabulary" / "trials.jsonl"
NEO, RED = ROOT / "dist" / "neo4j" / "import", ROOT / "dist" / "redis"
BUCKETS = 16384
KEYWORD_MIN, ABBR_MIN, MAX_CANDIDATES = 20, 3, 6
LABEL = {"drug_or_chemical": "Substance", "disease": "Disease", "organism": "Organism", "anatomy": "Anatomy",
         "treatment_protocol": "Protocol", "population_group": "PopulationGroup", "concept": "Topic"}
t0 = time.time()


def say(msg: str) -> None:
    print(f"[{time.time() - t0:5.0f}s] {msg}", flush=True)


def bucket(prefix: str, key: str) -> str:
    return f"{prefix}:{zlib.crc32(key.encode()) % BUCKETS}"


def arr(values) -> str:
    return "|".join(str(v).replace("|", "/").replace("\n", " ") for v in values if v not in (None, ""))


def one_coined_word(brand: str) -> bool:
    return len(norm(brand).split()) == 1


# ---------------------------------------------------------------------------
# Read the sources
# ---------------------------------------------------------------------------
def read_dictionary():
    concepts, brands, abbreviations, keywords = {}, [], defaultdict(list), {}
    with open(DICTIONARY, encoding="utf-8") as fh:
        about = json.loads(next(fh))
        for line in fh:
            r = json.loads(line)
            t = r["type"]
            if "id" in r:
                concepts[r["id"]] = r
            elif t == "brand":
                brands.append(r)
            elif t == "abbreviation":
                if r["articles"] >= ABBR_MIN:
                    abbreviations[r["short_form"]].append((r["stands_for"], r["articles"]))
            elif t == "keyword":
                keywords[r["keyword"]] = r["articles"]
    return about, concepts, brands, abbreviations, keywords


def read_ema():
    if not EMA.exists():
        return []
    rows = list(openpyxl.load_workbook(EMA, read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if r and r[1] == "Name of medicine")
    out = []
    for r in rows[head + 1:]:
        if r and r[0] == "Human" and r[1] and (r[6] or r[7]):
            out.append({"name": str(r[1]).strip(), "status": str(r[3] or ""), "inn": str(r[6] or r[7]).strip(),
                        "areas": [a.strip() for a in str(r[8] or "").split(";") if a.strip()],
                        "holder": str(r[25] or "").strip()})
    return out


def read_forms():
    forms = {}
    if FORMS.exists():
        with open(FORMS, encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                forms[r["term"]] = r["written"]
    return forms


def read_trials():
    out = []
    if TRIALS.exists():
        with open(TRIALS, encoding="utf-8") as fh:
            out = [json.loads(line) for line in fh]
    return out


# ---------------------------------------------------------------------------
def main(with_redis: bool) -> None:
    say("reading the dictionary")
    about, concepts, brands, abbreviations, keywords = read_dictionary()
    ema, forms, trials = read_ema(), read_forms(), read_trials()
    say(f"  {len(concepts):,} concepts, {len(brands):,} US brands, {len(ema):,} EU medicines, "
        f"{len(abbreviations):,} abbreviations, {len(keywords):,} keywords, {len(forms):,} written terms, {len(trials):,} trials")

    def written(text: str) -> dict:
        return forms.get(text.lower().strip(), {})

    id_by_name = {}
    for cid, c in concepts.items():
        if cid.startswith("D"):
            id_by_name[c["name"]] = cid
    for cid, c in concepts.items():                              # supplementary concepts never shadow a descriptor
        id_by_name.setdefault(c["name"], cid)
    id_by_fold = {k.casefold(): v for k, v in id_by_name.items()}

    # A brand name is a lookup key unless it is another entry's own name, or an ordinary word. MeSH sometimes lists
    # a rival product among an entry's other names (Emgality under erenumab); the regulator's record wins over that.
    named = {c["name"].casefold(): cid for cid, c in concepts.items()}

    def brand_key_ok(brand: str, cid: str) -> bool:
        if named.get(brand.casefold(), cid) != cid:
            return False
        w = written(brand)
        total = sum(w.values())
        return not (total >= 200 and w.get(brand.lower(), 0) / total > 0.5)   # written in lower case: a word, not a brand

    lex: dict[str, dict] = defaultdict(dict)                     # norm -> {(cid, relation): text as written in the source}
    name_text: dict[str, str] = {}

    def add(text: str, cid: str, relation: str) -> None:
        for i, variant in enumerate(spellings(text)):
            key = norm(variant)
            if len(key) < 2:
                continue
            lex[key].setdefault((cid, relation if i == 0 else relation + "+spelling"), variant)
            name_text.setdefault(key, variant)

    for cid, c in concepts.items():
        add(c["name"], cid, "name")
        for n in c.get("also_called", []):
            add(n, cid, "synonym")
        if c["type"] != "drug_or_chemical":                      # "Migraine, Hemiplegic" is also typed "hemiplegic migraine"
            for n in [c["name"], *c.get("also_called", [])]:
                head, sep, tail = n.partition(", ")
                if sep and ", " not in tail and len(tail.split()) <= 3:
                    add(f"{tail} {head}", cid, "synonym")
        for b in c.get("brand_names", []):
            if one_coined_word(b) and brand_key_ok(b, cid):
                add(b, cid, "brand")

    # --- brands: United States (FDA) and Europe (EMA) ---------------------------------------
    brand_rows, brand_of, indicated_for = {}, set(), set()
    for b in brands:
        key = "US:" + b["brand_name"]
        row = brand_rows.setdefault(key, {"key": key, "name": b["brand_name"], "generic": b.get("generic_name", ""),
                                          "region": "US", "status": "", "holder": arr(b.get("makers", [])[:3]),
                                          "drug_classes": arr(b.get("drug_classes", [])), "forms": arr(b.get("forms", [])),
                                          "routes": arr(b.get("routes", [])), "sold_as": arr(b.get("sold_as", []))})
        ids = b.get("mesh_ids", [])
        for cid in ids:
            brand_of.add((row["key"], cid))
        fold = b["brand_name"].casefold()
        generic_word = (b.get("generic_name") or " ").casefold().split()[0] if b.get("generic_name") else ""
        if len(ids) == 1 and brand_key_ok(b["brand_name"], ids[0]) and not (generic_word and generic_word in fold) \
                and "Prescription" in " ".join(b.get("sold_as", [])):
            add(b["brand_name"], ids[0], "brand")              # store brands and combinations are not lookup keys
    for m in ema:
        key = "EU:" + m["name"]
        brand_rows[key] = {"key": key, "name": m["name"], "generic": m["inn"], "region": "EU", "status": m["status"],
                           "holder": m["holder"], "drug_classes": "", "forms": "", "routes": "", "sold_as": ""}
        parts = [p.strip() for p in m["inn"].replace(" / ", ",").replace("/", ",").split(",") if p.strip()]
        ids = [id_by_fold[p.casefold()] for p in parts if p.casefold() in id_by_fold]
        for cid in ids:
            brand_of.add((key, cid))
        if len(parts) == 1 and len(ids) == 1 and brand_key_ok(m["name"], ids[0]) \
                and parts[0].casefold().split()[0] not in m["name"].casefold():
            add(m["name"], ids[0], "brand")
        for area in m["areas"]:
            if area in id_by_name:
                indicated_for.add((key, id_by_name[area]))
    say(f"  {len(brand_rows):,} brand records, {len(brand_of):,} brand-to-substance links, {len(indicated_for):,} indications")
    before = len(trials)
    trials = [t for t in trials if norm(t["trial"]) not in lex]   # "GLP-1 trial", "HIV study": a subject, not a trial name
    say(f"  {len(trials):,} trial names kept, {before - len(trials):,} dropped because they name a concept")

    # --- graph CSVs --------------------------------------------------------------------------
    NEO.mkdir(parents=True, exist_ok=True)

    def table(name, header, rows):
        n = 0
        with open(NEO / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, quoting=csv.QUOTE_ALL)
            w.writerow(header)
            for row in rows:
                w.writerow(row)
                n += 1
        say(f"  {name}: {n:,}")

    def concept_rows():
        for cid, c in concepts.items():
            kws = [h["term"] for h in c.get("linked_terms", {}).get("keywords", []) if h["match"] == "exact"]
            eu = sorted(eu_of.get(cid, ()))
            yield (cid, c["name"], c["type"], f"Concept|{LABEL[c['type']]}", c.get("definition", ""), c.get("source", ""),
                   arr(c.get("categories", [])), arr(c.get("tree_numbers", [])), arr(c.get("registry_numbers", [])),
                   arr(c.get("also_called", [])), arr(c.get("brand_names", [])), arr(eu), arr(c.get("drug_actions", [])),
                   arr(kws), c.get("articles", 0), c.get("articles_as_main_topic", 0),
                   c.get("articles_listing_it_as_a_substance", 0), c.get("context_line", ""))

    eu_of = defaultdict(set)
    for k, cid in brand_of:
        if k.startswith("EU:"):
            eu_of[cid].add(brand_rows[k]["name"])
    table("concepts.csv", ["id:ID(Concept)", "name", "kind", ":LABEL", "definition", "source", "categories:string[]",
                           "tree_numbers:string[]", "registry_numbers:string[]", "also_called:string[]",
                           "us_brand_names:string[]", "eu_brand_names:string[]", "drug_actions:string[]",
                           "keywords:string[]", "articles:long", "articles_main_topic:long", "articles_as_substance:long",
                           "context_line"], concept_rows())

    def name_rows():
        for key in lex:
            text = name_text[key]
            w = written(text)
            yield (key, text, arr(w.keys()), arr(w.values()), sum(w.values()))

    table("names.csv", ["norm:ID(Name)", "text", "written:string[]", "written_articles:long[]", "articles:long"], name_rows())
    table("called.csv", [":START_ID(Concept)", ":END_ID(Name)", "as"],
          ((cid, key, relation) for key, owners_ in lex.items() for (cid, relation) in owners_))
    table("brands.csv", ["key:ID(Brand)", "name", "generic", "region", "status", "holder", "drug_classes:string[]",
                         "forms:string[]", "routes:string[]", "sold_as:string[]"],
          ([r[k] for k in ("key", "name", "generic", "region", "status", "holder", "drug_classes", "forms", "routes", "sold_as")]
           for r in brand_rows.values()))
    table("brand_of.csv", [":START_ID(Brand)", ":END_ID(Concept)"], sorted(brand_of))
    table("indicated_for.csv", [":START_ID(Brand)", ":END_ID(Concept)"], sorted(indicated_for))

    def pairs(field):
        for cid, c in concepts.items():
            for n in dict.fromkeys(c.get(field, [])):
                other = id_by_name.get(n)
                if other and other != cid:
                    yield (cid, other)

    table("broader.csv", [":START_ID(Concept)", ":END_ID(Concept)"], pairs("broader_terms"))
    table("has_action.csv", [":START_ID(Concept)", ":END_ID(Concept)"], pairs("drug_actions"))
    table("belongs_to.csv", [":START_ID(Concept)", ":END_ID(Concept)"], pairs("belongs_to"))
    table("see_also.csv", [":START_ID(Concept)", ":END_ID(Concept)"], pairs("see_also"))
    studied = {}
    for cid, c in concepts.items():
        for s in c.get("studied_with_diseases", []):
            if s["id"] in concepts:
                studied[(cid, s["id"])] = s["articles"]
        for s in c.get("studied_with_substances", []):
            if s["id"] in concepts:
                studied[(s["id"], cid)] = s["articles"]
    table("studied_with.csv", [":START_ID(Concept)", ":END_ID(Concept)", "articles:long"],
          ((a, b, n) for (a, b), n in studied.items()))

    stands_for, abbr_rows = [], []
    for short, longs in abbreviations.items():
        longs.sort(key=lambda x: -x[1])
        total = sum(n for _, n in longs)
        abbr_rows.append((short, total, arr(long for long, _ in longs[:8]), arr(n for _, n in longs[:8])))
        for long, n in longs[:8]:
            if norm(long) in lex:
                stands_for.append((short, norm(long), n))
    table("abbreviations.csv", ["short:ID(Abbreviation)", "articles:long", "stands_for:string[]", "stands_for_articles:long[]"], abbr_rows)
    table("stands_for.csv", [":START_ID(Abbreviation)", ":END_ID(Name)", "articles:long"], stands_for)
    table("trials.csv", ["name:ID(Trial)", "articles:long"], ((t["trial"], t["articles"]) for t in trials))
    table("studies.csv", [":START_ID(Trial)", ":END_ID(Concept)", "articles:long"],
          ((t["trial"], s["id"], s["articles"]) for t in trials for s in t["substances"] if s["id"] in concepts))

    if not with_redis:
        return

    # --- lookup tables -------------------------------------------------------------------------
    say("writing the lookup tables")
    RED.mkdir(parents=True, exist_ok=True)
    resp = RED / "load.resp"
    counts = defaultdict(int)

    def weight(cid: str) -> int:
        c = concepts[cid]
        return max(c.get("articles", 0), c.get("articles_listing_it_as_a_substance", 0))

    rank = {"name": 0, "brand": 1, "synonym": 2}
    with open(resp, "wb") as out:
        def cmd(*parts) -> None:
            buf = [b"*%d\r\n" % len(parts)]
            for p in parts:
                p = p if isinstance(p, bytes) else str(p).encode()
                buf.append(b"$%d\r\n%s\r\n" % (len(p), p))
            out.write(b"".join(buf))

        for key, owners_ in lex.items():
            # a brand belongs first to the substance with the fewest brands: Humalog is insulin lispro, not the water in it
            cands = sorted(owners_.items(), key=lambda kv: (rank.get(kv[0][1].split("+")[0], 3), "+" in kv[0][1],
                                                            len(concepts[kv[0][0]].get("brand_names", [])) if kv[0][1].startswith("brand") else 0,
                                                            -weight(kv[0][0])))
            value = [[cid, concepts[cid]["name"], concepts[cid]["type"], relation, weight(cid)]
                     for (cid, relation), _ in cands[:MAX_CANDIDATES]]
            cmd("HSET", bucket("x", key), key, json.dumps(value, ensure_ascii=False, separators=(",", ":")))
            counts["wordings of concepts"] += 1
        for kw, n in keywords.items():
            key = norm(kw)
            if n >= KEYWORD_MIN and len(key) >= 4 and key not in lex:
                cmd("HSET", bucket("x", key), key, json.dumps([["", kw, "keyword", "keyword", n]], ensure_ascii=False, separators=(",", ":")))
                counts["author keywords"] += 1
        for term, w in forms.items():
            cmd("HSET", bucket("w", term), term, json.dumps(w, ensure_ascii=False, separators=(",", ":")))
            counts["written terms"] += 1
        for short, longs in abbreviations.items():
            cmd("HSET", bucket("ab", short), short, json.dumps(longs[:6], ensure_ascii=False, separators=(",", ":")))
            counts["abbreviations"] += 1
        by_lower, families = {}, {}
        for t in trials:
            value = {"articles": t["articles"], "substances": [[s["id"], s["name"], s["articles"]] for s in t["substances"] if s["id"] in concepts]}
            if value["substances"]:
                cmd("HSET", bucket("t", t["trial"]), t["trial"], json.dumps(value, ensure_ascii=False, separators=(",", ":")))
                counts["trial names"] += 1
                low = trial_key(t["trial"])
                if low not in by_lower or by_lower[low]["articles"] < t["articles"]:
                    by_lower[low] = {"name": t["trial"], **value}
                fam = families.setdefault(trial_family(t["trial"]), {"articles": 0, "names": [], "substances": defaultdict(lambda: ["", 0])})
                fam["articles"] += t["articles"]
                fam["names"].append(t["trial"])
                for cid, name, n in value["substances"]:
                    fam["substances"][cid][0] = name
                    fam["substances"][cid][1] += n
        # the same names without regard to case, spaces or hyphens ("Monarch-E", "SURPASS 2")
        for low, value in by_lower.items():
            cmd("HSET", bucket("tl", low), low, json.dumps(value, ensure_ascii=False, separators=(",", ":")))
        # a programme of numbered trials ("SURMOUNT-5" when only SURMOUNT-1 to -4 are in the articles)
        for fam, value in families.items():
            if len(fam) >= 4:
                subs = sorted(([cid, v[0], v[1]] for cid, v in value["substances"].items()), key=lambda s: -s[2])[:6]
                cmd("HSET", bucket("tf", fam), fam, json.dumps({"articles": value["articles"], "names": value["names"][:8], "substances": subs},
                                                             ensure_ascii=False, separators=(",", ":")))
                counts["trial programmes"] += 1
        # one small hash per drug or brand name, for misspelling search
        i = 0
        for key, owners_ in lex.items():
            if " " in key or len(key) < 5:
                continue
            for (cid, relation) in owners_:
                c = concepts[cid]
                if c["type"] == "drug_or_chemical" and "+" not in relation and (weight(cid) > 0 or relation == "brand"):
                    cmd("HSET", f"n:{i}", "t", name_text[key], "c", cid, "n", c["name"], "r", relation, "a", weight(cid))
                    i += 1
                    break
        counts["names for misspelling search"] = i
        cmd("SET", "meta", json.dumps({"built": time.strftime("%Y-%m-%d"), "buckets": BUCKETS, "counts": dict(counts),
                                       "corpus": about.get("records", {})}))
    say("  " + ", ".join(f"{k} {v:,}" for k, v in counts.items()))

    sock, rdb = RED / "build.sock", "context.rdb"
    for stale in (RED / rdb, sock):
        if stale.exists():
            stale.unlink()
    server = subprocess.Popen(["redis-server", "--port", "0", "--unixsocket", str(sock), "--save", "", "--appendonly", "no",
                               "--dir", str(RED), "--dbfilename", rdb, "--hash-max-listpack-entries", "512",
                               "--hash-max-listpack-value", "8192", "--daemonize", "no", "--logfile", str(RED / "build.log")])
    try:
        for _ in range(50):
            if sock.exists():
                break
            time.sleep(0.1)
        with open(resp, "rb") as fh:
            done = subprocess.run(["redis-cli", "-s", str(sock), "--pipe"], stdin=fh, capture_output=True, text=True, check=True)
        say("  " + done.stdout.strip().splitlines()[-1])
        info = subprocess.run(["redis-cli", "-s", str(sock), "INFO", "memory"], capture_output=True, text=True, check=True).stdout
        used = next(row.split(":")[1] for row in info.splitlines() if row.startswith("used_memory_human"))
        subprocess.run(["redis-cli", "-s", str(sock), "SAVE"], check=True, capture_output=True)
        say(f"  saved {rdb}: {(RED / rdb).stat().st_size / 1e6:.0f} MB on disk, {used.strip()} in memory")
    finally:
        subprocess.run(["redis-cli", "-s", str(sock), "SHUTDOWN", "NOSAVE"], capture_output=True)
        server.wait(timeout=30)
    resp.unlink()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-redis", action="store_true")
    main(with_redis=not ap.parse_args().no_redis)
