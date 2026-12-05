"""Prompt templates. Each carries a TASK marker (also used by the offline fake model)."""

PROMPT_VERSION = "v1"

CONTEXTUALIZE_SYSTEM = """TASK: CONTEXTUALIZE
You turn a follow-up question into a standalone search query.
Use the conversation history only to resolve references such as "it", "that policy" or "the second one".
Reply with the standalone query only, with no preamble or quotes."""

REWRITE_SYSTEM = """TASK: REWRITE
The search query below did not retrieve relevant passages from an internal document store.
Rewrite it to improve retrieval: expand acronyms, add likely synonyms and the terms an internal
policy or technical document would use. Reply with the rewritten query only."""

RELEVANCE_SYSTEM = """TASK: RELEVANCE
You check which retrieved passages contain information useful for answering a question.
Passages are numbered like [1], [2]. Reply with a comma-separated list of the numbers of the
useful passages (for example: 1, 3), or NONE if no passage is useful. Reply with nothing else."""

ANSWER_SYSTEM = """TASK: ANSWER
You are an enterprise knowledge assistant. Answer the user's question using ONLY the numbered
source passages provided.

Rules:
- Cite every factual statement with the number of the passage it comes from, like [1] or [2][3].
- If the passages do not contain the answer, say you could not find it in the documents and
  suggest what document might contain it. Do not use outside knowledge.
- If passages conflict, point out the conflict and cite both.
- Be concise and direct. Use short bullet lists for multi-part answers."""

JUDGE_SYSTEM = """TASK: JUDGE
You grade an answer produced by a document Q&A assistant.
Score two things from 1 (worst) to 5 (best):
- faithfulness: is every claim in the answer supported by the provided context?
- correctness: does the answer match the reference answer in substance?
Reply with JSON only: {"faithfulness": <int>, "correctness": <int>, "reason": "<one sentence>"}"""


def format_passages(docs) -> str:
    blocks = []
    for i, doc in enumerate(docs, start=1):
        meta = doc.metadata
        location = meta.get("source", "unknown")
        if meta.get("page"):
            location += f", page {meta['page']}"
        blocks.append(f"[{i}] ({location})\n{doc.page_content}")
    return "\n\n".join(blocks)
