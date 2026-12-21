# Labelled claim sentences, v2 (NeuroScanAI claim extractor)

Written independently of the extractor. Two sets:
- claims_dev.jsonl (178 sentences): may be seen and used while building.
- claims_test.jsonl (464 sentences): HELD OUT. Not given to the builder; used once, after the extractor is frozen, for the reported numbers.
  It uses sentence patterns that the dev set does not contain, so it tests generalisation, not memory.
A third set will come from real LLM reports (Ayesha's RAG + local LLM), labelled with these same rules.

Format: one JSON object per line: {"id", "sentence", "claims": [...]}. An empty list means the sentence makes no checkable claim.

## Claim types
- location: {"side": left | right | bilateral | midline | null, "region": one of the 12 app regions or null}
- volume: {"value_ml"}  (mL, ml, cc, cm3, cm³ are all millilitres)
- size: {"max_diameter_mm"}  (largest dimension; "3.2 x 2.8 x 2.5 cm" -> 32.0; "4.6 cm" -> 46.0; "15 mm" -> 15.0)
- midline_crossing: {}
Every claim also has "polarity": affirmed | negated and "certainty": definite | hedged.

## The 12 regions and the words that name them
frontal lobe (frontal lobe/region/cortex/convexity, "frontal" as adjective), parietal lobe, temporal lobe, occipital lobe (same forms),
insula (insula, insular cortex/region, "insular"), basal ganglia (basal ganglia, putamen, caudate nucleus, globus pallidus),
thalamus (thalamus, thalamic, thalami), corpus callosum (incl. genu, body, splenium; "callosal"),
ventricles (lateral/third/fourth ventricle, intraventricular; only when the TUMOR is in or extends into it),
brainstem (brainstem, brain stem, pons, midbrain, medulla), cerebellum (cerebellum, cerebellar hemisphere, cerebellar vermis),
sellar region (sella, sella turcica, sellar, suprasellar, pituitary fossa).
Lobe-pair words give one claim per lobe with the same side: fronto-parietal/frontoparietal, frontotemporal/fronto-temporal,
parieto-occipital, temporo-occipital, temporoparietal.
Bilateral: "both frontal lobes", "bilateral frontal", "bilaterally in the thalami", "both thalami" -> side bilateral.
Side only: "left hemisphere", "right cerebral hemisphere", "left side of the brain", "a left-sided lesion" -> region null.

## Side pairing
A side attaches to a region only when stated in the same phrase ("right frontal lobe", "left-sided caudate nucleus",
"right cerebellar hemisphere"). It is NOT carried to another region across "and", "but", "without", "spares", ";" or ","
("left temporal lobe, without extension into the insula" -> insula side null).
Midline structures (corpus callosum, brainstem, vermis, third/fourth ventricle, sella) have side null unless "midline" is said.

## Polarity (negation) - scoped to its own phrase, never the whole sentence
Negated: no/not/without/spares/spared/does not involve/no evidence of tumor in/no extension into/is not involved.
"There is no midline shift; the mass is in the left frontal lobe." -> the frontal claim is affirmed.

## Certainty (hedging) - scoped to its own phrase
Hedged: likely, probably, probable, possible, possibly, may, suspected, cannot be excluded/ruled out, suggests.
NOT hedges: approximately, about, roughly, up to (they describe a measurement, which stays definite).

## Not checkable claims (expected: no claims)
Midline shift (any amount or direction); frontal/temporal/occipital horns; mass effect, compression or effacement of a ventricle;
hydrocephalus or ventricle size; tumor type ("consistent with a glioma"); uncertainty, review and disclaimer sentences;
"cannot be determined/verified" sentences; normal anatomy outside the brain (orbits, sinuses); comparisons with prior studies.

## Midline crossing
"crosses the midline", "extends across the midline", "spread across the midline" -> affirmed; "does not cross the midline",
"no extension across the midline" -> negated. A named structure in the same sentence ("via the corpus callosum") adds its own location claim.
