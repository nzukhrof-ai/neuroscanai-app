"""The only way the app talks to a language model: the local Ollama on this machine (D163).

No scan data, report or prompt may leave the server (SECURITY.md sections 11 and 13), so:

1. The host must be a loopback address (127.0.0.0/8, ::1 or "localhost" resolving only to
   those). Anything else is refused when the client is made, so a wrong setting fails at once.
2. While a request runs, a socket guard refuses every connection from this thread to an address
   that is not loopback, whatever library makes it (a redirect, a proxy, a later code change).
   It is a Python audit hook, installed once per process and active only inside `local_only()`.
3. A model name containing ":cloud" or a "-cloud" tag (an Ollama cloud model: the local Ollama
   would forward the prompt to a remote service) is refused, at start-up and on every request
   (D165).
4. Proxy settings from the environment are ignored (`trust_env=False`), redirects are not
   followed, and every request has a timeout.

Every request asks Ollama to keep the model loaded for KEEP_ALIVE after it (D168), so a report
does not wait for the model to load again; `warm` loads it once when the worker starts.

This is a Python-level rule. An OS-level block (a Windows firewall rule for the worker's Python)
needs an administrator; the steps are in docs/progress.md and nothing on the system is changed.

Prompts, replies and report text are never logged.
"""

import ipaddress
import re
import socket
import sys
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx2

LOOPBACK_NAMES = frozenset({"localhost"})
KEEP_ALIVE = "30m"  # how long Ollama keeps a model loaded after a request (D168)


class LlmUnavailableError(RuntimeError):
    """Ollama did not answer in time, refused, or replied with an error. The text never holds
    prompt or report content."""


class ModelFailedError(LlmUnavailableError):
    """Ollama runs but failed on this call (HTTP 5xx): most often no memory to load the model."""


class NotLocalError(ValueError):
    """The model host, or an address a request tried to reach, is not on this machine."""


def _is_loopback_ip(text: str) -> bool:
    try:
        return ipaddress.ip_address(text.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def check_local_host(url: str) -> str:
    """The URL without a trailing slash, if it is plain http(s) to a loopback address."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise NotLocalError("the model host must be an http URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise NotLocalError("the model host must be a plain URL")
    host = parts.hostname
    if host in LOOPBACK_NAMES:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
        if not addresses or not all(_is_loopback_ip(str(a)) for a in addresses):
            raise NotLocalError("localhost does not resolve to loopback addresses only")
    elif not _is_loopback_ip(host):
        raise NotLocalError("the model host must be a loopback address (127.0.0.1, ::1)")
    return url.rstrip("/")


def check_local_model(name: str) -> str:
    """The model name, unless it names an Ollama cloud model: ":cloud" anywhere, or "cloud" in the
    tag after the last colon ("gpt-oss:120b-cloud" is a cloud model too)."""
    lowered = name.lower()
    tag = lowered.rsplit(":", 1)[1] if ":" in lowered else ""
    if ":cloud" in lowered or "cloud" in tag:
        raise NotLocalError("cloud models are refused: the model must run on this machine")
    return name


# ------------------------------------------------------------------ socket guard
_guard = threading.local()
_hook_lock = threading.Lock()
_hook_installed = False


def _audit(event: str, args: tuple[Any, ...]) -> None:
    if not getattr(_guard, "active", False):
        return
    if event == "socket.connect":
        address = args[1]
        if isinstance(address, tuple) and not _is_loopback_ip(str(address[0])):
            raise NotLocalError("a connection to a non-local address was refused")
    elif event == "socket.getaddrinfo":
        host = args[0]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        if host is not None and host not in LOOPBACK_NAMES and not _is_loopback_ip(str(host)):
            raise NotLocalError("a name lookup for a non-local host was refused")


def _install_hook() -> None:
    global _hook_installed
    with _hook_lock:
        if not _hook_installed:
            sys.addaudithook(_audit)  # cannot be removed; it does nothing outside local_only()
            _hook_installed = True


@contextmanager
def local_only() -> Iterator[None]:
    """Inside this block, this thread may connect to loopback addresses only."""
    _install_hook()
    previous = getattr(_guard, "active", False)
    _guard.active = True
    try:
        yield
    finally:
        _guard.active = previous


# ------------------------------------------------------------------ client
PS_TIMEOUT_S = 5.0
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class LoadedModel:
    name: str
    sha256: str  # Ollama's digest of the model
    device: str | None  # "cpu", "cuda" or "cuda and cpu"; None when Ollama does not say


def _device(entry: Mapping[str, Any]) -> str | None:
    """From how much of the model is in the GPU's memory."""
    size, on_gpu = entry.get("size"), entry.get("size_vram", 0)
    if not isinstance(size, int) or not isinstance(on_gpu, int) or size <= 0:
        return None
    if on_gpu <= 0:
        return "cpu"
    return "cuda" if on_gpu >= size else "cuda and cpu"


class LocalOllama:
    """Chat and embedding calls to the local Ollama. One instance can be shared by a worker."""

    def __init__(
        self,
        host: str,
        *,
        timeout_s: float,
        keep_alive: str = KEEP_ALIVE,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self.host = check_local_host(host)
        self._timeout = httpx2.Timeout(timeout_s, connect=min(10.0, timeout_s))
        self._keep_alive = keep_alive
        self._transport = transport  # tests only
        self._tokenizers: dict[str, Any] = {}  # model name -> app.rag.tokens.Llama3Tokenizer

    def _post(self, path: str, body: Mapping[str, Any]) -> dict[str, Any]:
        return self._request("POST", path, self._timeout, dict(body))

    def _request(
        self,
        method: str,
        path: str,
        timeout: httpx2.Timeout,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with local_only():
            try:
                with httpx2.Client(
                    timeout=timeout,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as http:
                    response = http.request(method, f"{self.host}{path}", json=body)
                    response.raise_for_status()
                    data = response.json()
            except NotLocalError:
                raise
            except httpx2.TimeoutException as exc:
                raise LlmUnavailableError("the local model did not answer in time") from exc
            except httpx2.HTTPStatusError as exc:
                code = exc.response.status_code
                if code >= 500:  # also "not enough memory to load the model"
                    raise ModelFailedError(f"the local model replied with HTTP {code}") from exc
                raise LlmUnavailableError(f"the local model replied with HTTP {code}") from exc
            except (httpx2.HTTPError, ValueError) as exc:
                raise LlmUnavailableError(
                    f"the local model could not be reached ({type(exc).__name__})"
                ) from exc
        if not isinstance(data, dict):
            raise LlmUnavailableError("the local model sent an unexpected reply")
        return data

    def chat_json(
        self, model: str, messages: Sequence[Mapping[str, str]], options: Mapping[str, Any]
    ) -> str:
        """The model's reply text, asked for as JSON (Ollama's format="json"). Not parsed here."""
        check_local_model(model)
        data = self._post(
            "/api/chat",
            {
                "model": model,
                "messages": [dict(m) for m in messages],
                "options": dict(options),
                "format": "json",
                "stream": False,
                "keep_alive": self._keep_alive,
            },
        )
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise LlmUnavailableError("the local model sent no reply text")
        return content

    def embed(self, model: str, text: str) -> list[float]:
        check_local_model(model)
        data = self._post(
            "/api/embed", {"model": model, "input": [text], "keep_alive": self._keep_alive}
        )
        vectors = data.get("embeddings")
        if not (isinstance(vectors, list) and vectors and isinstance(vectors[0], list)):
            raise LlmUnavailableError("the local model sent no embedding")
        return [float(v) for v in vectors[0]]

    def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int:
        """Tokens the model will read for these messages, counted here before sending (D169).
        The tokenizer comes from the local Ollama once per model (`/api/show`, verbose)."""
        from app.rag.tokens import Llama3Tokenizer  # app.rag.tokens imports this module

        check_local_model(model)
        tokenizer = self._tokenizers.get(model)
        if tokenizer is None:
            show = self._post("/api/show", {"model": model, "verbose": True})
            tokenizer = self._tokenizers[model] = Llama3Tokenizer.from_show(show)
        return int(tokenizer.chat_tokens(messages))

    def warm(self, model: str, options: Mapping[str, Any]) -> None:
        """Load the chat model now and keep it loaded (D168): a generate request without a prompt.

        `options` must hold the same num_ctx as the reports, or Ollama loads the model again with
        the first report."""
        check_local_model(model)
        self._post(
            "/api/generate",
            {
                "model": model,
                "options": dict(options),
                "keep_alive": self._keep_alive,
                "stream": False,
            },
        )

    def release(self, model: str) -> None:
        """Take the model out of memory now (D196): keep_alive 0, without a prompt."""
        check_local_model(model)
        self._post("/api/generate", {"model": model, "keep_alive": 0, "stream": False})

    def loaded(self, models: Sequence[str]) -> list[LoadedModel]:
        """Those of `models` that Ollama holds in memory now, with their checksum and where they run
        (`/api/ps`). Only read: it loads nothing and changes nothing."""
        data = self._request("GET", "/api/ps", httpx2.Timeout(PS_TIMEOUT_S))
        listed = data.get("models")
        found = []
        for entry in listed if isinstance(listed, list) else []:
            if not isinstance(entry, dict):
                continue
            tag = str(entry.get("name", ""))
            name = next((m for m in models if tag in (m, f"{m}:latest")), None)
            digest = str(entry.get("digest", "")).removeprefix("sha256:")
            if name is None or not _SHA256.fullmatch(digest):
                continue
            found.append(LoadedModel(name, digest, _device(entry)))
        return found
