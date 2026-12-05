import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.config import Settings, get_settings
from app.db import init_db, make_engine, make_sessionmaker
from app.observability import configure_langfuse
from app.rag.graph import RAGAgent
from app.rag.llm import get_chat_model, get_embeddings, get_grader_model
from app.rag.vectorstore import VectorIndex

logging.basicConfig(level=logging.INFO)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_langfuse(settings)
        engine = make_engine(settings.database_url)
        await init_db(engine)
        index = VectorIndex(settings, get_embeddings(settings))
        app.state.settings = settings
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.index = index
        app.state.agent = RAGAgent(
            index,
            get_chat_model(settings),
            get_grader_model(settings),
            k=settings.retrieval_k,
            max_rewrites=settings.max_query_rewrites,
        )
        yield
        await engine.dispose()

    app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    return app


app = create_app()
