# Toystack context service for LitLens

Turns a question typed in free text into the exact keyword strings a keyword-only search engine needs.
Built for LitLens: keyword search only, case sensitive, British and American spelling treated as different words.

```
"Datos de Mounjaro en pacientes en diálisis con diabetes tipo 2"

drug        ("Mounjaro" OR "mounjaro" OR "tirzepatide" OR "Tirzepatide" OR "Zepbound")
indication  ("T2DM" OR "T2D" OR "type 2 diabetes" OR "Type 2 Diabetes" OR "Type 2 diabetes" OR "NIDDM" ...)
condition   ("dialysis" OR "Dialysis" OR "hemodialysis" OR "Hemodialysis" OR "haemodialysis" OR "Haemodialysis" ...)
```

## What is in the three images

| Image | What it holds | Size | File in `dist/images/` |
|---|---|---|---|
| `toystack/context-graph` | Neo4j 5.26 Community with the context graph inside: 355,156 concepts (drugs, diseases, organisms, procedures), 1.0 million names, 43,815 brand records (US and EU), 63,864 abbreviations, 2,881 trial names, and the links between them. About 1.46 million nodes and 1.88 million relationships. Read only. | 1.7 GB | 507 MB |
| `toystack/context-lookup` | Redis 8 with its search engine and the lookup tables: every wording of every concept, the exact letter cases each of 1.38 million terms is written in, with article counts, abbreviations, trial names, and a misspelling index over drug and brand names. | 276 MB | 159 MB |
| `toystack/context-api` | The service (Python, FastAPI). All dependencies are inside; it needs no internet access. | 143 MB | 48 MB |

**The images do not contain the articles.** They contain what was learned from 40 million PubMed records:
which names exist, what they mean, how they are spelt and capitalised, and how often. LitLens keeps
searching its own 300 million articles; this service only tells it what to search for.

Sources: PubMed 2026 baseline (39,994,988 records), MeSH 2026, the FDA drug directory, the EMA medicines list.

## Run it

```bash
scripts/load_images.sh dist/github        # joins the split files, checks the checksums, then docker load
cp .env.example .env                      # set GRAPH_PASSWORD and LOOKUP_PASSWORD
                                          # and CONTEXT_VERSION=1.0.0-amd64 for the image files in this repository
docker compose up -d
curl -s localhost:8080/healthz
```

The image files travel in `dist/github/`, each under GitHub's 100 MB limit; the two larger images are split
into parts that `load_images.sh` puts back together. They are built for `linux/amd64`. For another processor:
`PLATFORM=linux/arm64 scripts/build_images.sh`, then `ARCH=arm64 scripts/save_images.sh`.

Memory: the three containers ran in about 1.1 GB here (graph heap 384 MB). The defaults in
`docker-compose.yml` give the graph 512 MB heap and 512 MB page cache; 4 GB for the host is comfortable.
The graph takes about 30 seconds to start; the service waits for it.

## Ask it

```bash
curl -s localhost:8080/v1/search-string -H 'content-type: application/json' \
  -d '{"question": "Does Taltz cause inflammatory bowel disease in psoriatic arthritis patients?"}'
```

The reply:

| Field | Meaning |
|---|---|
| `columns` | The four keyword columns the team already fills in: `drug`, `indication`, `condition`, `misc`. Each is ready to paste. |
| `search_string` | The columns joined with AND. With a model: only the concepts it marked as essential. |
| `search_string_broad` | The drug AND any one of the other concepts. Use it when the first string returns nothing. |
| `sub_queries` | Up to four tight searches, each one angle on the question. See [Sub-queries](#sub-queries). |
| `concepts` | For each concept: what was typed, what it was recognised as and why, every term with the number of articles that use it, and the exact letter cases it is written in. |
| `words_not_used` | Words of the question that went into no concept. Look here when something is missing. |
| `notes` | What to check: a drug added from a trial name, a corrected spelling, a short form that was not settled. |
| `understood_by` | `model` or `rules`. |

Options in the request body:

| Option | Default | Effect |
|---|---|---|
| `case_sensitive` | `true` | Every letter case a term is written in. `false` gives one lower-case string per term. |
| `use_model` | on when a model is configured | `false` reads the question by rules alone. |
| `narrower` | `false` | Adds the more specific terms under each disease or procedure. |
| `class_members` | `false` | Adds the drugs that belong to a named drug class. |
| `include_codes` | `false` | Adds development codes of a drug (LY3298176). |
| `all_names` | `false` | Adds every other name of an entry even when a narrower wording was typed. |
| `max_synonyms` | 5 | Other names kept per concept, most written first. |
| `drop_covered` | `true` | Leaves out a string that contains a shorter one already in the list. |
| `sub_queries` | 4 | How many sub-queries to return. 0 for none. |

Other endpoints: `GET /v1/lookup?q=Emgality` (what a word names and how it is written),
`GET /v1/concepts/{id}` (one concept's card), `GET /healthz`, and the interactive page at `/docs`.

A whole sheet at once (the input is only read; a new workbook is written):

```bash
docker compose cp questions.xlsx api:/tmp/in.xlsx
docker compose exec api python -m api.batch /tmp/in.xlsx /tmp/out.xlsx --column Query
docker compose cp api:/tmp/out.xlsx ./search_strings.xlsx
```

## How a question becomes a search string

1. **Find the names.** The question is cut into runs of up to seven words and every run is looked up in the
   wording table. The longest match wins. Trial names, capitalised short forms and misspelt brand names are
   looked up in their own tables.
2. **Understand it.** With a model configured, the question and those findings go to the model. It says which
   concepts the search needs, what role each has, what an abbreviation stands for in this question, and what the
   English term is when the question is not in English. Without a model, rules do this.
3. **Tie it back to the graph.** Everything the model names is looked up again. The graph supplies the generic
   name, US and EU brand names, synonyms and short forms.
4. **Write the strings from the literature.** Each term is given in its British and American spelling and in
   the letter cases it is really written in, with counts from 40 million articles. A synonym, spelling or case
   the articles do not use is left out. A wording the model offers is kept only if the dictionary knows it and
   at least 5 articles use it.

The model never writes a string that goes into the search unchecked, apart from the words the user typed.

## Sub-queries

One string with every synonym joined by OR returns too much from 300 million articles. So the answer also holds
up to four sub-queries. Each is one angle on the question, written as two or three terms that must all be in the
paper, and each term is one wording only. The ORs that remain are the other spelling and the letter case of that
same wording, because the engine tells them apart.

`trizepitide with dialysis, only homodialysis` gives:

| Angle | Search |
|---|---|
| tirzepatide in hemodialysis patients with type 2 diabetes | `("tirzepatide" OR "Tirzepatide") AND ("hemodialysis" OR "Hemodialysis" OR "haemodialysis" OR "Haemodialysis") AND ("type 2 diabetes" OR "Type 2 Diabetes")` |
| tirzepatide for obesity or weight loss in hemodialysis patients | `… AND ("obesity" OR "Obesity")` |
| tirzepatide in end-stage renal disease patients on hemodialysis | `… AND ("end-stage renal disease" OR "End-Stage Renal Disease")` |
| pharmacokinetics and safety of tirzepatide in hemodialysis | `… AND ("pharmacokinetics" OR "Pharmacokinetics")` |

The model chooses the angles. It cannot put a word into a search by itself:

- It is shown the graph entries the question was matched to and the entries next to them: narrower, broader,
  see also, what the drug is approved for, what it is written about together with, each in the wording the
  articles use most.
- Every term it returns is looked up in the dictionary. A term the dictionary does not have, or that fewer than
  5 articles use, is not searched. The sub-query that needed it is thrown away, not widened, and is listed under
  `sub_queries_dropped` with the reason.
- What the question limits itself to ("only haemodialysis") goes into every sub-query, and so does the drug.
- Each term says where it comes from in `grounded`: `named in the question`, `approved use of … in the graph`,
  `written about together with …`, `narrower than …`, `see also of …`, `entry of the dictionary`, `keyword of authors`.

Without a model the sub-queries are the drug paired with each other concept of the question.
`SUB_QUERY_CASE_FORMS=1` keeps only the commonest letter case of each spelling (fewer ORs, and papers that only
write the term at the start of a sentence or in a title are missed).

## The language model

Off by default. With `LLM_PROVIDER` empty, no question text leaves the stack.

```
LLM_PROVIDER=openai          # the wire format: "openai" (also Azure OpenAI, vLLM, Ollama) or "anthropic"
LLM_MODEL=...
LLM_BASE_URL=https://...     # the service calls <LLM_BASE_URL>/v1/chat/completions or /v1/messages
LLM_API_KEY=...
```

Set these in `.env`. Point them at an endpoint your organisation has approved: every question is sent there.
`LLM_URL` gives the full endpoint when it is not under `/v1/`; `LLM_API_KEY_HEADER=api-key` is for Azure OpenAI.
If the model cannot be reached, the question is read by rules and a note says so.

## Matching the search engine's syntax

The strings are written as `("a" OR "b") AND ("c")`. Change the pieces in the `api` service's environment:
`SYNTAX_OR`, `SYNTAX_AND`, `SYNTAX_QUOTE`, `SYNTAX_GROUP_OPEN`, `SYNTAX_GROUP_CLOSE`.
Other settings (`MAX_SYNONYMS`, `MAX_CASE_FORMS`, `MIN_FORM_SHARE`, `MAX_BRANDS` ...) are listed in `api/settings.py`.

## Measured on the 203 questions of ART_203

38 of the 203 rows carry the team's own keywords (146 terms). A term counts as found when it appears in the
output columns.

| | Rules only | With the model (Claude Sonnet) |
|---|---|---|
| Team terms that are words of the question | 53 of 66 | 62 of 66 |
| Team terms the searcher added from their own knowledge | 33 of 80 | 43 of 80 |
| Drug column matches the team's, when the question names the drug | 24 of 24 | 24 of 24 |
| Drug column matches the team's, when it does not | 4 of 9 | 4 of 9 |
| Questions that get a search string | 200 of 203 | 203 of 203 |

The model's answers vary a little from run to run; a second run found one term fewer.

## Limits

- The article counts come from PubMed titles and abstracts, not from LitLens. A term that PubMed never uses
  is dropped even if LitLens has it; a new brand name is kept even when PubMed has not printed it yet.
- "Written in the articles" is known for the 2.1 million terms in the dictionary. A phrase outside it has no
  count: if the user typed it, it is kept when it is one or two words; if the model offered it, it is dropped.
- A drug that the question neither names nor implies through a trial cannot be found (5 of the 9 above).
- Trial names come from abstracts. A trial too new to be in them is kept as typed and flagged (AMBRE, MYOJAK).
- `ctx/short_forms.py` is the one hand-kept list: short forms whose commonest meaning in all of medicine is not
  their meaning here (MACE, CV, T2D). Add to it as cases turn up.
- The amd64 images were built and inspected here but not run end to end; the arm64 build of the same files was.

## Rebuild from the corpus

Needs the corpus folder (set `CORPUS_DIR` to it; default `corpus/` beside this file), a local `redis-server`, Docker, and for the scan a Python with `pyahocorasick` and `orjson`.

```bash
python build/surface_scan.py --workers 14     # 15 minutes: exact written forms and trial names from the articles
python build/export_stores.py                 # 40 seconds: dist/neo4j/import/*.csv and dist/redis/context.rdb
PLATFORM=linux/amd64 scripts/build_images.sh  # 2 minutes
ARCH=amd64 scripts/save_images.sh
```

Tests: `python -m pytest tests/test_text.py` needs nothing;
`CONTEXT_API=http://localhost:8080 python -m pytest tests` runs against the live service.

## Layout

```
ctx/       text normalising, British/American spelling, short forms, shared by the build and the service
build/     surface_scan.py, export_stores.py
api/       analyse.py (rules), understand.py + llm.py (model), strings.py (the strings), app.py, batch.py, stores.py
images/    Dockerfiles for the graph, the lookup store and the service
scripts/   build_images.sh, save_images.sh, load_images.sh
tests/
dist/      built data and image files (not in version control)
```

## Licences to clear before deployment

Neo4j Community Edition is GPLv3. Redis 8 is offered under RSALv2, SSPLv1 or AGPLv3. MeSH and the FDA directory
are public; the EMA list may be reused with attribution; no article text is in the images.
