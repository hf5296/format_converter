"""
Format Converter - FastAPI Application
Self-hosted file format converter designed for Raspberry Pi 5.
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import APP_VERSION, TEMP_DIR
from .routes.convert import cleanup_path, router as convert_router
from .services.document_converter import check_libreoffice_available
from .services.media_converter import check_ffmpeg_available
from .services.pdf_converter import check_pdftoppm_available


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize temp storage, purge stale leftovers, and warm engine checks once."""
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    for entry in TEMP_DIR.iterdir():
        cleanup_path(entry)

    # Warm cached availability checks at startup
    check_ffmpeg_available()
    check_libreoffice_available()
    check_pdftoppm_available()
    yield


app = FastAPI(
    title="Format Converter",
    description="Self-hosted audio, image, document, video, and PDF converter",
    version=APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "Content-Disposition",
        "X-Output-Filename",
        "X-Original-Size",
        "X-Output-Size",
        "X-Converted-Count",
        "X-Failed-Count",
        "X-Remaining-Conversions",
    ],
)

app.include_router(convert_router)

FRONTEND_DIR = None
for candidate in (
    Path("/app/frontend"),
    Path(__file__).parent.parent.parent / "frontend",
    Path(__file__).parent.parent / "frontend",
):
    if candidate.exists() and (candidate / "index.html").exists():
        FRONTEND_DIR = candidate
        break

if FRONTEND_DIR and FRONTEND_DIR.exists():
    if (FRONTEND_DIR / "css").exists():
        app.mount("/css", StaticFiles(directory=FRONTEND_DIR / "css"), name="css")
    if (FRONTEND_DIR / "js").exists():
        app.mount("/js", StaticFiles(directory=FRONTEND_DIR / "js"), name="js")

    @app.get("/")
    async def serve_frontend():
        return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api")
async def api_root():
    return {
        "message": "Format Converter API",
        "version": APP_VERSION,
        "docs": "/docs",
        "endpoints": {
            "presets": "/api/presets",
            "formats": "/api/formats",
            "convert": "/api/convert",
            "batch_convert": "/api/batch-convert",
            "merge_pdf": "/api/merge-pdf",
            "limits": "/api/limits",
            "health": "/api/health",
        },
    }
