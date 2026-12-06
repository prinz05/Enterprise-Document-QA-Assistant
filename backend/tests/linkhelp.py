"""Issue emailed-link tokens directly in the database, e.g. an already-expired one."""

import asyncio
from datetime import timedelta

from app import db, linktokens


def issue_token(client, purpose, subject, lifetime=timedelta(hours=1), extra=None) -> str:
    async def go():
        engine = db.make_engine(client.app.state.settings.database_url)
        try:
            async with db.make_sessionmaker(engine)() as session:
                return await linktokens.issue(session, purpose, subject, lifetime, extra)
        finally:
            await engine.dispose()

    return asyncio.run(go())
