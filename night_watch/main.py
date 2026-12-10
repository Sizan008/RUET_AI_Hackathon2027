import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .api_docs import DECIDE_REQUEST
from .compiler import Compiler
from .ordering import SessionStore
from .processor import EventProcessor
from .relay import ModelRelay
from .validation import EventError, parse_event


def create_app() -> FastAPI:
    project_root = Path(__file__).resolve().parent.parent
    load_dotenv(project_root / ".env")
    app = FastAPI(title=os.getenv("APP_TITLE", "Night Watch"))

    mode = os.getenv("MODEL_TRANSPORT", "local")
    if mode == "relay":
        relay = ModelRelay(os.getenv("MODEL_RELAY_TOKEN", ""))
        app.add_api_websocket_route("/model-relay", relay.serve)
        store = SessionStore(EventProcessor(Compiler(relay)))
    elif mode == "local":
        store = SessionStore()
    else:
        raise ValueError("MODEL_TRANSPORT must be local or relay")
    app.state.sessions = store

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/decide", openapi_extra={"requestBody": DECIDE_REQUEST})
    async def decide(request: Request) -> JSONResponse:
        try:
            event = parse_event(await request.body())
            status, body = await store.submit(event)
        except EventError as exc:
            status, body = exc.status, {"error": exc.code}
        return JSONResponse(content=body, status_code=status)

    return app


app = create_app()
