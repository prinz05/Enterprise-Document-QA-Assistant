"""Qdrant-backed vector index."""

import uuid

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from app.config import Settings


class VectorIndex:
    def __init__(self, settings: Settings, embeddings: Embeddings):
        if settings.qdrant_url in ("", ":memory:"):
            self.client = QdrantClient(location=":memory:")
        else:
            self.client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key)
        self.collection = settings.qdrant_collection
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=qm.VectorParams(size=settings.embedding_dim, distance=qm.Distance.COSINE),
            )
            self.client.create_payload_index(
                collection_name=self.collection,
                field_name="metadata.document_id",
                field_schema=qm.PayloadSchemaType.KEYWORD,
            )
        self.store = QdrantVectorStore(
            client=self.client,
            collection_name=self.collection,
            embedding=embeddings,
        )

    async def add_documents(self, docs: list[Document]) -> int:
        if not docs:
            return 0
        ids = [str(uuid.uuid4()) for _ in docs]
        await self.store.aadd_documents(docs, ids=ids)
        return len(ids)

    async def search(self, query: str, k: int) -> list[Document]:
        results = await self.store.asimilarity_search_with_score(query, k=k)
        docs = []
        for doc, score in results:
            doc.metadata["score"] = round(float(score), 4)
            docs.append(doc)
        return docs

    def delete_document(self, document_id: str) -> None:
        self.client.delete(
            collection_name=self.collection,
            points_selector=qm.FilterSelector(
                filter=qm.Filter(
                    must=[qm.FieldCondition(key="metadata.document_id", match=qm.MatchValue(value=document_id))]
                )
            ),
        )
