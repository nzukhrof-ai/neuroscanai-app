"""
make_cards.py - make the 40 test facts cards (cards.json) for the real evaluation.

    python make_cards.py

Cards follow the team's facts-card contract exactly:
  - 2D image: hemisphere "cannot_verify", no regions, no volume
  - no tumor: location fields empty, label "no_tumor"
  - confidence below 0.70: tumor_type.uncertain = true
The same seed always gives the same cards, so the test set is reproducible.
Each entry in cards.json is {"id": "c01", "note": "...", "card": {...}}; only "card" is the real facts card.
"""
import json
import random
from collections import Counter

random.seed(7)

# plausible regions per tumor type (used only to build realistic test cards)
REGIONS_FOR = {
    "glioma": ["frontal lobe", "temporal lobe", "parietal lobe", "occipital lobe", "insula",
               "thalamus", "basal ganglia", "brainstem", "cerebellum", "corpus callosum"],
    "meningioma": ["frontal lobe", "parietal lobe", "temporal lobe", "occipital lobe",
                   "cerebellum", "sellar region", "ventricles"],
    "pituitary": ["sellar region"],
}


def vol():
    return round(random.choice([random.uniform(0.5, 6), random.uniform(6, 40), random.uniform(40, 90)]), 1)


def conf(uncertain):
    return round(random.uniform(0.45, 0.69), 2) if uncertain else round(random.uniform(0.72, 0.99), 2)


def card3d(label, hemi, regions, uncertain=False):
    return {"input_type": "3d_volume", "is_brain_mri": True, "tumor_present": True,
            "tumor_type": {"label": label, "confidence": conf(uncertain), "uncertain": uncertain},
            "hemisphere": hemi, "regions": regions, "volume_ml": vol()}


def card2d(label, uncertain):
    return {"input_type": "2d_image", "is_brain_mri": True, "tumor_present": True,
            "tumor_type": {"label": label, "confidence": conf(uncertain), "uncertain": uncertain},
            "hemisphere": "cannot_verify", "regions": [], "volume_ml": None}


def no_tumor(inp):
    return {"input_type": inp, "is_brain_mri": True, "tumor_present": False,
            "tumor_type": {"label": "no_tumor", "confidence": round(random.uniform(0.85, 0.99), 2), "uncertain": False},
            "hemisphere": None, "regions": [], "volume_ml": None}


items = []

# 3D, certain: each tumor type, all four sides, one and several regions
plan = [
    # label, hemisphere, number of regions
    ("glioma", "left", 1), ("glioma", "right", 1), ("glioma", "left", 2), ("glioma", "right", 2),
    ("glioma", "bilateral", 2), ("glioma", "bilateral", 3), ("glioma", "midline", 1), ("glioma", "left", 3),
    ("glioma", "right", 1), ("glioma", "midline", 2), ("glioma", "left", 1),
    ("meningioma", "left", 1), ("meningioma", "right", 1), ("meningioma", "midline", 1), ("meningioma", "right", 2),
    ("meningioma", "left", 2), ("meningioma", "bilateral", 2), ("meningioma", "midline", 2),
    ("pituitary", "midline", 1), ("pituitary", "midline", 1), ("pituitary", "left", 1), ("pituitary", "right", 1),
]
for label, hemi, n in plan:
    regs = random.sample(REGIONS_FOR[label], min(n, len(REGIONS_FOR[label])))
    items.append((card3d(label, hemi, regs), f"3D certain, {label}, {hemi}, {len(regs)} region(s)"))

# 3D, uncertain (confidence below 0.70)
for label, hemi in [("glioma", "left"), ("glioma", "right"), ("meningioma", "left"),
                    ("meningioma", "midline"), ("pituitary", "midline")]:
    items.append((card3d(label, hemi, random.sample(REGIONS_FOR[label], 1), uncertain=True),
                  f"3D uncertain, {label}, {hemi}"))

# 2D images (location can never be verified)
for label, unc in [("glioma", False), ("glioma", True), ("meningioma", False), ("meningioma", True),
                   ("pituitary", False), ("pituitary", True)]:
    items.append((card2d(label, unc), f"2D, {label}, {'uncertain' if unc else 'certain'}"))

# no tumor
for inp in ["3d_volume"] * 3 + ["2d_image"] * 2:
    items.append((no_tumor(inp), f"no tumor, {inp}"))

random.shuffle(items)
cards = [{"id": f"c{i:02d}", "note": note, "card": c} for i, (c, note) in enumerate(items, start=1)]

# rules check
for e in cards:
    c = e["card"]
    t = c["tumor_type"]
    assert t["uncertain"] == (t["confidence"] < 0.70), e["id"]
    if c["input_type"] == "2d_image" and c["tumor_present"]:
        assert c["hemisphere"] == "cannot_verify" and not c["regions"] and c["volume_ml"] is None
    if not c["tumor_present"]:
        assert c["hemisphere"] is None and not c["regions"] and c["volume_ml"] is None

json.dump(cards, open("cards.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)

print(f"Saved {len(cards)} cards to cards.json\n")
print("By tumor type :", dict(Counter(e["card"]["tumor_type"]["label"] for e in cards)))
print("By input type :", dict(Counter(e["card"]["input_type"] for e in cards)))
print("Uncertain     :", sum(e["card"]["tumor_type"]["uncertain"] for e in cards))
print("By side       :", dict(Counter(str(e["card"]["hemisphere"]) for e in cards)))
print("Regions per 3D tumor card:", dict(Counter(len(e["card"]["regions"]) for e in cards
                                                if e["card"]["input_type"] == "3d_volume" and e["card"]["tumor_present"])))
