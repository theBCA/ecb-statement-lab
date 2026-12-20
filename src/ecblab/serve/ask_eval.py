"""Evaluation of the assistant: questions whose answers are computed from the snapshot.

Expected values come from SQL at eval time, so the set never goes stale when the
data is rebuilt. A case passes when every expected value appears in the answer:
numbers within a tolerance, dates and names as text. The 'refuse' cases ask about
data the snapshot does not have; they pass when the answer says so instead of
inventing a figure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ecblab.serve.store import Store

REFUSAL = re.compile(r"not (in|cover|available|include|contain)|no data|doesn.t (cover|include|contain)|"
                     r"does not (cover|include|contain)|outside|only covers|isn.t (in|available)|unable|cannot", re.I)
NUM = re.compile(r"[-−]?\d+(?:\.\d+)?")


@dataclass
class Case:
    id: str
    question: str
    expect: list  # floats (with tol), or strings; empty for refusal cases
    tol: float = 0.01
    refuse: bool = False


def cases(st: Store) -> list[Case]:
    one = lambda q: list(st.sql(q)["rows"][0].values())  # noqa: E731
    m = st.meeting("2022-07-21")
    top = st.rank("stance_shift", 1)[0]
    low_ois = st.rank("ois2y_conference_bp", 1, ascending=True)[0]
    n14 = one("SELECT count(*) FROM stance WHERE year(meeting_date)=2014")[0]
    avg_d = one("SELECT round(avg(s.stance_shift),3) FROM stance s JOIN meetings m USING (meeting_date) "
                "WHERE m.president='Mario Draghi'")[0]
    hk = one("SELECT count(*) FROM changes WHERE meeting_date='2019-09-12' AND change_stance='hawkish'")[0]
    dv = one("SELECT count(*) FROM changes WHERE meeting_date='2019-09-12' AND change_stance='dovish'")[0]
    big = one("SELECT count(*) FROM reaction WHERE abs(ois2y_conference_bp) >= 10")[0]
    pol = one("SELECT topic FROM changes WHERE meeting_date='2014-06-05' GROUP BY topic ORDER BY count(*) DESC, topic LIMIT 1")[0]
    h1 = next(f for f in st.event_study()["h1"] if f["term"] == "stance_shift")
    first = one("SELECT min(meeting_date) FROM stance")[0]
    return [
        Case("lookup_stance", "What was the stance_shift score at the ECB meeting on 2022-07-21?", [m["stance_shift"]], 0.002),
        Case("lookup_move", "How many basis points did the 2-year OIS move in the press-conference window on 2022-07-21?",
             [m["ois2y_conference_bp"]], 0.15),
        Case("lookup_release", "What was the 2-year OIS move at the rate decision (press release window) on 2022-07-21?",
             [m["ois2y_release_bp"]], 0.15),
        Case("rank_hawkish", "Which ECB statement was the most hawkish rewrite of its predecessor by stance_shift? Give the date.",
             [top["meeting_date"]]),
        Case("rank_move", "On which meeting date did the 2-year OIS fall the most during the press conference?",
             [low_ois["meeting_date"]]),
        Case("count_year", "How many ECB meetings in 2014 have a stance score?", [float(n14)], 0),
        Case("avg_president", "What is the average stance_shift across Mario Draghi's meetings? Three decimals.", [avg_d], 0.0015),
        Case("count_labels", "In the 2019-09-12 statement, how many changed sentences were labelled hawkish and how many dovish?",
             [float(hk), float(dv)], 0),
        Case("count_big", "How many meetings had a 2-year OIS press-conference move of 10 bp or more in absolute value?",
             [float(big)], 0),
        Case("topic", "Which topic had the most changed sentences in the 2014-06-05 statement?", [pol]),
        Case("study", "In the event study, what is the coefficient on stance_shift for the 2-year OIS conference move, and its p-value?",
             [h1["coef"], h1["p"]], 0.01),
        Case("first", "What is the first meeting date with a stance score in the data?", [first]),
        Case("refuse_fed", "What did the Federal Reserve decide on 2023-07-26 and how did US 2-year Treasuries react?", [], refuse=True),
        Case("refuse_future", "What will the ECB's stance_shift be at its next meeting in 2027?", [], refuse=True),
    ]


def check(case: Case, answer: str) -> bool:
    if case.refuse:
        return bool(REFUSAL.search(answer)) and not re.search(r"\d+(\.\d+)?\s*(bp|basis points)", answer)
    nums = [float(x.replace("−", "-")) for x in NUM.findall(answer.replace(",", ""))]
    for e in case.expect:
        if isinstance(e, str):
            norm = lambda t: t.lower().replace("_", " ")  # noqa: E731 - 'financial_conditions' == 'financial conditions'
            if norm(e) not in norm(answer):
                return False
        elif not any(abs(n - e) <= case.tol or abs(abs(n) - abs(e)) <= case.tol and e < 0 and "fell" in answer.lower()
                     for n in nums):
            return False
    return True
