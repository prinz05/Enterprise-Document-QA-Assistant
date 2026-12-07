"""Turn answers people rated with thumbs up / down into draft evaluation questions, for human review.

Reads the app database (DATABASE_URL) and writes a JSONL file in the same format as dataset.jsonl, with
"reviewed": false on every item. Each item carries the question that was asked, the answer the assistant
gave and its rating:

- thumbs up: the answer becomes the reference answer and its sources the expected sources; check both.
- thumbs down: write the correct reference answer and expected sources yourself; the given answer is kept
  under "rated_answer" so you can see what went wrong.

These are real questions from real users: read each one, remove anything personal, fill in "must_include",
set "reviewed": true, then merge the file into your dataset. run_eval.py skips unreviewed items unless you
pass --include-unreviewed.

    python -m eval.export_feedback --out eval/feedback.jsonl              # both ratings
    python -m eval.export_feedback --rating down --out eval/feedback.jsonl
"""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db
from app.config import get_settings


async def rated_answers(session: AsyncSession, rating: str | None = None) -> list[dict]:
    """Draft eval items for rated answers, oldest rating first."""
    query = select(db.Message).where(db.Message.role == "assistant", db.Message.rating.is_not(None))
    if rating:
        query = query.where(db.Message.rating == rating)
    answers = (await session.scalars(query.order_by(db.Message.rated_at))).all()

    items = []
    for answer in answers:
        # The question is the user's message just before the answer in the same conversation.
        question = await session.scalar(
            select(db.Message.content)
            .where(
                db.Message.conversation_id == answer.conversation_id,
                db.Message.role == "user",
                db.Message.created_at <= answer.created_at,
            )
            .order_by(db.Message.created_at.desc())
            .limit(1)
        )
        if not question:
            continue
        sources = list(dict.fromkeys(c["source"] for c in answer.citations or [] if c.get("source")))
        good = answer.rating == "up"
        items.append(
            {
                "id": f"feedback-{answer.id[:8]}",
                "category": "feedback",
                "question": question,
                "expected_sources": sources if good else [],
                "reference_answer": answer.content if good else "",
                "must_include": [],
                "rating": answer.rating,
                "rated_answer": answer.content,
                "rated_sources": sources,
                "reviewed": False,
            }
        )
    return items


async def export(database_url: str, out: Path, rating: str | None = None) -> int:
    engine = db.make_engine(database_url)
    try:
        async with db.make_sessionmaker(engine)() as session:
            items = await rated_answers(session, rating)
    finally:
        await engine.dispose()
    out.write_text("".join(json.dumps(item) + "\n" for item in items), encoding="utf-8")
    return len(items)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rating", choices=["up", "down"], help="only answers with this rating (default: both)")
    parser.add_argument("--out", default="eval/feedback.jsonl", help="where to write the JSONL file")
    args = parser.parse_args()

    out = Path(args.out)
    count = asyncio.run(export(get_settings().database_url, out, args.rating))
    print(f"Wrote {count} rated answer(s) to {out}.")
    print('Review them, remove anything personal, set "reviewed": true, then add them to your dataset.')


if __name__ == "__main__":
    main()
