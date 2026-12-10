import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI


def create_app() -> FastAPI:
    project_root = Path(__file__).resolve().parent.parent
    load_dotenv(project_root / ".env")
    app = FastAPI(title=os.getenv("APP_TITLE", "Night Watch"))

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
