"""Retrieval pieces: chunking, citations, hybrid search and reranking."""

import asyncio

from langchain_core.documents import Document

from app.config import Settings
from app.rag.graph import RAGAgent, build_citations
from app.rag.llm import HashingEmbeddings, OfflineChatModel
from app.rag.loader import chunk_pages, extract_pages
from app.rag.rerank import LexicalReranker, get_reranker
from app.rag.text import tokens
from app.rag.vectorstore import BM25SparseEmbeddings, VectorIndex
from tests.conftest import SAMPLE_DOCS


def index_with(docs: list[Document], **settings) -> VectorIndex:
    s = Settings(_env_file=None, qdrant_url=":memory:", embedding_dim=64, **settings)
    index = VectorIndex(s, HashingEmbeddings(64))
    asyncio.run(index.add_documents(docs))
    return index


def doc(text: str, doc_id: str, owner: str = "u1", visibility: str = "private") -> Document:
    return Document(
        page_content=text,
        metadata={"document_id": doc_id, "owner_id": owner, "visibility": visibility, "source": f"{doc_id}.md"},
    )


def test_chunking_keeps_metadata():
    pages = extract_pages("handbook.md", (SAMPLE_DOCS / "employee_handbook.md").read_bytes())
    chunks = chunk_pages(
        pages,
        document_id="d1",
        source="handbook.md",
        chunk_size=300,
        chunk_overlap=50,
        extra_metadata={"owner_id": "u1", "visibility": "shared"},
    )
    assert len(chunks) > 3
    assert all(c.metadata["document_id"] == "d1" and c.metadata["visibility"] == "shared" for c in chunks)
    assert [c.metadata["chunk_index"] for c in chunks] == list(range(len(chunks)))


def test_build_citations_ignores_out_of_range_markers():
    docs = [Document(page_content="a", metadata={"source": "x.md"})]
    assert [c["index"] for c in build_citations("Fact [1]. Other [7].", docs)] == [1]


def test_tokens_keep_identifiers_whole():
    assert tokens("Policy POL-SEC-014 covers passwords") == ["policy", "pol-sec-014", "cover", "password"]


def test_sparse_embeddings_merge_repeated_words():
    vec = BM25SparseEmbeddings().embed_documents(["laptop laptop laptop encryption"])[0]
    assert len(vec.indices) == len(set(vec.indices)) == 2
    assert max(vec.values) > min(vec.values)  # repeated word weighs more, but saturates
    assert max(vec.values) < 3


def test_hybrid_search_finds_exact_identifiers_that_dense_search_misses():
    # Many near-identical passages: only the identifier distinguishes the right one.
    docs = [doc(f"Procurement policy section {i} describes vendor approval steps.", f"d{i}") for i in range(30)]
    docs.append(doc("Procurement policy POL-PRC-031 describes vendor approval steps.", "target"))
    hybrid = asyncio.run(index_with(docs).search("POL-PRC-031", k=3, user_id="u1"))
    assert hybrid[0].metadata["document_id"] == "target"


def test_search_respects_access_filter():
    docs = [
        doc("Quarterly revenue report", "mine", owner="u1"),
        doc("Quarterly revenue report", "theirs-private", owner="u2"),
        doc("Quarterly revenue report", "theirs-shared", owner="u2", visibility="shared"),
    ]
    index = index_with(docs)
    seen = {d.metadata["document_id"] for d in asyncio.run(index.search("revenue report", k=10, user_id="u1"))}
    assert seen == {"mine", "theirs-shared"}
    everything = {d.metadata["document_id"] for d in asyncio.run(index.search("revenue report", k=10))}
    assert everything == {"mine", "theirs-private", "theirs-shared"}


def test_dense_mode_still_works():
    index = index_with([doc("Laptops must use disk encryption", "a")], retrieval_mode="dense")
    assert index.retrieval_mode.value == "dense"
    assert asyncio.run(index.search("disk encryption", k=1, user_id="u1"))[0].metadata["document_id"] == "a"


def test_lexical_reranker_orders_by_overlap_and_truncates():
    docs = [doc("Unrelated text about lunch", "a"), doc("Password length is 14 characters", "b"), doc("Passwords", "c")]
    reranked = asyncio.run(LexicalReranker().rerank("minimum password length", docs, top_n=2))
    assert [d.metadata["document_id"] for d in reranked] == ["b", "c"]
    assert reranked[0].metadata["rerank_score"] > reranked[1].metadata["rerank_score"]


def test_get_reranker_validates_config():
    assert get_reranker(Settings(_env_file=None, rerank_provider="none")) is None
    try:
        get_reranker(Settings(_env_file=None, rerank_provider="bedrock"))
    except ValueError as exc:
        assert "BEDROCK_RERANK_MODEL_ARN" in str(exc)
    else:
        raise AssertionError("expected a ValueError")


def test_agent_reranks_a_larger_candidate_set():
    docs = [doc(f"Filler passage number {i} about office plants.", f"f{i}") for i in range(10)]
    docs.append(doc("Hardware security keys are required for administrators.", "target"))
    index = index_with(docs)
    seen_k = []
    original = index.search

    async def spy(query, k, user_id=None):
        seen_k.append(k)
        return await original(query, k, user_id)

    index.search = spy
    agent = RAGAgent(
        index, OfflineChatModel(), OfflineChatModel(), k=2, reranker=LexicalReranker(), rerank_candidates=8
    )
    result = asyncio.run(agent.ainvoke("Are security keys required for administrators?", user_id="u1"))
    assert seen_k[0] == 8  # retrieved candidates, then reranked down to k
    assert len(result["documents"]) <= 2
    assert result["documents"][0].metadata["document_id"] == "target"
    assert "rerank" in agent.graph.get_graph().nodes
