"""Qdrant-backed vector index with hybrid (dense + keyword) search and per-user access filtering."""

import logging
import uuid
from collections import Counter

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_qdrant import QdrantVectorStore, RetrievalMode, SparseEmbeddings
from langchain_qdrant.sparse_embeddings import SparseVector
from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from app.config import Settings
from app.rag.text import stable_hash, tokens

logger = logging.getLogger(__name__)

SPARSE_VECTOR_NAME = "keywords"
_SPARSE_BUCKETS = 2**31 - 1


class BM25SparseEmbeddings(SparseEmbeddings):
    """Keyword vectors for BM25-style search, computed locally (no model download).

    Documents get a saturated term frequency per hashed word; queries get weight 1 per word.
    The collection's IDF modifier makes Qdrant weight rare words (like policy numbers) higher,
    which together gives BM25 scoring.
    """

    def __init__(self, k1: float = 1.2):
        self.k1 = k1

    def _vector(self, weights: dict[str, float]) -> SparseVector:
        merged: dict[int, float] = {}
        for word, weight in weights.items():
            idx = stable_hash(word, _SPARSE_BUCKETS)
            merged[idx] = merged.get(idx, 0.0) + weight
        return SparseVector(indices=list(merged), values=list(merged.values()))

    def embed_documents(self, texts: list[str]) -> list[SparseVector]:
        vectors = []
        for text in texts:
            tf = Counter(tokens(text))
            vectors.append(self._vector({w: n * (self.k1 + 1) / (n + self.k1) for w, n in tf.items()}))
        return vectors

    def embed_query(self, text: str) -> SparseVector:
        return self._vector(dict.fromkeys(tokens(text), 1.0))


def access_filter(user_id: str | None) -> qm.Filter | None:
    """Chunks the user may see: their own documents plus shared ones. None = no restriction."""
    if user_id is None:
        return None
    return qm.Filter(
        should=[
            qm.FieldCondition(key="metadata.owner_id", match=qm.MatchValue(value=user_id)),
            qm.FieldCondition(key="metadata.visibility", match=qm.MatchValue(value="shared")),
        ]
    )


def _document_filter(document_id: str) -> qm.FilterSelector:
    return qm.FilterSelector(
        filter=qm.Filter(
            must=[qm.FieldCondition(key="metadata.document_id", match=qm.MatchValue(value=document_id))]
        )
    )


class VectorIndex:
    def __init__(self, settings: Settings, embeddings: Embeddings):
        if settings.qdrant_url in ("", ":memory:"):
            self.client = QdrantClient(location=":memory:")
        else:
            self.client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key)
        self.collection = settings.qdrant_collection
        if not self.client.collection_exists(self.collection):
            self._create_collection(settings.embedding_dim)

        mode = RetrievalMode.HYBRID if settings.retrieval_mode == "hybrid" else RetrievalMode.DENSE
        if mode == RetrievalMode.HYBRID and not self._has_sparse_vectors():
            logger.warning(
                "Collection '%s' was created without keyword vectors; using dense search. "
                "Recreate the collection and re-upload documents to enable hybrid search.",
                self.collection,
            )
            mode = RetrievalMode.DENSE
        self.retrieval_mode = mode
        # Keyword vectors are always written when the collection supports them,
        # so switching RETRIEVAL_MODE later needs no re-indexing.
        sparse = BM25SparseEmbeddings() if self._has_sparse_vectors() else None
        self.store = QdrantVectorStore(
            client=self.client,
            collection_name=self.collection,
            embedding=embeddings,
            retrieval_mode=mode,
            sparse_embedding=sparse,
            sparse_vector_name=SPARSE_VECTOR_NAME,
        )
        if mode == RetrievalMode.DENSE and sparse is not None:
            # QdrantVectorStore only writes sparse vectors in hybrid/sparse mode; keep them populated.
            self._writer = QdrantVectorStore(
                client=self.client,
                collection_name=self.collection,
                embedding=embeddings,
                retrieval_mode=RetrievalMode.HYBRID,
                sparse_embedding=sparse,
                sparse_vector_name=SPARSE_VECTOR_NAME,
            )
        else:
            self._writer = self.store

    def _create_collection(self, dim: int) -> None:
        self.client.create_collection(
            collection_name=self.collection,
            vectors_config=qm.VectorParams(size=dim, distance=qm.Distance.COSINE),
            sparse_vectors_config={SPARSE_VECTOR_NAME: qm.SparseVectorParams(modifier=qm.Modifier.IDF)},
        )
        if self.client.init_options.get("location") != ":memory:":
            for field in ("metadata.document_id", "metadata.owner_id", "metadata.visibility"):
                self.client.create_payload_index(
                    collection_name=self.collection,
                    field_name=field,
                    field_schema=qm.PayloadSchemaType.KEYWORD,
                )

    def _has_sparse_vectors(self) -> bool:
        info = self.client.get_collection(self.collection)
        return SPARSE_VECTOR_NAME in (info.config.params.sparse_vectors or {})

    async def add_documents(self, docs: list[Document]) -> int:
        if not docs:
            return 0
        ids = [str(uuid.uuid4()) for _ in docs]
        await self._writer.aadd_documents(docs, ids=ids)
        return len(ids)

    async def search(self, query: str, k: int, user_id: str | None = None) -> list[Document]:
        results = await self.store.asimilarity_search_with_score(query, k=k, filter=access_filter(user_id))
        docs = []
        for doc, score in results:
            doc.metadata["score"] = round(float(score), 4)
            docs.append(doc)
        return docs

    def set_visibility(self, document_id: str, visibility: str) -> None:
        self.client.set_payload(
            collection_name=self.collection,
            payload={"visibility": visibility},
            key="metadata",
            points=_document_filter(document_id),
        )

    def delete_document(self, document_id: str) -> None:
        self.client.delete(collection_name=self.collection, points_selector=_document_filter(document_id))
