"""The question read by a language model, then tied back to the context graph.

The model does what a dictionary cannot: it tells the subject of a question from the request around it,
reads an abbreviation from its context, names the thing a loose phrase means ("skin indications" ->
skin diseases), and reads a question that is not in English. It does not write the search string.
Everything it names is looked up in the same tables as before, so brand names, synonyms, both
spellings and letter case still come from the 40 million articles, and a wording the model offers
that those articles never use is dropped.

The rules in analyse.py run first. What they find is given to the model as notes, and is the
answer when no model is configured or the model cannot be reached.
"""
from __future__ import annotations

from difflib import SequenceMatcher
from functools import lru_cache

from ctx.text import norm, trial_family, trial_key

from . import llm, stores
from .analyse import Mention, _is_drug, _merge, _plural_forms, analyse

SYSTEM = """You read questions that doctors and field staff send to a pharmaceutical company's medical information \
team, and say what a literature search for each question must contain.

You do not write the search string. A dictionary built from 40 million articles does that: for every concept you \
name it adds brand names, synonyms, British and American spellings and letter case, and it drops any wording the \
literature never uses. Your job is the part a dictionary cannot do: understand the question.

Return one JSON object and nothing else:
{"language": "<ISO 639-1 code of the question's language>",
 "about": "<one English sentence: what is being asked>",
 "concepts": [{"phrase": "", "role": "", "meaning": "", "search_terms": [], "essential": true}]}

concepts: the things a paper must be about to answer the question. At most 6, most important first.
- phrase: the exact words in the question that name it, copied character for character. "" when the question \
implies it without naming it.
- role: one of
  "drug"        the one product the question is about (at most one concept has this role)
  "indication"  the disease that product is being used for
  "condition"   another disease, patient state, procedure, body part or event the question is about \
(dialysis, pregnancy, bariatric surgery, a named side effect)
  "comparator"  any other drug or drug class
  "trial"       a named study or study programme
  "other"       a measure, outcome or specific topic (tumour burden, absorption, waist-to-height ratio)
- meaning: its standard English name in the medical literature: the generic name of a drug, the full form of an \
abbreviation, the English term when the question is in another language, the right spelling when it is misspelt.
- search_terms: up to 5 other wordings authors really use for exactly this thing, each at most 5 words; [] when \
there are none. A paper that uses the wording must be about exactly this thing: no broader term, no narrower \
one, no related condition (for dialysis: "renal replacement therapy" yes, "end-stage kidney disease" no). Do not list brand names, spelling variants, plurals or \
letter-case variants: the dictionary adds those.
- essential: false when the search should still return a paper that does not mention it.

Rules
- Leave out the request itself: who is asking, where to send the answer, "studies", "data", "information", \
"publications", "efficacy", "safety", "real-world evidence", meetings and dates. A named adverse event is a \
concept; "safety" on its own is not.
- Read every abbreviation from the context of the question. If you cannot tell what it stands for, give the \
abbreviation itself as both phrase and meaning.
- If no drug is named but a named trial studies one, add that drug with phrase "". The dictionary notes say what \
each trial's articles are about. Do not guess a drug from anything else.
- When one message holds several questions, cover the concepts of all of them.
- The dictionary notes are what a word-for-word lookup found. They can be wrong: an everyday word that is also a \
drug name, an abbreviation read the wrong way. Treat them as hints."""

ROLES = {"drug": "drug", "indication": "indication", "condition": "condition", "comparator": "misc", "trial": "misc", "other": "misc"}
_PREFER = {"drug": ("drug_or_chemical",), "comparator": ("drug_or_chemical",), "indication": ("disease",), "condition": ("disease",)}


def _notes(question: str, found: list[Mention]) -> str:
    lines = []
    for m in found:
        if m.kind == "trial":
            subs = ", ".join(name for _, name, _ in (m.extra.get("substances") or [])[:3])
            lines.append(f'- "{m.text}": a study name' + (f"; its articles are about {subs}" if subs else "; not in the articles"))
        elif m.start == m.end:
            continue                                             # a drug the rules added from a trial
        else:
            lines.append(f'- "{m.text}": {m.name} ({m.kind.replace("_", " ")}; {m.how})')
    return f"Question:\n{question}\n\nDictionary notes:\n" + ("\n".join(lines) or "- nothing recognised")


@lru_cache(maxsize=2048)
def _read(question: str, notes: str) -> dict:
    reply = llm.ask_json(SYSTEM, notes)
    if not isinstance(reply.get("concepts"), list):
        raise llm.Unavailable("the reply has no list of concepts")
    return reply


def _kind(entry, card) -> str:
    if entry[2] == "drug_or_chemical":
        if _is_drug(card):
            return "drug"
        return "substance" if (card.get("registry_numbers") or card["id"].startswith("C")) else "drug_class"
    if entry[2] == "disease":
        return "disease"
    return "procedure" if "technique or equipment" in (card.get("categories") or []) else "topic"


def understand(question: str) -> tuple[list[Mention], dict]:
    """The concepts of a question as the model reads them, each tied to the graph. Raises llm.Unavailable."""
    found = analyse(question)
    reply = _read(question, _notes(question, found))
    english = str(reply.get("language", "en")).lower()[:2] == "en"
    items = []
    for c in reply["concepts"][:8]:
        if not isinstance(c, dict):
            continue
        phrase, meaning = str(c.get("phrase") or "").strip(), str(c.get("meaning") or "").strip()
        role = c.get("role") if c.get("role") in ROLES else "other"
        if not (phrase or meaning):
            continue
        at = question.find(phrase) if phrase else -1
        if phrase and at < 0:
            at = question.lower().find(phrase.lower())
            phrase = question[at:at + len(phrase)] if at >= 0 else ""
        more = [str(t).strip() for t in (c.get("search_terms") or []) if isinstance(t, str) and 2 < len(t.strip()) <= 80][:6]
        items.append({"phrase": phrase, "meaning": meaning or phrase, "role": role, "at": at, "more": more,
                      "essential": c.get("essential") is not False})

    # one round trip for every wording the model gave
    keys = {norm(t) for it in items for t in (it["meaning"], it["phrase"]) if t}
    plural = {k: _plural_forms(k) for k in keys}
    table = stores.table("x", list(keys | {p for ps in plural.values() for p in ps}))
    trials = [it for it in items if it["role"] == "trial"]
    by_name = stores.table("tl", [trial_key(it["phrase"] or it["meaning"]) for it in trials])
    by_family = stores.table("tf", [trial_family(it["phrase"] or it["meaning"]) for it in trials])
    cards = stores.cards([e[0] for entries in table.values() for e in entries if e[0]])

    def entries_of(text: str) -> list:
        key = norm(text)
        return table.get(key) or next((table[p] for p in plural.get(key, []) if p in table), [])

    def resolve(it: dict):
        """The graph entry for what the model named: its meaning first, then the words typed."""
        want = _PREFER.get(it["role"], ())
        for text in dict.fromkeys(t for t in (it["meaning"], it["phrase"]) if t):
            entries = [e for e in entries_of(text) if e[0] and e[0] in cards]
            entries.sort(key=lambda e: e[2] not in want)         # a stable sort: the role's own kind first
            if entries and (not want or entries[0][2] in want or it["role"] in ("indication", "condition")):
                return entries[0]
        return None

    mentions, have_drug = [], False
    for it in items:
        text = it["phrase"] or it["meaning"]
        start, end = (it["at"], it["at"] + len(it["phrase"])) if it["phrase"] else (0, 0)
        extra = {"meaning": it["meaning"], "model_terms": it["more"], "essential": it["essential"],
                 "implied": not it["phrase"], "translated": not english and it["role"] not in ("drug", "comparator", "trial")}
        if len(text) <= 10 and " " not in text and sum(ch.isupper() for ch in text) >= 2 and norm(text) != norm(it["meaning"]):
            extra["letters"] = [text]                            # an abbreviation: searched in this exact case only
        column = ROLES[it["role"]]
        if it["role"] == "drug":
            column, have_drug = ("misc" if have_drug else "drug"), True

        if it["role"] == "trial":
            data, how = by_name.get(trial_key(text)), "trial"
            if data is None:
                data, how = by_family.get(trial_family(text)), "trial programme"
            name = data["name"] if data and how == "trial" else text
            if data is None:
                data, how = {"articles": 0, "substances": []}, "name of a study, not in the articles"
            mentions.append(Mention(text=text, start=start, end=end, kind="trial", name=name, how=how, articles=data["articles"],
                                    column=column, extra=extra | {"substances": data.get("substances", [])}))
            continue

        entry = resolve(it)
        if entry is None and it["role"] in ("drug", "comparator") and " " not in text:
            close = stores.close_names(text, limit=1)             # a misspelling the model did not correct
            if close and close[0]["articles"] >= 20:
                cards.update(stores.cards([close[0]["concept_id"]]))
                c = close[0]
                entry = [c["concept_id"], c["concept"], "drug_or_chemical", f"close spelling of {c['name']}", c["articles"]]
                extra["misspelt"] = True
        if entry is not None and it["phrase"] and " " not in it["phrase"] and not entries_of(it["phrase"]) and english:
            # A typed word the dictionary does not know, standing for something it does know. It is a misspelling when it
            # is nearly the word the model corrected it to ("trizepitide", "homodialysis"), or a letter or two off a name
            # of the same drug ("Mounjaroo"). A misspelling is not searched. An unknown brand name is nothing like the
            # generic name, so it stays.
            near = SequenceMatcher(None, it["phrase"].lower(), it["meaning"].lower()).ratio() >= 0.8
            if near or (it["role"] in ("drug", "comparator")
                        and any(c["concept_id"] == entry[0] for c in stores.close_names(it["phrase"], limit=3))):
                extra["misspelt"] = True
        if entry is not None:
            card = cards[entry[0]]
            how = entry[3].replace("+", ", other ") + ("; implied by the question" if extra["implied"] else "")
            mentions.append(Mention(text=text, start=start, end=end, kind=_kind(entry, card), concept_id=entry[0], name=card["name"],
                                    how=how, articles=entry[4], column=column, extra=extra | {"card": card}))
        else:
            keyword = next((e for e in entries_of(it["meaning"]) + entries_of(it["phrase"]) if e[2] == "keyword"), None)
            how = "keyword of authors" if keyword else "not in the dictionary; searched as worded"
            mentions.append(Mention(text=text, start=start, end=end, kind="phrase", name=it["meaning"], how=how,
                                    articles=keyword[4] if keyword else 0, column=column, extra=extra | {"card": None}))

    merged = _merge(mentions)
    for m in mentions:                                           # a concept named twice keeps every wording offered for it
        first = next(x for x in merged if (x.concept_id or (x.kind, norm(x.name))) == (m.concept_id or (m.kind, norm(m.name))))
        if first is not m:
            first.extra["model_terms"] = list(dict.fromkeys(first.extra["model_terms"] + [m.extra["meaning"]] + m.extra["model_terms"]))
            first.extra["essential"] = first.extra["essential"] or m.extra["essential"]
    return merged, {"about": str(reply.get("about", ""))[:400], "language": str(reply.get("language", ""))[:8]}
