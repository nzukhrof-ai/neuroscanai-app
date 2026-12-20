"""The claim extractor (D131). Sentences here are written for these tests, not taken from the
labelled sets, so they test the rules of ml/evaluation/claims/README.md rather than the dev
sentences."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from app.inference.contract import Hemisphere, Region
from app.reports.claims import extract, names_location
from app.reports.contract import Certainty, Claim, ClaimType, Polarity

L, R, B, M = Hemisphere.LEFT, Hemisphere.RIGHT, Hemisphere.BILATERAL, Hemisphere.MIDLINE
FRONTAL, PARIETAL, TEMPORAL, OCCIPITAL = (
    Region.FRONTAL_LOBE,
    Region.PARIETAL_LOBE,
    Region.TEMPORAL_LOBE,
    Region.OCCIPITAL_LOBE,
)
DEV_SET = Path(__file__).resolve().parents[2] / "ml" / "evaluation" / "claims" / "claims_dev.jsonl"


def places(sentence: str) -> list[tuple[Hemisphere | None, Region | None, str]]:
    """(side, region, flags) of every location claim; flags: N negated, H hedged."""
    out = []
    for c in extract(sentence):
        if c.type is ClaimType.LOCATION:
            flags = ("N" if c.polarity is Polarity.NEGATED else "") + (
                "H" if c.certainty is Certainty.HEDGED else ""
            )
            out.append((c.side, c.region, flags))
    return out


def kinds(sentence: str) -> list[str]:
    return [c.type.value for c in extract(sentence)]


# ---------------------------------------------------------------- side pairing


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("Heterogeneous enhancement in the left parietal convexity.", [(L, PARIETAL, "")]),
        ("The mass is located in the left posterior temporal lobe.", [(L, TEMPORAL, "")]),
        ("A mass in the left caudate nucleus.", [(L, Region.BASAL_GANGLIA, "")]),
        ("The lesion lies in the frontal lobe on the right.", [(R, FRONTAL, "")]),
        (
            "The lesion is located in the right hemisphere of the cerebellum.",
            [(R, Region.CEREBELLUM, "")],
        ),
        # A side is not carried across "and" (README, side pairing).
        ("A left frontal and parietal mass.", [(L, FRONTAL, ""), (None, PARIETAL, "")]),
        (
            "The tumor occupies the left frontal and temporal lobes.",
            [(L, FRONTAL, ""), (None, TEMPORAL, "")],
        ),
        ("The lesion involves the left and right frontal lobes.", [(B, FRONTAL, "")]),
        # Midline structures take no left or right.
        ("The lesion involves the left side of the pons.", [(None, Region.BRAINSTEM, "")]),
        ("A midline mass in the third ventricle.", [(M, Region.VENTRICLES, "")]),
        ("The tumor involves the cerebellar vermis.", [(None, Region.CEREBELLUM, "")]),
        # Lobe pairs, also three lobes in one word, and the side after the noun.
        (
            "A frontotemporoparietal mass on the left.",
            [(L, FRONTAL, ""), (L, TEMPORAL, ""), (L, PARIETAL, "")],
        ),
        (
            "The mass is centred in the left temporo-insular region.",
            [(L, TEMPORAL, ""), (L, Region.INSULA, "")],
        ),
        # Bilateral.
        ("Lesions involve the frontal lobes bilaterally.", [(B, FRONTAL, "")]),
        ("The thalami are involved.", [(B, Region.THALAMUS, "")]),
        ("The lesion is bilateral.", [(B, None, "")]),
        # Side only.
        ("There is a right parafalcine mass.", [(R, None, "")]),
        ("The tumor is right-sided.", [(R, None, "")]),
        ("The tumor is midline.", [(M, None, "")]),
        ("A left-sided lesion in the left frontal lobe.", [(L, FRONTAL, "")]),
        # One claim for one structure named twice.
        (
            "The mass involves the genu and body of the corpus callosum.",
            [(None, Region.CORPUS_CALLOSUM, "")],
        ),
        (
            "An intraventricular mass fills the right lateral ventricle.",
            [(R, Region.VENTRICLES, "")],
        ),
    ],
)
def test_sides_pair_with_regions_in_the_same_phrase(
    sentence: str, expected: list[tuple[Hemisphere | None, Region | None, str]]
) -> None:
    assert places(sentence) == expected


# ---------------------------------------------------------------- polarity and certainty


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("No tumor is seen in the left frontal lobe.", [(L, FRONTAL, "N")]),
        ("The lesion spares the insula.", [(None, Region.INSULA, "N")]),
        (
            "The insula and thalamus are spared.",
            [(None, Region.INSULA, "N"), (None, Region.THALAMUS, "N")],
        ),
        ("Extension into the left thalamus is not seen.", [(L, Region.THALAMUS, "N")]),
        ("The brainstem is normal.", [(None, Region.BRAINSTEM, "N")]),
        (
            "Neither the thalamus nor the basal ganglia are involved.",
            [(None, Region.THALAMUS, "N"), (None, Region.BASAL_GANGLIA, "N")],
        ),
        (
            "No involvement of the left thalamus or basal ganglia.",
            [(L, Region.THALAMUS, "N"), (None, Region.BASAL_GANGLIA, "N")],
        ),
        # Negation stays in its own phrase.
        (
            "The lesion involves the left frontal lobe and the insula is not involved.",
            [(L, FRONTAL, ""), (None, Region.INSULA, "N")],
        ),
        (
            "The mass does not extend into the right frontal lobe "
            "but involves the left frontal lobe.",
            [(R, FRONTAL, "N"), (L, FRONTAL, "")],
        ),
        (
            "There is a mass in the left occipital lobe, but the right occipital lobe is spared.",
            [(L, OCCIPITAL, ""), (R, OCCIPITAL, "N")],
        ),
        # Hedging.
        ("Involvement of the left insula cannot be excluded.", [(L, Region.INSULA, "H")]),
        (
            "Involvement of the thalamus and basal ganglia cannot be excluded.",
            [(None, Region.THALAMUS, "H"), (None, Region.BASAL_GANGLIA, "H")],
        ),
        ("The right frontal lobe is likely involved.", [(R, FRONTAL, "H")]),
        ("Findings are concerning for a left temporal glioma.", [(L, TEMPORAL, "H")]),
        (
            "The mass involves the left frontal lobe and probably the insula.",
            [(L, FRONTAL, ""), (None, Region.INSULA, "H")],
        ),
        ("The pons is unlikely to be involved.", [(None, Region.BRAINSTEM, "NH")]),
        # A hedge in a side remark does not reach the next phrase.
        ("The mass, likely a glioma, is in the left frontal lobe.", [(L, FRONTAL, "")]),
    ],
)
def test_polarity_and_certainty_stay_in_their_phrase(
    sentence: str, expected: list[tuple[Hemisphere | None, Region | None, str]]
) -> None:
    assert places(sentence) == expected


def test_approximately_is_not_a_hedge() -> None:
    (claim,) = extract("The tumour volume is approximately 12.5 cubic centimetres.")
    assert claim.certainty is Certainty.DEFINITE
    assert claim.value_ml == 12.5


# ---------------------------------------------------------------- not about the tumor's place


@pytest.mark.parametrize(
    "sentence",
    [
        "The left frontal mass causes 6 mm of rightward midline shift.",
        "Midline shift of 5 mm to the left is present, and the mass is in the right frontal lobe.",
        "The frontal horns are effaced, and the tumor is in the right parietal lobe.",
        "The left frontal mass causes mass effect on the left lateral ventricle.",
    ],
)
def test_midline_shift_horns_and_pressed_ventricles_are_left_out(sentence: str) -> None:
    sides = {side for side, _, _ in places(sentence)}
    regions = {region for _, region, _ in places(sentence)}
    assert Region.VENTRICLES not in regions
    assert len(sides) == 1  # only the tumor's own side


@pytest.mark.parametrize(
    "sentence",
    [
        "The ventricles are enlarged.",
        "The left lateral ventricle is effaced by the mass.",
        "There is effacement of the right lateral ventricle.",
        "Mass effect on the fourth ventricle causes obstructive hydrocephalus.",
        "The tumor abuts the right lateral ventricle.",
        "The left maxillary sinus is clear.",
        "Compared with the prior study, the left frontal mass has grown.",
        "There is a lesion in the posterior fossa.",
        "Slice thickness is 5 mm.",
        "The location of the tumor cannot be determined.",
        "The appearance suggests a meningioma.",
    ],
)
def test_sentences_without_a_checkable_claim(sentence: str) -> None:
    assert extract(sentence) == []


def test_a_location_the_report_cannot_check_still_counts_as_named() -> None:
    """The writer may not name a place for a 2D image, even in a sentence `extract` skips."""
    sentence = "The location in the left frontal lobe cannot be determined."
    assert extract(sentence) == []
    assert names_location(sentence)
    assert not names_location("The frontal horn of the left lateral ventricle is compressed.")


# ---------------------------------------------------------------- v1.1 (D136)


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("Signal change is seen in both frontal lobes.", [(B, FRONTAL, "")]),
        ("Both cerebellar hemispheres contain small enhancing foci.", [(B, Region.CEREBELLUM, "")]),
        ("The temporal lobes are both affected by the infiltrating glioma.", [(B, TEMPORAL, "")]),
        ("The parietal lobes both show abnormal enhancement.", [(B, PARIETAL, "")]),
        ("The occipital lobes are both spared.", [(B, OCCIPITAL, "N")]),
        ("The frontal lobes may both be involved.", [(B, FRONTAL, "H")]),
        # A list: "both" means the two lobes, not two sides.
        (
            "The frontal and parietal lobes are both involved.",
            [(None, FRONTAL, ""), (None, PARIETAL, "")],
        ),
        # A singular region takes no side from "both".
        (
            "The right temporal lobe and insula are both involved.",
            [(R, TEMPORAL, ""), (None, Region.INSULA, "")],
        ),
    ],
)
def test_both_after_a_plural_region_is_bilateral(
    sentence: str, expected: list[tuple[Hemisphere | None, Region | None, str]]
) -> None:
    assert places(sentence) == expected


@pytest.mark.parametrize(
    "sentence",
    [
        "Midline shift measures 6 mm to the right.",
        "The midline shift measures approximately 9 mm.",
        "The midline is shifted by 8 mm.",
        "The midline is shifted to the left by 5 mm.",
        "The midline structures are displaced 7 mm toward the right.",
        "There is 11 mm of midline shift.",
        "A 6-mm leftward midline shift is noted.",
        "Deviation of the midline by 4 mm is present.",
        "Midline shift, measuring 3 mm, is unchanged in character.",
        "Shift of the midline structures amounts to 12 mm.",
    ],
)
def test_a_midline_shift_is_never_a_size_or_volume(sentence: str) -> None:
    assert extract(sentence) == []


@pytest.mark.parametrize(
    ("sentence", "size_mm"),
    [
        ("The mass causing midline shift measures 3.5 cm.", 35.0),
        ("A 52 mm mass produces 9 mm of midline shift to the left.", 52.0),
        ("The tumor measures 41 mm and the midline is shifted by 6 mm.", 41.0),
        ("The lesion with associated midline shift measures 2.8 cm.", 28.0),
    ],
)
def test_the_tumor_size_next_to_a_midline_shift_is_kept(sentence: str, size_mm: float) -> None:
    sizes = [c.max_diameter_mm for c in extract(sentence) if c.type is ClaimType.SIZE]
    assert sizes == [size_mm]


# ---------------------------------------------------------------- measurements and midline crossing


@pytest.mark.parametrize(
    ("sentence", "kind", "value"),
    [
        ("A 4.6 cm mass is seen.", ClaimType.SIZE, 46.0),
        ("The enhancing mass measures 32 x 28 mm.", ClaimType.SIZE, 32.0),
        ("The mass measures approximately 3.4 cm \u00d7 2.1 cm.", ClaimType.SIZE, 34.0),
        ("A 1.2-cm nodule is present.", ClaimType.SIZE, 12.0),
        ("The tumour measures 25 millimetres.", ClaimType.SIZE, 25.0),
        ("The lesion measures up to 4.6 cm.", ClaimType.SIZE, 46.0),
        ("The volume is 9 cm³.", ClaimType.VOLUME, 9.0),
        ("The volume is 9 cc.", ClaimType.VOLUME, 9.0),
        ("The volume is 9 ML.", ClaimType.VOLUME, 9.0),
    ],
)
def test_measurements(sentence: str, kind: ClaimType, value: float) -> None:
    (claim,) = extract(sentence)
    assert claim.type is kind
    assert (claim.value_ml if kind is ClaimType.VOLUME else claim.max_diameter_mm) == value


@pytest.mark.parametrize(
    ("sentence", "polarity", "certainty"),
    [
        ("The mass extends across the midline.", Polarity.AFFIRMED, Certainty.DEFINITE),
        (
            "There is no evidence of tumor crossing the midline.",
            Polarity.NEGATED,
            Certainty.DEFINITE,
        ),
        ("The lesion does not extend across the midline.", Polarity.NEGATED, Certainty.DEFINITE),
        ("Spread across the midline is possible.", Polarity.AFFIRMED, Certainty.DEFINITE),
        ("The mass possibly crosses the midline.", Polarity.AFFIRMED, Certainty.HEDGED),
    ],
)
def test_midline_crossing(sentence: str, polarity: Polarity, certainty: Certainty) -> None:
    (claim,) = extract(sentence)
    assert claim.type is ClaimType.MIDLINE_CROSSING
    assert (claim.polarity, claim.certainty) == (polarity, certainty)


def test_a_crossing_does_not_negate_the_place_before_it() -> None:
    claims = extract("The left frontal tumour does not cross the midline.")
    assert kinds("The left frontal tumour does not cross the midline.") == [
        "location",
        "midline_crossing",
    ]
    assert [c.polarity for c in claims] == [Polarity.AFFIRMED, Polarity.NEGATED]


# ---------------------------------------------------------------- spans


@pytest.mark.parametrize(
    ("sentence", "spans"),
    [
        ("A mass is seen in the left frontal lobe.", ["left frontal lobe"]),
        (
            "A 15 mm nodule is in the right-sided insular cortex.",
            ["15 mm", "right-sided insular cortex"],
        ),
        ("The tumor does not cross the midline.", ["cross the midline"]),
        ("The volume is 24.1 mL.", ["24.1 mL"]),
    ],
)
def test_spans_are_the_words_the_claim_was_read_from(sentence: str, spans: list[str]) -> None:
    assert [sentence[c.start : c.end] for c in extract(sentence)] == spans


def test_the_same_sentence_always_gives_the_same_claims() -> None:
    sentence = "Possible involvement of the left insula, without extension into the thalamus."
    assert extract(sentence) == extract(sentence)
    assert all(isinstance(c, Claim) for c in extract(sentence))


# ---------------------------------------------------------------- the labelled dev set


def _eval_module() -> ModuleType:
    path = DEV_SET.parent / "eval_claims.py"
    spec = importlib.util.spec_from_file_location("eval_claims", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_dev_set_stays_at_its_frozen_score() -> None:
    """The extractor was frozen at 100% on the dev set (D134); this keeps a later change honest."""
    result = _eval_module().evaluate(DEV_SET)
    assert result.sentences == 178
    assert result.overall("exact")[2] >= 0.98
    assert len(result.false_alarms) == 0


def test_the_evaluation_counts_fields_and_false_alarms(tmp_path: Path) -> None:
    def location(side: str | None, region: str | None) -> dict[str, object]:
        return {
            "type": "location",
            "side": side,
            "region": region,
            "polarity": "affirmed",
            "certainty": "definite",
        }

    rows = [
        {
            "id": "a",
            "sentence": "A mass is in the left frontal lobe.",
            "claims": [location("left", "frontal lobe")],
        },
        # Labelled with the wrong side on purpose: one side error, region still right.
        {
            "id": "b",
            "sentence": "A mass is in the right insula.",
            "claims": [location("left", "insula")],
        },
        # Labelled with no claims, but the extractor finds one: a false alarm.
        {"id": "c", "sentence": "The tumor is in the pons.", "claims": []},
        {"id": "d", "sentence": "The result is uncertain.", "claims": []},
    ]
    path = tmp_path / "labelled.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    module = _eval_module()
    result = module.evaluate(path)
    assert (result.fields["side"].tp, result.fields["side"].n_gold) == (1, 2)
    assert (result.fields["region"].tp, result.fields["region"].n_pred) == (2, 3)
    assert result.no_claim_sentences == 2
    assert [a["id"] for a in result.false_alarms] == ["c"]
    assert [m["id"] for m in result.mismatches] == ["b", "c"]
    text = module.report(result, path)
    assert "false alarms): 1" in text
    assert '"pons"' in text


# ---------------------------------------------------------------- v1.2 (D151)
# New sentences, none from claims_llm_test.jsonl (a test checks that).

V12_SIDE_ONLY = [
    ("The mass sits on the midline.", [(M, None, "")]),
    ("A meningioma lies on the midline, abutting the falx.", [(M, None, "")]),
    ("The enhancing lesion is centered on the midline.", [(M, None, "")]),
    ("The lesion has a midline location.", [(M, None, "")]),
    ("Its midline position is unchanged.", [(M, None, "")]),
    ("The tumor is situated in the midline.", [(M, None, "")]),
    ("There is bilateral involvement.", [(B, None, "")]),
    ("Bilateral extension is seen.", [(B, None, "")]),
    ("The abnormal signal is bilateral.", [(B, None, "")]),
    ("There is no bilateral involvement.", [(B, None, "N")]),
    ("Possible bilateral involvement.", [(B, None, "H")]),
    ("The mass is probably on the midline.", [(M, None, "H")]),
    (
        "A glioma is centered on the midline, involving the pons.",
        [(M, None, ""), (None, Region.BRAINSTEM, "")],
    ),
]


@pytest.mark.parametrize(("sentence", "expected"), V12_SIDE_ONLY)
def test_midline_and_bilateral_alone_are_side_claims(
    sentence: str, expected: list[tuple[Hemisphere | None, Region | None, str]]
) -> None:
    assert places(sentence) == expected


@pytest.mark.parametrize(
    "sentence",
    [
        "There is mass effect on the midline structures.",
        "Pressure on the midline structure is mild.",
        "The tumor does not cross the midline.",
    ],
)
def test_on_the_midline_structures_is_no_side_claim(sentence: str) -> None:
    assert places(sentence) == []


def test_v12_sentences_are_not_copied_from_the_llm_set() -> None:
    path = DEV_SET.parent / "claims_llm_test.jsonl"
    held_out = {
        json.loads(line)["sentence"].lower()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    assert not {s.lower() for s, _ in V12_SIDE_ONLY} & held_out
