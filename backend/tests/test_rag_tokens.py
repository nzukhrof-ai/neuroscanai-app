"""Counting prompt tokens before sending (app/rag/tokens.py, D169).

A toy vocabulary checks the byte-level BPE and the chat template arithmetic; the real llama3.1
tokenizer comes only from the local Ollama, so the comparison with Ollama's own count is a
real-model test (RUN_REAL_LLM=1).
"""

import json
import os

import httpx2
import pytest

from app.core.config import Settings
from app.rag.llm import LlmUnavailableError, LocalOllama
from app.rag.tokens import _BYTE_CHAR, SPECIALS, Llama3Tokenizer, UnsupportedTokenizerError

BYTES = list(_BYTE_CHAR.values())  # every single byte is a token, as in the real vocabulary
MERGES = ["H e", "He l", "Hel l", "Hell o", "Ġ w", "Ġw o"]
VOCAB = [*BYTES, "He", "Hel", "Hell", "Hello", "Ġw", "Ġwo", *SPECIALS]


def toy() -> Llama3Tokenizer:
    return Llama3Tokenizer(VOCAB, MERGES)


def show(**changes: object) -> dict:  # type: ignore[type-arg]
    info: dict[str, object] = {
        "tokenizer.ggml.model": "gpt2",
        "tokenizer.ggml.pre": "llama-bpe",
        "tokenizer.ggml.tokens": VOCAB,
        "tokenizer.ggml.merges": MERGES,
    }
    reply: dict = {"model_info": info, "template": "<|start_header_id|>{{ .System }}"}  # type: ignore[type-arg]
    for key, value in changes.items():
        if key == "template":
            reply["template"] = value
        else:
            info[key.replace("_", ".")] = value
    return reply


def test_bpe_merges_by_rank_and_bytes_are_the_fallback() -> None:
    tok = toy()
    assert tok.count("Hello") == 1  # merged all the way
    assert tok.count(" world") == 4  # "Ġwo" + r, l, d
    assert tok.count("Hello world") == 5
    assert tok.count("é") == 2  # two UTF-8 bytes, no merge
    assert tok.count("") == 0


def test_the_pre_tokenizer_splits_like_llama3() -> None:
    tok = toy()
    # numbers in groups of at most 3 digits: 1234 -> "123", "4"; each digit is one byte token here
    assert tok.count("1234") == 4
    # the contraction "'s" is its own piece
    assert tok.count("it's") == tok.count("it") + tok.count("'s")


def test_chat_tokens_add_the_llama3_template() -> None:
    tok = toy()
    messages = [{"role": "system", "content": "Hello"}, {"role": "user", "content": "Hello"}]
    # 1 begin + per message (2 header tokens + role + "\n\n"+content + eot) + assistant header
    per_message = 2 + tok.count("system") + tok.count("\n\nHello") + 1
    user = 2 + tok.count("user") + tok.count("\n\nHello") + 1
    assistant = 2 + tok.count("assistant") + tok.count("\n\n")
    assert tok.chat_tokens(messages) == 1 + per_message + user + assistant
    with pytest.raises(UnsupportedTokenizerError):
        tok.chat_tokens([{"role": "user", "content": "Hello"}])


@pytest.mark.parametrize(
    "changes",
    [
        {"tokenizer_ggml_model": "llama"},
        {"tokenizer_ggml_pre": "qwen2"},
        {"template": "{{ .Prompt }}"},
        {"tokenizer_ggml_tokens": []},
        {"tokenizer_ggml_tokens": BYTES},  # no llama3 chat tokens
    ],
)
def test_another_tokenizer_or_template_is_refused(changes: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(UnsupportedTokenizerError) as raised:
        Llama3Tokenizer.from_show(show(**changes))
    assert isinstance(raised.value, LlmUnavailableError)  # the writer then falls back


def test_the_client_fetches_the_tokenizer_once_per_model() -> None:
    sent: list[tuple[str, dict]] = []  # type: ignore[type-arg]

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append((request.url.path, json.loads(request.content)))
        return httpx2.Response(200, json=show())

    client = LocalOllama(
        "http://127.0.0.1:11434", timeout_s=5, transport=httpx2.MockTransport(handler)
    )
    messages = [{"role": "system", "content": "Hello"}, {"role": "user", "content": "Hello"}]
    first = client.prompt_tokens("llama3.1:8b", messages)
    assert client.prompt_tokens("llama3.1:8b", messages) == first == toy().chat_tokens(messages)
    assert sent == [("/api/show", {"model": "llama3.1:8b", "verbose": True})]


@pytest.mark.real_llm
@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="calls the real local LLM")
def test_the_count_is_ollamas_own(settings: Settings) -> None:
    """The count before sending equals Ollama's prompt_eval_count (checked 2026-12-24: 42 = 42,
    c20 401 = 401, c08 3,275 = 3,275)."""
    client = LocalOllama(settings.ollama_host, timeout_s=settings.report_llm_timeout_s)
    messages = [
        {"role": "system", "content": "You write short reports."},
        {"role": "user", "content": "Hello world, it's 3.14159 — naïve café \u00d72 ²\n\n  done."},
    ]
    ours = client.prompt_tokens(settings.report_llm_model, messages)
    reply = client._post(
        "/api/chat",
        {
            "model": settings.report_llm_model,
            "messages": messages,
            "stream": False,
            "options": {"num_ctx": 4096, "num_predict": 1},
        },
    )
    assert ours == reply["prompt_eval_count"]
