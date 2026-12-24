"""Counting prompt tokens for llama3.1 as the local Ollama does, before a prompt is sent (D169).

Ollama has no counting endpoint, and letting the model read a prompt to count it takes minutes on a
laptop CPU. The model's own tokenizer is a byte-level BPE (GGUF "gpt2" model, "llama-bpe"
pre-tokenizer); its vocabulary and merge list come from the local Ollama (`/api/show` with
`verbose`), so nothing of it is stored in this repository. This module rebuilds that tokenizer and
adds the fixed tokens of the llama3.1 chat template for a system and a user message.

Checked against Ollama's own count (`prompt_eval_count`) for the longest tumor-card prompt (c08,
3,275 tokens) and for short prompts (tests/test_rag_tokens.py, real-model test).

Anything else (another tokenizer, another chat template) is refused with UnsupportedTokenizerError:
the writer then sends nothing and the report falls back (a prompt that cannot be counted is never
sent).
"""

import itertools
import re
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any

from app.rag.llm import LlmUnavailableError

# The llama3 pre-tokenizer (llama.cpp "llama-bpe"), with \p{L} and \p{N} spelled out below because
# the standard re module has no Unicode property classes.
_PATTERN = (
    r"(?:'[sS]|'[tT]|'[rR][eE]|'[vV][eE]|'[mM]|'[lL][lL]|'[dD])"
    r"|[^\r\n{L}{N}]?[{L}]+"
    r"|[{N}]{{1,3}}"
    r"| ?[^\s{L}{N}]+[\r\n]*"
    r"|\s*[\r\n]+"
    r"|\s+(?!\S)"
    r"|\s+"
)
# The llama3.1 chat template (Ollama) for one system and one user message, no tools:
#   <|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n{system}<|eot_id|>
#   <|start_header_id|>user<|end_header_id|>\n\n{user}<|eot_id|>
#   <|start_header_id|>assistant<|end_header_id|>\n\n
TEMPLATE_MARK = "<|start_header_id|>"
SPECIALS = ("<|begin_of_text|>", "<|start_header_id|>", "<|end_header_id|>", "<|eot_id|>")


class UnsupportedTokenizerError(LlmUnavailableError):
    """The model's tokenizer or chat template is not the llama3 one this module rebuilds. A prompt
    that cannot be counted is not sent, so the report falls back like an unavailable model."""


def _class_of(prefix: str) -> str:
    """A character class body for every code point whose Unicode category starts with prefix."""
    ranges: list[tuple[int, int]] = []
    for cp in range(sys.maxunicode + 1):
        if unicodedata.category(chr(cp)).startswith(prefix):
            if ranges and ranges[-1][1] == cp - 1:
                ranges[-1] = (ranges[-1][0], cp)
            else:
                ranges.append((cp, cp))
    return "".join(
        re.escape(chr(a)) if a == b else f"{re.escape(chr(a))}-{re.escape(chr(b))}"
        for a, b in ranges
    )


@lru_cache(maxsize=1)
def _pretokenizer() -> re.Pattern[str]:
    return re.compile(_PATTERN.format(L=_class_of("L"), N=_class_of("N")))


def _bytes_to_unicode() -> dict[int, str]:
    """The GPT-2 byte-to-character map that byte-level BPE vocabularies are written in."""
    keep = [*range(ord("!"), ord("~") + 1), *range(ord("¡"), ord("¬") + 1)]
    keep += range(ord("®"), ord("ÿ") + 1)
    chars = list(keep)
    extra = 0
    for b in range(256):
        if b not in keep:
            keep.append(b)
            chars.append(256 + extra)
            extra += 1
    return dict(zip(keep, map(chr, chars), strict=True))


_BYTE_CHAR = _bytes_to_unicode()


class Llama3Tokenizer:
    """Counts tokens with the model's own vocabulary and merges."""

    def __init__(self, tokens: Sequence[str], merges: Sequence[str]) -> None:
        self._vocab = {t: i for i, t in enumerate(tokens)}
        self._ranks: dict[tuple[str, str], int] = {}
        for rank, merge in enumerate(merges):
            left, _, right = merge.partition(" ")
            self._ranks[(left, right)] = rank
        missing = [s for s in SPECIALS if s not in self._vocab]
        if missing:
            raise UnsupportedTokenizerError("the vocabulary has no llama3 chat tokens")
        self._cache: dict[str, int] = {}

    @classmethod
    def from_show(cls, show: Mapping[str, Any]) -> "Llama3Tokenizer":
        """From Ollama's `/api/show` reply (verbose): refuses anything but the llama3 tokenizer and
        chat template, because the count would then be wrong."""
        info = show.get("model_info") or {}
        if info.get("tokenizer.ggml.model") != "gpt2" or info.get("tokenizer.ggml.pre") != (
            "llama-bpe"
        ):
            raise UnsupportedTokenizerError("not the llama3 tokenizer")
        if TEMPLATE_MARK not in str(show.get("template") or ""):
            raise UnsupportedTokenizerError("not the llama3 chat template")
        tokens, merges = info.get("tokenizer.ggml.tokens"), info.get("tokenizer.ggml.merges")
        if not (isinstance(tokens, list) and isinstance(merges, list) and tokens and merges):
            raise UnsupportedTokenizerError("Ollama sent no tokenizer (verbose show)")
        return cls([str(t) for t in tokens], [str(m) for m in merges])

    def _bpe(self, piece: str) -> int:
        """Tokens in one pre-tokenized piece."""
        cached = self._cache.get(piece)
        if cached is not None:
            return cached
        word = "".join(_BYTE_CHAR[b] for b in piece.encode("utf-8"))
        if word in self._vocab:
            self._cache[piece] = 1
            return 1
        parts = list(word)
        while len(parts) > 1:
            pairs = [(self._ranks.get(pair), i) for i, pair in enumerate(itertools.pairwise(parts))]
            ranked = [(r, i) for r, i in pairs if r is not None]
            if not ranked:
                break
            _, i = min(ranked)
            parts[i : i + 2] = [parts[i] + parts[i + 1]]
        self._cache[piece] = len(parts)
        return len(parts)

    def count(self, text: str) -> int:
        """Tokens in plain text (no special tokens in it)."""
        return sum(self._bpe(p) for p in _pretokenizer().findall(text))

    def chat_tokens(self, messages: Sequence[Mapping[str, str]]) -> int:
        """Tokens of a system + user chat after the llama3.1 template, as Ollama counts them."""
        if [m.get("role") for m in messages] != ["system", "user"]:
            raise UnsupportedTokenizerError("only one system and one user message are counted")
        total = 1  # <|begin_of_text|>
        for message in messages:
            # <|start_header_id|>role<|end_header_id|>\n\n content <|eot_id|>
            total += 2 + self.count(str(message["role"]))
            total += self.count("\n\n" + str(message["content"])) + 1
        # <|start_header_id|>assistant<|end_header_id|>\n\n
        return total + 2 + self.count("assistant") + self.count("\n\n")
