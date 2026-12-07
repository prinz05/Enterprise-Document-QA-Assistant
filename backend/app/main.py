import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.admin import router as admin_router
from app.api.routes import router
from app.auth import resolve_jwt_secret
from app.config import Settings, get_settings
from app.db import make_engine, make_sessionmaker, run_migrations
from app.logging_setup import RequestIdMiddleware, configure_logging
from app.mailer import get_mailer
from app.observability import configure_langfuse
from app.rag.graph import RAGAgent
from app.rag.llm import get_chat_model, get_embeddings, get_grader_model
from app.rag.rerank import get_reranker
from app.rag.vectorstore import VectorIndex
from app.ratelimit import RateLimiter
from app.services import ensure_admin, fail_interrupted_documents, remove_stale_uploads


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        problems = settings.production_problems()
        if problems:
            raise RuntimeError(
                "Refusing to start with ENVIRONMENT=production:\n  - " + "\n  - ".join(problems)
            )
        configure_langfuse(settings)
        if settings.run_migrations:
            await run_migrations(settings.database_url)
        engine = make_engine(settings.database_url)
        sessionmaker = make_sessionmaker(engine)
        await ensure_admin(sessionmaker, settings)
        await fail_interrupted_documents(sessionmaker)
        await asyncio.to_thread(remove_stale_uploads, settings.upload_path)
        index = VectorIndex(settings, get_embeddings(settings))
        app.state.settings = settings
        app.state.sessionmaker = sessionmaker
        app.state.index = index
        app.state.auth_limiter = RateLimiter(settings.auth_rate_limit_per_minute)
        app.state.chat_limiter = RateLimiter(
            settings.chat_rate_limit_per_minute, 60, "You are asking questions too quickly. Please wait a moment."
        )
        app.state.upload_limiter = RateLimiter(
            settings.upload_rate_limit_per_hour, 3600, "Too many uploads. Please try again later."
        )
        app.state.feedback_limiter = RateLimiter(
            settings.feedback_rate_limit_per_minute, 60, "You are rating answers too quickly. Please wait a moment."
        )
        # Emails per address per hour (verification and reset links): stops the app being used to spam an inbox.
        # Counted per (client, address) and, more loosely, per address, so one person can't use up an address's
        # quota and stop its real owner from getting a link.
        app.state.email_pair_limiter = RateLimiter(3, 3600)
        app.state.email_limiter = RateLimiter(10, 3600)
        app.state.chat_active = {}  # user id -> start times of their running questions
        app.state.mailer = get_mailer(settings)
        app.state.jwt_secret = resolve_jwt_secret(settings.jwt_secret)
        # Index at most two uploads at a time so a bulk upload can't starve chat requests.
        app.state.ingest_semaphore = asyncio.Semaphore(2)
        app.state.agent = RAGAgent(
            index,
            get_chat_model(settings),
            get_grader_model(settings),
            k=settings.retrieval_k,
            max_rewrites=settings.max_query_rewrites,
            reranker=get_reranker(settings),
            rerank_candidates=settings.rerank_candidates,
            skip_grading_rerank_score=settings.skip_grading_rerank_score,
        )
        yield
        await engine.dispose()

    app = FastAPI(title=settings.app_name, version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "X-Request-ID", "X-Requested-With"],
        allow_credentials=True,  # the web app signs in with an HttpOnly cookie
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestIdMiddleware)
    app.include_router(router)
    app.include_router(admin_router)
    return app


app = create_app()
