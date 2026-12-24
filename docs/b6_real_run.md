# B6 real run: the 38 synthetic cards through the local model (D167)

Run on 2026-12-23 on the owner's laptop. Synthetic facts cards only (`ml/rag/cards.json`), no patient data. Every card went
through the app's own report path: `make_writer(settings)` with `REPORT_WRITER=rag-report-1`, then `build_report` with the
app's default checker. Prompt and rules unchanged (prompt fingerprint 5d3b76e0b6f6; temperature 0.2, num_ctx 4096,
seed 42, then 43 on an invalid reply). Script: `ml/rag/real_run.py`. Raw model replies are kept locally in
`ml/rag/real_run/` (git-ignored: they may echo paper text); this page has no paper text beyond the kept background
sentences, each with its source.

## Setup

| Item | Value |
|---|---|
| Machine | Intel Core i5-8365U (4 cores, 8 threads), no GPU, 15.8 GB RAM; Docker/WSL limited to 4 GB |
| Free RAM | 7.0 GB before the run; 2.2 GB right after it (the model alone takes 5.6 GB loaded) |
| Ollama | 0.40.25, listening on 127.0.0.1:11434 only; `llama3.1:8b` and `nomic-embed-text` |
| Report timeout | 180 s per model call (`REPORT_LLM_TIMEOUT_S`, the app default) |
| Checker | `mock-check-1` (still the default, D143): every claim compared with the facts card; the real CGVM check needs a mask |
| Cards | 38: 33 with a tumor (6 of them 2D, 8 uncertain), 5 without; a 3D tumor card got a placeholder `mask_file` the model never sees |

## B1 real-model test

`tests/test_rag_llm.py::test_real_local_ollama_embeds_and_answers_json`: **passed** (32 s). It failed before for memory (D165, point 6).

## Summary

| Measure | Result |
|---|---|
| Written by the model | **6 of 38** (1 of 33 tumor cards, 5 of 5 no-tumor cards) |
| Fallback (fixed sentences, labelled) | **32 of 38**, all `model_unavailable`: the model call passed the 180 s limit |
| Retries after an invalid reply | 0 |
| Seconds per card | median 180.2, max 180.7 (a fallback stops at the limit) |
| Seconds, model-written cards | c01 76.9, c02 26.5, c15 73.7, c20 55.2, c22 63.3, c37 24.0 |
| Sentences the model wrote / kept | 20 / 19 (in the 6 model-written reports) |
| Sentences added by the app | 242 (all 32 fallback reports, plus the fixed lines in the 6 others) |
| Dropped by a logged rule | 0 (see the notes: one drop is not logged) |
| Background sentences kept | 2 (both in c01, each with its source) |
| Sentences marked contradicted | **0** |

The contradicted count is 0, as it should be, but it covers only 6 model-written reports; the other 32 are fixed sentences.

## Every card

| Card | Kind | Written by | Seconds | Model wrote | Kept | Dropped (rule) | Background kept | Contradicted |
|---|---|---|---|---|---|---|---|---|
| c01 | 3D certain, glioma, right, 1 region(s) | model | 76.9 | 8 | 8 | - | 2 | 0 |
| c02 | no tumor, 3d_volume | model | 26.5 | 2 | 2 | - | 0 | 0 |
| c03 | 3D certain, pituitary, midline, 1 region(s) | fallback (model_unavailable) | 180.1 | 0 | 0 | - | 0 | 0 |
| c04 | 3D certain, meningioma, midline, 2 region(s) | fallback (model_unavailable) | 180.3 | 0 | 0 | - | 0 | 0 |
| c05 | 3D certain, glioma, left, 2 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c06 | 3D certain, glioma, right, 1 region(s) | fallback (model_unavailable) | 180.7 | 0 | 0 | - | 0 | 0 |
| c07 | 2D, meningioma, uncertain | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c08 | 2D, pituitary, uncertain | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c09 | 3D certain, glioma, bilateral, 3 region(s) | fallback (model_unavailable) | 180.4 | 0 | 0 | - | 0 | 0 |
| c10 | 3D certain, glioma, midline, 2 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c11 | 3D certain, glioma, right, 2 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c12 | 3D certain, meningioma, midline, 1 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c13 | 2D, pituitary, certain | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c14 | 3D certain, glioma, bilateral, 2 region(s) | fallback (model_unavailable) | 180.3 | 0 | 0 | - | 0 | 0 |
| c15 | no tumor, 2d_image | model | 73.7 | 2 | 2 | - | 0 | 0 |
| c16 | 2D, glioma, uncertain | fallback (model_unavailable) | 180.1 | 0 | 0 | - | 0 | 0 |
| c17 | 3D certain, glioma, left, 1 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c18 | 3D certain, meningioma, left, 1 region(s) | fallback (model_unavailable) | 180.3 | 0 | 0 | - | 0 | 0 |
| c19 | 3D certain, meningioma, left, 2 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c20 | no tumor, 2d_image | model | 55.2 | 3 | 2 | - | 0 | 0 |
| c21 | 3D uncertain, pituitary, midline | fallback (model_unavailable) | 180.1 | 0 | 0 | - | 0 | 0 |
| c22 | no tumor, 3d_volume | model | 63.3 | 2 | 2 | - | 0 | 0 |
| c23 | 3D certain, meningioma, right, 1 region(s) | fallback (model_unavailable) | 180.1 | 0 | 0 | - | 0 | 0 |
| c24 | 2D, meningioma, certain | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c25 | 3D certain, glioma, midline, 1 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c26 | 3D uncertain, meningioma, left | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c27 | 2D, glioma, certain | fallback (model_unavailable) | 180.3 | 0 | 0 | - | 0 | 0 |
| c28 | 3D uncertain, meningioma, midline | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c29 | 3D certain, pituitary, midline, 1 region(s) | fallback (model_unavailable) | 180.3 | 0 | 0 | - | 0 | 0 |
| c30 | 3D certain, glioma, left, 3 region(s) | fallback (model_unavailable) | 180.3 | 0 | 0 | - | 0 | 0 |
| c31 | 3D certain, pituitary, left, 1 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c32 | 3D certain, pituitary, right, 1 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c33 | 3D certain, meningioma, right, 2 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c34 | 3D uncertain, glioma, left | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c35 | 3D certain, glioma, left, 1 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |
| c36 | 3D uncertain, glioma, right | fallback (model_unavailable) | 180.4 | 0 | 0 | - | 0 | 0 |
| c37 | no tumor, 3d_volume | model | 24.0 | 3 | 3 | - | 0 | 0 |
| c38 | 3D certain, meningioma, bilateral, 2 region(s) | fallback (model_unavailable) | 180.2 | 0 | 0 | - | 0 | 0 |

## Diagnostic, not part of the run: how long a tumor card needs here

Card c03 (3D pituitary, midline) once more with the limit raised to 900 s: written by the model in **377.9 s**,
one call, no retry. The model wrote 5 sentences, 3 were kept; dropped: background: place word, background: start; nothing contradicted.
A tumor card sends the facts card plus 4 passages (a long prompt); a no-tumor card sends no passages, which is why only
those fit in 180 s. c01 fitted (76.9 s) most likely because Ollama still held the same prompt from two test calls just
before the run (it took 147.6 s on its own the second time and timed out the first time, while the model was loading).

## Three example reports

The disclaimer ("Decision support only. Not a diagnosis. Review by a qualified specialist is required.") is added by
the page and the PDF, not stored in the report. Status after each sentence is the checker's.

### Glioma, 3D: c01 (3D certain, glioma, right, 1 region(s))

Written by: the model; 76.9 s.

Findings:
- The tumor is a glioma. — *no location claim*
- The glioma is located on the right side. — *verified*
- The glioma is located in the thalamus. — *verified*
- The volume of the glioma is 13.3 mL. — *verified*

Impression:
- Glioma identified on MRI. — *no location claim*
- Right-sided glioma in the thalamus. — *verified*
- Review by a qualified specialist is required. — *no location claim*

Background from the reference library:
- Typically, gliomas are high-grade and aggressive tumors. (Source: Advances of MR imaging in glioma: what the neurosurgeon needs to know, 2025, page 1.)
- In general, gliomas are difficult to treat due to their infiltrative nature, molecular heterogeneity, and poor response to therapy. (Source: Advances of MR imaging in glioma: what the neurosurgeon needs to know, 2025, page 1.)

### Pituitary, 2D: c13 (2D, pituitary, certain)

Written by: fixed sentences (fallback: model_unavailable); 180.2 s.

Findings:
- A tumor is detected; no outline is available for a single 2D image. — *no location claim*
- The side and region of the tumor cannot be verified for this scan. — *no location claim*
- The volume cannot be measured on a 2D image. — *no location claim*
- The appearance suggests a pituitary tumor (model confidence 76%). — *no location claim*

Impression:
- The result suggests a pituitary tumor. — *no location claim*
- Review by a qualified specialist is required. — *no location claim*

### No tumor: c02 (no tumor, 3d_volume)

Written by: the model; 26.5 s.

Findings:
- No tumor is seen. — *no location claim*
- No tumor detected by the model. — *no location claim*

Impression:
- No tumor is identified. — *no location claim*
- A normal result does not rule out small lesions or lesions visible only on other sequences. — *no location claim*
- Specialist review is required. — *no location claim*

No 2D pituitary card was written by the model in this run (c08 and c13 both timed out), so the 2D example is the
labelled fallback.

## What went wrong or needs a look

1. **Speed (main finding).** On this laptop's CPU a tumor card needs about 6 minutes (377.9 s measured), twice the
   180 s limit, so 32 of 33 tumor reports fell back to fixed sentences. The fallback worked every time (labelled,
   never with the deliberate test mistake), but the model's report was not tested on tumor cards. Nothing was
   changed to improve the numbers.
2. **A drop that is not logged.** c20 (no tumor): the model wrote a background sentence and cited a passage it was
   never given. Both were removed correctly (no background for no-tumor reports, D165), but this drop does not appear
   in the writer's drop log, so "dropped by a logged rule" reads 0 for the run. A logging gap, not a safety gap.
3. **Background content is not checked for medical accuracy.** c01 kept "Typically, gliomas are high-grade and
   aggressive tumors." It passes the rules (no place word, cited, one sentence), but it overgeneralises: many
   gliomas are low-grade. The rules check place, format and citation, not truth.
4. **A sentence without a final period.** c03 (diagnostic): the impression "Pituitary tumor" was kept as it was.
5. **Pituitary background and "sellar".** c03's background was dropped for a place word ("sellar") and for the wrong
   opening word, as D165 B3 expected; pituitary reports will rarely keep background.

## What this run does not show

- How the model's tumor reports behave across the 33 tumor cards (only c01 and the diagnostic c03 were model-written).
- The real CGVM check (it needs real masks); the checker here compares claims with the facts card.
- Anything about real scans: the cards are synthetic.

## Follow-up (D168)

- Points 2 and 4 above are fixed: every dropped sentence is logged with its rule (also background without a tumor),
  and every kept sentence ends with a period.
- Point 3: background is kept only if 60% of its content words are in the cited passage (`unsupported_background`
  otherwise). The c01 sentence still passes (all its words are in the passage); see D168 for this limit.
- Point 1: the limit is now 600 s, the model stays loaded (keep_alive 30m, warm-up at worker start), and the timed
  run is redone on Ayesha's GPU laptop (`docs/ayesha_b6_run.md`). This page stays the record of the CPU run.
