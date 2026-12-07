"""The evaluation dataset and tooling."""

import json
from collections import Counter

from eval.generate_dataset import load_chunks, parse_reply
from eval.run_eval import DEFAULT_DATASET, load_dataset, sample_items, summarize
from tests.conftest import SAMPLE_DOCS


def test_dataset_is_consistent_with_the_sample_documents():
    items = load_dataset(DEFAULT_DATASET)
    assert len(items) >= 30
    assert len({i["id"] for i in items}) == len(items), "ids must be unique"
    categories = Counter(i["category"] for i in items)
    assert {"factual", "identifier", "multi_doc", "follow_up", "out_of_scope"} <= set(categories)

    docs = {p.name: p.read_text(encoding="utf-8") for p in SAMPLE_DOCS.iterdir()}
    for item in items:
        assert item["question"] and item["reference_answer"], item["id"]
        for source in item["expected_sources"]:
            assert source in docs, f"{item['id']}: unknown source {source}"
        corpus = " ".join(docs[s] for s in item["expected_sources"]).lower()
        for fact in item["must_include"]:
            assert fact.lower() in corpus, f"{item['id']}: '{fact}' is not in its expected sources"
        if item["category"] == "out_of_scope":
            assert item["expected_sources"] == [] and item["must_include"] == []
        if item["category"] == "multi_doc":
            assert len(item["expected_sources"]) >= 2
        for role, content in item.get("history", []):
            assert role in {"user", "assistant"} and content


def test_unreviewed_items_are_skipped_by_default(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text(
        "\n".join(json.dumps({"id": i, "reviewed": r}) for i, r in [("a", True), ("b", False)])
        + "\n"
        + json.dumps({"id": "c"})
        + "\n",
        encoding="utf-8",
    )
    assert [i["id"] for i in load_dataset(path)] == ["a", "c"]
    assert [i["id"] for i in load_dataset(path, include_unreviewed=True)] == ["a", "b", "c"]


def test_summarize_handles_missing_metrics():
    rows = [
        {"latency_ms": 10, "cost_usd": 0.01, "input_tokens": 5, "output_tokens": 5, "retrieval_hit": 1.0},
        {"latency_ms": 30, "cost_usd": 0.03, "input_tokens": 5, "output_tokens": 15, "abstained": 0.0},
    ]
    s = summarize(rows)
    assert s["n"] == 2 and s["retrieval_hit_rate"] == 1.0 and s["abstention_accuracy"] == 0.0
    assert s["latency_p50_ms"] == 20 and s["avg_total_tokens"] == 15
    assert s["judge_correctness"] is None


def test_generator_reply_parsing():
    assert parse_reply('Sure! {"question": "Q?", "reference_answer": "A.", "must_include": ["x"]}')["question"] == "Q?"
    assert parse_reply('{"skip": true}') is None
    assert parse_reply("no json here") is None
    assert parse_reply('{"question": "", "reference_answer": "A"}') is None


def test_generator_loads_passages_from_a_folder():
    chunks = load_chunks(SAMPLE_DOCS, chunk_size=600, chunk_overlap=50)
    assert {c.metadata["source"] for c in chunks} == {p.name for p in SAMPLE_DOCS.glob("*.md")}
    assert all(len(c.page_content) >= 200 for c in chunks)


def test_a_small_limit_still_covers_every_category():
    items = load_dataset(DEFAULT_DATASET)
    picked = sample_items(items, 5)
    assert len(picked) == 5
    assert {i["category"] for i in picked} == {i["category"] for i in items}  # one of each of the five kinds


def test_limit_zero_or_too_large_keeps_everything():
    items = load_dataset(DEFAULT_DATASET)
    assert sample_items(items, None) == items
    assert sample_items(items, 1000) == items
