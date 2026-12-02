"""Everything the service reads from its environment. No secret has a default."""
from __future__ import annotations

import os

REDIS_URL = os.environ.get("REDIS_URL", "redis://lookup:6379/0")
REDIS_PASSWORD = os.environ.get("REDIS_PASSWORD") or None
NEO4J_URL = os.environ.get("NEO4J_URL", "bolt://graph:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "")
BUCKETS = int(os.environ.get("LOOKUP_BUCKETS", "16384"))

# How a search string is written for the keyword engine. Change these to match its syntax.
OR_TOKEN = os.environ.get("SYNTAX_OR", " OR ")
AND_TOKEN = os.environ.get("SYNTAX_AND", " AND ")
QUOTE = os.environ.get("SYNTAX_QUOTE", '"')
GROUP_OPEN, GROUP_CLOSE = os.environ.get("SYNTAX_GROUP_OPEN", "("), os.environ.get("SYNTAX_GROUP_CLOSE", ")")

MAX_SYNONYMS = int(os.environ.get("MAX_SYNONYMS", "5"))          # other wordings kept per concept, most written first
MIN_MODEL_TERM_ARTICLES = int(os.environ.get("MIN_MODEL_TERM_ARTICLES", "5"))  # a wording the model offers must be written this often
SUB_QUERIES = int(os.environ.get("SUB_QUERIES", "4"))            # tight sub-queries returned beside the search string; 0 = none
SUB_QUERY_CASE_FORMS = int(os.environ.get("SUB_QUERY_CASE_FORMS", "2"))  # letter cases kept per spelling in a sub-query
SUB_QUERY_NEIGHBOURS = int(os.environ.get("SUB_QUERY_NEIGHBOURS", "10"))  # graph neighbours of each kind shown to the model
MAX_BRANDS = int(os.environ.get("MAX_BRANDS", "8"))              # United States brand names kept per drug
MAX_CASE_FORMS = int(os.environ.get("MAX_CASE_FORMS", "4"))      # exact-case forms kept per wording
MIN_FORM_SHARE = float(os.environ.get("MIN_FORM_SHARE", "0.02"))  # a case form must be this share of the wording's uses
MIN_SYNONYM_ARTICLES = int(os.environ.get("MIN_SYNONYM_ARTICLES", "25"))   # another name must be written in this many articles
MIN_SYNONYM_SHARE = float(os.environ.get("MIN_SYNONYM_SHARE", "0.01"))     # and in this share of the most written name's articles
MIN_SPELLING_ARTICLES = int(os.environ.get("MIN_SPELLING_ARTICLES", "3"))  # the other spelling must be written this often

# The language model that reads the question. Leave LLM_PROVIDER empty and no question text leaves the service.
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "").strip().lower()          # "", "anthropic" or "openai" (the wire format)
LLM_MODEL = os.environ.get("LLM_MODEL", "").strip()
LLM_API_KEY = os.environ.get("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")      # e.g. https://gateway.example.com
LLM_URL = os.environ.get("LLM_URL", "").strip()                            # the full endpoint, when it is not <base>/v1/...
LLM_API_KEY_HEADER = os.environ.get("LLM_API_KEY_HEADER", "").strip()      # e.g. "api-key" for Azure OpenAI
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "1500"))
LLM_TEMPERATURE = os.environ.get("LLM_TEMPERATURE", "0").strip()           # empty: do not send the parameter
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "60"))
