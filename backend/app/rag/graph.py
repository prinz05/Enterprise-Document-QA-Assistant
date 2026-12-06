"""Multi-step RAG agent built with LangGraph.

    contextualize -> retrieve -> [rerank] -> grade --(relevant)--> generate -> END
                        ^                      |
                        |        (nothing relevant, rewrites left)
                        +------- rewrite <-----+

* contextualize: turns a follow-up into a standalone query using chat history.
* retrieve:      hybrid (vector + keyword) search on Qdrant, limited to documents the user may see.
* rerank:        optional; re-orders a larger candidate set and keeps the best k.
* grade:         LLM keeps only passages that help answer the question.
* rewrite:       if nothing relevant came back, reformulate the query and retry.
* generate:      answers from the kept passages with numbered citations.
"""

import re
from collections.abc import AsyncIterator
from typing import TypedDict

from langchain_core.documents import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from app.rag import prompts
from app.rag.rerank import Reranker
from app.rag.vectorstore import VectorIndex

NO_ANSWER = (
    "I couldn't find information about this in the indexed documents. "
    "Try rephrasing the question or uploading the document that covers it."
)


class RAGState(TypedDict, total=False):
    question: str
    history: list[BaseMessage]
    user_id: str | None  # restricts retrieval to the user's own and shared documents
    query: str
    documents: list[Document]
    relevant: list[Document]
    rewrites: int
    answer: str
    citations: list[dict]


def _text(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content.strip()
    # Bedrock Converse may return a list of content blocks; keep the text ones.
    parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return "".join(parts).strip()


def _format_history(history: list[BaseMessage]) -> str:
    lines = []
    for m in history:
        role = "User" if isinstance(m, HumanMessage) else "Assistant"
        lines.append(f"{role}: {_text(m)[:1500]}")
    return "\n".join(lines)


def build_citations(answer: str, docs: list[Document]) -> list[dict]:
    """Return the passages actually cited in the answer (by [n] markers)."""
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", answer)})
    citations = []
    for n in cited:
        if 1 <= n <= len(docs):
            meta = docs[n - 1].metadata
            citations.append(
                {
                    "index": n,
                    "document_id": meta.get("document_id"),
                    "source": meta.get("source", "unknown"),
                    "page": meta.get("page"),
                    "chunk_index": meta.get("chunk_index"),
                    "score": meta.get("score"),
                    "snippet": docs[n - 1].page_content[:500],
                }
            )
    return citations


class RAGAgent:
    def __init__(
        self,
        index: VectorIndex,
        llm: BaseChatModel,
        grader: BaseChatModel,
        *,
        k: int = 6,
        max_rewrites: int = 1,
        reranker: Reranker | None = None,
        rerank_candidates: int = 20,
        skip_grading_rerank_score: float | None = None,
    ):
        self.index = index
        self.llm = llm
        self.grader = grader
        self.k = k
        self.max_rewrites = max_rewrites
        self.reranker = reranker
        self.rerank_candidates = max(rerank_candidates, k)
        self.skip_grading_rerank_score = skip_grading_rerank_score
        self.graph = self._build()

    # ---- nodes ---------------------------------------------------------
    async def contextualize(self, state: RAGState) -> RAGState:
        history = state.get("history") or []
        if not history:
            return {"query": state["question"], "rewrites": 0}
        msg = await self.grader.ainvoke(
            [
                SystemMessage(prompts.CONTEXTUALIZE_SYSTEM),
                HumanMessage(
                    f"Conversation history:\n{_format_history(history)}\n\nQuestion: {state['question']}"
                ),
            ],
            config={"run_name": "contextualize"},
        )
        return {"query": _text(msg) or state["question"], "rewrites": 0}

    async def retrieve(self, state: RAGState) -> RAGState:
        k = self.rerank_candidates if self.reranker else self.k
        docs = await self.index.search(state["query"], k=k, user_id=state.get("user_id"))
        return {"documents": docs}

    async def rerank(self, state: RAGState) -> RAGState:
        if self.reranker is None:  # the node is only wired in when a reranker exists
            return {}
        docs = await self.reranker.rerank(state["query"], state.get("documents") or [], self.k)
        return {"documents": docs}

    async def grade(self, state: RAGState) -> RAGState:
        docs = state.get("documents") or []
        if not docs:
            return {"relevant": []}
        # A confident reranker makes the LLM relevance check redundant: keep what it scored highly.
        threshold = self.skip_grading_rerank_score
        if self.reranker and threshold is not None:
            confident = [d for d in docs if d.metadata.get("rerank_score", 0.0) >= threshold]
            if confident:
                return {"relevant": confident}
        msg = await self.grader.ainvoke(
            [
                SystemMessage(prompts.RELEVANCE_SYSTEM),
                HumanMessage(f"Question: {state['question']}\n\n{prompts.format_passages(docs)}"),
            ],
            config={"run_name": "grade_relevance"},
        )
        reply = _text(msg)
        if reply.upper().startswith("NONE"):
            return {"relevant": []}
        keep = {int(n) for n in re.findall(r"\d+", reply)}
        # A reply with no valid passage numbers means "nothing relevant": better to rewrite the query or
        # abstain than to answer from passages the grader did not vouch for.
        return {"relevant": [d for i, d in enumerate(docs, start=1) if i in keep]}

    async def rewrite(self, state: RAGState) -> RAGState:
        msg = await self.grader.ainvoke(
            [
                SystemMessage(prompts.REWRITE_SYSTEM),
                HumanMessage(f"Original question: {state['question']}\nQuestion: {state['query']}"),
            ],
            config={"run_name": "rewrite_query"},
        )
        return {"query": _text(msg) or state["query"], "rewrites": state.get("rewrites", 0) + 1}

    async def generate(self, state: RAGState) -> RAGState:
        docs = state.get("relevant") or []
        if not docs:
            return {"answer": NO_ANSWER, "citations": []}
        # Note: the answer is generated for the user's original question; ``query`` (possibly rewritten)
        # only steers retrieval, so the reply addresses what the user actually asked.
        msg = await self.llm.ainvoke(
            [
                SystemMessage(prompts.ANSWER_SYSTEM),
                *(state.get("history") or []),
                HumanMessage(
                    f"Source passages:\n\n{prompts.format_passages(docs)}\n\n"
                    f"Question: {state['question']}"
                ),
            ],
            config={"run_name": "generate_answer"},
        )
        answer = _text(msg)
        return {"answer": answer, "citations": build_citations(answer, docs)}

    # ---- routing -------------------------------------------------------
    def route_after_grade(self, state: RAGState) -> str:
        if state.get("relevant"):
            return "generate"
        if state.get("rewrites", 0) < self.max_rewrites:
            return "rewrite"
        return "generate"

    def _build(self):
        g = StateGraph(RAGState)
        g.add_node("contextualize", self.contextualize)
        g.add_node("retrieve", self.retrieve)
        g.add_node("grade", self.grade)
        g.add_node("rewrite", self.rewrite)
        g.add_node("generate", self.generate)
        g.add_edge(START, "contextualize")
        g.add_edge("contextualize", "retrieve")
        if self.reranker:
            g.add_node("rerank", self.rerank)
            g.add_edge("retrieve", "rerank")
            g.add_edge("rerank", "grade")
        else:
            g.add_edge("retrieve", "grade")
        g.add_conditional_edges("grade", self.route_after_grade, {"generate": "generate", "rewrite": "rewrite"})
        g.add_edge("rewrite", "retrieve")
        g.add_edge("generate", END)
        return g.compile()

    async def ainvoke(
        self,
        question: str,
        history: list[BaseMessage] | None = None,
        config: dict | None = None,
        user_id: str | None = None,
    ) -> RAGState:
        state = {"question": question, "history": history or [], "user_id": user_id}
        return await self.graph.ainvoke(state, config=config)


    def astream_events(
        self,
        question: str,
        history: list[BaseMessage] | None = None,
        config: dict | None = None,
        user_id: str | None = None,
    ) -> AsyncIterator[dict]:
        """Stream LangGraph events: node starts, LLM token chunks and the final state."""
        state = {"question": question, "history": history or [], "user_id": user_id}
        return self.graph.astream_events(state, config=config, version="v2")

def history_to_messages(rows: list[tuple[str, str]]) -> list[BaseMessage]:
    return [HumanMessage(c) if role == "user" else AIMessage(c) for role, c in rows]
