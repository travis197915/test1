"""How every term is actually written in the 40 million articles.

A keyword engine that is case sensitive and spelling sensitive needs the exact strings people
write, not a canonical name. This pass takes every name in the context dictionary (plus the
British and American spelling of each), finds it as a whole word in every title and abstract,
and records the exact written form: "tirzepatide" vs "Tirzepatide", "tumour burden" vs
"tumor burden". A spelling that is never written that way gets no line and is never offered.

The same pass collects clinical trial names ("SURMOUNT-5 trial", "monarchE study") with the
substances listed by the articles that mention them, so a question that names only a trial
can be tied to its drug.

Run with an environment that has pyahocorasick and orjson:
  python build/surface_scan.py [--shards 2] [--workers 14]
Writes vocabulary/surface_forms.jsonl and vocabulary/trials.jsonl in the corpus folder.
"""
from __future__ import annotations

import argparse
import glob
import gzip
import multiprocessing
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import ahocorasick
import orjson

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ctx.variants import spellings  # noqa: E402

CORPUS = Path(os.environ.get("CORPUS_DIR") or Path(__file__).resolve().parents[1] / "corpus")   # the corpus folder
DICTIONARY = CORPUS / "toystack_context_dictionary.jsonl"
EMA = CORPUS / "reference" / "ema_medicines.xlsx"
OUT_FORMS, OUT_TRIALS = CORPUS / "vocabulary" / "surface_forms.jsonl", CORPUS / "vocabulary" / "trials.jsonl"
MIN_LEN, MAX_LEN, KEEP_FORMS = 3, 80, 8

# A trial name before the word that marks it: all capitals, or a capital inside the word
# ("monarchE", "CheckMate"), with optional parts like "-ALZ 2", "-431", "-Breast03".
TRIAL = re.compile(r"\b((?:[A-Z]{3,}|[A-Za-z]+[A-Z][A-Za-z]*)(?:[- ](?:[A-Z]{2,}|[A-Za-z]*\d+[A-Za-z]?))*)"
                   r"\s+(?:trial|study|trials|studies|program|programme|investigators)\b")

t0 = time.time()
AUTOMATON: ahocorasick.Automaton | None = None


def say(msg: str) -> None:
    print(f"[{time.time() - t0:6.0f}s] {msg}", flush=True)


def ema_names() -> list[str]:
    import openpyxl
    if not EMA.exists():
        return []
    rows = list(openpyxl.load_workbook(EMA, read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if r and r[1] == "Name of medicine")
    return [str(r[1]).strip() for r in rows[head + 1:] if r and r[0] == "Human" and r[1]]


def patterns() -> list[str]:
    """Every name worth looking for, lower-cased, with both spellings."""
    names: set[str] = set()
    with open(DICTIONARY, "rb") as fh:
        next(fh)
        for line in fh:
            r = orjson.loads(line)
            t = r["type"]
            if "id" in r:
                names.update([r["name"], *r.get("also_called", ()), *r.get("brand_names", ())])
            elif t == "brand":
                names.add(r["brand_name"])
            elif t == "abbreviation":
                names.add(r["stands_for"])
            elif t == "keyword":
                names.add(r["keyword"])
    names.update(ema_names())
    out: set[str] = set()
    for n in names:
        for s in spellings(n):
            s = s.lower().strip()
            if MIN_LEN <= len(s) <= MAX_LEN:
                out.add(s)
    return sorted(out)


def scan(shard: str):
    forms: Counter = Counter()
    trials: Counter = Counter()
    trial_subs: Counter = Counter()
    articles = 0
    with gzip.open(shard, "rb") as fh:
        for line in fh:
            a = orjson.loads(line)
            text = a["title"] + " \n " + a.get("abstract", "")
            low = text.lower()
            if len(low) != len(text):                    # a letter whose lower case is longer: positions would drift
                continue
            articles += 1
            n, seen = len(low), set()
            for end, (pid, length) in AUTOMATON.iter(low):
                start = end - length + 1
                if (start == 0 or not low[start - 1].isalnum()) and (end + 1 == n or not low[end + 1].isalnum()):
                    seen.add((pid, text[start:end + 1]))
            forms.update(seen)
            if " trial" in low or " stud" in low:
                found = {m.group(1) for m in TRIAL.finditer(text)}
                if found:
                    subs = {(c["id"], c["name"]) for c in a.get("chemicals", ())
                            if c.get("registry_number") and not c["registry_number"].startswith("EC ")}
                    for name in found:
                        trials[name] += 1
                        for s in subs:
                            trial_subs[(name, *s)] += 1
    return articles, dict(forms), dict(trials), dict(trial_subs)


def main() -> None:
    global AUTOMATON
    ap = argparse.ArgumentParser()
    ap.add_argument("--shards", type=int, default=0, help="only the newest N shards (for a trial run)")
    ap.add_argument("--workers", type=int, default=14)
    args = ap.parse_args()

    say("collecting names")
    pats = patterns()
    say(f"  {len(pats):,} strings to look for")
    AUTOMATON = ahocorasick.Automaton()
    for pid, p in enumerate(pats):
        AUTOMATON.add_word(p, (pid, len(p)))
    AUTOMATON.make_automaton()
    say("  search structure ready")

    shards = sorted(glob.glob(str(CORPUS / "articles" / "*.jsonl.gz")))
    if args.shards:
        shards = shards[-args.shards:]
    forms: Counter = Counter()
    trials: Counter = Counter()
    trial_subs: Counter = Counter()
    articles = 0
    with multiprocessing.get_context("fork").Pool(args.workers) as pool:
        for i, (n, f, t, ts) in enumerate(pool.imap_unordered(scan, shards), 1):
            articles += n
            forms.update(f)
            trials.update(t)
            trial_subs.update(ts)
            if i % 50 == 0 or i == len(shards):
                say(f"  {i}/{len(shards)} shards, {articles:,} articles, {len(forms):,} written forms")

    by_pattern: dict[int, list] = defaultdict(list)
    for (pid, surface), n in forms.items():
        by_pattern[pid].append((n, surface))
    suffix = ".trial" if args.shards else ""
    with open(str(OUT_FORMS) + suffix, "wb") as out:
        for pid in sorted(by_pattern):
            top = sorted(by_pattern[pid], reverse=True)[:KEEP_FORMS]
            out.write(orjson.dumps({"term": pats[pid], "articles": sum(n for n, _ in by_pattern[pid]),
                                    "written": {s: n for n, s in top}}) + b"\n")
    say(f"saved {len(by_pattern):,} terms that are written in the articles (of {len(pats):,} looked for)")

    subs_of: dict[str, list] = defaultdict(list)
    for (name, cid, cname), n in trial_subs.items():
        subs_of[name].append((n, cid, cname))
    kept = 0
    with open(str(OUT_TRIALS) + suffix, "wb") as out:
        for name, n in trials.most_common():
            if n < 3 or name not in subs_of:
                continue
            top = sorted(subs_of[name], reverse=True)[:5]
            if top[0][0] / n < 0.4:                              # no one substance stands out: not a drug trial name
                continue
            out.write(orjson.dumps({"trial": name, "articles": n,
                                    "substances": [{"id": c, "name": cn, "articles": k} for k, c, cn in top]}) + b"\n")
            kept += 1
    say(f"saved {kept:,} trial names tied to a substance (of {len(trials):,} candidates)")


if __name__ == "__main__":
    main()
