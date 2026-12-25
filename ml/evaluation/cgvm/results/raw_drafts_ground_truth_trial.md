# Raw drafts, ground-truth outlines

**In 2 drafts the model made 0 wrong claims (side, region, volume, size, midline); the writer removed 0, CGVM flagged 0 in the final reports.**

**Try-out: these are not the cases of the test split, so this is not a result.**

| Case | Report | Raw sentences | Raw claims | Raw contradicted | of those removed | Removed sentences | Removed by reason | Final contradicted | Final cannot verify | Report seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| trial_001 | model | 5 | 6 | 0 | 0 | 1 | volume (the app's tumor core sentence) 1 | 0 | 0 | 335.9 |
| PIT_101 | model | 4 | 1 | 0 | 0 | 2 | prompt wording replaced 1; volume (the app's tumor core sentence) 1 | 0 | 0 | 300.1 |
| **All** | 2 by the model | 9 | 7 | 0 | 0 | 3 | see below | 0 | 0 | 636.0 |

## By kind of claim: all (2 reports)

| Kind of claim | Raw claims | verified | contradicted | cannot verify | contradicted, removed | Final claims | contradicted | cannot verify |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| side | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 |
| region | 4 | 4 | 0 | 0 | 0 | 4 | 0 | 0 |
| volume | 2 | 2 | 0 | 0 | 0 | 2 | 0 | 0 |
| size | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| midline | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## By kind of claim: brats (1 reports)

| Kind of claim | Raw claims | verified | contradicted | cannot verify | contradicted, removed | Final claims | contradicted | cannot verify |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| side | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 |
| region | 4 | 4 | 0 | 0 | 0 | 4 | 0 | 0 |
| volume | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 |
| size | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| midline | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## By kind of claim: pituitary (1 reports)

| Kind of claim | Raw claims | verified | contradicted | cannot verify | contradicted, removed | Final claims | contradicted | cannot verify |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| side | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| region | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| volume | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 |
| size | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| midline | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Sentences removed, by reason

| Reason | Sentences |
| --- | --- |
| volume (the app's tumor core sentence) | 2 |
| prompt wording replaced | 1 |

Removed although every claim fits the outline: 2. Raw sentences no claim could be read from: 0. Second attempts after a broken reply: 0.

Settings: masks ground-truth, trial True, device None, language_model llama3.1:8b, prompt 52d919ef151c, checker cgvm-1, uncertain_threshold 0.7.
