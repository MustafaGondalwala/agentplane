"""Something on the model port that does not speak HTTP is an ordinary failure."""

from __future__ import annotations

import socketserver
import threading
from collections.abc import Iterator

import pytest

from agentplane.embeddings import get_provider, ollama_ready


class _NotHttp(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.recv(65536)
        self.request.sendall(b"SSH-2.0-not-http\r\n")


@pytest.fixture
def not_http() -> Iterator[str]:
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _NotHttp)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_probe_answers_not_ready(not_http: str) -> None:
    assert not ollama_ready(base_url=not_http)


def test_ollama_embed_raises_a_runtime_error(not_http: str) -> None:
    from agentplane.embeddings import OllamaEmbeddingProvider

    with pytest.raises(RuntimeError, match="ollama embed failed"):
        OllamaEmbeddingProvider(base_url=not_http).embed(["x"])


def test_openai_compatible_embed_raises_a_runtime_error(not_http: str) -> None:
    provider = get_provider("openai-compatible", openai_base_url=not_http)

    with pytest.raises(RuntimeError, match="openai-compatible embed failed"):
        provider.embed(["x"])
