"""Concepts -> the exact strings to search for, and the search string.

For every concept the wordings are: what was typed, the preferred name, the brand names of a
drug, the other names that are really written in the literature (most written first), and a
short form when the concept is what that short form mostly stands for. Each wording is then
given in its other spelling (British or American) and in the letter cases it is written in,
with the number of articles for each. A name, spelling or case that the 40 million articles
never use is left out. The exceptions are what the user typed and registered brand names:
a new brand can be missing from abstracts and still be in a larger collection.
"""
from __future__ import annotations

import re

from ctx.text import norm, tokens
from ctx.variants import spellings

from . import llm, settings, stores, subqueries
from .analyse import _TOKEN, REQUEST_WORDS, Mention, analyse
from .understand import understand

COLUMNS = ("drug", "indication", "condition", "misc")


def _natural(name: str) -> bool:
    """Not an index heading such as "Diabetes Mellitus, Type 2"."""
    return ", " not in name


def _wordings(m: Mention, include_codes: bool, all_names: bool = False) -> list[tuple[str, str]]:
    """(wording, why it is there), before spelling and case."""
    # Not searched as typed: a misspelling, words in another language, and a concept the question only implies.
    not_as_typed = m.extra.get("misspelt") or m.extra.get("implied") or m.extra.get("translated")
    out: list[tuple[str, str]] = [] if not_as_typed else [(m.text, "as typed")]
    out += [(t, "as typed") for t in m.extra.get("also_typed", [])]
    card = m.extra.get("card")
    meaning = m.extra.get("meaning") or ""                       # set when a model read the question
    offered = [(t, "wording offered by the model") for t in m.extra.get("model_terms", [])]
    typed = [t for t, _ in out] + [t for t in (m.extra.get("stands_for"), meaning) if t]
    if m.kind == "trial":
        if m.name and m.how == "trial" and m.name != m.text:
            out.append((m.name, "trial name as written"))
        return out
    if m.extra.get("stands_for"):
        out.append((m.extra["stands_for"], "what the short form stands for"))
    if meaning and (not_as_typed or norm(meaning) != norm(m.text)):
        out.append((meaning, "standard term"))
    if not card:
        if not meaning and m.name and norm(m.name) != norm(m.text):
            out.append((m.name, "keyword"))
        return out + offered
    if _natural(card["name"]):
        out.append((card["name"], "preferred name"))
    if m.kind == "drug":
        for b in (card.get("us_brand_names") or [])[:settings.MAX_BRANDS]:
            if len(norm(b).split()) == 1:
                out.append((b, "brand name, United States"))
        for b in card.get("eu_brand_names") or []:
            out.append((b, "brand name, Europe"))
    # The other names of an entry are its synonyms and its narrower wordings. They widen the search safely when the
    # entry itself was typed. When one of the other names was typed ("neoadjuvant chemotherapy" under Neoadjuvant
    # Therapy) the rest may be its neighbours ("neoadjuvant radiotherapy"), so they are left out unless asked for.
    typed_is_entry = any(norm(t) == norm(card["name"]) or sorted(norm(t).split()) == sorted(norm(card["name"]).split())
                         for t in typed) or m.kind in ("drug", "substance")
    for name in card.get("also_called") or []:
        if not _natural(name) or not (typed_is_entry or all_names):
            continue
        is_code = any(ch.isdigit() for ch in name) and " " not in name
        if m.kind in ("drug", "substance") and not (is_code and include_codes):
            continue                                             # salts, chemical names and codes are not how a drug is searched
        out.append((name, "other name"))
    if not m.extra.get("stands_for"):
        # a short form counts when it stands for a wording already in the list: IBD for inflammatory bowel disease, but not
        # LOAD (late-onset Alzheimer's disease) for Alzheimer's disease
        here = {norm(t) for t, _ in out} | {norm(s) for t, _ in out for s in spellings(t)}
        shorts = sorted((x for x in card.get("short_forms") or [] if x[1] and x[2] and x[1] / x[2] >= 0.5 and x[1] >= 30
                         and len(x[0]) >= 3 and x[3] in here), key=lambda x: -x[1])
        out += [(x[0], "short form") for x in shorts[:1]]
    return out + offered


def _case_forms(written: dict) -> list[dict]:
    total = sum(written.values())
    ranked = sorted(written.items(), key=lambda kv: -kv[1])
    return [{"text": s, "articles": n} for i, (s, n) in enumerate(ranked)
            if i == 0 or (n / total >= settings.MIN_FORM_SHARE and n >= 2)][:settings.MAX_CASE_FORMS]


def terms_for(m: Mention, include_codes: bool = False, max_synonyms: int | None = None, all_names: bool = False) -> list[dict]:
    max_synonyms = settings.MAX_SYNONYMS if max_synonyms is None else max_synonyms
    seen, wordings = set(), []
    for text, why in _wordings(m, include_codes, all_names):
        if text.lower() not in seen:
            seen.add(text.lower())
            wordings.append((text, why, spellings(text)))
    written = stores.table("w", [s.lower() for _, _, sp in wordings for s in sp])

    def count(s: str) -> int:
        return sum(written.get(s.lower(), {}).values())

    fixed = [(t, why, sp, sum(map(count, sp))) for t, why, sp in wordings if why != "other name"]
    others = sorted(((t, why, sp, sum(map(count, sp))) for t, why, sp in wordings if why == "other name"), key=lambda x: -x[3])
    best = max([x[3] for x in fixed + others] or [0])
    floor = max(settings.MIN_SYNONYM_ARTICLES, best * settings.MIN_SYNONYM_SHARE)
    have = {tokens(t) for t, *_ in fixed}
    for x in others:                                             # most written first; not a reordering of one already kept
        if x[3] >= floor and tokens(x[0]) not in have and max_synonyms > 0:
            have.add(tokens(x[0]))
            fixed.append(x)
            max_synonyms -= 1

    out, done = [], set()
    for text, why, sp, _ in fixed:
        for i, s in enumerate(sp):
            if s.lower() in done:
                continue
            w = written.get(s.lower(), {})
            keep_unseen = i == 0 and (why.startswith(("brand name", "short form", "trial name"))
                                      or (why == "as typed" and (len(s.split()) <= 2 or len(fixed) == 1)))
            if not w and not keep_unseen:
                continue
            if why.startswith("brand name") and sum(w.values()) >= 200 and w.get(s.lower(), 0) / sum(w.values()) > 0.5:
                continue                                         # written in lower case: an ordinary word, not a brand
            if i > 0 and sum(w.values()) < settings.MIN_SPELLING_ARTICLES:
                continue
            if why.startswith("wording offered") and sum(w.values()) < settings.MIN_MODEL_TERM_ARTICLES:
                continue                                         # the model's wording is rare in the literature
            done.add(s.lower())
            letters = s in m.extra.get("letters", ()) or (s == m.text and (m.how == "abbreviation" or m.kind == "abbreviation"))
            if why.startswith(("wording offered", "standard term")) and " " not in s and len(s) <= 10 and sum(ch.isupper() for ch in s) >= 2:
                letters = True                                   # "PsA" from the model is not "PSA"
            if why == "short form" or letters:
                forms = [{"text": s, "articles": w.get(s, 0)}]     # letters stand for something only in this exact case
            else:
                forms = _case_forms(w) if w else [{"text": s, "articles": 0}]
            if why == "as typed" and i == 0 and s in w and s not in [f["text"] for f in forms]:
                forms.append({"text": s, "articles": w[s]})
            out.append({"term": s, "why": why if i == 0 else f"{why}, other spelling", "articles": sum(w.values()),
                        "seen_in_articles": bool(w), "forms": forms})
    if not out and wordings:                                     # nothing is written in the articles: keep the main wording, marked
        text, why = wordings[0][0], wordings[0][1]
        out.append({"term": text, "why": f"{why}, not found in the articles", "articles": 0, "seen_in_articles": False,
                    "forms": [{"text": text, "articles": 0}]})
    return out


def _covered(strings: list[str]) -> list[str]:
    """Drop a string that contains another one as whole words: a search for the shorter already finds it."""
    keep = []
    for s in strings:
        inside = any(t != s and len(t) < len(s) and re.search(rf"(?<![A-Za-z0-9]){re.escape(t)}(?![A-Za-z0-9])", s) for t in strings)
        if not inside:
            keep.append(s)
    return keep


def _quote(s: str) -> str:
    return f"{settings.QUOTE}{s}{settings.QUOTE}"


def _group(strings: list[str]) -> str:
    body = settings.OR_TOKEN.join(_quote(s) for s in strings)
    return f"{settings.GROUP_OPEN}{body}{settings.GROUP_CLOSE}" if len(strings) > 1 else body


def build(question: str, *, case_sensitive: bool = True, include_codes: bool = False, narrower: bool = False,
          class_members: bool = False, max_synonyms: int | None = None, drop_covered: bool = True, all_names: bool = False,
          use_model: bool | None = None, sub_queries: int | None = None) -> dict:
    question = " ".join(question.split())
    notes, mentions, read = [], None, {"about": "", "language": ""}
    if llm.configured() and use_model is not False:
        try:
            mentions, read = understand(question)
        except llm.Unavailable as exc:
            notes.append(f"The model could not be used ({exc}); the question was read by rules.")
    by_model = mentions is not None
    if not by_model:
        mentions = analyse(question)
    used = [(m.start, m.end) for m in mentions]
    not_used = list(dict.fromkeys(
        t.group(0).lower() for t in _TOKEN.finditer(question)
        if len(t.group(0)) >= 4 and t.group(0).isalpha() and t.group(0).lower() not in REQUEST_WORDS
        and not any(a <= t.start() < b for a, b in used)))
    concepts = []
    for m in mentions:
        terms = terms_for(m, include_codes=include_codes, max_synonyms=max_synonyms, all_names=all_names)
        more = []
        if narrower and m.concept_id and m.kind in ("disease", "procedure", "topic"):
            more = [(n, "narrower term") for n in stores.narrower(m.concept_id) if _natural(n)]
        if class_members and m.concept_id and m.kind == "drug_class":
            more = [(n, "member of the class") for n in stores.members(m.concept_id) if _natural(n)]
        if more:
            written = stores.table("w", [n.lower() for n, _ in more])
            for n, why in more:
                w = written.get(n.lower())
                if w:
                    terms.append({"term": n, "why": why, "articles": sum(w.values()), "seen_in_articles": True, "forms": _case_forms(w)})
        strings, seen = [], set()
        for t in terms:
            for f in ([x["text"] for x in t["forms"]] if case_sensitive else [t["term"].lower()]):
                if f not in seen:
                    seen.add(f)
                    strings.append(f)
        if drop_covered:
            strings = _covered(strings)
        card = m.extra.get("card") or {}
        wider = None
        if m.extra.get("wider"):                                 # the disease named inside a longer phrase
            w = m.extra["wider"]
            inner = Mention(text=w["text"], start=m.start, end=m.end, kind="disease", concept_id=w["concept_id"], name=w["name"],
                            how=w["how"], extra={"card": stores.cards([w["concept_id"]]).get(w["concept_id"])})
            inner_strings = list(dict.fromkeys(
                f for t in terms_for(inner, max_synonyms=max_synonyms, all_names=all_names)
                for f in ([x["text"] for x in t["forms"]] if case_sensitive else [t["term"].lower()])))
            inner_strings = _covered(inner_strings) if drop_covered else inner_strings
            wider = {"concept": w["name"], "concept_id": w["concept_id"], "strings": inner_strings, "search": _group(inner_strings)}
        concepts.append({"typed": "" if m.extra.get("implied") else m.text, "wider": wider, "essential": m.extra.get("essential", True),
                         "concept": m.name, "concept_id": m.concept_id, "kind": m.kind, "column": m.column,
                         "recognised_as": m.how, "definition": card.get("definition", ""), "terms": terms, "strings": strings,
                         "search": _group(strings)})

    columns = {c: [x for x in concepts if x["column"] == c] for c in COLUMNS}
    everything = [x["search"] for c in COLUMNS for x in columns[c]]
    if by_model:                                                 # the model said which concepts a paper must mention
        core = [x["search"] for c in COLUMNS for x in columns[c] if x["essential"]] or everything
        rest = ("indication", "condition", "misc")
    else:
        core = [x["search"] for c in ("drug", "indication", "condition") for x in columns[c]]
        if not columns["indication"] and not columns["condition"]:
            core = everything                                    # nothing else to go on: the trial name or short form counts
        rest = ("indication", "condition")
    about = list(dict.fromkeys(s for c in rest for x in columns[c]
                               for s in (x["wider"]["strings"] if x["wider"] else x["strings"])))
    drug = [x["search"] for x in columns["drug"]]
    broad = settings.AND_TOKEN.join(drug + ([_group(about)] if about else [])) if drug else _group(about) if about else ""
    if len(core) > 3:
        notes.append(f"{len(core)} concepts are joined with AND. If nothing comes back, use the broad string or drop a column.")
    if not concepts:
        notes.append("Nothing in the question matched a drug, disease, procedure or trial name.")
    elif not columns["drug"]:
        notes.append("No drug or brand was recognised; the search is not limited to a product.")
    for x, m in zip(concepts, mentions, strict=True):
        if m.extra.get("read_from_articles"):
            notes.append(f"{x['typed']} was read as {m.extra['stands_for']}, its commonest meaning in the articles. Check.")
        if x["recognised_as"].startswith(("close spelling", "studied in", "name of a study", "trial programme", "short form not",
                                          "not in the dictionary")):
            notes.append(f"{x['typed'] or x['concept']}: {x['recognised_as']}. Check this is what was meant.")
        elif m.extra.get("misspelt"):
            notes.append(f"{x['typed']} was read as a misspelling of {m.extra.get('meaning') or x['concept']} and is not searched as typed.")
        elif m.extra.get("implied"):
            notes.append(f"{x['concept']} is not named in the question; the model added it. Check.")
    subs = subqueries.plan(question, mentions, read["about"], n=settings.SUB_QUERIES if sub_queries is None else sub_queries,
                           case_sensitive=case_sensitive, use_model=by_model)
    notes += subs["notes"]
    return {"question": question, "understood_by": "model" if by_model else "rules", "about": read["about"], "language": read["language"],
            "sub_queries": subs["sub_queries"], "sub_queries_by": subs["by"], "sub_queries_dropped": subs["dropped"],
            "columns": {c: settings.AND_TOKEN.join(x["search"] for x in columns[c]) for c in COLUMNS},
            "search_string": settings.AND_TOKEN.join(core),
            "search_string_broad": broad,
            "search_string_all_concepts": settings.AND_TOKEN.join(everything),
            "concepts": concepts, "words_not_used": not_used, "notes": notes}
