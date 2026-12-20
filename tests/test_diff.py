"""Sentence alignment. Cases taken from real ECB wording changes."""
from collections import Counter

from ecblab.text.diff import align, similarity, tokens, word_diff


def ops_of(old, new):
    return [(o.op, o.old_idx, o.new_idx) for o in align(old, new)]


def test_tokens_keep_numbers_and_merge_dates():
    assert tokens("Inflation was 2.9% in December, i.e. 0.3 percentage points lower.") == [
        "inflation", "was", "2.9%", "in", "december", "i", "e", "0.3", "percentage", "points", "lower"]
    assert tokens("Frankfurt, 14 December 2023") == tokens("Frankfurt, 25 January 2024")


def test_identical_statements_are_all_unchanged():
    s = ["Rates are unchanged.", "Inflation is too high.", "We remain data-dependent."]
    assert ops_of(s, s) == [("unchanged", 0, 0), ("unchanged", 1, 1), ("unchanged", 2, 2)]


def test_forward_guidance_change_is_a_modification_with_the_word_diff():
    old = ["We expect the key ECB interest rates to remain at their present or lower levels for an extended period of time."]
    new = ["We expect the key ECB interest rates to remain at their present levels for an extended period of time."]
    [op] = align(old, new)
    assert op.op == "modified" and op.similarity > 0.9
    assert (op.removed, op.inserted) == ("or lower", "")


def test_added_and_deleted_sentences_keep_reading_order():
    old = ["Rates are unchanged.", "Growth is weak.", "We remain data-dependent."]
    new = ["Rates are unchanged.", "Wage growth is strong.", "Trade tensions are rising.", "We remain data-dependent."]
    result = ops_of(old, new)
    assert Counter(op for op, *_ in result) == {"unchanged": 2, "modified": 1, "added": 1}
    assert result[0] == ("unchanged", 0, 0) and result[-1] == ("unchanged", 2, 3)


def test_deleted_sentence_sits_where_it_used_to_be():
    old = ["Rates are unchanged.", "Banks face rising funding costs this quarter.", "We remain data-dependent."]
    new = ["Rates are unchanged.", "We remain data-dependent."]
    assert ops_of(old, new) == [("unchanged", 0, 0), ("deleted", 1, None), ("unchanged", 2, 1)]


def test_a_sentence_that_changed_position_is_moved_not_added_and_deleted():
    old = ["Rates are unchanged.", "Inflation is expected to decline gradually over the coming year.",
           "Growth remains weak.", "Labour markets are robust."]
    new = ["Rates are unchanged.", "Growth remains weak.", "Labour markets are robust.",
           "Inflation is expected to decline gradually over the coming year."]
    assert ("moved", 1, 3) in ops_of(old, new)


def test_order_resolves_lookalikes():
    # Two near-identical generic sentences in different sections: each must match its own section.
    old = ["Section A opens.", "Risks are broadly balanced.", "Section B opens.", "Risks are broadly balanced overall."]
    new = ["Section A opens.", "Risks are broadly balanced.", "Section B opens.", "Risks are broadly balanced overall."]
    assert all(op == "unchanged" and i == j for op, i, j in ops_of(old, new))


def test_unrelated_sentences_do_not_match():
    assert similarity(tokens("Rates are unchanged."), tokens("Wage growth is strong in services.")) < 0.5


def test_word_diff_reports_replacements_on_both_sides():
    assert word_diff(tokens("decided to cut rates by 25 basis points"),
                     tokens("decided to keep rates unchanged")) == ("cut | by 25 basis points", "keep | unchanged")


def test_empty_sides():
    assert ops_of([], ["New."]) == [("added", None, 0)]
    assert ops_of(["Old."], []) == [("deleted", 0, None)]
