"""Checks against the running service: CONTEXT_API=http://localhost:8080 python -m pytest tests/test_service.py"""
import json
import os
import urllib.request

import pytest

API = os.environ.get("CONTEXT_API", "http://localhost:8080")


def ask(question: str, **options) -> dict:
    """By rules unless a test asks for the model, so the answers do not depend on which model is configured."""
    body = json.dumps({"question": question, "use_model": False, **options}).encode()
    req = urllib.request.Request(f"{API}/v1/search-string", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.load(res)


def by_column(res: dict, column: str) -> list[dict]:
    return [c for c in res["concepts"] if c["column"] == column]


def test_health():
    with urllib.request.urlopen(f"{API}/healthz", timeout=30) as res:
        body = json.load(res)
    assert body["status"] == "ok" and body["graph_concepts"] > 300_000


def test_brand_and_generic_in_both_markets():
    drug = by_column(ask("Efficacy of Verzenios in early breast cancer"), "drug")[0]
    assert drug["concept"] == "abemaciclib"
    assert {"Verzenios", "Verzenio", "abemaciclib", "Abemaciclib"} <= set(drug["strings"])


def test_british_and_american_spelling_and_case():
    res = ask("tirzepatide in patients on haemodialysis")
    strings = {s for c in res["concepts"] for s in c["strings"]}
    assert {"haemodialysis", "Haemodialysis", "hemodialysis", "Hemodialysis"} <= strings


def test_case_can_be_ignored():
    res = ask("tirzepatide in patients on haemodialysis", case_sensitive=False)
    assert all(s == s.lower() for c in res["concepts"] for s in c["strings"])


@pytest.mark.parametrize(("brand", "substance"), [("Emgality", "galcanezumab"), ("Humalog", "Insulin Lispro"),
                                                  ("Taltz", "ixekizumab"), ("Kisunla", "donanemab"), ("Olumiant", "baricitinib")])
def test_brand_names_its_own_substance(brand, substance):
    assert by_column(ask(f"use of {brand} in pregnancy"), "drug")[0]["concept"] == substance


def test_trial_names_the_drug():
    res = ask("In monarchE, positive lymph node number before and after neoadjuvant chemotherapy?")
    assert by_column(res, "drug")[0]["concept"] == "abemaciclib"
    assert any("studied in" in n for n in res["notes"])


def test_comparator_is_not_the_product():
    res = ask("SURMOUNT-5 results on weight loss versus semaglutide")
    assert by_column(res, "drug")[0]["concept"] == "Tirzepatide"
    assert "Semaglutide" in [c["concept"] for c in by_column(res, "misc")]
    assert "SURMOUNT-5" in res["columns"]["misc"]


def test_short_forms():
    res = ask("Could you send the efficacy of TALTZ in axSpA, and the incidence of MACE")
    concepts = {c["typed"]: c for c in res["concepts"]}
    assert concepts["axSpA"]["concept"] == "Axial Spondyloarthritis"
    assert "omega" not in json.dumps(res).lower()               # MACE is not the tear gas


def test_misspelt_brand():
    res = ask("Dr asks about Mounjaroo and gastroparesis")
    drug = by_column(res, "drug")[0]
    assert drug["concept"] == "Tirzepatide" and "Mounjaroo" not in drug["strings"]


def test_misspelt_generic_name_in_lower_case():
    res = ask("trizepitide with dialysis")
    drug = by_column(res, "drug")[0]
    assert drug["concept"] == "Tirzepatide" and "trizepitide" not in drug["strings"] and "tirzepatide" in drug["strings"]


def test_ordinary_words_are_not_read_as_drugs():
    res = ask("The nutritionist regularly and anecdotally recommends vegetables to participants")
    assert by_column(res, "drug") == []


def test_sub_queries_by_rules_pair_the_drug_with_each_concept():
    res = ask("Mounjaro in patients on dialysis with heart failure")
    subs = res["sub_queries"]
    assert res["sub_queries_by"] == "rules" and len(subs) == 2
    for q in subs:
        assert '"tirzepatide"' in q["search_string"] and "Mounjaro" not in q["search_string"]   # one wording: the generic name
        assert all(t["grounded"] == "named in the question" for t in q["terms"])
    assert '"dialysis"' in subs[0]["search_string"] + subs[1]["search_string"]
    assert ask("Mounjaro in dialysis", sub_queries=0)["sub_queries"] == []


def test_request_language_is_not_searched():
    res = ask("The doctor requests information for a patient. Please send it to the MSL by email.")
    assert res["concepts"] == [] and res["search_string"] == ""


def test_specific_phrase_keeps_the_wider_disease():
    res = ask("use of tirzepatide in hypothalamic obesity")
    phrase = next(c for c in res["concepts"] if c["typed"] == "hypothalamic obesity")
    assert phrase["wider"]["concept"] == "Obesity"
    assert '"obesity"' in res["search_string_broad"]


def model_enabled() -> bool:
    with urllib.request.urlopen(f"{API}/healthz", timeout=30) as res:
        return json.load(res)["model"]["enabled"]


needs_model = pytest.mark.skipif(not model_enabled(), reason="no language model is configured")


@needs_model
def test_model_reads_an_abbreviation_from_its_context():
    res = ask("HCP requests the meta-analysis on the MDA evaluation of different biotherapies in PsA", use_model=True)
    assert res["understood_by"] == "model"
    strings = {s for c in res["concepts"] for s in c["strings"]}
    assert "minimal disease activity" in strings and "psoriatic arthritis" in strings
    assert "PSA" not in strings                                 # letters keep their case: PsA is not PSA


@needs_model
def test_model_reads_another_language_and_the_graph_writes_the_strings():
    res = ask("Datos de Mounjaro en pacientes en diálisis con diabetes tipo 2", use_model=True)
    drug = by_column(res, "drug")[0]
    assert drug["concept"] == "Tirzepatide" and {"tirzepatide", "Mounjaro", "Zepbound"} <= set(drug["strings"])
    strings = {s for c in res["concepts"] for s in c["strings"]}
    assert "diálisis" not in strings and {"dialysis", "Dialysis"} <= strings


@needs_model
def test_model_leaves_the_request_out():
    res = ask("Dr XXX asks whether Taltz can be used in pregnancy. Please send the studies to the MSL by email.", use_model=True)
    assert {c["concept"] for c in res["concepts"]} == {"ixekizumab", "Pregnancy"}


@needs_model
def test_model_misspelling_is_not_searched():
    drug = by_column(ask("Dr asks about Mounjaroo and gastroparesis", use_model=True), "drug")[0]
    assert drug["concept"] == "Tirzepatide" and "Mounjaroo" not in drug["strings"]


@needs_model
def test_model_narrows_to_what_was_asked_and_drops_misspellings():
    res = ask("trizepitide with dialysis, only homodialysis", use_model=True)
    strings = {s for c in res["concepts"] for s in c["strings"]}
    assert {"tirzepatide", "hemodialysis", "haemodialysis"} <= strings
    assert not {"trizepitide", "homodialysis", "dialysis", "Dialysis"} & strings


@needs_model
def test_sub_queries_are_tight_grounded_and_keep_the_limit():
    res = ask("trizepitide with dialysis, only homodialysis", use_model=True)
    subs = res["sub_queries"]
    assert res["sub_queries_by"] == "model" and 2 <= len(subs) <= 4
    assert len({q["search_string"] for q in subs}) == len(subs)
    for q in subs:
        text = q["search_string"]
        assert '"tirzepatide"' in text and '"hemodialysis"' in text and '"haemodialysis"' in text
        assert "peritoneal" not in text.lower() and "trizepitide" not in text and "Mounjaro" not in text
        assert 2 <= len(q["terms"]) <= 4
        for t in q["terms"]:                                     # every term is tied to the question or to the dictionary
            assert t["grounded"] and t["strings"] and (t["articles"] >= 5 or t["grounded"] == "named in the question")
            assert len(t["strings"]) <= 4
