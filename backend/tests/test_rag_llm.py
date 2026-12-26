"""The local-only LLM client (app/rag/llm.py, D163): loopback host, socket guard, error mapping.

No test here needs Ollama except the two marked real_llm (skipped unless RUN_REAL_LLM=1).
"""

import json
import socket
import threading

import httpx2
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.rag.llm import (
    LlmUnavailableError,
    LocalOllama,
    NotLocalError,
    check_local_host,
    check_local_model,
    local_only,
)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434",
        "http://127.0.0.1:11434/",
        "http://127.8.9.10:11434",
        "http://[::1]:11434",
        "http://localhost:11434",
        "https://127.0.0.1:8443",
    ],
)
def test_loopback_hosts_are_accepted(url: str) -> None:
    assert check_local_host(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:11434",
        "http://192.168.1.20:11434",
        "http://0.0.0.0:11434",
        "http://ollama.example.com:11434",
        "http://host.docker.internal:11434",
        "ftp://127.0.0.1/",
        "127.0.0.1:11434",
        "http://user:pw@127.0.0.1:11434",
        "http://127.0.0.1:11434/?next=http://10.0.0.5",
    ],
)
def test_other_hosts_are_refused(url: str) -> None:
    with pytest.raises(NotLocalError):
        check_local_host(url)


def test_settings_refuse_a_non_local_ollama_host(settings: Settings) -> None:
    assert settings.ollama_host == "http://127.0.0.1:11434"
    with pytest.raises(ValidationError, match="loopback"):
        Settings(_env_file=None, ollama_host="http://10.1.2.3:11434")


@pytest.mark.parametrize(
    "name", ["gpt-oss:120b-cloud", "qwen3:CLOUD", "deepseek-v3.1:671b:cloud", "x:cloud"]
)
def test_cloud_model_names_are_refused(name: str) -> None:
    with pytest.raises(NotLocalError, match="cloud"):
        check_local_model(name)


def test_settings_refuse_a_cloud_model(settings: Settings) -> None:
    assert check_local_model(settings.report_llm_model) == "llama3.1:8b"
    with pytest.raises(ValidationError, match="cloud"):
        Settings(_env_file=None, report_llm_model="gpt-oss:120b-cloud")
    with pytest.raises(ValidationError, match="cloud"):
        Settings(_env_file=None, embed_model="nomic-embed-text:cloud")


@pytest.mark.parametrize(
    "name", ["llama3.1:8b", "nomic-embed-text", "nomic-embed-text:latest", "cloudy-model:7b"]
)
def test_local_model_names_pass(name: str) -> None:
    assert check_local_model(name) == name


def test_every_request_refuses_a_cloud_model_before_anything_is_sent() -> None:
    sent: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200, json={})

    client = _client(handler)
    with pytest.raises(NotLocalError):
        client.chat_json("gpt-oss:120b-cloud", [], {})
    with pytest.raises(NotLocalError):
        client.embed("nomic-embed-text:cloud", "q")
    assert sent == []


# ------------------------------------------------------------------ guard
def test_guard_refuses_a_non_local_connection_before_it_is_made() -> None:
    with local_only(), socket.socket() as s, pytest.raises(NotLocalError):
        s.connect(("192.0.2.1", 80))  # TEST-NET address: refused by the guard, not the network


def test_guard_refuses_a_lookup_of_a_non_local_name() -> None:
    with local_only(), pytest.raises(NotLocalError):
        socket.getaddrinfo("ollama.example.com", 11434)


def test_guard_lets_loopback_through() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with local_only(), socket.create_connection(server.getsockname(), timeout=5):
            pass


def test_guard_is_off_outside_the_block_and_in_other_threads() -> None:
    socket.getaddrinfo("192.0.2.1", 80)  # numeric: no lookup on the network
    seen: list[BaseException | None] = []

    def other_thread() -> None:
        try:
            socket.getaddrinfo("192.0.2.1", 80)
            seen.append(None)
        except BaseException as exc:  # recorded for the assertion
            seen.append(exc)

    with local_only():
        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join()
        with pytest.raises(NotLocalError):
            socket.getaddrinfo("192.0.2.1", 80)
    assert seen == [None]
    socket.getaddrinfo("192.0.2.1", 80)


# ------------------------------------------------------------------ client
def _client(handler) -> LocalOllama:  # type: ignore[no-untyped-def]
    return LocalOllama(
        "http://127.0.0.1:11434", timeout_s=5, transport=httpx2.MockTransport(handler)
    )


def test_chat_asks_for_json_without_streaming_and_returns_the_text() -> None:
    sent: list[dict] = []  # type: ignore[type-arg]

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json={"message": {"role": "assistant", "content": "{}"}})

    reply = _client(handler).chat_json(
        "llama3.1:8b", [{"role": "user", "content": "hi"}], {"seed": 42}
    )
    assert reply == "{}"
    assert sent == [
        {
            "model": "llama3.1:8b",
            "messages": [{"role": "user", "content": "hi"}],
            "options": {"seed": 42},
            "format": "json",
            "stream": False,
            "keep_alive": "30m",
        }
    ]


def test_embed_returns_the_vector() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert json.loads(request.content) == {
            "model": "nomic-embed-text",
            "input": ["q"],
            "keep_alive": "30m",
        }
        return httpx2.Response(200, json={"embeddings": [[0.5, 1, -2]]})

    assert _client(handler).embed("nomic-embed-text", "q") == [0.5, 1.0, -2.0]


def test_warm_loads_the_model_with_the_given_context_and_keeps_it() -> None:  # D168
    sent: list[tuple[str, dict]] = []  # type: ignore[type-arg]

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append((request.url.path, json.loads(request.content)))
        return httpx2.Response(200, json={"done": True})

    _client(handler).warm("llama3.1:8b", {"num_ctx": 4096})
    assert sent == [
        (
            "/api/generate",
            {
                "model": "llama3.1:8b",
                "options": {"num_ctx": 4096},
                "keep_alive": "30m",
                "stream": False,
            },
        )
    ]
    with pytest.raises(NotLocalError):
        _client(handler).warm("gpt-oss:120b-cloud", {"num_ctx": 4096})
    assert len(sent) == 1  # a cloud model is refused before anything is sent


def test_release_takes_the_model_out_of_memory() -> None:  # D196
    sent: list[tuple[str, dict]] = []  # type: ignore[type-arg]

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append((request.url.path, json.loads(request.content)))
        return httpx2.Response(200, json={"done": True})

    _client(handler).release("llama3.1:8b")
    assert sent == [
        ("/api/generate", {"model": "llama3.1:8b", "keep_alive": 0, "stream": False}),
    ]


def test_loaded_says_which_models_ran_where_and_only_reads() -> None:  # D221
    def entry(name: str, digest: str, size: int, on_gpu: int) -> dict[str, object]:
        return {"name": name, "digest": digest, "size": size, "size_vram": on_gpu}

    listed = [
        entry("llama3.1:8b", "ab" * 32, 100, 60),
        entry("nomic-embed-text:latest", "sha256:" + "cd" * 32, 10, 0),
        entry("someone-elses:7b", "ef" * 32, 10, 10),
        "not an entry",
    ]

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert (request.method, request.url.path, request.content) == ("GET", "/api/ps", b"")
        return httpx2.Response(200, json={"models": listed})

    found = _client(handler).loaded(["llama3.1:8b", "nomic-embed-text"])
    assert [(m.name, m.sha256[:2], m.device) for m in found] == [
        ("llama3.1:8b", "ab", "cuda and cpu"),
        ("nomic-embed-text", "cd", "cpu"),
    ]
    assert _client(lambda _: httpx2.Response(200, json={"models": None})).loaded(["a"]) == []


@pytest.mark.parametrize(
    ("response", "words"),
    [
        (httpx2.Response(500, text="boom"), "HTTP 500"),
        (httpx2.Response(404, json={"error": "model not found"}), "HTTP 404"),
        (httpx2.Response(302, headers={"location": "http://10.0.0.5/"}), "HTTP 302"),
        (httpx2.Response(200, text="not json"), "could not be reached"),
        (httpx2.Response(200, json=["a list"]), "unexpected reply"),
        (httpx2.Response(200, json={"message": {}}), "no reply text"),
    ],
)
def test_bad_replies_become_one_error(response: httpx2.Response, words: str) -> None:
    with pytest.raises(LlmUnavailableError, match=words):
        _client(lambda request: response).chat_json("m", [], {})


def test_timeouts_and_refusals_become_one_error() -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    def refused(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    with pytest.raises(LlmUnavailableError, match="in time"):
        _client(slow).chat_json("m", [], {})
    with pytest.raises(LlmUnavailableError, match="ConnectError"):
        _client(refused).chat_json("m", [], {})


def test_an_unreachable_local_port_is_unavailable_not_a_hang() -> None:
    with socket.socket() as s:  # a free port with nothing listening
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(LlmUnavailableError):
        LocalOllama(f"http://127.0.0.1:{port}", timeout_s=5).embed("m", "q")


def test_error_texts_never_hold_the_prompt() -> None:
    secret = "PATIENT-TEXT-123"

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, text=secret)

    with pytest.raises(LlmUnavailableError) as caught:
        _client(handler).chat_json("m", [{"role": "user", "content": secret}], {})
    assert secret not in str(caught.value)


# ------------------------------------------------------------------ real model
@pytest.mark.real_llm
def test_real_local_ollama_embeds_and_answers_json(settings: Settings) -> None:
    client = LocalOllama(settings.ollama_host, timeout_s=settings.report_llm_timeout_s)
    assert len(client.embed(settings.embed_model, "search_query: glioma MRI")) > 100
    reply = client.chat_json(
        settings.report_llm_model,
        [{"role": "user", "content": 'Reply with the JSON object {"ok": true} only.'}],
        {"temperature": 0, "seed": 42},
    )
    assert isinstance(json.loads(reply), dict)
