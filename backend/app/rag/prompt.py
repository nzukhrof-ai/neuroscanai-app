"""The report prompt, frozen (D162): build_messages is Ayesha's function from PR #19, unchanged.

Its fingerprint is the first 12 hex digits of sha256(source of build_messages + the model options)
and is stored with every report, so anyone can show which prompt wrote it. It is 52d919ef151c
(5d3b76e0b6f6 before num_predict was added, D169: the prompt text is the same); a
test fails if one character of the function or the options changes. That is why the function keeps its original
formatting and has no type hints (formatting is switched off around it; mypy and the line length
check skip this file, see pyproject.toml). The app does not edit the prompt to change wording: the
report safety rules (Part B) replace the two sentences whose wording differs from the app's.

The prompt holds only the facts card and the retrieved passages. It never holds the tumor mask,
a file name, DICOM text or anything the user typed (SECURITY.md section 13).
"""

import hashlib
import inspect
import json
from typing import Any

from app.inference.contract import Hemisphere

MAX_BACKGROUND = 2  # at most 2 background sentences per report
# The prompt's own wording of these two sentences (frozen). The app replaces them with its exact
# wording after the model answers (D162).
UNCERTAIN_LINE = "Uncertain, specialist review recommended."
NO_LOCATION_LINE = "The location cannot be determined from a single image."
SIDES = [h.value for h in Hemisphere if h is not Hemisphere.CANNOT_VERIFY]

SEED = 42
# num_predict caps the reply so prompt and reply always fit in num_ctx (D169): the longest prompt is
# 3,275 tokens and the longest reply seen about 150; a reply cut at 400 is invalid JSON, so the
# writer asks once more and then falls back.
MODEL_OPTIONS: dict[str, Any] = {
    "temperature": 0.2,
    "num_ctx": 4096,
    "num_predict": 400,
    "seed": SEED,
}
MODEL_OPTIONS_TEXT = "temperature=0.2;num_ctx=4096;num_predict=400;seed=42;format=json"
# The longest prompt that leaves room for the whole reply: 4096 - 400 = 3696 tokens (D169). A longer
# one loses its lowest-ranked passages before it is sent; it is never sent too long.
MAX_PROMPT_TOKENS = int(MODEL_OPTIONS["num_ctx"]) - int(MODEL_OPTIONS["num_predict"])
FROZEN_FINGERPRINT = "52d919ef151c"  # 5d3b76e0b6f6 until D169 added num_predict


# fmt: off
def build_messages(card, passages):
    label = card["tumor_type"]["label"].replace("_", " ")
    rules = [
        "Use ONLY the facts card for the tumor type, side, region and volume. Never take a location or a number from the passages and never guess one.",
        "Use the passages only for general wording: what this tumor type typically looks like on MRI and how radiology reports are phrased. Do not invent findings about this patient.",
        "Write short, plain radiology-style sentences. One fact per sentence.",
    ]
    if card["input_type"] == "2d_image" or card["hemisphere"] == "cannot_verify":
        rules.append(f'This is a single 2D image. Include the sentence: "{NO_LOCATION_LINE}" and mention no side or region.')
    if not card["tumor_present"]:
        rules.append("No tumor is present. Write NO sentence about location, side, region or volume. Say that no tumor is seen.")
    if card["tumor_type"]["uncertain"]:
        rules.append(f'The result is uncertain. Include in the impression: "{UNCERTAIN_LINE}"')
    rules.append("Findings and impression must NOT describe signal, enhancement, edema, necrosis, size or any other imaging detail. The facts card has none, so state only the tumor type, side, region and volume it gives.")
    if card["hemisphere"] in SIDES:
        rules.append(f'State the side exactly as the card gives it: "{card["hemisphere"]}".')
    rules.append("Do not write any disclaimer sentence; it is added automatically.")
    if card["tumor_present"]:
        rules.append(f'Also write a "background" list of at most {MAX_BACKGROUND} sentences. Each sentence is GENERAL knowledge about this tumor TYPE taken from a passage, starts with "Typically" or "In general", and ends with the id of the passage it came from, for example [chunk_0123]. Keep every qualifier from the passage (grade, subtype, "some", "often", "low-grade") and never turn "some" or "most" into "all". Never mention left, right, bilateral, midline or any brain region in the background, and never describe this patient there.')
    else:
        rules.append('Leave "background" as an empty list.')

    sources = "\n\n".join(f"[{p['id']}] {p['text']}" for p in passages)
    system = ("You write short radiology-style MRI reports for a decision-support research prototype.\n"
              "Rules:\n- " + "\n- ".join(rules) + "\n\n"
              'Reply with JSON only, in exactly this shape:\n'
              '{"findings": ["sentence", "..."], "impression": ["sentence", "..."], "background": ["Typically ... [chunk_0001]"], "sources": ["chunk_0001"]}\n'
              '"sources" lists only the passage ids you actually cited in "background".')
    user = (f"FACTS CARD (tumor: {label}):\n{json.dumps(card, indent=1)}\n\n"
            f"PASSAGES:\n{sources}\n\nWrite the report JSON now.")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
# fmt: on


def prompt_fingerprint() -> str:
    """Short fingerprint of the prompt code and model options, stored with every report."""
    source = inspect.getsource(build_messages) + MODEL_OPTIONS_TEXT
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]


def messages_for(card: dict[str, Any], passages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Typed entry point for the app: the frozen prompt for one facts card and its passages."""
    messages: list[dict[str, str]] = build_messages(card, passages)
    return messages
