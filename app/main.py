import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.settings import Settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.getLogger("uvicorn.error").info("Ready")
    yield


def create_app() -> FastAPI:
    settings = Settings()
    settings.validate_web()
    app = FastAPI(title="HR and IT Helpdesk", lifespan=lifespan)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app
