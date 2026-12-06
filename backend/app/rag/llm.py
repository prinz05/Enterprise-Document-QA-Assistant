"""Factories for chat models and embeddings (AWS Bedrock, or offline fakes)."""

import math
import re
from collections import OrderedDict
from collections.abc import Iterator
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.chat_models import SimpleChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGenerationChunk

from app.config import Settings
from app.rag.text import overlap as _overlap
from app.rag.text import stable_hash
from app.rag.text import tokens as _tokens

# ---- offline mode ------------------------------------------------------
# Lightweight lexical stand-ins so the whole pipeline (and the UI) can run without
# AWS: retrieval and answers are keyword-based, not semantic. Never use for real results.

_PASSAGE = re.compile(r"^\[(\d+)\] \([^\n]*\)\n(.*?)(?=^\[\d+\] \(|\Z)", re.MULTILINE | re.DOTALL)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n{2,}")
_LINE_WRAP = re.compile(r"(?<!\n)\n(?!\n)")  # a single newline inside a paragraph


class HashingEmbeddings(Embeddings):
    """Bag-of-words hashed into a fixed-size, L2-normalised vector."""

    def __init__(self, size: int):
        self.size = size

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.size
        for w in _tokens(text):
            vec[stable_hash(w, self.size)] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class OfflineChatModel(SimpleChatModel):
    """Deterministic stand-in for Bedrock used in tests and offline demos.

    It recognises the task markers used in prompts.py so that every node of the
    LangGraph workflow gets a well-formed response, using simple keyword overlap.
    """

    relevance_threshold: float = 0.3

    @property
    def _llm_type(self) -> str:
        return "offline-fake"

    def _call(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any) -> str:
        system = str(messages[0].content) if messages else ""
        last = str(messages[-1].content) if messages else ""
        # The current question is the last "Question:" line (earlier ones may sit in history).
        questions = re.findall(r"Question:\s*(.+)", last)
        question = questions[-1].strip() if questions else last
        # In the answer prompt the question follows the passages; keep it out of the last passage.
        passage_text = re.sub(r"\n+Question:.*\Z", "", last, flags=re.DOTALL)
        passages = [(int(n), body) for n, body in _PASSAGE.findall(passage_text)]

        if "TASK: REWRITE" in system or "TASK: CONTEXTUALIZE" in system:
            return question
        if "TASK: JUDGE" in system:
            return '{"faithfulness": 5, "correctness": 5, "reason": "offline judge"}'
        if "TASK: RELEVANCE" in system:
            keep = [str(n) for n, body in passages if _overlap(question, body) >= self.relevance_threshold]
            return ", ".join(keep) if keep else "NONE"

        best, best_score = None, 0.0
        for n, body in passages:
            for sentence in _SENTENCE_SPLIT.split(_LINE_WRAP.sub(" ", body)):
                sentence = sentence.strip()
                if not sentence or sentence.startswith("#"):
                    continue
                score = _overlap(question, sentence)
                if score > best_score:
                    best, best_score = (n, sentence), score
        if best is None:
            return "I could not find this in the provided documents."
        return f"{best[1]} [{best[0]}]"

    def _stream(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> Iterator[ChatGenerationChunk]:
        """Stream the reply word by word, like a real model would."""
        for piece in re.findall(r"\S+\s*", self._call(messages, stop, run_manager, **kwargs)):
            chunk = ChatGenerationChunk(message=AIMessageChunk(content=piece))
            if run_manager:
                run_manager.on_llm_new_token(piece, chunk=chunk)
            yield chunk


def get_chat_model(settings: Settings, model_id: str | None = None) -> BaseChatModel:
    if settings.llm_provider == "fake":
        return OfflineChatModel()

    from langchain_aws import ChatBedrockConverse

    return ChatBedrockConverse(
        model=model_id or settings.bedrock_chat_model_id,
        region_name=settings.aws_region,
        max_tokens=settings.max_tokens,
    )


def get_grader_model(settings: Settings) -> BaseChatModel:
    return get_chat_model(settings, settings.grader_model_id)


class CachedQueryEmbeddings(Embeddings):
    """Remembers recent query embeddings so repeated or retried questions don't pay for another call."""

    def __init__(self, inner: Embeddings, max_size: int = 512):
        self.inner = inner
        self.max_size = max_size
        self._cache: OrderedDict[str, list[float]] = OrderedDict()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.inner.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        if text in self._cache:
            self._cache.move_to_end(text)
            return self._cache[text]
        vector = self.inner.embed_query(text)
        self._cache[text] = vector
        if len(self._cache) > self.max_size:
            self._cache.popitem(last=False)
        return vector


def get_embeddings(settings: Settings) -> Embeddings:
    if settings.llm_provider == "fake":
        return HashingEmbeddings(size=settings.embedding_dim)

    from langchain_aws import BedrockEmbeddings

    return CachedQueryEmbeddings(
        BedrockEmbeddings(
            model_id=settings.bedrock_embedding_model_id,
            region_name=settings.aws_region,
        )
    )
