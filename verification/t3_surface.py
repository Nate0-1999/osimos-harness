"""Local stand-in for the separately installed T3 application in rendered Rack fixtures."""

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from harness.t3_passthrough import _ROUTE_READER


def install_t3_surface(app: FastAPI) -> None:
    @app.post("/v1/t3/front/frame")
    async def open_frame(request: Request, thread: str | None = None) -> dict:
        return {
            "url": str(request.url_for("surface")),
            "bound": bool(thread),
            "generation": "fixture",
            "prompt": None,
        }

    @app.get("/v1/t3/front/frame")
    async def frame_state() -> dict:
        return {"running": True, "prompt": None}

    @app.get("/__scenario__/t3", response_class=HTMLResponse)
    async def surface() -> str:
        return "<!doctype html><title>T3 fixture</title><main>T3 fixture surface</main>"

    @app.get("/_osimos/thread-route", response_class=HTMLResponse)
    async def route_reader() -> HTMLResponse:
        return HTMLResponse(_ROUTE_READER)
