"""OpenAI-compatible `/v1/embeddings` client for llama-server / LM Studio / Ollama."""

from __future__ import annotations

import httpx

from poe2_workbench.config import Settings, get_settings

# multilingual-e5-large has a 512-token context limit; ~1400 chars stays safely within budget.
MAX_DOC_CHARS = 1400


class EmbeddingClient:
    """Thin persistent HTTP client for local OpenAI-compatible embedding endpoints."""

    def __init__(self, settings: Settings | None = None, timeout: float = 60.0) -> None:
        self.settings = settings or get_settings()
        self.base_url = self.settings.embedding_base_url.rstrip("/")
        self.model = self.settings.embedding_model
        self.query_prefix = self.settings.embedding_query_prefix
        self.passage_prefix = self.settings.embedding_passage_prefix
        self._client = httpx.Client(
            timeout=timeout,
            headers={"Authorization": f"Bearer {self.settings.embedding_api_key}"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> EmbeddingClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _request_batch(self, inputs: list[str]) -> list[list[float]]:
        resp = self._client.post(
            f"{self.base_url}/embeddings",
            json={"model": self.model, "input": inputs},
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])
        # Guarantee output order matches input indices
        data_sorted = sorted(data, key=lambda item: item.get("index", 0))
        return [item["embedding"] for item in data_sorted]

    def embed_passages(self, texts: list[str], batch_size: int | None = None) -> list[list[float]]:
        """Embed documents with E5 `passage: ` prefix and safe truncation/batching."""
        bs = batch_size or self.settings.embedding_batch_size
        prefixed = [f"{self.passage_prefix}{t[:MAX_DOC_CHARS]}" for t in texts]
        vectors: list[list[float]] = []
        for i in range(0, len(prefixed), bs):
            chunk = prefixed[i : i + bs]
            try:
                vectors.extend(self._request_batch(chunk))
            except httpx.HTTPStatusError:
                # Fallback to smaller sub-batches if a single large doc overflows server ubatch
                for item in chunk:
                    vectors.extend(self._request_batch([item[:900]]))
        return vectors

    def embed_query(self, query: str) -> list[float]:
        """Embed a single search query with E5 `query: ` prefix."""
        vec = self._request_batch([f"{self.query_prefix}{query[:MAX_DOC_CHARS]}"])
        return vec[0]
