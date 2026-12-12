"""Loopback embedding requests never go through a proxy (N6, tkt_087d5d179c)."""

from __future__ import annotations

import threading
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agentplane.embeddings import get_provider, ollama_ready

_REPLY = (
    b'{"embedding": [1.0], "data": [{"embedding": [1.0]}],'
    b' "models": [{"name": "nomic-embed-text:latest"}]}'
)


@pytest.fixture
def servers(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, list[str], list[str]]]:
    """A model server and a proxy on the loopback; the environment points at the proxy."""
    model_seen: list[str] = []
    proxy_seen: list[str] = []
    running: list[ThreadingHTTPServer] = []

    def serve(seen: list[str]) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(_REPLY)

            do_POST = do_GET  # noqa: N815

            def log_message(self, format: str, *args: object) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        running.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    model = serve(model_seen)
    proxy = serve(proxy_seen)
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(name, proxy)
    # urlopen keeps the first opener it built, with the proxies of that moment.
    monkeypatch.setattr(urllib.request, "_opener", None)
    yield model, model_seen, proxy_seen
    for server in running:
        server.shutdown()
        server.server_close()


def test_ollama_requests_go_direct(servers: tuple[str, list[str], list[str]]) -> None:
    model, model_seen, proxy_seen = servers
    from agentplane.embeddings import OllamaEmbeddingProvider

    assert ollama_ready(base_url=model)
    OllamaEmbeddingProvider(base_url=model).embed(["def secret(): ..."])

    assert proxy_seen == []
    assert model_seen == ["/api/tags", "/api/embeddings"]


def test_local_openai_compatible_requests_go_direct(
    servers: tuple[str, list[str], list[str]],
) -> None:
    model, model_seen, proxy_seen = servers

    get_provider("openai-compatible", openai_base_url=model).embed(["def secret(): ..."])

    assert proxy_seen == []
    assert model_seen == ["/embeddings"]


def test_opted_in_remote_requests_keep_the_proxy(
    servers: tuple[str, list[str], list[str]],
) -> None:
    _, model_seen, proxy_seen = servers
    remote = get_provider(
        "openai-compatible", openai_base_url="http://models.invalid/v1", allow_remote=True
    )

    remote.embed(["x"])

    assert proxy_seen == ["http://models.invalid/v1/embeddings"]
    assert model_seen == []
