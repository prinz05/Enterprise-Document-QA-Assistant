"""Rerankers: re-order retrieved passages by relevance before grading and answering.

Retrieval (vector + keyword search) is fast but approximate. A reranker scores each
(query, passage) pair directly, so the best passages reach the model even when they
were not at the top of the search results.
"""

import asyncio
from typing import Protocol

from langchain_core.documents import Document

from app.config import Settings
from app.rag.text import overlap


class Reranker(Protocol):
    async def rerank(self, query: str, docs: list[Document], top_n: int) -> list[Document]: ...


class BedrockReranker:
    """Uses a Bedrock rerank model, e.g. Amazon Rerank or Cohere Rerank."""

    def __init__(self, model_arn: str, region_name: str):
        from langchain_aws.document_compressors.rerank import BedrockRerank

        self._client = BedrockRerank(model_arn=model_arn, region_name=region_name)

    async def rerank(self, query: str, docs: list[Document], top_n: int) -> list[Document]:
        if not docs:
            return []
        results = await asyncio.to_thread(
            self._client.rerank, [d.page_content for d in docs], query, min(top_n, len(docs))
        )
        reranked = []
        for r in results:
            doc = docs[r["index"]]
            doc.metadata["rerank_score"] = round(float(r["relevance_score"]), 4)
            reranked.append(doc)
        return reranked


class LexicalReranker:
    """Offline reranker: orders passages by keyword overlap with the query (stable for ties)."""

    async def rerank(self, query: str, docs: list[Document], top_n: int) -> list[Document]:
        scored = [(overlap(query, d.page_content), i, d) for i, d in enumerate(docs)]
        scored.sort(key=lambda t: (-t[0], t[1]))
        reranked = []
        for score, _, doc in scored[:top_n]:
            doc.metadata["rerank_score"] = round(score, 4)
            reranked.append(doc)
        return reranked


def get_reranker(settings: Settings) -> Reranker | None:
    if settings.rerank_provider == "none":
        return None
    if settings.rerank_provider == "lexical":
        return LexicalReranker()
    if settings.rerank_provider == "bedrock":
        if not settings.bedrock_rerank_model_arn:
            raise ValueError("RERANK_PROVIDER=bedrock requires BEDROCK_RERANK_MODEL_ARN")
        return BedrockReranker(settings.bedrock_rerank_model_arn, settings.aws_region)
    raise ValueError(f"Unknown RERANK_PROVIDER '{settings.rerank_provider}' (use none, bedrock or lexical)")
