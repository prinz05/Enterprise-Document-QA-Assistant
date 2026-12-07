# Evaluation

`backend/eval/dataset.jsonl` holds 36 questions over the five documents in `sample_docs/`, each with
expected source documents, must-include facts and a reference answer:

| Category | Count | Tests |
|---|---|---|
| `factual` | 21 | Single facts: limits, deadlines, approvals |
| `identifier` | 5 | Questions naming an exact ID such as `POL-PRC-031` or `SEC-VR-12` (where keyword search matters) |
| `multi_doc` | 3 | Answers that need passages from two documents |
| `follow_up` | 3 | Follow-ups that only make sense with the earlier turns (`history`) |
| `out_of_scope` | 4 | Questions the documents don't answer, which the assistant should decline |

Before the full run, spend a few cents on a smoke test. With `LLM_PROVIDER=bedrock` the runner first makes one
tiny embedding call and one tiny chat call, and stops with a readable message if credentials, model access,
model ids or `EMBEDDING_DIM` are wrong. `--limit N` then runs only N questions, spread across the categories:

```bash
cd backend
python -m eval.run_eval --label smoke --limit 5
```

The full runs:

```bash
cd backend
python -m eval.run_eval --label baseline
# change a prompt, chunking or retrieval setting, then compare:
python -m eval.run_eval --label dense --retrieval-mode dense --compare baseline
python -m eval.run_eval --label reranked --rerank bedrock --compare baseline
python -m eval.run_eval --label k4 --k 4 --compare baseline
python -m eval.run_eval --label chunks500 --chunk-size 500 --compare baseline
```

Results are saved to `eval/results/<label>.json`, with a breakdown per category. With Langfuse enabled,
every eval question is traced and its scores are attached to the trace so runs can be compared in the
Langfuse UI.

## Building an eval set from your own documents

The sample questions cover the sample documents. To evaluate on your own documents, draft questions with
the model and review them:

```bash
cd backend
python -m eval.generate_dataset --docs /path/to/your/docs --n 40 --out eval/generated.jsonl
```

Each draft records the passage it came from and is marked `"reviewed": false`. Read each one, fix or
delete it, set `"reviewed": true`, and add it to your dataset. `run_eval` skips unreviewed items unless you
pass `--include-unreviewed`, so model-written questions never count without a human check.

### From thumbs up / down in the app

Every answer has a thumbs up and a thumbs down button. To turn rated answers into draft eval items, run this
where the backend can reach its database (`DATABASE_URL`):

```bash
python -m eval.export_feedback --out eval/feedback.jsonl        # both ratings
python -m eval.export_feedback --rating down --out eval/feedback.jsonl
```

Each item holds the question that was asked and the answer it got (`rated_answer`). A thumbs-up answer
becomes the draft reference answer, with its sources as the expected sources; for a thumbs-down answer you
write both yourself. The items are real questions from real users, so remove anything personal before adding
them to the dataset. Like generated items, they start as `"reviewed": false`.

Admins see only the number of answers rated good and bad, in the Admin panel; never the questions or answers.

## Metrics

| Metric | What it measures |
|---|---|
| Retrieval hit rate | A passage from an expected source document survived relevance grading |
| Source recall | Share of the expected source documents that survived (matters for multi-document questions) |
| Citation precision | Share of cited passages that come from an expected source |
| Keyword recall | Share of must-include facts (e.g. "14", "2 weeks") present in the answer |
| Abstention accuracy | Out-of-scope questions answered with "not found" and no citations |
| Judge faithfulness / correctness | LLM-as-judge scores (1–5): claims supported by context; matches the reference |
| Latency p50 / p95 | End-to-end agent time per question |
| Avg tokens / cost | Tokens across all graph steps, priced with `PRICE_*_PER_MTOK` |

## Results

Bedrock results are pending: they will be added after the first run against AWS Bedrock with the
36-question sample set.

| Run | Model | Retrieval | Rerank | Hit rate | Source recall | Keyword recall | Abstention | Faithfulness | Correctness | p50 latency | Avg cost |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | Claude Opus 5.5 (Bedrock) | hybrid | none | — | — | — | — | — | — | — | — |
| dense | Claude Opus 5.5 (Bedrock) | dense | none | — | — | — | — | — | — | — | — |
| reranked | Claude Opus 5.5 (Bedrock) | hybrid | Bedrock | — | — | — | — | — | — | — | — |

Offline mode (`LLM_PROVIDER=fake`) also runs the eval end to end and is used as a smoke test in CI, but
its scores reflect keyword matching and a stub judge, not model quality, so they are not reported here.

[Back to README](../README.md)
