"""Sub-queries: a few tight searches instead of one wide one.

One string with every synonym joined by OR returns too much from 300 million articles. A sub-query is
one angle on the question, written as two or three terms that must all be in the paper, and each term
is given in one wording only (with its other spelling and letter case, because the engine tells them apart).

A language model chooses the angles, but it cannot put a word into a search by itself:

- it is shown the entries of the context graph the question was matched to, the entries next to them
  (narrower, broader, see also, what a drug is approved for and written about with), and nothing else;
- every term it returns is looked up in the dictionary. A term the dictionary does not have, or that
  fewer than MIN_MODEL_TERM_ARTICLES articles use, is not searched, and the sub-query that needed it is
  thrown away, not widened;
- what the question limits itself to ("only haemodialysis") is added to every sub-query.

Without a model the sub-queries are the drug paired with each other concept of the question.
"""
from __future__ import annotations

from functools import lru_cache

from ctx.text import norm
from ctx.variants import spellings

from . import llm, settings, stores
from .analyse import Mention, _plural_forms

SYSTEM = """You plan a literature search. The search engine matches keywords only, over 300 million articles, so \
one long string of synonyms returns far too much. You split the question into sub-queries instead. Each sub-query \
is one angle a paper could answer, written as 2 or 3 terms that must all appear in the paper.

You are given the question and the entries of a context graph that its words were matched to, with the entries \
that sit next to them in the graph and the number of articles behind each. This context is what you work from. \
You do not answer the question and you do not add facts of your own.

Return one JSON object and nothing else:
{"always": [], "sub_queries": [{"angle": "", "terms": []}]}

always: the terms without which a paper cannot answer the question: the product it is about, the patient group, \
setting or condition it asks about, and anything it limits itself to ("only haemodialysis", "in children"). Three \
at most. Only numbered entries, written exactly as listed. They are added to every sub-query.

sub_queries: aim for %(n)d when the question is wide enough to have them, at most %(m)d, the most useful first.
- The first sub-query is the question itself: the "always" terms and nothing else.
- Each of the others adds one term to them: one angle the question is plainly about or that the context shows \
next to its entries.
- angle: one short English line saying what this search looks for.
- terms: 2 or 3 terms, 4 at most, counting the ones in "always".

Rules for terms
- Take a term from the context whenever it has one, written exactly as listed there.
- When the context has no term for an angle the question is plainly about, use the standard keyword for it, one \
to three words, the way an article's keyword list has it ("pharmacokinetics", "kidney transplantation", \
"adverse effects").
- Every term is checked against the dictionary of the graph. A sub-query with a term the dictionary does not \
have, or that no article uses, is thrown away. So: no invented words, no long phrases, no brand names, no \
request words ("studies", "data", "information", "results", "evidence", "clinical trial"), and never two wordings of the same thing in one sub-query.
- Stay inside the question. A sub-query may be narrower than the question, never wider, and never about a \
neighbouring thing the question left out. When the question says "only" one thing, the entries beside it in the \
context are not used.
- Sub-queries must differ in angle, not in wording. Do not pad: if the question has one angle, return one."""


def _plain(name: str) -> str:
    """An index heading the way a paper writes it: "Kidney Failure, Chronic" -> "chronic kidney failure"."""
    return " ".join(reversed(name.split(", "))).lower()


def _is_letters(term: str) -> bool:
    return " " not in term and len(term) <= 10 and sum(ch.isupper() for ch in term) >= 2


def _term_of(m: Mention) -> str:
    """The one wording a concept of the question is searched by."""
    if m.extra.get("sub_term"):
        return m.extra["sub_term"]
    card = m.extra.get("card") or {}
    if m.kind == "trial":
        return m.name or m.text
    if m.kind == "drug" and card.get("name") and ", " not in card["name"]:
        return card["name"].lower()                              # the generic name, not the brand that was typed
    if m.extra.get("meaning") or m.extra.get("stands_for"):
        return m.extra.get("meaning") or m.extra["stands_for"]   # the full form, not the letters that were typed
    if m.extra.get("misspelt") or m.extra.get("implied") or m.how.startswith("close spelling"):
        return _plain(m.name)
    return m.text


def _settle(mentions: list[Mention]) -> None:
    """Typed "children", standard term "pediatric patients": the one the articles write more often is the wording."""
    open_ = [m for m in mentions if m.kind not in ("trial", "drug") and m.text and m.extra.get("meaning")
             and norm(m.text) != norm(m.extra["meaning"]) and not _is_letters(m.text) and not m.extra.get("letters")
             and not any(m.extra.get(k) for k in ("misspelt", "implied", "translated", "stands_for"))]
    if not open_:
        return
    written = stores.table("w", list({s.lower() for m in open_ for t in (m.text, m.extra["meaning"]) for s in spellings(t)}))

    def count(t: str) -> int:
        return sum(sum(written.get(s.lower(), {}).values()) for s in spellings(t))

    for m in open_:
        if count(m.text) >= count(m.extra["meaning"]):
            m.extra["sub_term"] = m.text


def _strings(term: str, written: dict, *, exact: bool, case_sensitive: bool, typed: bool) -> tuple[list[str], int]:
    """The exact strings for one term, and the number of articles that use it. ([], 0) when it cannot be searched."""
    out, total = [], 0
    for i, s in enumerate(spellings(term)):
        w = written.get(s.lower(), {})
        n = sum(w.values())
        if n < (settings.MIN_MODEL_TERM_ARTICLES if i == 0 else settings.MIN_SPELLING_ARTICLES):
            if i == 0 and typed:
                out.append(s if case_sensitive else s.lower())   # the user's own word is searched even when unseen
            elif i == 0:
                return [], 0
            continue
        total += n
        if not case_sensitive:
            forms = [s.lower()]
        elif exact:
            forms = [s]                                          # letters and study names mean something in this case only
        else:
            ranked = sorted(w.items(), key=lambda kv: -kv[1])
            forms = [f for j, (f, k) in enumerate(ranked) if j == 0 or k / n >= settings.MIN_FORM_SHARE][:settings.SUB_QUERY_CASE_FORMS]
        out += [f for f in forms if f not in out]
    return out, total


def _group(strings: list[str]) -> str:
    body = settings.OR_TOKEN.join(f"{settings.QUOTE}{s}{settings.QUOTE}" for s in strings)
    return f"{settings.GROUP_OPEN}{body}{settings.GROUP_CLOSE}" if len(strings) > 1 else body


def _context(question: str, about: str, mentions: list[Mention], near: dict) -> str:
    lines = [f"Question:\n{question}"]
    if about:
        lines.append(f"What is asked: {about}")
    lines.append("\nEntries of the context graph matched to the question:")
    for i, m in enumerate(mentions, 1):
        typed = f', typed "{m.text}"' if m.text and norm(m.text) != norm(_term_of(m)) and not m.extra.get("implied") else ""
        lines.append(f"{i}. {_term_of(m)} ({m.kind.replace('_', ' ')}{typed})")
        for label, key in (("class", "actions"), ("approved for", "indicated_for"), ("written about together with", "studied_with"),
                           ("narrower", "narrower"), ("broader", "broader"), ("see also", "see_also")):
            items = (near.get(m.concept_id) or {}).get(key) or []
            if items:
                lines.append(f"   {label}: " + "; ".join(
                    name + (f" [{n:,} articles on both]" if key == "studied_with" else "")
                    + (" (also written: " + ", ".join(also) + ")" if also else "") for _, name, n, also in items))
    return "\n".join(lines)


@lru_cache(maxsize=2048)
def _ask(context: str, n: int) -> dict:
    reply = llm.ask_json(SYSTEM % {"n": n, "m": n + 2}, context)
    if not isinstance(reply.get("sub_queries"), list):
        raise llm.Unavailable("the reply has no list of sub-queries")
    return reply


def _neighbours(mentions: list[Mention]) -> dict:
    """What sits next to each concept in the graph: {id: {relation: [(id, wording, articles, other wordings)]}}.

    Each neighbour is given in the wording the articles use most ("type 2 diabetes", not the index heading
    "Diabetes Mellitus, Type 2"), with up to two more. A neighbour no article writes in any of its names is left out."""
    here = {m.concept_id for m in mentions}
    near = stores.around([m.concept_id for m in mentions if m.concept_id])
    names = {i: list(dict.fromkeys(_plain(x) for x in [name, *also] if len(x) >= 6 and not x.isupper()))
             for v in near.values() for items in v.values() for i, name, _, also in items}
    every = list({x for xs in names.values() for x in xs})
    written = stores.table("w", list({s.lower() for x in every for s in spellings(x)}))
    entries = stores.table("x", list({norm(x) for x in every}))

    def count(x: str) -> int:
        return sum(sum(written.get(s.lower(), {}).values()) for s in spellings(x))

    best = {}
    for i, xs in names.items():                                  # a wording counts when it names this entry first of all
        own = [x for x in xs if next((e[0] for e in entries.get(norm(x), []) if e[0]), None) == i]
        ranked = sorted(((count(x), x) for x in own), key=lambda t: -t[0])
        ranked = [(n, x) for n, x in ranked if n >= settings.MIN_MODEL_TERM_ARTICLES]
        seen, kept = set(), []
        for _, x in ranked:                                      # one of "haemodialysis" and "hemodialysis"
            if not seen & {s.lower() for s in spellings(x)}:
                seen |= {s.lower() for s in spellings(x)}
                kept.append(x)
        if kept:
            best[i] = kept[:3]
    return {cid: {key: [(i, best[i][0], n, best[i][1:]) for i, _, n, _ in items if i in best and i not in here][:settings.SUB_QUERY_NEIGHBOURS]
                  for key, items in v.items()} for cid, v in near.items()}


def _by_rules(mentions: list[Mention], n: int) -> list[dict]:
    subject = next((m for m in mentions if m.column == "drug"), None)
    others = [m for c in ("indication", "condition", "misc") for m in mentions if m.column == c and m is not subject]
    if subject is None:
        return [{"angle": " and ".join(_term_of(m) for m in others[:3]), "terms": [_term_of(m) for m in others[:3]]}] if others else []
    if not others:
        return [{"angle": _term_of(subject), "terms": [_term_of(subject)]}]
    return [{"angle": f"{_term_of(subject)} and {_term_of(o)}", "terms": [_term_of(subject), _term_of(o)]} for o in others[:n]]


def plan(question: str, mentions: list[Mention], about: str = "", *, n: int = 4, case_sensitive: bool = True,
         use_model: bool = True) -> dict:
    """Up to n sub-queries. {"by": "model"|"rules", "sub_queries": [...], "dropped": [...], "notes": [...]}"""
    notes: list[str] = []
    if n <= 0 or not mentions:
        return {"by": "", "sub_queries": [], "dropped": [], "notes": notes}
    _settle(mentions)
    near, proposed, always, by = {}, None, [], "rules"
    if use_model and llm.configured():
        try:
            near = _neighbours(mentions)
            reply = _ask(_context(question, about, mentions, near), n)
            proposed = [q for q in reply["sub_queries"] if isinstance(q, dict) and isinstance(q.get("terms"), list)]
            always = [str(t) for t in reply.get("always") or [] if isinstance(t, str)]
            by = "model"
        except llm.Unavailable as exc:
            notes.append(f"The model could not plan the sub-queries ({exc}); they were made by rules.")
    if not proposed:
        proposed, always, by = _by_rules(mentions, n), [], "rules"

    # every wording the plan uses, looked up in one round trip each
    asked = [str(t).strip() for q in proposed for t in q["terms"] if isinstance(t, str) and str(t).strip()]
    own = [_term_of(m) for m in mentions]
    keys = {norm(t) for t in asked}
    plural = {k: _plural_forms(k) for k in keys}
    table = stores.table("x", list(keys | {p for ps in plural.values() for p in ps}))
    written = stores.table("w", [s.lower() for t in asked + own for s in spellings(t)])
    beside = {i: (label, m) for m in mentions for label, items in (near.get(m.concept_id) or {}).items() for i, *_ in items}
    by_key = {}
    for m in mentions:
        for t in (_term_of(m), m.text, m.name, _plain(m.name or ""), m.extra.get("meaning") or ""):
            if t:
                by_key.setdefault(norm(t), m)
    by_id = {m.concept_id: m for m in reversed(mentions) if m.concept_id}

    def ground(term: str) -> dict | None:
        """The term tied to the question or to the dictionary. None when it is neither."""
        key = norm(term)
        entries = table.get(key) or next((table[p] for p in plural.get(key, []) if p in table), [])
        entry = next((e for e in entries if e[0]), None) or next(iter(entries), None)
        m = by_key.get(key)
        if m is not None and m.concept_id and entry and entry[0] and entry[0] != m.concept_id and key != norm(_term_of(m)):
            m = None                                             # another entry than the concept of the question: its own term
        if m is None and entry and entry[0] in by_id and norm(term) == norm(_term_of(by_id[entry[0]])):
            m = by_id[entry[0]]
        if m is not None:
            t = _term_of(m)
            exact = m.kind == "trial" or (t == m.text and (m.how == "abbreviation" or m.kind == "abbreviation")) or _is_letters(t)
            strings, articles = _strings(t, written, exact=exact, case_sensitive=case_sensitive, typed=True)
            return {"term": t, "concept": m.name, "concept_id": m.concept_id, "grounded": "named in the question",
                    "articles": articles, "strings": strings, "key": m.concept_id or norm(t)}
        if not entry:
            return None
        strings, articles = _strings(term, written, exact=_is_letters(term), case_sensitive=case_sensitive, typed=False)
        if not strings:
            return None
        if entry[0] in beside:
            label, src = beside[entry[0]]
            how = {"studied_with": "written about together with", "indicated_for": "approved use of", "actions": "class of",
                   "narrower": "narrower than", "broader": "broader than", "see_also": "see also of"}[label]
            grounded = f"{how} {_term_of(src)} in the graph"
        else:
            grounded = "entry of the dictionary" if entry[0] else "keyword of authors"
        return {"term": term, "concept": entry[1], "concept_id": entry[0], "grounded": grounded, "articles": articles,
                "strings": strings, "key": entry[0] or key}

    subject = next((m for m in mentions if m.column == "drug"), None)
    fixed = [g for g in (ground(_term_of(subject)) if subject and by == "model" else None,) if g]
    for t in always:                                             # only what the question itself names can be forced in
        g = ground(t)
        if g and g["grounded"] == "named in the question" and g["key"] not in [x["key"] for x in fixed]:
            fixed.append(g)

    kept, dropped, seen = [], [], set()
    for q in proposed:
        angle = str(q.get("angle") or "").strip()[:200]
        terms = [str(t).strip() for t in q["terms"] if isinstance(t, str) and str(t).strip()]
        grounded = [(t, ground(t)) for t in terms]
        missing = [t for t, g in grounded if g is None]
        if missing:
            dropped.append({"angle": angle, "terms": terms, "why": "not in the dictionary, or not written in the articles: " + ", ".join(missing)})
            continue
        parts = list(fixed)
        for _, g in grounded:
            if g["key"] not in [x["key"] for x in parts] and len(parts) < 4:
                parts.append(g)
        signature = frozenset(x["key"] for x in parts)
        if by == "model" and len(parts) < 2 and len(mentions) > 1:
            dropped.append({"angle": angle, "terms": terms, "why": "a single term is not a sub-query"})
            continue
        if not parts or signature in seen:
            if parts:
                dropped.append({"angle": angle, "terms": terms, "why": "the same search as an earlier sub-query"})
            continue
        seen.add(signature)
        if len(kept) < n:
            kept.append({"angle": angle or " and ".join(x["term"] for x in parts),
                         "search_string": settings.AND_TOKEN.join(_group(x["strings"]) for x in parts),
                         "terms": [{k: v for k, v in x.items() if k != "key"} for x in parts]})
    if by == "model" and not kept:                               # nothing the model proposed could be grounded
        notes.append("None of the sub-queries the model proposed could be tied to the dictionary; they were made by rules.")
        again = plan(question, mentions, about, n=n, case_sensitive=case_sensitive, use_model=False)
        return {**again, "dropped": dropped, "notes": notes}
    return {"by": by, "sub_queries": kept, "dropped": dropped, "notes": notes}
