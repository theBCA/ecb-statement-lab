"""Rule-based sentence splitter tuned for ECB statements.

Why not an off-the-shelf model (spaCy, NLTK punkt)? The diff in phase 5 aligns
sentences across two statements, so the split must be *deterministic and
stable*: the same paragraph must always split the same way, across library
versions. A small rule set we test ourselves gives that guarantee.

Approach: find candidate boundaries (. ! ? followed by space and an
upper-case letter, digit or opening quote), then veto the ones that are
really abbreviations, initials or list markers.
"""
from __future__ import annotations

import re

# Tokens that end with "." but do not end a sentence (compared lower-case, without the dot).
ABBREVIATIONS = frozenset(
    """
    mr mrs ms dr prof st no nos art arts para paras fig figs vol vols
    e.g i.e etc vs cf approx ca incl excl esp viz al
    jan feb mar apr jun jul aug sep sept oct nov dec
    """.split()
)
DOTTED_ABBREV_RE = re.compile(r"(?:[a-z]\.)+[a-z]")  # u.s, e.u, b.o.p
BOILERPLATE_RE = re.compile(r"^(?:[^A-Za-z]*|ladies and gentlemen\W*|good afternoon\W*)$", re.I)
CANDIDATE_RE = re.compile(r"[.!?][\"'”’)\]]*\s+(?=[A-Z0-9“\"'(‘])")
LAST_TOKEN_RE = re.compile(r"(\S+)$")


def split_sentences(paragraph: str) -> list[str]:
    text = paragraph.strip()
    if not text:
        return []
    sentences: list[str] = []
    start = 0
    for m in CANDIDATE_RE.finditer(text):
        end = m.end()
        before = text[start : m.start() + 1]  # up to and including the punctuation
        if _is_false_boundary(before):
            continue
        sentences.append(text[start:end].strip())
        start = end
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _is_false_boundary(chunk: str) -> bool:
    if not chunk.endswith("."):
        return False  # ! and ? always end a sentence
    m = LAST_TOKEN_RE.search(chunk)
    if not m:
        return False
    token = m.group(1).lstrip("(“\"'‘").rstrip(".").lower()
    if token in ABBREVIATIONS or DOTTED_ABBREV_RE.fullmatch(token):
        return True
    if len(token) == 1 and token.isalpha():  # initials: "Willem F. Duisenberg"
        return True
    if re.fullmatch(r"\(?[ivx]+\)?|\(?\d+\)?", token) and len(chunk.split()) <= 2:
        return True  # list markers at the start: "1. ", "(ii). "
    return False


def is_boilerplate(sentence: str) -> bool:
    """Greetings and separators ("Ladies and gentlemen,", "* * *"): kept, but flagged."""
    return bool(BOILERPLATE_RE.match(sentence.strip()))
