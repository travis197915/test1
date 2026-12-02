"""British and American spellings of a term.

`to_uk` and `to_us` rewrite every word they have a rule for; `spellings` returns the term with
both. The rules are deliberately broad ("emia" -> "aemia" would also rewrite "academia"), because
nothing produced here is used unchecked: a spelling is kept only when it is found written that
way in the article collection (see build/surface_scan.py). A made-up word has no hits and is
dropped.
"""
from __future__ import annotations

import re

# (American, British) fragments, matched inside a lower-cased word.
_INSIDE = [
    # -or / -our
    ("tumor", "tumour"), ("color", "colour"), ("behavior", "behaviour"), ("labor", "labour"), ("favor", "favour"),
    ("flavor", "flavour"), ("honor", "honour"), ("odor", "odour"), ("vapor", "vapour"), ("neighbor", "neighbour"),
    ("harbor", "harbour"), ("vigor", "vigour"), ("rumor", "rumour"), ("endeavor", "endeavour"), ("armor", "armour"),
    # -er / -re
    ("fiber", "fibre"), ("center", "centre"), ("caliber", "calibre"), ("goiter", "goitre"), ("titer", "titre"),
    ("theater", "theatre"), ("maneuver", "manoeuvre"), ("specter", "spectre"), ("somber", "sombre"),
    # e / ae
    ("anemi", "anaemi"), ("anesthe", "anaesthe"), ("hemo", "haemo"), ("hema", "haema"), ("emia", "aemia"),
    ("emic", "aemic"), ("pediatr", "paediatr"), ("orthoped", "orthopaed"), ("gynec", "gynaec"), ("feces", "faeces"),
    ("fecal", "faecal"), ("cecum", "caecum"), ("cecal", "caecal"), ("etiolog", "aetiolog"), ("defecat", "defaecat"),
    ("paleo", "palaeo"), ("archeo", "archaeo"), ("cesarean", "caesarean"), ("cesium", "caesium"),
    ("encyclopedi", "encyclopaedi"), ("leukocyt", "leucocyt"), ("leukopeni", "leucopeni"), ("leukoplak", "leucoplak"),
    # e / oe
    ("esophag", "oesophag"), ("edema", "oedema"), ("estrogen", "oestrogen"), ("estradiol", "oestradiol"),
    ("estrus", "oestrus"), ("estrone", "oestrone"), ("estriol", "oestriol"), ("rrhea", "rrhoea"), ("pnea", "pnoea"),
    ("fetus", "foetus"), ("fetal", "foetal"), ("celiac", "coeliac"), ("homeo", "homoeo"), ("pharmacopeia", "pharmacopoeia"),
    # single / double l
    ("labeling", "labelling"), ("labeled", "labelled"), ("modeling", "modelling"), ("modeled", "modelled"),
    ("counseling", "counselling"), ("counselor", "counsellor"), ("counseled", "counselled"), ("signaling", "signalling"),
    ("signaled", "signalled"), ("channeling", "channelling"), ("tunneling", "tunnelling"), ("tunneled", "tunnelled"),
    ("traveling", "travelling"), ("traveler", "traveller"), ("canceled", "cancelled"), ("leveling", "levelling"),
    ("fueling", "fuelling"), ("dialing", "dialling"), ("swiveling", "swivelling"), ("jewelry", "jewellery"),
    ("enrollment", "enrolment"), ("fulfillment", "fulfilment"), ("installment", "instalment"), ("skillful", "skilful"),
    # -og / -ogue, -ense / -ence
    ("defense", "defence"), ("offense", "offence"), ("pretense", "pretence"),
    # others
    ("sulf", "sulph"), ("aluminum", "aluminium"), ("artifact", "artefact"), ("judgment", "judgement"),
    ("acknowledgment", "acknowledgement"), ("skeptic", "sceptic"), ("licorice", "liquorice"), ("mustache", "moustache"),
]
# Whole words only: the same letters inside a longer word mean something else ("parameter", "program" as a verb).
_WHOLE = [
    ("meter", "metre"), ("meters", "metres"), ("liter", "litre"), ("liters", "litres"), ("gray", "grey"),
    ("program", "programme"), ("programs", "programmes"), ("aging", "ageing"), ("mold", "mould"), ("molds", "moulds"),
    ("analog", "analogue"), ("analogs", "analogues"), ("catalog", "catalogue"), ("catalogs", "catalogues"),
    ("dialog", "dialogue"), ("dialogs", "dialogues"), ("homolog", "homologue"), ("homologs", "homologues"),
    ("ortholog", "orthologue"), ("orthologs", "orthologues"), ("license", "licence"), ("licenses", "licences"),
    ("practice", "practise"), ("specialty", "speciality"), ("specialties", "specialities"), ("disk", "disc"),
    ("disks", "discs"), ("inquiry", "enquiry"), ("inquiries", "enquiries"), ("plow", "plough"), ("draft", "draught"),
    ("fetuses", "foetuses"), ("feces", "faeces"),
]
_UNIT = re.compile(r"^(milli|centi|kilo|micro|nano|deci)(meter|metre|liter|litre)(s?)$")
# -ize / -ise and -yze / -yse endings, on words long enough not to be "size" or "prize".
_IZE = re.compile(r"^(.{4,})i([zs])(e|es|ed|ing|er|ers|ation|ations|able)$")
_YZE = re.compile(r"^(anal|paral|catal|dial|hydrol|electrol|autol|haemol|hemol|pyrol)y([zs])(e|es|ed|ing|er|ers)$")
_WORD = re.compile(r"[A-Za-z]+")

_US_UK_WHOLE = dict(_WHOLE)
_UK_US_WHOLE = {uk: us for us, uk in _WHOLE}


def _word(word: str, british: bool) -> str:
    """One lower-cased word in the other spelling, or the word itself."""
    whole = (_US_UK_WHOLE if british else _UK_US_WHOLE).get(word)
    if whole:
        return whole
    m = _UNIT.match(word)
    if m:
        stem = {"meter": "metre", "liter": "litre"} if british else {"metre": "meter", "litre": "liter"}
        return m.group(1) + stem.get(m.group(2), m.group(2)) + m.group(3)
    m = _IZE.match(word)
    if m:
        return f"{m.group(1)}i{'s' if british else 'z'}{m.group(3)}"
    m = _YZE.match(word)
    if m:
        return f"{m.group(1)}y{'s' if british else 'z'}{m.group(3)}"
    for us, uk in _INSIDE:
        src, dst = (us, uk) if british else (uk, us)
        if src in word and not (british and uk in word):        # already British: leave "haemo" alone
            word = word.replace(src, dst)
    return word


def _convert(text: str, british: bool) -> str:
    def swap(m: re.Match) -> str:
        w = m.group(0)
        new = _word(w.lower(), british)
        if new == w.lower():
            return w
        if w.isupper() and len(w) > 1:
            return new.upper()
        if w[0].isupper():
            return new[0].upper() + new[1:]
        return new

    return _WORD.sub(swap, text)


def to_uk(text: str) -> str:
    return _convert(text, british=True)


def to_us(text: str) -> str:
    return _convert(text, british=False)


def spellings(text: str) -> list[str]:
    """The term as given, then its British and American spellings when they differ."""
    out = [text]
    for other in (to_uk(text), to_us(text)):
        if other not in out:
            out.append(other)
    return out
