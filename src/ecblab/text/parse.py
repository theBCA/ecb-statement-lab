"""Turn one raw ECB statement page into structured paragraphs.

Pure Python, no Spark: it is called from a Spark UDF in the Silver layer, but
keeping it free of Spark makes it fast to test and easy to reason about.

The page holds the prepared statement followed by the Q&A transcript. Where the
statement ends depends on the era, so boundary rules are tried in order and the
one that fired is recorded on the result (`boundary_rule`). The Silver data
quality checks then flag any meeting where no rule fired.

    rule              era          signal
    qa_section        1999-~2010   Q&A lives in its own div.section
    closing_sentence  ~2011-       "We are now at your disposal for questions." /
                                   "We are now ready to take your questions."
    first_question    fallback     first paragraph starting "Question:"
    none              -            no boundary found: everything is kept, flagged
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser

# Variants seen in the archive: "We are now at your disposal for questions." (2011-21),
# "We are now ready to take your questions." (2022-), "I am now open to questions."
# (2007), and 2020-03-12, which closes with a paragraph starting "Before we take
# your questions, ...". Whole-paragraph match, or a paragraph that opens with
# "Before we take your questions".
CLOSING_RE = re.compile(
    r"^(?:(?:i am|we are) now (?:open to|ready (?:to take|for)|at your disposal for) (?:your )?questions\W*$"
    r"|we stand ready to answer your questions\W*$"
    r"|before we take your questions\b)",
    re.I,
)
QUESTION_RE = re.compile(r"^question\b", re.I)
QA_HEADING_RE = re.compile(r"transcript of the questions", re.I)
BOILERPLATE_RE = re.compile(
    r"^(reproduction is permitted|jump to the transcript|with (?:the|a) transcript of the questions)", re.I
)
WS_RE = re.compile(r"\s+")
# Meetings outside Frankfurt open with the host governor's welcome address, which
# ends by handing over: "But now, Mr. President, the floor is yours."
HANDOVER_RE = re.compile(r"\bthe floor is yours\b", re.I)
HANDOVER_SEARCH_LIMIT = 30  # only near the top of the page
# Q&A roles. Early transcripts label turns ("Question: ...", "Duisenberg: ...") and a
# turn can span paragraphs, so an unlabelled paragraph continues the previous turn.
# Later transcripts print each question paragraph in bold and leave answers plain.
SPEAKER_RE = re.compile(r"^(?:(?:President|Vice-President|Mr\.?|Ms\.?|Mrs\.?)\s+)?[A-Z][\w'’.\-]+(?: [A-Z][\w'’.\-]+){0,2}:\s")
QUESTION_LABEL_RE = re.compile(r"^question\s*\d*\s*:", re.I)
NO_WORDS_RE = re.compile(r"^[\W\d_]*$")


@dataclass(frozen=True)
class Paragraph:
    idx: int
    heading: str | None  # topic heading in force (2022+: "Inflation", "Risk assessment", ...)
    text: str


@dataclass
class ParsedStatement:
    speakers: str
    paragraphs: list[Paragraph] = field(default_factory=list)
    qa_paragraphs: list[str] = field(default_factory=list)
    qa_roles: list[str] = field(default_factory=list)  # "question" | "answer", parallel to qa_paragraphs
    guest_paragraphs: list[str] = field(default_factory=list)  # host's welcome address
    boundary_rule: str = "none"

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.paragraphs)


def clean(s: str) -> str:
    return WS_RE.sub(" ", s.replace("\xa0", " ")).strip()


def parse_statement(html: bytes | str) -> ParsedStatement:
    tree = LexborHTMLParser(html)
    main = tree.css_first("main")
    if main is None:
        raise ValueError("no <main> element: page layout changed")
    sections = main.css("div.section")
    if not sections:
        raise ValueError("no div.section in <main>: page layout changed")

    # Era 1: the Q&A is its own section with a "Transcript of the questions" heading.
    qa_section_idx = next(
        (i for i, s in enumerate(sections) if (h := s.css_first("h2")) and QA_HEADING_RE.search(h.text())),
        None,
    )
    statement_sections = sections if qa_section_idx is None else sections[:qa_section_idx]
    qa_sections = [] if qa_section_idx is None else sections[qa_section_idx:]

    blocks = [n for s in statement_sections for n in s.css("h2, h3, h4, p")]
    speakers = clean(blocks[0].text()) if blocks and blocks[0].tag == "h2" else ""

    result = ParsedStatement(speakers=speakers, boundary_rule="qa_section" if qa_sections else "none")
    heading: str | None = None
    in_qa = False
    qa_nodes = []
    for node in blocks:
        text = clean(node.text())
        if not text or BOILERPLATE_RE.search(text) or text == speakers:
            continue
        if in_qa:
            qa_nodes.append((node, text))
            continue
        if node.tag in ("h2", "h3", "h4"):
            # The speaker line (first h2) was skipped above. Since 2022 the topic
            # headings ("Inflation", "Risk assessment") are h2 as well.
            if not QA_HEADING_RE.search(text):
                heading = text
            continue
        if CLOSING_RE.search(text):
            result.boundary_rule = "closing_sentence"
            in_qa = True
            continue
        if QUESTION_RE.search(text):
            if result.boundary_rule == "none":
                result.boundary_rule = "first_question"
            in_qa = True
            qa_nodes.append((node, text))
            continue
        result.paragraphs.append(Paragraph(idx=len(result.paragraphs), heading=heading, text=text))

    _split_off_guest_address(result)

    for s in qa_sections:
        qa_nodes.extend((n, t) for n in s.css("p") if (t := clean(n.text())) and not BOILERPLATE_RE.search(t))
    _assign_roles(result, qa_nodes)
    return result


def strip_turn_label(text: str) -> str:
    """'Question: Mr. President, ...' -> 'Mr. President, ...'; 'Duisenberg: Well, ...' -> 'Well, ...'."""
    m = QUESTION_LABEL_RE.match(text) or SPEAKER_RE.match(text)
    return text[m.end():].strip() if m else text


def _is_bold(node, text: str) -> bool:
    bold = "".join(b.text() for b in node.css("strong, b"))
    return bool(bold) and len(clean(bold)) >= 0.9 * len(text)


def _assign_roles(result: ParsedStatement, qa_nodes: list) -> None:
    """Label each Q&A paragraph as a journalist's question or an ECB answer."""
    # Labelled era: several "Question:" turns. One answer that happens to begin with the
    # word "Question" must not switch a bold-era page into continuation mode.
    labelled = sum(bool(QUESTION_LABEL_RE.search(t)) for _, t in qa_nodes) >= 3
    role = "question"  # the transcript opens with a question
    for node, text in qa_nodes:
        if NO_WORDS_RE.match(text):  # "* * *" separators
            continue
        if QUESTION_LABEL_RE.search(text) or _is_bold(node, text):
            role = "question"
        elif SPEAKER_RE.match(text) or not labelled:
            role = "answer"
        # else: labelled era, unlabelled paragraph -> continues the current turn
        result.qa_paragraphs.append(text)
        result.qa_roles.append(role)


def _split_off_guest_address(result: ParsedStatement) -> None:
    """Move a host governor's welcome address out of the statement."""
    head = result.paragraphs[:HANDOVER_SEARCH_LIMIT]
    cut = next((p.idx for p in head if HANDOVER_RE.search(p.text)), None)
    if cut is None:
        return
    result.guest_paragraphs = [p.text for p in result.paragraphs[: cut + 1]]
    guest_heading = result.paragraphs[cut].heading
    result.paragraphs = [
        Paragraph(idx=i, heading=None if p.heading == guest_heading else p.heading, text=p.text)
        for i, p in enumerate(result.paragraphs[cut + 1 :])
    ]
