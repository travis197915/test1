"""A question in free text -> the concepts in it.

No model is involved. The question is cut into word runs of up to seven words; every run is
looked up in the wording table (all names, other names, brand names and both spellings of
355,156 concepts, plus author keywords). The longest runs win. Capitalised short forms are
looked up in the abbreviation table and trial names in the trial table. What is left is
sorted into the four columns the team already uses:

  drug        the first substance or brand named (or the one a named trial studies)
  indication  a disease the drug is authorised for or is mostly studied in
  condition   any other disease, procedure, body part or state
  misc        other drugs, drug classes, trials, and specific phrases

Words that only describe the request ("doctor", "information", "send") name MeSH entries too
and are dropped by the lists below.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ctx.short_forms import KNOWN
from ctx.text import norm, trial_family, trial_key

from . import stores

MAX_WORDS = 7
_TOKEN = re.compile(r"[A-Za-z0-9\u00C0-\u024F\u0370-\u03FF]+")
_BREAK = re.compile(r"[.;:?!\n\u2022()\[\]\"“”]|\s[-–/]\s|,\s")

# Request language. Each of these is also a MeSH entry or an author keyword.
REQUEST_WORDS = set("""
a about above across after again all also although an and any are as ask asked asking asks at available be because been
before being below between both but by can case cases clarification clarified clarifies clinician colleague contact could
customer data dear detail details did do doctor doctors does dr during each either email evidence existing experience
following for from further give given had has have having hcp hcps he help her him his how however i if in include
including indication indications info information inquiry interest interested into is it its know knowing known latest
like literature lilly made mail make material materials may me medical might more most msl much my need needs new no not
now of on one only or other our out over patient patients people per physician physicians please possible presentation
product products professor provide provided providing publication publications published question questions rather
receive received recent recently regarding related relevant rep reply report reported reports request requested
requesting requests response result results said sales same scientific see send sending sent share she should show
shown since so some specific specifically studies study such summary than thank thanks that the their them then there
these they this those through to trial trials under update us use used using very want wanted wants was we well were
what when where whether which while who whom why will wish with within without would year years yes yet you your
article articles bibliography slides images letter data document documents paper papers abstract abstracts poster
posters congress meeting session department hospital clinic center centre team group groups number numbers percentage
proportion time times day days week weeks month months hour hours first second third last next long short high low
different several many few two three four five six adult adults male female man men woman women child children person
general current currently ongoing upcoming potential possible additional special particular certain kind type types
level levels rate rates point points profile profiles setting part cause effect effects impact role outcome outcomes
analysis analyses comparison compared versus vs treatment treatments therapy therapies treated drug drugs medicine
medication medications dose doses dosage dosing administration label labels start starting started stop stopped
switch change changes increase increased decrease decreased reduction development approval approved market global
safety efficacy effectiveness tolerability benefit benefits risk risks adverse event events side reaction reactions
light uncertainty together improve improves improved reduce reduces reduced disease diseases disorder disorders condition conditions incidence prevalence injection injections pain hope trust attention urgent decision field area areas works working state chamber spring end march april june july january february august september october november december monday today tomorrow chinese society nurse specialist pharmacist pharmacists lecture training nature problem problems issue issues mechanism action evaluation email method preferred unsolicited solicited topic everything anything something nothing aware view clinical real world evidence randomized randomised controlled placebo phase open label subgroup post hoc extension
""".split())
REQUEST_PHRASES = {"real world evidence", "real world", "clinical trial", "clinical trials", "clinical study", "adverse event",
                   "adverse events", "side effect", "side effects", "efficacy and safety", "safety and efficacy",
                   "health care professional", "medical information", "sales rep", "case report", "case reports",
                   "long term", "follow up", "post hoc analysis", "post hoc", "open label", "phase iii", "phase ii",
                   "phase 3", "phase 2", "meta analysis", "systematic review", "subgroup analysis", "clinical data",
                   "scientific material", "treatment outcome", "drug therapy", "patient profile", "clinical session"}
REQUEST_SHORT = {"HCP", "HCPs", "MSL", "MSLs", "PV", "CR", "ADM", "FAQ", "AE", "AEs", "AEPC", "RWE", "RCT", "RCTs", "OS",
                 "PFS", "CI", "HR", "OR", "SD", "IU", "MG", "ML", "KG", "XXX", "XX", "XXXX", "USA", "UK", "EU", "FDA", "EMA",
                 "PZN", "READY", "SEND", "TO", "NO", "ET", "HT", "AND", "ID", "II", "III", "IV", "PDF", "Q1", "Q2", "Q3"}
# MeSH branches that describe people, places, publishing and administration rather than medicine.
SKIP_CATEGORIES = {"named group", "geography", "publication characteristic", "information science", "humanities",
                   "discipline or occupation", "anthropology, education, sociology", "technology, industry, agriculture",
                   "health care"}
# One-word entries from these branches are everyday words ("hope", "trust", "attention").
SOFT_CATEGORIES = SKIP_CATEGORIES | {"psychiatry and psychology"}
RARE_WORD = 10_000                 # a one-word author keyword counts when it is written in fewer articles than this
KEEP_KINDS = {"drug_or_chemical", "disease", "organism", "anatomy", "treatment_protocol"}


TRIAL_WORDS = {"trial", "trials", "study", "studies", "data", "results", "programme", "program", "cohort", "registry"}
COMPARED = ("versus", "vs", "vs.", "compared to", "compared with", "comparison with", "comparison to", "than", "instead of",
            "switching from", "switch from", "switched from")
_NUMBERING = re.compile(r"^(?:\d{1,3}[A-Za-z]?|[IVX]{1,4}|ALZ|MS|AA\d?|OSA|MMO|MAX|EXT|J)$")


@dataclass
class Mention:
    text: str                      # as typed
    start: int
    end: int
    kind: str                      # drug, substance, drug_class, disease, procedure, topic, phrase, trial, abbreviation, name
    concept_id: str = ""
    name: str = ""
    how: str = ""                  # name, synonym, brand, spelling, abbreviation, trial, keyword, close spelling
    articles: int = 0
    column: str = "misc"
    extra: dict = field(default_factory=dict)


def _segments(text: str):
    """Runs of words that no sentence mark splits, as (word, start, end)."""
    pos = 0
    for m in [*_BREAK.finditer(text), None]:
        end = m.start() if m else len(text)
        toks = [(t.group(0), pos + t.start(), pos + t.end()) for t in _TOKEN.finditer(text[pos:end])]
        if toks:
            yield toks
        pos = m.end() if m else end


def _plural_forms(key: str) -> list[str]:
    head, _, last = key.rpartition(" ")
    pre = head + " " if head else ""
    out = []
    if last.endswith("ies") and len(last) > 4:
        out.append(pre + last[:-3] + "y")
    if last.endswith("es") and len(last) > 4:
        out.append(pre + last[:-2])
    if last.endswith("s") and not last.endswith("ss") and len(last) > 3:
        out.append(pre + last[:-1])
    elif not last.endswith("s"):
        out.append(pre + last + "s")
    return out


def _is_drug(card: dict) -> bool:
    """A medicine, as opposed to a protein, a gene product or a laboratory chemical."""
    return bool(card.get("us_brand_names") or card.get("eu_brand_names"))


def _usable(entry, card, words: int) -> str | None:
    """The kind a table entry counts as, or None when it is request language or the wrong sort of entry."""
    _, _, kind, how, weight = entry
    if kind == "keyword":
        return "phrase" if weight >= (50 if words >= 2 else 20) else None
    if card is None or kind == "population_group":
        return None
    if kind == "drug_or_chemical":
        if _is_drug(card):
            return "drug"
        if card.get("registry_numbers") or card["id"].startswith("C"):
            return "substance"
        return None if (how.startswith("synonym") and words == 1) else "drug_class"
    if kind == "disease":
        return "disease"
    cats = set(card.get("categories") or [])
    if kind not in KEEP_KINDS and cats and (cats <= SKIP_CATEGORIES or (words == 1 and cats <= SOFT_CATEGORIES)):
        return None
    return "procedure" if "technique or equipment" in cats else "topic"


def analyse(question: str) -> list[Mention]:
    question = " ".join(question.split())
    segments = list(_segments(question))
    words_all = [t for toks in segments for t, _, _ in toks if t.isalpha() and len(t) > 1]
    shouting = bool(words_all) and sum(t.isupper() for t in words_all) / len(words_all) > 0.5

    # 1. every run of up to seven words, looked up in one round trip
    runs = []
    for toks in segments:
        for i in range(len(toks)):
            for j in range(i, min(i + MAX_WORDS, len(toks))):
                start, end = toks[i][1], toks[j][2]
                key = norm(question[start:end])
                if not key or key in REQUEST_PHRASES:
                    continue
                if i == j and (key in REQUEST_WORDS or len(key) < 3 or toks[i][0] in REQUEST_SHORT or toks[i][0] in KNOWN):
                    continue
                if i != j and toks[i][0].lower() in REQUEST_WORDS and toks[j][0].lower() in REQUEST_WORDS:
                    continue
                runs.append((j - i + 1, start, end, key))
    keys = {k for *_, k in runs}
    plural = {k: _plural_forms(k) for k in keys}
    found = stores.table("x", list(keys | {p for ps in plural.values() for p in ps}))
    cards = stores.cards([e[0] for entries in found.values() for e in entries[:3] if e[0]])
    one_word = [k for k in found if " " not in k and found[k][0][2] == "keyword"]
    rare = {k: 0 < sum(w.values()) < RARE_WORD for k, w in stores.table("w", one_word).items()}

    mentions: list[Mention] = []
    taken: list[tuple[int, int]] = []

    def free(start, end):
        return all(end <= a or start >= b for a, b in taken)

    def take(m: Mention):
        mentions.append(m)
        taken.append((m.start, m.end))

    # 2. the longest run wins. A phrase that authors use as a keyword ("muscle loss") counts as well, unless a drug or a
    #    disease is named inside it ("early breast cancer"): then the name is taken and the phrase is not.
    ordered = sorted(runs, key=lambda r: (-r[0], r[1]))

    def entries_of(key):
        if key in found:
            return found[key]
        other = next((found[p] for p in plural[key] if p in found), [])
        return [e for e in other if e[2] != "drug_or_chemical"]   # "improves" is not the substance ImProv

    def inside(start, end, kinds):
        """The longest drug or disease named inside a longer run, as (run, entry)."""
        for w, s, e, k in ordered:
            if s >= start and e <= end and (s, e) != (start, end):
                for entry in entries_of(k)[:1]:
                    if _usable(entry, cards.get(entry[0]), w) in kinds:
                        return (s, e), entry
        return None

    def spot(single_words: bool) -> None:
        for words, start, end, key in ordered:
            if not free(start, end):
                continue
            span = question[start:end]
            edge = {span.split()[0].lower(), span.split()[-1].lower()}
            for entry in entries_of(key)[:3]:
                kind = _usable(entry, cards.get(entry[0]), words)
                if kind is None:
                    continue
                extra = {}
                if kind == "phrase":
                    if (words == 1) != single_words:
                        break
                    if edge & REQUEST_WORDS or (words == 1 and (len(key) < 7 or not rare.get(key))):
                        break
                    if inside(start, end, ("drug", "substance")):
                        break                                    # "tirzepatide treatment": the drug is the subject
                    wider = inside(start, end, ("disease",))
                    if wider:                                    # "hypothalamic obesity": the phrase, with obesity as the wider term
                        (ws, we), w_entry = wider
                        extra["wider"] = {"text": question[ws:we], "concept_id": w_entry[0], "name": w_entry[1],
                                          "how": w_entry[3], "articles": w_entry[4]}
                elif single_words:
                    break
                take(Mention(text=span, start=start, end=end, kind=kind, concept_id=entry[0], name=entry[1],
                             how=entry[3].replace("+", ", other "), articles=entry[4], extra=extra))
                break

    spot(False)

    # 3. trial names among the words not yet used
    spans = []                                                   # (base word, start, [end of base, end with numbering...], cue)
    for toks in segments:
        for i, (t, s, e) in enumerate(toks):
            if not free(s, e) or len(t) < 4 or not t[0].isalpha() or t in REQUEST_SHORT or t.lower() in REQUEST_WORDS:
                continue
            ends, k = [e], i + 1
            while k < len(toks) and k <= i + 2 and question[ends[-1]:toks[k][1]] in ("-", " ", "") \
                    and _NUMBERING.match(toks[k][0]) and free(toks[k][1], toks[k][2]):
                ends.append(toks[k][2])
                k += 1
            near = {toks[x][0].lower() for x in (i - 1, k) if 0 <= x < len(toks)}
            cue = len(ends) > 1 or bool(near & TRIAL_WORDS)
            marked = (t.isupper() and not shouting) or any(ch.isupper() for ch in t[1:]) and not t.isupper()
            if marked or (t[0].isupper() and (len(ends) > 1 or near & {"trial", "trials", "study", "studies"})):
                spans.append((t, s, ends, cue))
    by_name = stores.table("tl", [trial_key(question[s:e]) for _, s, ends, _ in spans for e in ends])
    by_family = stores.table("tf", [trial_family(t) for t, *_ in spans])
    for t, s, ends, cue in spans:
        hit = None
        for e in reversed(ends):
            data = by_name.get(trial_key(question[s:e]))
            if data and e == ends[-1]:
                hit = (e, data["name"], data, "trial")
                break
            if data:                                             # SURMOUNT-5 when the articles only have SURMOUNT-1 to -4
                hit = (ends[-1], question[s:ends[-1]], data, "trial programme")
                break
        if hit is None and cue and trial_family(t) in by_family:
            hit = (ends[-1], question[s:ends[-1]], by_family[trial_family(t)], "trial programme")
        if hit is None and cue and t.isupper() and not shouting and len(t) >= 5:
            hit = (ends[-1], question[s:ends[-1]], {"articles": 0, "substances": []}, "name of a study, not in the articles")
        if hit and free(s, hit[0]):
            e, name, data, how = hit
            take(Mention(text=question[s:e], start=s, end=e, kind="trial", name=name, how=how, articles=data["articles"],
                         extra={"substances": data["substances"]}))

    spot(True)

    # 4. capitalised short forms
    loose = [(t, s, e) for toks in segments for (t, s, e) in toks if free(s, e)]
    short = [(t, s, e) for t, s, e in loose if t not in REQUEST_SHORT and 2 <= len(t) <= 10
             and sum(ch.isupper() for ch in t) >= 2 and not (shouting and t.isalpha() and len(t) > 5)]
    stands = stores.table("ab", [t for t, _, _ in short])
    stands.update({t: [[long, 10 ** 6] for long in KNOWN[t]] for t, _, _ in short if t in KNOWN and not (shouting and len(t) < 3)})
    long_found = stores.table("x", [norm(long) for longs in stands.values() for long, _ in longs[:3]])
    cards.update(stores.cards([e[0][0] for e in long_found.values() if e and e[0][0] and e[0][0] not in cards]))
    pending = []
    for t, s, e in short:
        defined = next((m for m in mentions if question[s - 1:s] == "(" and 0 <= s - 1 - m.end <= 1), None)
        if defined is not None and free(s, e):                   # "medication-overuse headache (MOH)": the writer says what it is
            defined.extra.setdefault("also_typed", []).append(t)
            defined.extra.setdefault("letters", []).append(t)
            taken.append((s, e))
            continue
        longs = stands.get(t)
        if not longs or not free(s, e):
            continue
        total = sum(n for _, n in longs)
        options = []
        for long, n in longs[:3]:
            entries = long_found.get(norm(long))
            kind, cid, name = "abbreviation", "", long
            if entries:
                kind = _usable(entries[0], cards.get(entries[0][0]), 2)
                cid, name = entries[0][0], entries[0][1]
            if kind:
                options.append((long, n, n / total, kind, cid, name))
        if options:
            pending.append((t, s, e, options))
            taken.append((s, e))

    # 5. a capitalised word nothing recognised may be a misspelt drug or brand name
    #    ("Mounjaroo"). So may a long lower-case word the dictionary does not know ("trizepitide"), but only against
    #    generic names that are written about often, because ordinary words are lower case too.
    for t, s, e in loose:
        if not free(s, e) or len(t) < 6 or not t.isalpha() or t.lower() in REQUEST_WORDS:
            continue
        capital = t[0].isupper() and not t.isupper() and s > 0 and question[s - 2:s - 1] not in ".?!:"
        plain = t.islower() and len(t) >= 9 and norm(t) not in found
        if capital or plain:
            if stores.table("w", [t.lower()]):
                continue                                         # a real word, not a misspelling
            close = stores.close_names(t, limit=1, distance=3 if len(t) >= 10 else 2)
            cards.update(stores.cards([c["concept_id"] for c in close if c["concept_id"] not in cards]))
            if plain and not capital and close and not (close[0]["as"] in ("name", "synonym") and close[0]["articles"] >= 100):
                continue
            if close and close[0]["articles"] >= 20 and _is_drug(cards.get(close[0]["concept_id"]) or {}):
                c = close[0]
                take(Mention(text=t, start=s, end=e, kind="drug", concept_id=c["concept_id"], name=c["concept"],
                             how=f"close spelling of {c['name']}", articles=c["articles"], extra={"misspelt": True}))

    mentions.sort(key=lambda m: m.start)
    return _columns(question, _merge(mentions), pending, cards)


def _merge(mentions: list[Mention]) -> list[Mention]:
    """The same concept named twice ("Mounjaro ... tirzepatide") is one concept."""
    out, seen = [], {}
    for m in mentions:
        key = m.concept_id or (m.kind, norm(m.name))
        if key in seen:
            first = seen[key]
            also = first.extra.setdefault("also_typed", [])
            if m.text.lower() != first.text.lower() and m.text.lower() not in [t.lower() for t in also]:
                also.append(m.text)
            continue
        seen[key] = m
        out.append(m)
    return out


def _columns(question: str, mentions: list[Mention], pending: list, cards: dict) -> list[Mention]:
    def card_of(cid):
        if cid and cid not in cards:
            cards.update(stores.cards([cid]))
        return cards.get(cid)

    def compared(m: Mention) -> bool:
        before = question[max(0, m.start - 20):m.start].lower().rstrip(" (")
        return before.endswith(COMPARED)

    # the product the question is about
    drugs = [m for m in mentions if m.kind == "drug"] or [m for m in mentions if m.kind == "substance" and m.concept_id.startswith("C")]
    named = {m.concept_id: m for m in drugs}
    primary = next((m for m in drugs if not compared(m)), None)
    for m in [m for m in mentions if m.kind == "trial" and m.extra.get("substances")]:
        subs = m.extra["substances"]
        cards.update(stores.cards([cid for cid, _, _ in subs if cid not in cards]))
        in_trial = next((named[cid] for cid, _, _ in subs if cid in named and not compared(named[cid])), None)
        if in_trial is not None:
            primary = in_trial if primary is None or primary.concept_id not in {c for c, _, _ in subs} else primary
            break
        lead = next(((cid, name, n) for cid, name, n in subs if cards.get(cid) and (_is_drug(cards[cid]) or cid.startswith("C"))), None)
        if lead and primary is None:
            cid, name, n = lead
            primary = Mention(text=cards[cid]["name"], start=m.start, end=m.start, kind="drug", concept_id=cid,
                              name=cards[cid]["name"], how=f"studied in {m.name}", articles=n)
            mentions.insert(mentions.index(m), primary)
            break
    if primary is None and drugs:
        primary = drugs[0]
    card = card_of(primary.concept_id) if primary else None
    related = (card["indicated_for"] | card["studied_with"]) if card else set()

    # short forms: the meaning that fits the product, else the meaning that clearly leads
    for t, s, e, options in pending:
        pick = next((o for o in options if o[4] and o[4] in related), None)
        lead = options[0]
        if pick is None and lead[2] >= 0.6 and lead[1] >= 30 and (lead[4] or t in KNOWN):
            pick = lead                                          # one meaning leads, and it is a medical term
        if pick is None and len(t) < 3:
            continue
        if pick is None:                                         # several meanings and nothing to choose by: keep the letters
            meanings = "; ".join(o[0] for o in options)
            mentions.append(Mention(text=t, start=s, end=e, kind="abbreviation", name=t, articles=lead[1],
                                    how=f"short form not settled (in the articles: {meanings}), kept as typed"))
            continue
        long, n, _, kind, cid, name = pick
        mentions.append(Mention(text=t, start=s, end=e, kind=kind, concept_id=cid, name=name, how="abbreviation", articles=n,
                                extra={"stands_for": long, "read_from_articles": t not in KNOWN}))
    mentions.sort(key=lambda m: m.start)
    mentions = _merge(mentions)

    label = (card["indicated_for"] | card["studied_most"]) if card else set()
    for m in mentions:
        m.extra["card"] = card_of(m.concept_id)
        if m is primary:
            m.column = "drug"
        elif m.kind == "disease" or m.extra.get("wider"):
            cid = m.concept_id or m.extra["wider"]["concept_id"]
            m.column = "indication" if cid in label else "condition"
        elif m.kind in ("procedure", "topic", "phrase"):
            m.column = "condition"
        else:
            m.column = "misc"
    return mentions
