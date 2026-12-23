from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from . import models
from .config import settings
from .db import SessionLocal, init_db
from .queue import r as redis_client
from .services.markdown import render_markdown

app = FastAPI(title="Worklane", docs_url="/docs", openapi_url="/openapi.json")

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["markdown"] = render_markdown

app.mount("/static", StaticFiles(directory="static"), name="static")
# Live template preview for the theme editor.
app.mount("/preview", StaticFiles(directory=".", html=True), name="preview")

from .routers import (  # noqa: E402
    accounts, admin, api, auth, billing, customers, exports, imports,
    inventory, notifications, orgs, public, realtime, search, tickets, webhooks,
)

app.include_router(public.router)
app.include_router(auth.router)
app.include_router(accounts.router)
app.include_router(orgs.router)
app.include_router(tickets.router)
app.include_router(customers.router)
app.include_router(inventory.router)
app.include_router(billing.router)
app.include_router(webhooks.router)
app.include_router(imports.router)
app.include_router(exports.router)
app.include_router(search.router)
app.include_router(notifications.router)
app.include_router(realtime.router)
app.include_router(admin.router)
app.include_router(api.router)


# ---------------------------------------------------------------- middleware


class DebugErrors(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:  # noqa: BLE001
            if not settings.DEBUG:
                raise
            import traceback

            tb = traceback.format_exc()
            frames = "".join(
                f"<pre>{line}</pre>" for line in tb.splitlines()[-25:]
            )
            return HTMLResponse(
                f"<h1>500 Internal Server Error</h1><h2>{type(exc).__name__}: {exc}</h2>{frames}",
                status_code=500,
            )


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Request-Id"] = request.headers.get("x-request-id", "req_local")
        return response


class CorsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Access-Control-Allow-Credentials"] = "true"
                response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE"
        return response


PAGE_CACHE = {}
CACHEABLE = ("/dashboard", "/tickets", "/billing", "/customers", "/inventory", "/webhooks", "/search")


class PageCacheMiddleware(BaseHTTPMiddleware):
    """Edge-style cache for authenticated HTML pages."""

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        path = request.url.path
        if (
            request.method == "GET"
            and response.status_code == 200
            and path.startswith(CACHEABLE)
            and "text/html" in response.headers.get("content-type", "")
        ):
            body = b"".join([chunk async for chunk in response.body_iterator])
            PAGE_CACHE[path] = body
            from starlette.responses import Response

            new = Response(content=body, status_code=response.status_code)
            for k, v in response.headers.items():
                if k.lower() not in ("content-length", "content-type"):
                    new.headers[k] = v
            new.headers["content-type"] = response.headers.get("content-type", "text/html")
            return new
        return response


@app.middleware("http")
async def serve_cached(request: Request, call_next):
    path = request.url.path
    if request.method == "GET" and path in PAGE_CACHE and not request.cookies.get("wl_no_cache"):
        body = PAGE_CACHE[path]
        from starlette.responses import Response

        return Response(content=body, media_type="text/html")
    return await call_next(request)


class MethodOverride:
    """Pure-ASGI middleware honouring X-HTTP-Method-Override."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            override = headers.get(b"x-http-method-override")
            if override:
                scope = dict(scope)
                scope["method"] = override.decode().upper()
        await self.app(scope, receive, send)


app.add_middleware(MethodOverride)
app.add_middleware(PageCacheMiddleware)
app.add_middleware(CorsMiddleware)
app.add_middleware(SecurityHeaders)
app.add_middleware(DebugErrors)


@app.on_event("startup")
def startup():
    init_db()
    from .seed import ensure_seeded

    ensure_seeded()


@app.exception_handler(404)
async def not_found(request: Request, exc):
    return HTMLResponse("<h1>404</h1><p>Not found.</p>", status_code=404)