import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings
from app.database import make_engine, make_session_factory
from app.routes.common import ApiError
from app.routes.devices import router as devices_router
from app.routes.ingest import router as ingest_router
from app.routes.reports import router as reports_router
from app.routes.sessions import router as sessions_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = make_engine(settings.database_url)
        app.state.session_factory = make_session_factory(engine)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="FitnessBench API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    if settings.allowed_pwa_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[settings.allowed_pwa_origin],
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.get("/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.exception_handler(ApiError)
    def api_error(_request: Request, error: ApiError) -> JSONResponse:
        if error.status_code == 409:
            logging.getLogger("uvicorn.error").info(
                "request_rejected path=%s code=%s", _request.url.path, error.code
            )
        return JSONResponse(
            status_code=error.status_code,
            content={"error": {"code": error.code, "message": error.message}},
        )

    @app.exception_handler(HTTPException)
    def http_error(_request: Request, error: HTTPException) -> JSONResponse:
        message = str(error.detail)
        return JSONResponse(
            status_code=error.status_code,
            content={"error": {"code": "HTTP_ERROR", "message": message}},
        )

    @app.exception_handler(RequestValidationError)
    def validation_error(
        _request: Request, error: RequestValidationError
    ) -> JSONResponse:
        too_large = any(item["type"] == "too_long" for item in error.errors())
        return JSONResponse(
            status_code=413 if too_large else 422,
            content={
                "error": {
                    "code": "BATCH_TOO_LARGE" if too_large else "INVALID_REQUEST",
                    "message": "Request exceeds the batch limit."
                    if too_large
                    else "Request fields are invalid.",
                }
            },
        )

    app.include_router(devices_router)
    app.include_router(sessions_router)
    app.include_router(ingest_router)
    app.include_router(reports_router)

    return app


app = create_app()
