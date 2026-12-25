# Raw drafts, predicted outlines

**In 2 drafts the model made 0 wrong claims (side, region, volume, size, midline); the writer removed 0, CGVM flagged 0 in the final reports.**

| Case | Report | Raw sentences | Raw claims | Raw contradicted | of those removed | Removed sentences | Removed by reason | Final contradicted | Final cannot verify | Report seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| GLI_01666_000 | model | 5 | 5 | 0 | 0 | 1 | volume (the app's tumor core sentence) 1 | 0 | 0 | 333.7 |
| PIT_90 | model | 4 | 1 | 0 | 0 | 4 | prompt wording replaced 2; tumor type stated as fact (uncertain) 1; volume (the app's tumor core sentence) 1 | 0 | 0 | 298.2 |
| **All** | 2 by the model | 9 | 6 | 0 | 0 | 5 | see below | 0 | 0 | 631.9 |

## By kind of claim: all (2 reports)

| Kind of claim | Raw claims | verified | contradicted | cannot verify | contradicted, removed | Final claims | contradicted | cannot verify |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| side | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 |
| region | 3 | 3 | 0 | 0 | 0 | 3 | 0 | 0 |
| volume | 2 | 2 | 0 | 0 | 0 | 2 | 0 | 0 |
| size | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| midline | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Sentences removed, by reason

| Reason | Sentences |
| --- | --- |
| volume (the app's tumor core sentence) | 2 |
| prompt wording replaced | 2 |
| tumor type stated as fact (uncertain) | 1 |

Removed although every claim fits the outline: 2. Raw sentences no claim could be read from: 0. Second attempts after a broken reply: 0.

Settings: masks predicted, trial False, device cpu, language_model llama3.1:8b, prompt 52d919ef151c, checker cgvm-1, uncertain_threshold 0.7.
