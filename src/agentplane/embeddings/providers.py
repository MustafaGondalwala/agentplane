"""Embedding providers: stub, none, ollama, openai-compatible (ADR-0006 §1)."""

from __future__ import annotations

import hashlib
import http.client
import json
import struct
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

from agentplane.domain.chunk import EmbeddingRejectedError

__all__ = [
    "NoneEmbeddingProvider",
    "OllamaEmbeddingProvider",
    "OpenAICompatibleEmbeddingProvider",
    "StubEmbeddingProvider",
    "get_provider",
    "ollama_ready",
    "query_provider",
]

_STUB_DIM = 32
_OLLAMA_DIM = 768
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
_OLLAMA_URL = "http://127.0.0.1:11434/api/embeddings"
_OLLAMA_MODEL = "nomic-embed-text"
# An over-long input is halved until the model takes it, but not below this.
_MIN_TRUNCATED = 500
# Statuses that blame the input. Ollama answers 500 for one over its context length.
_REJECTED_STATUS = frozenset({400, 413, 422, 500})
# What a failed or non-HTTP exchange raises (``HTTPException`` is not an ``OSError``).
_HTTP_ERRORS = (urllib.error.URLError, http.client.HTTPException, ValueError, OSError)


class StubEmbeddingProvider:
    """Deterministic hash-derived vectors for tests (never touches the network)."""

    @property
    def name(self) -> str:
        return "stub"

    @property
    def dim(self) -> int:
        return _STUB_DIM

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return [_stub_vec(text) for text in texts]


class NoneEmbeddingProvider:
    """Keyword-only mode: embed returns empty vectors of length 0."""

    @property
    def name(self) -> str:
        return "none"

    @property
    def dim(self) -> int:
        return 0

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return [() for _ in texts]


class OllamaEmbeddingProvider:
    """Local Ollama ``nomic-embed-text`` via stdlib ``urllib`` (127.0.0.1 only)."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = _OLLAMA_MODEL,
        timeout_s: float = 60.0,
    ) -> None:
        self._url = base_url.rstrip("/") + "/api/embeddings"
        self._model = model
        self._timeout = timeout_s
        _assert_loopback(self._url)

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def dim(self) -> int:
        return _OLLAMA_DIM

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        """Embed ``text``, cutting its end off while the model says it is too long."""
        while True:
            payload = json.dumps({"model": self._model, "prompt": text}).encode("utf-8")
            req = urllib.request.Request(
                self._url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with _open(req, timeout_s=self._timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                detail = _error_detail(exc)
                if "context length" in detail and len(text) > _MIN_TRUNCATED:
                    text = text[: max(_MIN_TRUNCATED, len(text) // 2)]
                    continue
                raise _http_failure("ollama", exc, detail) from exc
            except _HTTP_ERRORS as exc:
                raise RuntimeError(f"ollama embed failed: {exc}") from exc
        vec = body.get("embedding")
        if not isinstance(vec, list) or not vec:
            raise RuntimeError("ollama embed returned no embedding")
        return [float(x) for x in vec]


class OpenAICompatibleEmbeddingProvider:
    """OpenAI-compatible embeddings HTTP API. Remote hosts need ``allow_remote``."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str = "",
        model: str = "text-embedding-3-small",
        allow_remote: bool = False,
        timeout_s: float = 60.0,
        dim: int = 1536,
    ) -> None:
        self._url = base_url.rstrip("/") + "/embeddings"
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_s
        self._dim = dim
        if not _is_loopback(self._url) and not allow_remote:
            raise ValueError(
                "remote embedding endpoint requires index.allow_remote = true; "
                "in a terminal run: agentplane settings set index.allow_remote true"
            )

    @property
    def name(self) -> str:
        return "openai-compatible"

    @property
    def dim(self) -> int:
        return self._dim

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        payload = json.dumps({"model": self._model, "input": list(texts)}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        req = urllib.request.Request(self._url, data=payload, headers=headers, method="POST")
        try:
            with _open(req, timeout_s=self._timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise _http_failure("openai-compatible", exc, _error_detail(exc)) from exc
        except _HTTP_ERRORS as exc:
            raise RuntimeError(f"openai-compatible embed failed: {exc}") from exc
        data = body.get("data")
        if not isinstance(data, list) or len(data) != len(texts):
            raise RuntimeError("openai-compatible embed size mismatch")
        out: list[list[float]] = []
        for item in data:
            if not isinstance(item, dict):
                raise RuntimeError("openai-compatible embed bad item")
            vec = item.get("embedding")
            if not isinstance(vec, list):
                raise RuntimeError("openai-compatible embed missing vector")
            out.append([float(x) for x in vec])
        return out


def ollama_ready(
    *,
    base_url: str = "http://127.0.0.1:11434",
    model: str = _OLLAMA_MODEL,
    timeout_s: float = 0.5,
) -> bool:
    """True when a loopback Ollama answers and already holds ``model``.

    Lists the installed models only; it never loads one.
    """
    url = base_url.rstrip("/") + "/api/tags"
    _assert_loopback(url)
    try:
        with _open(url, timeout_s=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except _HTTP_ERRORS:
        return False
    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        return False
    names = {str(m.get("name", "")) for m in models if isinstance(m, dict)}
    return bool(names & {model, f"{model}:latest"})


def get_provider(
    name: str,
    *,
    allow_remote: bool = False,
    openai_base_url: str = "",
    openai_api_key: str = "",
) -> Any:
    """Build a provider by name.

    ``auto`` is ``ollama`` when :func:`ollama_ready`, else ``none`` (ADR-0006 §1).
    Other names: ``stub`` (tests only), ``none``, ``ollama``, ``openai-compatible``.
    """
    key = name.strip().lower()
    if key == "auto":
        key = "ollama" if ollama_ready() else "none"
    if key == "stub":
        return StubEmbeddingProvider()
    if key == "none":
        return NoneEmbeddingProvider()
    if key == "ollama":
        return OllamaEmbeddingProvider()
    if key in {"openai-compatible", "openai"}:
        if not openai_base_url:
            raise ValueError("openai-compatible provider needs a base_url")
        return OpenAICompatibleEmbeddingProvider(
            base_url=openai_base_url,
            api_key=openai_api_key,
            allow_remote=allow_remote,
        )
    raise ValueError(f"unknown embedding provider: {name}")


def query_provider(
    stored: set[str],
    *,
    allow_remote: bool = False,
    openai_base_url: str = "",
    openai_api_key: str = "",
) -> Any | None:
    """The provider that can embed a query for this index, or None for keywords only.

    ``stored`` names the providers that made the vectors in the index.
    """
    if "ollama" in stored and ollama_ready():
        return get_provider("ollama")
    if "openai-compatible" in stored and openai_base_url:
        return get_provider(
            "openai-compatible",
            allow_remote=allow_remote,
            openai_base_url=openai_base_url,
            openai_api_key=openai_api_key,
        )
    if "stub" in stored:
        return get_provider("stub")
    return None


def _error_detail(exc: urllib.error.HTTPError) -> str:
    """The start of an error response body, or nothing when it cannot be read."""
    try:
        return exc.read(500).decode("utf-8", errors="replace").strip()
    except (http.client.HTTPException, OSError):
        return ""


def _http_failure(provider: str, exc: urllib.error.HTTPError, detail: str) -> RuntimeError:
    kind = EmbeddingRejectedError if exc.code in _REJECTED_STATUS else RuntimeError
    return kind(f"{provider} embed failed: {exc} {detail}".rstrip())


def _stub_vec(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    # Expand digest into dim floats in [-1, 1]
    vals: list[float] = []
    while len(vals) < _STUB_DIM:
        for i in range(0, len(digest) - 3, 4):
            raw = struct.unpack_from(">I", digest, i)[0]
            vals.append((raw / 0xFFFFFFFF) * 2.0 - 1.0)
            if len(vals) >= _STUB_DIM:
                break
        digest = hashlib.sha256(digest).digest()
    return vals[:_STUB_DIM]


def _is_loopback(url: str) -> bool:
    return (urlparse(url).hostname or "") in _LOOPBACK


def _open(target: str | urllib.request.Request, *, timeout_s: float) -> Any:
    """``urlopen`` that never proxies the loopback, whatever the environment says (N6)."""
    url = target if isinstance(target, str) else target.full_url
    if _is_loopback(url):
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return direct.open(target, timeout=timeout_s)
    return urllib.request.urlopen(target, timeout=timeout_s)


def _assert_loopback(url: str) -> None:
    if not _is_loopback(url):
        raise ValueError("ollama provider must target loopback")
