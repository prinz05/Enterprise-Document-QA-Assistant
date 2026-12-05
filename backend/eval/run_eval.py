"""Offline evaluation for the RAG assistant.

Runs every question in a JSONL dataset through the LangGraph agent and records:
  * retrieval hit rate   - did a passage from an expected source survive grading?
  * citation precision   - share of cited passages that come from an expected source
  * keyword recall       - share of must-include facts present in the answer
  * abstention accuracy  - out-of-scope questions answered with "not found" and no citations
  * LLM-judge scores     - faithfulness and correctness (1-5)
  * latency, tokens and cost per question

Results go to eval/results/<label>.json so prompt / retrieval changes can be compared:

    python -m eval.run_eval --label baseline
    python -m eval.run_eval --label k4 --k 4 --compare baseline

When Langfuse is configured, each question is traced and the scores are attached to its trace.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.config import Settings, get_settings
from app.observability import build_run_config, configure_langfuse, flush_langfuse, summarize_usage
from app.rag.graph import NO_ANSWER, RAGAgent
from app.rag.llm import get_chat_model, get_embeddings, get_grader_model
from app.rag.loader import chunk_pages, extract_pages
from app.rag.prompts import JUDGE_SYSTEM, PROMPT_VERSION
from app.rag.vectorstore import VectorIndex

ROOT = Path(__file__).resolve().parent
DEFAULT_DATASET = ROOT / "dataset.jsonl"
DEFAULT_DOCS = ROOT.parent.parent / "sample_docs"
RESULTS_DIR = ROOT / "results"

METRICS = [
    "retrieval_hit_rate",
    "citation_precision",
    "keyword_recall",
    "abstention_accuracy",
    "judge_faithfulness",
    "judge_correctness",
    "latency_p50_ms",
    "latency_p95_ms",
    "avg_cost_usd",
    "avg_total_tokens",
]


def load_dataset(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


async def ingest_folder(index: VectorIndex, settings: Settings, folder: Path) -> int:
    total = 0
    for path in sorted(folder.iterdir()):
        if path.is_file():
            pages = extract_pages(path.name, path.read_bytes())
            chunks = chunk_pages(
                pages,
                document_id=path.stem,
                source=path.name,
                chunk_size=settings.chunk_size,
                chunk_overlap=settings.chunk_overlap,
            )
            total += await index.add_documents(chunks)
    return total


async def judge(grader, question: str, answer: str, context: str, reference: str) -> dict:
    msg = await grader.ainvoke(
        [
            SystemMessage(JUDGE_SYSTEM),
            HumanMessage(
                f"Question: {question}\n\nContext:\n{context}\n\n"
                f"Reference answer: {reference}\n\nAnswer to grade: {answer}"
            ),
        ]
    )
    text = msg.content if isinstance(msg.content, str) else "".join(
        b.get("text", "") for b in msg.content if isinstance(b, dict)
    )
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        data = json.loads(text[start:end])
        return {
            "faithfulness": int(data["faithfulness"]),
            "correctness": int(data["correctness"]),
            "reason": data.get("reason", ""),
        }
    except (ValueError, KeyError):
        return {"faithfulness": None, "correctness": None, "reason": f"unparseable judge output: {text[:200]}"}


def score_langfuse(handler, scores: dict) -> None:
    trace_id = getattr(handler, "last_trace_id", None) if handler else None
    if not trace_id:
        return
    try:
        from langfuse import get_client

        client = get_client()
        for name, value in scores.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                client.create_score(trace_id=trace_id, name=name, value=float(value))
    except Exception as exc:
        print(f"  (langfuse scoring skipped: {exc})", file=sys.stderr)


async def evaluate(args: argparse.Namespace) -> dict:
    overrides = {}
    if args.k:
        overrides["retrieval_k"] = args.k
    if args.chunk_size:
        overrides["chunk_size"] = args.chunk_size
    if args.qdrant_url:
        overrides["qdrant_url"] = args.qdrant_url
    else:
        overrides["qdrant_url"] = ":memory:"
        overrides["qdrant_collection"] = "eval"
    settings = get_settings().model_copy(update=overrides)
    configure_langfuse(settings)

    index = VectorIndex(settings, get_embeddings(settings))
    if not args.skip_ingest:
        n = await ingest_folder(index, settings, Path(args.docs))
        print(f"Indexed {n} chunks from {args.docs}")

    grader = get_grader_model(settings)
    agent = RAGAgent(
        index,
        get_chat_model(settings),
        grader,
        k=settings.retrieval_k,
        max_rewrites=settings.max_query_rewrites,
    )

    items = load_dataset(Path(args.dataset))
    rows = []
    for item in items:
        config, usage_cb = build_run_config(
            settings,
            session_id=f"eval-{args.label}",
            tags=["eval", args.label, f"prompt:{PROMPT_VERSION}"],
            metadata={"eval_item": item["id"], "retrieval_k": settings.retrieval_k},
        )
        started = time.perf_counter()
        result = await agent.ainvoke(item["question"], config=config)
        latency_ms = int((time.perf_counter() - started) * 1000)
        usage = summarize_usage(usage_cb, settings)

        answer = result["answer"]
        expected = set(item.get("expected_sources", []))
        kept_sources = {d.metadata.get("source") for d in result.get("relevant", [])}
        cited_sources = [c["source"] for c in result.get("citations", [])]
        context = "\n\n".join(d.page_content for d in result.get("relevant", []))

        row = {
            "id": item["id"],
            "question": item["question"],
            "answer": answer,
            "cited_sources": cited_sources,
            "latency_ms": latency_ms,
            **usage,
        }
        if expected:
            row["retrieval_hit"] = float(bool(expected & kept_sources))
            row["citation_precision"] = (
                sum(s in expected for s in cited_sources) / len(cited_sources) if cited_sources else 0.0
            )
            must = item.get("must_include", [])
            row["keyword_recall"] = (
                sum(m.lower() in answer.lower() for m in must) / len(must) if must else 1.0
            )
        else:
            row["abstained"] = float(not cited_sources or answer == NO_ANSWER)

        verdict = await judge(grader, item["question"], answer, context, item["reference_answer"])
        row["judge_faithfulness"] = verdict["faithfulness"]
        row["judge_correctness"] = verdict["correctness"]
        row["judge_reason"] = verdict["reason"]

        handler = next((cb for cb in config["callbacks"] if cb is not usage_cb), None)
        score_langfuse(handler, {k: row.get(k) for k in (
            "retrieval_hit", "citation_precision", "keyword_recall", "abstained",
            "judge_faithfulness", "judge_correctness",
        )})
        rows.append(row)
        print(
            f"  {item['id']:<20} {latency_ms:>6} ms  "
            f"faith={row['judge_faithfulness']} correct={row['judge_correctness']}"
        )

    flush_langfuse(settings)
    summary = summarize(rows)
    report = {
        "label": args.label,
        "prompt_version": PROMPT_VERSION,
        "model": settings.bedrock_chat_model_id,
        "llm_provider": settings.llm_provider,
        "config": {
            "retrieval_k": settings.retrieval_k,
            "chunk_size": settings.chunk_size,
            "chunk_overlap": settings.chunk_overlap,
            "max_query_rewrites": settings.max_query_rewrites,
        },
        "summary": summary,
        "results": rows,
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{args.label}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved {out}")
    return report


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(statistics.mean(values), 4) if values else None


def summarize(rows: list[dict]) -> dict:
    latencies = sorted(r["latency_ms"] for r in rows)
    p95_index = max(0, round(0.95 * len(latencies)) - 1)
    return {
        "n": len(rows),
        "retrieval_hit_rate": _mean(r.get("retrieval_hit") for r in rows),
        "citation_precision": _mean(r.get("citation_precision") for r in rows),
        "keyword_recall": _mean(r.get("keyword_recall") for r in rows),
        "abstention_accuracy": _mean(r.get("abstained") for r in rows),
        "judge_faithfulness": _mean(r.get("judge_faithfulness") for r in rows),
        "judge_correctness": _mean(r.get("judge_correctness") for r in rows),
        "latency_p50_ms": statistics.median(latencies) if latencies else None,
        "latency_p95_ms": latencies[p95_index] if latencies else None,
        "avg_cost_usd": _mean(r["cost_usd"] for r in rows),
        "avg_total_tokens": _mean(r["input_tokens"] + r["output_tokens"] for r in rows),
    }


def print_summary(report: dict, baseline: dict | None = None) -> None:
    print(f"\n{'metric':<22}{report['label']:>14}" + (f"{baseline['label']:>14}{'delta':>12}" if baseline else ""))
    for metric in METRICS:
        value = report["summary"].get(metric)
        line = f"{metric:<22}{_fmt(value):>14}"
        if baseline:
            base = baseline["summary"].get(metric)
            delta = value - base if value is not None and base is not None else None
            line += f"{_fmt(base):>14}{_fmt(delta, signed=True):>12}"
        print(line)


def _fmt(value, signed: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value:+.4g}" if signed else f"{value:.4g}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--label", default="baseline", help="name for this run (results/<label>.json)")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--docs", default=str(DEFAULT_DOCS), help="folder of documents to index")
    parser.add_argument("--k", type=int, help="override retrieval_k")
    parser.add_argument("--chunk-size", type=int, help="override chunk_size")
    parser.add_argument("--qdrant-url", help="use an existing Qdrant instead of an in-memory one")
    parser.add_argument("--skip-ingest", action="store_true", help="don't index --docs (use with --qdrant-url)")
    parser.add_argument("--compare", help="label of a previous run to compare against")
    args = parser.parse_args()

    report = asyncio.run(evaluate(args))
    baseline = None
    if args.compare:
        path = RESULTS_DIR / f"{args.compare}.json"
        if path.exists():
            baseline = json.loads(path.read_text(encoding="utf-8"))
        else:
            print(f"No results found for '{args.compare}'", file=sys.stderr)
    print_summary(report, baseline)


if __name__ == "__main__":
    main()
