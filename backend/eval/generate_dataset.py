"""Draft evaluation questions from your own documents, for human review.

Samples passages from a folder of documents and asks the model to write one question per passage,
with a reference answer and the key facts an answer must contain. The output is a JSONL file in the
same format as dataset.jsonl, with "reviewed": false on every item.

Generated questions are a starting point, not ground truth: read each one, fix or delete it, set
"reviewed": true, then merge the file into your dataset. run_eval.py skips unreviewed items unless
you pass --include-unreviewed.

    python -m eval.generate_dataset --docs /path/to/your/docs --n 40 --out eval/generated.jsonl
"""

import argparse
import asyncio
import json
import random
import sys
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.config import get_settings
from app.rag.llm import get_grader_model
from app.rag.loader import SUPPORTED_EXTENSIONS, chunk_pages, extract_pages

GENERATE_SYSTEM = """TASK: GENERATE_EVAL
You write evaluation questions for an internal document Q&A assistant.
Given one passage from a company document, write a question an employee might realistically ask
whose answer is fully contained in the passage. Prefer questions about specific rules, numbers,
deadlines, approvals or identifiers. Do not mention "the passage" or "the document" in the question.

Reply with JSON only:
{"question": "...",
 "reference_answer": "<one or two sentences>",
 "must_include": ["<short exact phrase from the passage>", ...]}
"must_include" holds 1-2 short phrases (numbers, names, identifiers) that a correct answer must contain,
copied exactly from the passage. If the passage has no answerable content, reply {"skip": true}."""


def load_chunks(folder: Path, chunk_size: int, chunk_overlap: int, min_chars: int = 200):
    chunks = []
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
            pages = extract_pages(path.name, path.read_bytes())
            chunks += chunk_pages(
                pages, document_id=path.stem, source=path.name, chunk_size=chunk_size, chunk_overlap=chunk_overlap
            )
    return [c for c in chunks if len(c.page_content) >= min_chars]


def parse_reply(text: str) -> dict | None:
    try:
        data = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except ValueError:
        return None
    if data.get("skip") or not data.get("question") or not data.get("reference_answer"):
        return None
    return data


async def generate(args: argparse.Namespace) -> int:
    settings = get_settings()
    if settings.llm_provider == "fake":
        print("Question generation needs a real model: set LLM_PROVIDER=bedrock.", file=sys.stderr)
        return 1

    chunks = load_chunks(Path(args.docs), settings.chunk_size, settings.chunk_overlap)
    if not chunks:
        print(f"No usable text found in {args.docs}", file=sys.stderr)
        return 1
    random.Random(args.seed).shuffle(chunks)
    model = get_grader_model(settings)
    semaphore = asyncio.Semaphore(args.concurrency)

    async def one(i: int, chunk) -> dict | None:
        async with semaphore:
            msg = await model.ainvoke(
                [
                    SystemMessage(GENERATE_SYSTEM),
                    HumanMessage(f"Passage from {chunk.metadata['source']}:\n\n{chunk.page_content}"),
                ]
            )
        text = (
            msg.content
            if isinstance(msg.content, str)
            else "".join(b.get("text", "") for b in msg.content if isinstance(b, dict))
        )
        data = parse_reply(text)
        if data is None:
            return None
        # Keep only must-include phrases that really occur in the passage.
        must = [m for m in data.get("must_include", []) if m and m.lower() in chunk.page_content.lower()]
        return {
            "id": f"gen-{i:03d}",
            "category": "generated",
            "question": data["question"].strip(),
            "expected_sources": [chunk.metadata["source"]],
            "reference_answer": data["reference_answer"].strip(),
            "must_include": must,
            "source_passage": chunk.page_content,
            "reviewed": False,
        }

    results = await asyncio.gather(*(one(i, c) for i, c in enumerate(chunks[: args.n])))
    items = [r for r in results if r]
    out = Path(args.out)
    out.write_text("".join(json.dumps(item) + "\n" for item in items), encoding="utf-8")
    print(f"Wrote {len(items)} draft questions to {out} ({args.n - len(items)} passages skipped).")
    print('Review them, set "reviewed": true on the ones you keep, then add them to your dataset.')
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--docs", required=True, help="folder with your documents (PDF, DOCX, MD, TXT)")
    parser.add_argument("--n", type=int, default=40, help="number of passages to sample")
    parser.add_argument("--out", default="eval/generated.jsonl")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--concurrency", type=int, default=4)
    sys.exit(asyncio.run(generate(parser.parse_args())))


if __name__ == "__main__":
    main()
