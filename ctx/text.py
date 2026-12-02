"""Text normalising shared by the build and the service."""
from __future__ import annotations

import re

_norm_re = re.compile(r"[^a-z0-9 ]+")
_ws = re.compile(r"\s+")
STOP = {"of", "and", "the", "in", "for", "with", "to", "a", "an", "or", "type", "disease", "disorder",
        "patients", "therapy", "treatment", "agents"}


def norm(s: str) -> str:
    """Lower case, punctuation to spaces, single spaces. The key every name is looked up by."""
    return _ws.sub(" ", _norm_re.sub(" ", s.lower())).strip()


def stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokens(s: str) -> frozenset[str]:
    return frozenset(stem(w) for w in norm(s).split() if w and w not in STOP)


_TRIAL_NUMBER = re.compile(r"(?:[\s\-]+(?:[ivx]+|ext|extension|alz|ms|aa|osa|mmo|max|j)|[\s\-]*\d+[a-z]?)+$")


def trial_key(name: str) -> str:
    """A trial name without case, spaces or hyphens."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def trial_family(name: str) -> str:
    """The programme a numbered trial belongs to: SURMOUNT-5 -> surmount, TRAILBLAZER-ALZ 2 -> trailblazer."""
    return trial_key(_TRIAL_NUMBER.sub("", name.lower()))
