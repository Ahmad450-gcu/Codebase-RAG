import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.api.routes import router
from app.api.security import RateLimiter
from app.logging_config import configure_logging
from app.services import Services, build_services
from app.settings import get_settings

logger = logging.getLogger("app.request")
WEB_DIR = Path(__file__).parent / "web"

def create_app(services: Services | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if services is None:
            settings = get_settings()
            configure_logging(settings.log_level)
            app.state.services = build_services(settings)
        else:
            app.state.services = services
        app.state.rate_limiter = RateLimiter(app.state.services.settings.rate_limit_per_minute)
        yield
        if services is None:
            app.state.services.close()

    app = FastAPI(title="Codebase RAG", version="1.0.0", lifespan=lifespan)
    settings = services.settings if services else get_settings()
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        if request.url.path.startswith("/api"):
            logger.info("request", extra={
                "request_id": request_id, "method": request.method, "path": request.url.path,
                "status": response.status_code, "ms": round((time.perf_counter() - started) * 1000),
            })
        return response

    @app.get("/health")
    def health(request: Request):
        s = request.app.state.services
        return {
            "status": "ok",
            "embedding_model": s.embedding_model_name,
            "llm": {"configured": s.llm is not None, "generation_model": getattr(s.llm, "generation_model", None),
                    "grader_model": getattr(s.llm, "grader_model", None)},
            "auth_required": bool(s.settings.api_key),
            "allow_local_paths": s.settings.allow_local_paths,
            "repositories": len(s.store.list_repositories()),
        }

    app.include_router(router)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    return app

app = create_app()
