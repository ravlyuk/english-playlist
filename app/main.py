import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import APP_DIR
from app.database import init_db
from app.dependencies import LoginRequiredError
from app.routers import api, auth, pages
from app.services.database_backup import keep_database_backed_up
from app.services.playlist_sync import keep_playlist_synced
from app.templating import render

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await init_db()
    sync_task = asyncio.create_task(keep_playlist_synced())
    backup_task = asyncio.create_task(keep_database_backed_up())
    yield
    for task in (sync_task, backup_task):
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="English Playlist", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
for router_module in (auth, pages, api):
    app.include_router(router_module.router)


def _is_api_request(request: Request) -> bool:
    return request.url.path.startswith("/api/")


@app.exception_handler(LoginRequiredError)
async def handle_login_required(request: Request, _error: LoginRequiredError) -> Response:
    if _is_api_request(request):
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    next_path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={next_path}", status_code=303)


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(request: Request, error: HTTPException) -> Response:
    if _is_api_request(request):
        return JSONResponse({"detail": error.detail}, status_code=error.status_code)
    message = error.detail if error.status_code != 404 else "Сторінку не знайдено"
    return render(
        request,
        "error.html",
        {"status_code": error.status_code, "message": message},
        status_code=error.status_code,
    )


def cache_control_for(path: str, *, has_version: bool, status_code: int) -> str:
    """Cache fingerprinted static files, and never cache pages or API replies.

    Watch progress, the daily plan and the login session change while the site
    is open, so HTML and JSON stay uncached. CSS and JS URLs already carry a
    version, so a long cache is safe: a new deploy changes the query string.
    """
    if status_code != 200 or not path.startswith("/static/"):
        return "no-store"
    if has_version:
        return "public, max-age=31536000, immutable"
    return "public, max-age=86400, must-revalidate"


@app.middleware("http")
async def add_security_headers(request: Request, call_next) -> Response:  # type: ignore[no-untyped-def]
    response: Response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers["Cache-Control"] = cache_control_for(
        request.url.path,
        has_version=bool(request.query_params.get("v")),
        status_code=response.status_code,
    )
    return response


@app.get("/healthz", include_in_schema=False)
async def healthcheck() -> dict[str, str]:
    return {"status": "ok"}
