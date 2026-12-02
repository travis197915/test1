"""HTTP service: a question in free text -> search strings for a keyword-only engine."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from ctx.text import norm, trial_key
from ctx.variants import spellings

from . import llm, stores
from .strings import build


@asynccontextmanager
async def lifespan(_: FastAPI):
    stores.ensure_name_index()
    yield


app = FastAPI(title="Toystack context service", version="1.0.0", lifespan=lifespan,
              description="Turns a free-text question into exact keyword search strings, using a context graph of "
                          "drugs, diseases, brands, abbreviations and trial names built from 40 million articles.")


class Ask(BaseModel):
    question: str = Field(min_length=2, max_length=5000)
    case_sensitive: bool = Field(True, description="Give every letter case the term is written in. Turn off for an engine that ignores case.")
    include_codes: bool = Field(False, description="Add development codes of a drug (LY3298176).")
    narrower: bool = Field(False, description="Add the more specific terms under each disease or procedure.")
    class_members: bool = Field(False, description="Add the drugs that belong to a named drug class.")
    max_synonyms: int | None = Field(None, ge=0, le=30, description="Other names kept per concept.")
    use_model: bool | None = Field(None, description="Read the question with the language model. Default: yes when one is configured.")
    all_names: bool = Field(False, description="Add every other name of an entry even when a narrower wording was typed.")
    drop_covered: bool = Field(True, description="Leave out a string that contains a shorter one already in the list.")
    sub_queries: int | None = Field(None, ge=0, le=8, description="Tight sub-queries to return beside the search string. Default 4; 0 for none.")


@app.get("/healthz")
def healthz():
    try:
        return {"status": "ok", **stores.health(), "model": llm.describe()}
    except Exception as exc:  # noqa: BLE001 - report which store is down
        raise HTTPException(503, f"store not ready: {exc}") from exc


@app.post("/v1/search-string")
def search_string(ask: Ask):
    return build(ask.question, case_sensitive=ask.case_sensitive, include_codes=ask.include_codes,
                 narrower=ask.narrower, class_members=ask.class_members, max_synonyms=ask.max_synonyms,
                 drop_covered=ask.drop_covered, all_names=ask.all_names, use_model=ask.use_model,
                 sub_queries=ask.sub_queries)


@app.get("/v1/lookup")
def lookup(q: str = Query(min_length=2, max_length=200)):
    """What one word or phrase names, and how it is written."""
    key = norm(q)
    entries = stores.table("x", [key]).get(key, [])
    cards = stores.cards([e[0] for e in entries if e[0]])
    written = stores.table("w", [s.lower() for s in spellings(q)])
    return {"query": q,
            "names": [{"concept_id": e[0], "concept": e[1], "kind": e[2], "as": e[3], "articles": e[4],
                       "definition": (cards.get(e[0]) or {}).get("definition", "")} for e in entries],
            "written": written,
            "short_form_of": stores.table("ab", [q]).get(q, []),
            "trial": stores.table("tl", [trial_key(q)]).get(trial_key(q)),
            "close_names": [] if entries else stores.close_names(q)}


@app.get("/v1/concepts/{concept_id}")
def concept(concept_id: str, narrower: bool = False):
    card = stores.cards([concept_id]).get(concept_id)
    if not card:
        raise HTTPException(404, "no such concept")
    card = {k: (sorted(v) if isinstance(v, set) else v) for k, v in card.items()}
    if narrower:
        card["narrower"] = stores.narrower(concept_id)
    return card
