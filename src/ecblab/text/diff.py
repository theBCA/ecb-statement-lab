"""Sentence alignment between two consecutive statements.

The question for each sentence of the new statement: is it carried over
unchanged, a reworded version of an old sentence, or new? And which old
sentences were dropped?

Why lexical similarity and not embeddings? The signal we want IS the wording.
"at their present or lower levels" vs "at their present levels" is one deleted
phrase that markets price; an embedding model calls the two sentences nearly
identical by design. Token-level edit similarity sees exactly that change, is
deterministic, and costs nothing.

Algorithm
1. Tokenise (lower case, numbers with decimals and % kept as one token).
2. Similarity = difflib ratio on token lists (order-aware edit similarity),
   computed only when a cheap set-overlap prefilter passes.
3. Monotonic alignment by dynamic programming (Needleman-Wunsch without gap
   penalties): choose the order-preserving set of pairs with the largest total
   similarity. ECB statements keep their structure, so order is information:
   it stops a generic sentence from matching a look-alike in another section.
4. Second pass: unmatched old/new sentences that are near-identical are paired
   as `moved` (a sentence that changed position breaks monotonicity).
5. For modified sentences, a word-level diff says what changed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
# A meeting date in the text changes every time and means nothing: one token for all dates.
DATE_RE = re.compile(rf"\b\d{{1,2}} (?:{MONTHS}) \d{{4}}\b")
TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)*%?|[a-z]+(?:[-'][a-z]+)*")
MATCH_MIN = 0.5     # below this, two sentences are not "the same sentence"
MOVE_MIN = 0.8      # a moved sentence must be nearly identical
PREFILTER_MIN = 0.2  # set overlap below which the ratio cannot reach MATCH_MIN in practice

OPS = ("unchanged", "modified", "moved", "added", "deleted")


def tokens(sentence: str) -> list[str]:
    text = sentence.lower().replace("’", "'").replace("‘", "'")
    text = DATE_RE.sub(" datetoken ", text)
    return TOKEN_RE.findall(text)


def similarity(a: list[str], b: list[str]) -> float:
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    if len(sa & sb) / len(sa | sb) < PREFILTER_MIN:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


@dataclass(frozen=True)
class Op:
    op: str
    old_idx: int | None
    new_idx: int | None
    similarity: float
    removed: str | None = None  # words only in the old sentence
    inserted: str | None = None  # words only in the new sentence


def word_diff(old: list[str], new: list[str]) -> tuple[str, str]:
    removed, inserted = [], []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ("delete", "replace"):
            removed.append(" ".join(old[i1:i2]))
        if tag in ("insert", "replace"):
            inserted.append(" ".join(new[j1:j2]))
    return " | ".join(removed), " | ".join(inserted)


def align(old: list[str], new: list[str]) -> list[Op]:
    """Align two lists of sentences. Returns ops in reading order of the new statement."""
    A, B = [tokens(s) for s in old], [tokens(s) for s in new]
    n, m = len(A), len(B)
    sim = [[similarity(A[i], B[j]) for j in range(m)] for i in range(n)]

    # best[i][j] = best total similarity aligning A[i:] with B[j:]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            take = sim[i][j] + best[i + 1][j + 1] if sim[i][j] >= MATCH_MIN else -1.0
            best[i][j] = max(take, best[i + 1][j], best[i][j + 1])

    pairs: list[tuple[int, int]] = []
    i = j = 0
    while i < n and j < m:
        if sim[i][j] >= MATCH_MIN and best[i][j] == sim[i][j] + best[i + 1][j + 1]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1

    matched_old = {p[0] for p in pairs}
    matched_new = {p[1] for p in pairs}
    moved: list[tuple[int, int]] = []
    for j in range(m):
        if j in matched_new:
            continue
        cands = [(sim[i][j], i) for i in range(n) if i not in matched_old and sim[i][j] >= MOVE_MIN]
        if cands:
            _, i = max(cands)
            moved.append((i, j))
            matched_old.add(i)
            matched_new.add(j)

    ops: list[Op] = []
    for i, j in pairs + moved:
        s = sim[i][j]
        if A[i] == B[j]:
            kind = "unchanged" if (i, j) in pairs else "moved"
            ops.append(Op(kind, i, j, 1.0))
        else:
            rem, ins = word_diff(A[i], B[j])
            ops.append(Op("modified" if (i, j) in pairs else "moved", i, j, round(s, 4), rem, ins))
    ops += [Op("added", None, j, 0.0, None, " ".join(B[j])) for j in range(m) if j not in matched_new]
    ops += [Op("deleted", i, None, 0.0, " ".join(A[i]), None) for i in range(n) if i not in matched_old]
    # reading order: new sentences by position; deleted ones right after their old neighbour's match
    return sorted(ops, key=lambda o: (o.new_idx if o.new_idx is not None else _anchor(o.old_idx, pairs), o.op != "deleted"))


def _anchor(old_idx: int | None, pairs: list[tuple[int, int]]) -> float:
    """Place a deleted sentence after the new sentence matched to its nearest preceding old one."""
    assert old_idx is not None
    before = [j for i, j in pairs if i < old_idx]
    return (max(before) if before else -1) + 0.5
