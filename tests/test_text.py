"""Parser and sentence-splitter tests. Each era's page layout is reproduced in
miniature; every case here is a failure mode seen on the real archive."""
import io

import openpyxl
import pytest

from ecblab.ingest.eampd import validate_xlsx
from ecblab.text.parse import parse_statement
from ecblab.text.sentences import is_boilerplate, split_sentences


def page(*sections: str) -> str:
    body = "".join(f'<div class="section">{s}</div>' for s in sections)
    return f"<html><body><main>{body}<p>Reproduction is permitted provided that the source is acknowledged.</p></main></body></html>"


# ---------- statement / Q&A boundary, one test per era ----------

def test_era1_qa_in_its_own_section():
    html = page(
        "<h2>Willem F. Duisenberg, President of the ECB</h2>"
        "<p>With a transcript of the questions and answers</p>"
        "<p>Rates are unchanged.</p><p>Inflation is subdued.</p>",
        "<h2>Transcript of the questions asked and the answers given</h2>"
        "<p>Question: Why?</p><p>Duisenberg: Because.</p>",
    )
    r = parse_statement(html)
    assert r.boundary_rule == "qa_section"
    assert [p.text for p in r.paragraphs] == ["Rates are unchanged.", "Inflation is subdued."]
    assert r.qa_paragraphs == ["Question: Why?", "Duisenberg: Because."]
    assert r.speakers.startswith("Willem F. Duisenberg")


@pytest.mark.parametrize("closing", [
    "We are now at your disposal for questions.",  # 2011-2021
    "We are now ready to take your questions.",  # 2022-
    "I am now open to questions.",  # 2007
    "Before we take your questions, we would like to thank health workers.",  # 2020-03-12
])
def test_closing_sentence_variants(closing):
    html = page(f"<h2>Speaker</h2><p>Rates are unchanged.</p><p>{closing}</p><p>Question: Why?</p>")
    r = parse_statement(html)
    assert r.boundary_rule == "closing_sentence"
    assert [p.text for p in r.paragraphs] == ["Rates are unchanged."]
    assert r.qa_paragraphs == ["Question: Why?"]


def test_first_question_fallback_and_none_flag():
    r = parse_statement(page("<h2>S</h2><p>Rates are unchanged.</p><p>Question: Why?</p>"))
    assert r.boundary_rule == "first_question"
    r = parse_statement(page("<h2>S</h2><p>Rates are unchanged.</p><p>More text.</p>"))
    assert r.boundary_rule == "none" and len(r.paragraphs) == 2


def test_2022_topic_headings_are_h2():
    html = page("<h2>Christine Lagarde, President of the ECB</h2><p>Decision.</p>"
                "<h2>Inflation</h2><p>Inflation fell.</p><h2>Risk assessment</h2><p>Risks are balanced.</p>"
                "<p>We are now ready to take your questions.</p>")
    r = parse_statement(html)
    assert [(p.heading, p.text) for p in r.paragraphs] == [
        (None, "Decision."), ("Inflation", "Inflation fell."), ("Risk assessment", "Risks are balanced.")]


def test_host_welcome_address_is_split_off():
    html = page("<h2>Jean-Claude Trichet, President of the ECB</h2>"
                "<h2>Welcome address by the host</h2><p>Welcome to Berlin.</p><p>But now, Mr. President, the floor is yours.</p>"
                "<p>Rates are unchanged.</p><p>We are now at your disposal for questions.</p>")
    r = parse_statement(html)
    assert r.guest_paragraphs == ["Welcome to Berlin.", "But now, Mr. President, the floor is yours."]
    assert [(p.idx, p.heading, p.text) for p in r.paragraphs] == [(0, None, "Rates are unchanged.")]


def test_layout_change_fails_loudly():
    with pytest.raises(ValueError, match="no <main>"):
        parse_statement("<html><body><p>new site</p></body></html>")


# ---------- sentences ----------

@pytest.mark.parametrize("text, expected", [
    ("Inflation was 2.5 per cent. Rates are unchanged.", ["Inflation was 2.5 per cent.", "Rates are unchanged."]),
    ("Mr Draghi spoke. Dr. Duisenberg agreed.", ["Mr Draghi spoke.", "Dr. Duisenberg agreed."]),
    ("Willem F. Duisenberg said so. Next.", ["Willem F. Duisenberg said so.", "Next."]),
    ("Growth in the U.S. economy slowed, e.g. in Q3. Fine.", ["Growth in the U.S. economy slowed, e.g. in Q3.", "Fine."]),
    ('The book (the "B.o.p. Book"). Next one.', ['The book (the "B.o.p. Book").', "Next one."]),
    ("Is it? Yes! Done.", ["Is it?", "Yes!", "Done."]),
    ("", []),
])
def test_split_sentences(text, expected):
    assert split_sentences(text) == expected


def test_boilerplate():
    assert is_boilerplate("* * *") and is_boilerplate("Ladies and gentlemen,")
    assert not is_boilerplate("Rates are unchanged.")


# ---------- EA-MPD validation ----------

def _xlsx(sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name in sheets:
        wb.create_sheet(name).append(["date", "OIS_2Y"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_validate_xlsx():
    validate_xlsx(_xlsx(["Notes", "Press Release Window", "Press Conference Window", "Monetary Event Window"]))
    with pytest.raises(ValueError, match="missing sheets"):
        validate_xlsx(_xlsx(["Notes", "Press Release Window"]))
    with pytest.raises(ValueError, match="zip signature"):
        validate_xlsx(b"<html>moved</html>")


def test_qa_roles_labelled_era_continuation_and_bold_era():
    old = page("<h2>Willem F. Duisenberg, President</h2><p>Rates are unchanged.</p>",
               "<h2>Transcript of the questions asked</h2>"
               "<p>Question: Will you cut?</p><p>Also, a second point.</p>"
               "<p>Duisenberg: No.</p><p>We see no need.</p>"
               "<p>Question: And the euro?</p><p>Question: One more?</p><p>Duisenberg: Fine.</p>")
    r = parse_statement(old)
    assert r.qa_roles == ["question", "question", "answer", "answer", "question", "question", "answer"]
    new = page("<h2>Christine Lagarde, President</h2><p>Rates are unchanged.</p>"
               "<p>We are now ready to take your questions.</p><p>* * *</p>"
               "<p><strong>Is the window closing?</strong></p><p>Question time is short, but no.</p>"
               "<p><strong>On wages?</strong></p><p>Wages are easing.</p>")
    r = parse_statement(new)
    assert r.qa_roles == ["question", "answer", "question", "answer"]


def test_strip_turn_label():
    from ecblab.text.parse import strip_turn_label
    assert strip_turn_label("Question: Mr. President, why?") == "Mr. President, why?"
    assert strip_turn_label("President Draghi: Thank you.") == "Thank you."
    assert strip_turn_label("Duisenberg: Well, no.") == "Well, no."
    assert strip_turn_label("Wages are easing: slowly.") == "Wages are easing: slowly."
