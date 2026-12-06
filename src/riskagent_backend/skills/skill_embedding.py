"""Skill embedding client with remote LLM embedding + deterministic local fallback."""

from __future__ import annotations

import logging
from typing import Any

from riskagent_backend import config
from riskagent_backend.knowledge.chroma_store import embed_text_dense
from riskagent_backend.llm import LlmClient

logger = logging.getLogger(__name__)


class SkillEmbeddingClient:
    """Embedding client for SkillStore / ChromaVectorStore.

    Uses ``LlmClient.embed()`` when LLM is enabled and an API key
    (``LLM_EMBEDDING_API_KEY`` or ``LLM_API_KEY``) is configured; falls back
    smoothly to deterministic ``embed_text_dense()`` when offline or when
    API key / URL is unset.
    """

    def __init__(self, *, llm_client: Any | None = None, dims: int = 256) -> None:
        self._llm_client = llm_client
        self._dims = int(dims)

    def _has_remote_credentials(self) -> bool:
        if config.is_llm_disabled():
            return False
        s = config.get_settings()
        api_key = (
            (getattr(s, "llm_embedding_api_key", "") or "").strip()
            or (getattr(s, "llm_api_key", "") or "").strip()
        )
        if not api_key:
            return False
        embedding_url = (getattr(s, "llm_embedding_base_url", "") or "").strip()
        base_url = (getattr(s, "llm_base_url", "") or "").strip()
        return bool(embedding_url or base_url)

    async def embed(self, text: str) -> list[float]:
        """Generate an embedding vector for ``text``."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text 不能为空")

        if self._llm_client is not None:
            try:
                return await self._llm_client.embed(text, stage="skill_embedding")
            except Exception as exc:  # noqa: BLE001 - fallback when remote fails
                logger.warning("Injected LLM embed failed, falling back to dense hash embedding: %s", exc)
                return embed_text_dense(text, dims=self._dims)

        if self._has_remote_credentials():
            try:
                client = LlmClient()
                return await client.embed(text, stage="skill_embedding")
            except Exception as exc:  # noqa: BLE001 - fallback when offline or upstream fails
                logger.warning("Remote embedding failed, falling back to dense hash embedding: %s", exc)

        return embed_text_dense(text, dims=self._dims)


__all__ = ["SkillEmbeddingClient"]
