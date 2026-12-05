"""Factories for chat models and embeddings (AWS Bedrock, or offline fakes)."""

import re
from typing import Any

from langchain_core.embeddings import DeterministicFakeEmbedding, Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.chat_models import SimpleChatModel
from langchain_core.messages import BaseMessage

from app.config import Settings


class OfflineChatModel(SimpleChatModel):
    """Deterministic stand-in for Bedrock used in tests and offline development.

    It recognises the task markers used in prompts.py so that every node of the
    LangGraph workflow gets a well-formed response.
    """

    @property
    def _llm_type(self) -> str:
        return "offline-fake"

    def _call(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any) -> str:
        system = str(messages[0].content) if messages else ""
        last = str(messages[-1].content) if messages else ""
        if "TASK: RELEVANCE" in system:
            numbers = re.findall(r"^\[(\d+)\]", last, flags=re.MULTILINE)
            return ", ".join(numbers) if numbers else "NONE"
        if "TASK: REWRITE" in system or "TASK: CONTEXTUALIZE" in system:
            match = re.search(r"Question:\s*(.+)", last)
            return match.group(1).strip() if match else last
        if "TASK: JUDGE" in system:
            return '{"faithfulness": 5, "correctness": 5, "reason": "offline judge"}'
        first_source = re.search(r"^\[(\d+)\][^\n]*\n(.+)", last, flags=re.MULTILINE)
        if first_source:
            return f"{first_source.group(2).strip()[:300]} [{first_source.group(1)}]"
        return "I could not find this in the provided documents."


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


def get_embeddings(settings: Settings) -> Embeddings:
    if settings.llm_provider == "fake":
        return DeterministicFakeEmbedding(size=settings.embedding_dim)

    from langchain_aws import BedrockEmbeddings

    return BedrockEmbeddings(
        model_id=settings.bedrock_embedding_model_id,
        region_name=settings.aws_region,
    )
