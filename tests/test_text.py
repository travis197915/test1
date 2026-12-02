"""Checks that need no database: python -m pytest tests/test_text.py"""
from ctx.short_forms import KNOWN
from ctx.text import norm, trial_family, trial_key
from ctx.variants import spellings, to_uk, to_us


def test_norm_is_the_lookup_key():
    assert norm("Diabetes Mellitus, Type 2") == "diabetes mellitus type 2"
    assert norm("  GLP-1   receptor ") == "glp 1 receptor"


def test_both_spellings():
    assert to_uk("tumor burden") == "tumour burden"
    assert to_us("haemodialysis") == "hemodialysis"
    assert to_uk("Hemodialysis") == "Haemodialysis"            # the case pattern is kept
    assert set(spellings("anemia")) == {"anemia", "anaemia"}
    assert spellings("psoriasis") == ["psoriasis"]             # nothing to change


def test_trial_names():
    assert trial_key("TRAILBLAZER-ALZ 2") == "trailblazeralz2"
    assert trial_family("SURMOUNT-5") == "surmount"
    assert trial_family("MONARCH 2") == "monarch"
    assert trial_family("monarchE") == "monarche"
    assert trial_family("MATRIX") == "matrix"                   # a name ending in x is not a numbered trial


def test_known_short_forms_are_exact():
    assert KNOWN["T2D"] == ["type 2 diabetes"]
    assert "t2d" not in KNOWN
    assert len(KNOWN["AD"]) == 2                                # settled by the drug in the question
