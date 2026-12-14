"""Embedding provider adapters (interface layer; stdlib HTTP only)."""

from __future__ import annotations

from agentplane.embeddings.providers import (
    NoneEmbeddingProvider,
    OllamaEmbeddingProvider,
    OpenAICompatibleEmbeddingProvider,
    StubEmbeddingProvider,
    get_provider,
    ollama_ready,
    query_provider,
)

__all__ = [
    "NoneEmbeddingProvider",
    "OllamaEmbeddingProvider",
    "OpenAICompatibleEmbeddingProvider",
    "StubEmbeddingProvider",
    "get_provider",
    "ollama_ready",
    "query_provider",
]
