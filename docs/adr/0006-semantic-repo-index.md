# ADR-0006: semantic repository index

Status: accepted (2026-12-12, with the 1.0.0 roadmap). Owner: ap-architect. · Date: 2026-12-12

Related: [roadmap-v0.2.md](../product/roadmap-v0.2.md) lane D, PRD M7, K2 (standard library only), N2 (no LLM calls in the daemon), N6 (no content to external services without a human decision).

## Context

The human asked for a repository scan and knowledge "like how Cursor knows things about the repo", with embeddings from the start (2026-12-12).

Cursor's codebase indexing, per its public docs, splits files into syntax-aware chunks, embeds them, stores the vectors, and syncs changes by comparing a tree of file hashes, so only changed files are re-embedded. Its rules and memories add curated context on top.

Two kickoff decisions constrain how we do this:

- **K2:** the Python runtime has no third-party dependencies.
- **N2:** the daemon never calls an LLM and needs no API key.

An embedding model is a model call, so the design has to say how it fits these rules.

## Decision

### 1. Embeddings come from a provider over HTTP, called with the standard library

| Provider | Default | What leaves the machine | Notes |
|---|---|---|---|
| `ollama` | yes, when reachable at `127.0.0.1:11434` | nothing | Model `nomic-embed-text` (about 274 MB, 768 dimensions). Called with `urllib` |
| `openai-compatible` | no, opt-in | code chunks | Any endpoint with the OpenAI embeddings API (including local servers). Remote hosts require the human to enable `index.allow_remote = true` (N6) |
| `none` | when nothing else is available | nothing | Keyword search and the symbol map only |

No Python package is added (K2 holds). The provider is a port in `services/ports.py`; the HTTP client lives in an interface-layer adapter.

### 2. N2 is clarified, not dropped

The daemon may call a **local embedding model** through the provider port. It still never calls a generating LLM, never sends prompts, and needs no API key for the default path. The PRD is updated with this sentence when the ADR is accepted.

### 3. Chunks follow the code's structure

- Python: one chunk per top-level function or class (methods stay with their class unless the class is longer than about 120 lines), found with `ast`.
- A chunk is at most 3,000 characters; a longer one is split at line breaks (a longer single line is cut). If Ollama still says the input is over its context length, the provider embeds the start of it. A chunk the provider rejects is logged and kept for keyword search only; it never ends the run.
- Other languages: pattern rules for function and class starts first; tree-sitter can be added later as an optional extra.
- Files with no structure (docs, config): windows of about 60 lines with 10 lines of overlap.
- Each chunk records path, line range, symbol name, language, module (from `modules.toml`) and a content hash.

### 4. Storage and sync

- Vectors are stored in `.agentplane/index.db` (SQLite, WAL), separate from `plane.db`. Not in git; rebuildable.
- Vectors are stored as float32 blobs. Each row also has a BM25 keyword entry (SQLite FTS5 when available, otherwise a plain inverted index table).
- Sync compares per-file and per-chunk content hashes. Only new or changed chunks are embedded; removed chunks are deleted.
- The scheduler checks for changes (git status and file modification times) every few minutes, and `agentplane index` forces a run.
- Indexing runs as one throttled background job. It pauses when the host reports memory pressure. On the origin Mac it holds the `local-ml` lock while embedding.

### 5. Search is hybrid

A query runs keyword search and vector search, merges them by reciprocal rank fusion, and boosts chunks in the caller's module. Results are `{path, start_line, end_line, symbol, module, score, source}` where `source` is `vector`, `keyword` or `both`. The same search covers knowledge entries and checkpoints, so one question can return code and the team's notes together.

Vector scoring is plain-Python cosine over a candidate set: the top 500 keyword hits plus the module's chunks, or a full scan when the index has fewer than 20,000 chunks. If that is too slow, an optional extra (for example NumPy) can be added later behind the same port.

### 6. Quality is measured

A retrieval set of questions with known answer files (starting from `demon:knowledge/retrieval_eval.jsonl`) runs in CI against a small fixture repository with a stub provider, and on demand against real repositories. The target is recall@10 of at least 0.8 on the origin repository.

**Decided by the human, 2026-12-13:** 1.0.0 ships with search as it is (hybrid recall@10 0.66, keyword 0.48 on this repository; see [testing.md](../testing.md#retrieval-quality-adr-0006-section-6)). The 0.8 target moves to after 1.0.0. The target above is kept as originally written.

## Consequences

Positive:

- Search by meaning works on a typical developer Mac with no Python dependencies and no data leaving the machine.
- Without Ollama, the product still works: keyword search, the symbol map and the knowledge bank do not need embeddings.
- The same index serves context packs, the MCP `search_code` tool, REST and the dashboard.

Negative or accepted:

- Users who want semantic search must install Ollama and pull one model. `doctor` explains how.
- Plain-Python vector scoring limits speed on very large repositories until an optional accelerator is added.
- The first index of a large repository takes minutes and uses memory while embedding; it runs in the background and is throttled.

## Alternatives rejected

- **A bundled embedding library (sentence-transformers, ONNX Runtime):** large dependencies, breaks K2, and loads a model into the daemon's memory.
- **A vector database service:** another process to install and run.
- **A remote embedding API by default:** sends code off the machine (N6) and needs an API key (N2).
- **Keyword search only:** does not meet the human's decision (D3) to have embeddings from the start.

## Owners

- `ap-architect`: this ADR, the provider port and the result shape.
- `ap-index`: scan, chunking, provider adapters, index storage, sync and search.
- `ap-qa`: retrieval evaluation, incremental re-index tests, memory and speed checks on the origin Mac.
