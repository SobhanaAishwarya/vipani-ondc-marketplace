"""FastAPI application entry point.

Run (from the repository root):
    uvicorn main:app --reload --app-dir backend
or simply:
    python backend/main.py

Interactive API documentation: http://localhost:8000/docs
Frontend:                      http://localhost:8000/
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from app.config import FRONTEND_DIR, settings  # noqa: E402
from app.database.session import init_db  # noqa: E402
from app.routes import (  # noqa: E402
    auth,
    blockchain,
    data_sources,
    misc_routes,
    orders,
    products,
)

app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description=(
        "Blockchain-AI Enhanced ONDC Implementation - an ONDC-INSPIRED marketplace "
        "combining AI fraud detection, a hybrid recommendation engine, decentralized "
        "trust scoring on Ethereum, and automated dispute resolution.\n\n"
        "**This system is not connected to the production ONDC network.** "
        "See docs/ondc-context.md."
    ),
)

# CORS is restricted to the configured origins rather than "*", so a hostile
# page cannot drive this API using a logged-in user's browser session.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Never leak a stack trace to the client."""
    import traceback

    if settings.DEBUG:
        traceback.print_exc()
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error. Check the server log for details."},
    )


@app.on_event("startup")
def on_startup() -> None:
    # Refuse to start a non-development deployment with the published default
    # JWT secret: anyone reading this repository could otherwise forge an admin
    # token. Development stays permissive so the demo needs no setup.
    problems = settings.validate_for_runtime()
    if problems:
        raise RuntimeError(
            "Refusing to start with an insecure configuration:\n  - "
            + "\n  - ".join(problems)
        )

    init_db()
    from app.blockchain.client import get_chain_client
    from app.services.fraud_service import get_model

    model = get_model()
    client = get_chain_client()

    print("\n" + "=" * 72)
    print(f"  {settings.APP_NAME}")
    print("=" * 72)
    print(f"  Environment     : {settings.ENV}")
    print(f"  Database        : {settings.DATABASE_URL.split('://')[0]}")
    print(f"  Fraud model     : {model.model_version}")
    if not model.loaded:
        print("                    ^ run ml/fraud_detection/train_order_risk.py")
    print(f"  Blockchain      : {settings.BLOCKCHAIN_NETWORK} -> "
          f"{'connected' if client.available else (client.error or 'not connected')}")
    if client.available:
        print(f"  TrustRegistry   : {client.trust_registry_address}")
        print(f"  Escrow          : {client.escrow_address}")
    print(f"  API docs        : http://localhost:8000/docs")
    print("=" * 72 + "\n")


@app.get("/api/health", tags=["system"])
def health() -> dict:
    from app.blockchain.client import get_chain_client
    from app.services.fraud_service import get_model

    client = get_chain_client()
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "environment": settings.ENV,
        "fraud_model_loaded": get_model().loaded,
        "fraud_model_version": get_model().model_version,
        "blockchain_connected": client.available,
        "blockchain_network": client.network,
        "ondc_disclaimer": (
            "ONDC-inspired implementation. Not connected to the production ONDC network."
        ),
    }


# ----------------------------------------------------------------- routers
app.include_router(auth.router)
app.include_router(products.router)
app.include_router(orders.router)
app.include_router(blockchain.router)
app.include_router(misc_routes.recommendations_router)
app.include_router(misc_routes.fraud_router)
app.include_router(misc_routes.trust_router)
app.include_router(misc_routes.sellers_router)
app.include_router(misc_routes.disputes_router)
app.include_router(misc_routes.analytics_router)
app.include_router(misc_routes.admin_router)
app.include_router(data_sources.router)


# ---------------------------------------------------------------- frontend
# The frontend is plain HTML/CSS/JS served directly by this app, so the whole
# project runs from one process with no build step.
if FRONTEND_DIR.exists():
    app.mount("/css", StaticFiles(directory=FRONTEND_DIR / "css"), name="css")
    app.mount("/js", StaticFiles(directory=FRONTEND_DIR / "js"), name="js")
    if (FRONTEND_DIR / "assets").exists():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")

    @app.get("/{page}.html", include_in_schema=False)
    def page(page: str) -> FileResponse:
        # Only serve known pages; never join untrusted input onto a path.
        candidate = (FRONTEND_DIR / "pages" / f"{page}.html").resolve()
        root = (FRONTEND_DIR / "pages").resolve()
        if candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        top = (FRONTEND_DIR / f"{page}.html").resolve()
        if top.is_file() and top.is_relative_to(FRONTEND_DIR.resolve()):
            return FileResponse(top)
        return FileResponse(FRONTEND_DIR / "index.html", status_code=404)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=settings.DEBUG)
