# Prior work and where this project fits

Survey done 2026-12-20: one pass of web search plus a manual check of the EA-MPD file.
Items marked (abstract) were read only at abstract or snippet level.

## Closest work
| Work | What it does | How we use it |
|---|---|---|
| Acosta & Meade 2015 (FEDS Note), Ehrmann & Talmi 2020 (JME, Bank of Canada) (abstract) | Similarity between consecutive statements at document level; a big change after a run of similar statements raises volatility | Baseline: "how much changed" (cosine similarity). We measure *what* changed and in which direction |
| Schmeling & Wagner (JFQA) | Tone of ECB press conferences, 1999–2017, intraday; a more positive tone relative to the previous conference moves rates and equities | Baseline: dictionary tone change at document level |
| Picault & Renault 2017 (JIMF) (abstract) | ECB-specific n-gram lexicon | Baseline: dictionary method |
| Trillion Dollar Words (Shah et al., ACL 2023) | FOMC hawkish/dovish/neutral sentence labels, RoBERTa model, CC BY-NC 4.0 | Transfer baseline for the sentence classifier; measure Fed-to-ECB domain shift |
| Bundesbank MILA, monetary.live, Commerzbank "ChatECB" (snippets) | LLM or tone classification of central bank sentences | Products, not market-reaction studies with baselines |

Still unread and possibly close: Bank of Italy QEF 1075/26 and Fed FEDS 2026-029. **Check these before writing up results.**

## The key data source: EA-MPD (verified)
Euro Area Monetary Policy event-study Database (Altavilla, Brugnolini, Gürkaynak, Motto, Ragusa 2019).
ECB-hosted xlsx, last update 4 November 2025, events from 1999-01-07 to 2025-10-30.

- Three intraday windows, as changes of median quotes:
  - **Press Release Window**: before vs. after the decision press release. Until June 2022 this was 13:25–13:35 vs 14:00–14:10 CET.
  - **Press Conference Window**: until June 2022, 14:15–14:25 vs 15:40–15:50 CET.
  - **Monetary Event Window**: the union of the two.
  - The window times changed in July 2022; read the notes sheet before using post-2022 data.
- Instruments: OIS from 1W to 20Y, German yields from 3M to 30Y, IT/FR/ES 2/5/10Y, STOXX50, SX7E (banks), EURUSD, EURGBP, EURJPY.

**This solves the timing problem from phase 1.** Daily ECB Data Portal series stay
for the long horizon and for robustness; the main dependent variable becomes the
intraday window change.

### A subtlety the data exposed
The monetary policy *statement* is read at the start of the press conference, and
the Q&A follows within the same window. So:
- Statement diff → test against the **Press Conference Window**. The Q&A is a
  confounder; control for it, or report it as a limitation.
- Decision press release diff → test against the **Press Release Window**, which
  is clean. Since ~2022 the press releases carry more forward guidance, so this
  second text is worth adding.

## What is new here
1. Sentence-level diff: only *changed* sentences are labelled and aggregated, not the whole document.
2. ECB-specific, with the statement and the press release separated by window.
3. LLM labels measured against a hand-labelled gold set, and the labelled signal
   compared head-to-head with the similarity, dictionary-tone, transfer-model and
   rate-decision baselines out of sample.

## Duplicate risk
If we used daily data with a whole-text tone score, this would just be
Schmeling–Wagner with an LLM swapped in. The diff plus the windows is what makes it different.
