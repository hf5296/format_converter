"""
Conversion API Routes
Handles single & bulk file conversion, PDF merging, format discovery,
streaming disk-backed I/O, and safe Unicode filename headers.
"""

import asyncio
import re
import shutil
import unicodedata
import uuid
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import aiofiles
from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse

from ..config import (
    APP_VERSION,
    FILE_EXPIRY_MINUTES,
    MAX_CONVERSIONS_PER_DAY,
    MAX_FILE_SIZE_BYTES,
    MAX_FILE_SIZE_MB,
    MAX_FILES_PER_BATCH,
    RATE_LIMIT_ENABLED,
    TEMP_DIR,
)
from ..services.document_converter import (
    DOCUMENT_CONVERSION_MAP,
    SUPPORTED_INPUT_FORMATS as DOC_INPUT_FORMATS,
    SUPPORTED_OUTPUT_FORMATS as DOC_OUTPUT_FORMATS,
    check_libreoffice_available,
    convert_document_file,
    is_valid_document_conversion,
    requires_libreoffice,
)
from ..services.image_converter import (
    SUPPORTED_INPUT_FORMATS as IMAGE_INPUT_FORMATS,
    SUPPORTED_OUTPUT_FORMATS as IMAGE_OUTPUT_FORMATS,
    convert_image_file,
)
from ..services.media_converter import (
    AUDIO_INPUT_FORMATS,
    AUDIO_OUTPUT_FORMATS,
    VIDEO_INPUT_FORMATS,
    VIDEO_OUTPUT_FORMATS,
    check_ffmpeg_available,
    convert_audio_file,
    convert_video_file,
)
from ..services.pdf_converter import (
    PDF_OUTPUT_IMAGE_FORMATS,
    check_pdftoppm_available,
    merge_files_to_pdf,
    pdf_to_images_file,
)
from ..services.rate_limiter import rate_limiter

router = APIRouter(prefix="/api", tags=["convert"])

TEMP_DIR.mkdir(parents=True, exist_ok=True)

CHUNK_SIZE = 1024 * 1024  # 1 MB streaming chunks

CONTENT_TYPES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
    "opus": "audio/opus",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "gif": "image/gif",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "tiff": "image/tiff",
    "ico": "image/x-icon",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "odt": "application/vnd.oasis.opendocument.text",
    "rtf": "application/rtf",
    "txt": "text/plain; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "json": "application/json; charset=utf-8",
    "yaml": "application/x-yaml; charset=utf-8",
    "zip": "application/zip",
}

PRESETS = [
    # Audio
    {"id": "m4a-to-mp3", "name": "M4A → MP3", "from": "m4a", "to": "mp3", "category": "audio"},
    {"id": "wav-to-mp3", "name": "WAV → MP3", "from": "wav", "to": "mp3", "category": "audio"},
    {"id": "flac-to-mp3", "name": "FLAC → MP3", "from": "flac", "to": "mp3", "category": "audio"},
    {"id": "mp4-to-mp3", "name": "MP4 → MP3", "from": "mp4", "to": "mp3", "category": "audio"},
    {"id": "m4a-to-wav", "name": "M4A → WAV", "from": "m4a", "to": "wav", "category": "audio"},
    # Images
    {"id": "heic-to-jpg", "name": "HEIC → JPG", "from": "heic", "to": "jpg", "category": "image"},
    {"id": "png-to-jpg", "name": "PNG → JPG", "from": "png", "to": "jpg", "category": "image"},
    {"id": "webp-to-jpg", "name": "WebP → JPG", "from": "webp", "to": "jpg", "category": "image"},
    {"id": "jpg-to-webp", "name": "JPG → WebP", "from": "jpg", "to": "webp", "category": "image"},
    {"id": "png-to-ico", "name": "PNG → ICO", "from": "png", "to": "ico", "category": "image"},
    # Documents & PDF
    {"id": "docx-to-pdf", "name": "DOCX → PDF", "from": "docx", "to": "pdf", "category": "document"},
    {"id": "pptx-to-pdf", "name": "PPTX → PDF", "from": "pptx", "to": "pdf", "category": "document"},
    {"id": "xlsx-to-pdf", "name": "XLSX → PDF", "from": "xlsx", "to": "pdf", "category": "document"},
    {"id": "pdf-to-png", "name": "PDF → PNG", "from": "pdf", "to": "png", "category": "document"},
    {"id": "md-to-pdf", "name": "MD → PDF", "from": "md", "to": "pdf", "category": "document"},
    # Video & Data
    {"id": "mov-to-mp4", "name": "MOV → MP4", "from": "mov", "to": "mp4", "category": "video"},
    {"id": "mkv-to-mp4", "name": "MKV → MP4", "from": "mkv", "to": "mp4", "category": "video"},
    {"id": "mp4-to-gif", "name": "MP4 → GIF", "from": "mp4", "to": "gif", "category": "video"},
    {"id": "json-to-yaml", "name": "JSON → YAML", "from": "json", "to": "yaml", "category": "data"},
    {"id": "csv-to-xlsx", "name": "CSV → XLSX", "from": "csv", "to": "xlsx", "category": "data"},
]


def get_client_ip(request: Request) -> str:
    """Get real client IP, handling reverse proxies."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def sanitize_stem(filename: str) -> str:
    """Extract a clean, safe filename stem preserving Unicode (e.g. Arabic) characters."""
    raw_stem = Path(filename).stem.strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_stem).strip(". ")
    return cleaned or "converted"


def build_content_disposition(filename: str) -> str:
    """
    Build an RFC 5987 Content-Disposition header that is strictly latin-1 safe
    for ASGI/HTTP while preserving exact UTF-8 filenames (e.g. Arabic, spaces).
    """
    normalized = unicodedata.normalize("NFKD", filename)
    ascii_fallback = normalized.encode("ascii", "ignore").decode("ascii")
    ascii_fallback = re.sub(r'["\\;\r\n]', "_", ascii_fallback).strip()
    if not ascii_fallback or ascii_fallback.startswith("."):
        ext = Path(filename).suffix.encode("ascii", "ignore").decode("ascii")
        ascii_fallback = f"converted{ext}"
    encoded_utf8 = quote(filename, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded_utf8}'


def cleanup_path(path: Path):
    """Safely remove a temporary file or directory."""
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink(missing_ok=True)
    except OSError:
        pass


def cleanup_old_files():
    """Remove orphaned temporary files/directories older than FILE_EXPIRY_MINUTES."""
    if not TEMP_DIR.exists():
        return
    expiry = datetime.now() - timedelta(minutes=FILE_EXPIRY_MINUTES)
    for entry in TEMP_DIR.iterdir():
        try:
            mtime = datetime.fromtimestamp(entry.stat().st_mtime)
            if mtime < expiry:
                cleanup_path(entry)
        except OSError:
            continue
    rate_limiter.cleanup_old_entries()


async def save_upload_to_disk(upload: UploadFile, dest_path: Path) -> int:
    """Stream an UploadFile to disk in chunks with strict file size enforcement."""
    total = 0
    async with aiofiles.open(dest_path, "wb") as out_file:
        while True:
            chunk = await upload.read(CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE_SIZE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"File exceeds maximum size limit of {MAX_FILE_SIZE_MB} MB",
                )
            await out_file.write(chunk)
    if total == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    return total


def _deduplicate_name(name: str, used: set[str]) -> str:
    """Ensure unique filenames inside a ZIP archive."""
    if name.lower() not in used:
        used.add(name.lower())
        return name
    stem = Path(name).stem
    suffix = Path(name).suffix
    idx = 1
    while True:
        candidate = f"{stem} ({idx}){suffix}"
        if candidate.lower() not in used:
            used.add(candidate.lower())
            return candidate
        idx += 1


def _build_conversion_matrix() -> dict[str, list[str]]:
    """Return mapping of each supported input extension -> sorted list of valid outputs."""
    ffmpeg_ok = check_ffmpeg_available()
    lo_ok = check_libreoffice_available()
    pdf_ok = check_pdftoppm_available()

    matrix: dict[str, set[str]] = {}

    # Images
    for ext in IMAGE_INPUT_FORMATS:
        targets = {o for o in IMAGE_OUTPUT_FORMATS if o != "jpeg"}
        matrix.setdefault(ext, set()).update(targets)

    # Audio
    if ffmpeg_ok:
        for ext in AUDIO_INPUT_FORMATS:
            matrix.setdefault(ext, set()).update(AUDIO_OUTPUT_FORMATS)
        # Video -> video formats + audio extraction
        for ext in VIDEO_INPUT_FORMATS:
            matrix.setdefault(ext, set()).update(VIDEO_OUTPUT_FORMATS | AUDIO_OUTPUT_FORMATS)

    # Documents & Data
    for ext, targets in DOCUMENT_CONVERSION_MAP.items():
        allowed = {
            t for t in targets
            if lo_ok or not requires_libreoffice(ext, t)
        }
        if allowed:
            matrix.setdefault(ext, set()).update(allowed)

    # PDF -> images
    if pdf_ok:
        matrix.setdefault("pdf", set()).update({"png", "jpg"})

    return {k: sorted(v) for k, v in sorted(matrix.items())}


def _default_output_map() -> dict[str, str]:
    """Sensible default target format per input extension for instant UX."""
    defaults: dict[str, str] = {}
    for ext in AUDIO_INPUT_FORMATS:
        defaults[ext] = "wav" if ext == "mp3" else "mp3"
    for ext in VIDEO_INPUT_FORMATS:
        defaults[ext] = "mp3" if ext == "mp4" else "mp4"
    for ext in IMAGE_INPUT_FORMATS:
        defaults[ext] = "png" if ext in ("jpg", "jpeg") else "jpg"
    for ext in ("doc", "docx", "odt", "rtf", "txt", "html", "htm", "md", "xls", "xlsx", "ods", "ppt", "pptx", "odp"):
        defaults[ext] = "pdf"
    defaults.update({
        "pdf": "png",
        "csv": "xlsx",
        "json": "yaml",
        "yaml": "json",
        "yml": "json",
    })
    return defaults


async def _convert_single_on_disk(
    input_path: Path,
    work_dir: Path,
    original_filename: str,
    input_format: str,
    output_format: str,
    *,
    quality: int = 90,
    max_dimension: Optional[int] = None,
    strip_metadata: bool = False,
    audio_bitrate: str = "192k",
    audio_sample_rate: Optional[int] = None,
    audio_normalize: bool = False,
    video_resolution: Optional[int] = None,
    pdf_dpi: int = 150,
) -> tuple[Path, str, str]:
    """
    Dispatch a single file conversion on disk.
    Returns (output_path, download_filename, media_type).
    """
    inp = input_format.lower().lstrip(".")
    out = output_format.lower().lstrip(".")
    if out == "jpeg":
        out = "jpg"

    stem = sanitize_stem(original_filename)
    out_filename = f"{stem}.{out}"
    out_path = work_dir / f"out_{uuid.uuid4().hex[:8]}.{out}"

    # 1. PDF -> PNG/JPG
    if inp == "pdf" and out in PDF_OUTPUT_IMAGE_FORMATS:
        if not check_pdftoppm_available():
            raise HTTPException(status_code=503, detail="PDF image export requires poppler-utils")
        return await pdf_to_images_file(input_path, work_dir, stem, out, dpi=pdf_dpi)

    # 2. Image -> Image / PDF / ICO
    if inp in IMAGE_INPUT_FORMATS and out in IMAGE_OUTPUT_FORMATS:
        await convert_image_file(
            input_path=input_path,
            output_path=out_path,
            input_format=inp,
            output_format=out,
            quality=quality,
            max_dimension=max_dimension,
            strip_metadata=strip_metadata,
        )
        return out_path, out_filename, CONTENT_TYPES.get(out, "application/octet-stream")

    # 3. Audio -> Audio
    if inp in AUDIO_INPUT_FORMATS and out in AUDIO_OUTPUT_FORMATS:
        if not check_ffmpeg_available():
            raise HTTPException(status_code=503, detail="Audio conversion requires FFmpeg")
        await convert_audio_file(
            input_path=input_path,
            output_path=out_path,
            output_format=out,
            bitrate=audio_bitrate,
            sample_rate=audio_sample_rate,
            normalize=audio_normalize,
            input_is_video=False,
        )
        return out_path, out_filename, CONTENT_TYPES.get(out, "application/octet-stream")

    # 4. Video -> Audio (extract audio)
    if inp in VIDEO_INPUT_FORMATS and out in AUDIO_OUTPUT_FORMATS:
        if not check_ffmpeg_available():
            raise HTTPException(status_code=503, detail="Audio extraction requires FFmpeg")
        await convert_audio_file(
            input_path=input_path,
            output_path=out_path,
            output_format=out,
            bitrate=audio_bitrate,
            sample_rate=audio_sample_rate,
            normalize=audio_normalize,
            input_is_video=True,
        )
        return out_path, out_filename, CONTENT_TYPES.get(out, "application/octet-stream")

    # 5. Video -> Video / GIF
    if inp in VIDEO_INPUT_FORMATS and out in VIDEO_OUTPUT_FORMATS:
        if not check_ffmpeg_available():
            raise HTTPException(status_code=503, detail="Video conversion requires FFmpeg")
        await convert_video_file(
            input_path=input_path,
            output_path=out_path,
            output_format=out,
            resolution=video_resolution,
        )
        return out_path, out_filename, CONTENT_TYPES.get(out, "application/octet-stream")

    # 6. Documents & structured data
    if is_valid_document_conversion(inp, out):
        if requires_libreoffice(inp, out) and not check_libreoffice_available():
            raise HTTPException(
                status_code=503,
                detail="This document conversion requires LibreOffice, which is not installed",
            )
        await convert_document_file(input_path, out_path, inp, out)
        return out_path, out_filename, CONTENT_TYPES.get(out, "application/octet-stream")

    raise HTTPException(
        status_code=400,
        detail=f"Unsupported conversion: .{inp} → .{out}",
    )


@router.get("/presets")
async def get_presets():
    """Get available quick conversion presets with live engine availability."""
    ffmpeg_ok = check_ffmpeg_available()
    lo_ok = check_libreoffice_available()
    pdf_ok = check_pdftoppm_available()

    result = []
    for preset in PRESETS:
        item = preset.copy()
        inp, out = item["from"], item["to"]
        available = True
        reason = None

        if item["category"] in ("audio", "video"):
            if not ffmpeg_ok:
                available = False
                reason = "FFmpeg not installed"
        elif inp == "pdf" and out in PDF_OUTPUT_IMAGE_FORMATS:
            if not pdf_ok:
                available = False
                reason = "poppler-utils not installed"
        elif is_valid_document_conversion(inp, out) and requires_libreoffice(inp, out):
            if not lo_ok:
                available = False
                reason = "LibreOffice not installed"

        item["available"] = available
        if reason:
            item["reason"] = reason
        result.append(item)

    return {"presets": result}


@router.get("/formats")
async def get_formats():
    """Return full format capabilities and input->output conversion matrix."""
    ffmpeg_ok = check_ffmpeg_available()
    lo_ok = check_libreoffice_available()
    pdf_ok = check_pdftoppm_available()

    return {
        "audio": {
            "input": sorted(AUDIO_INPUT_FORMATS),
            "output": sorted(AUDIO_OUTPUT_FORMATS),
            "available": ffmpeg_ok,
        },
        "video": {
            "input": sorted(VIDEO_INPUT_FORMATS),
            "output": sorted(VIDEO_OUTPUT_FORMATS | AUDIO_OUTPUT_FORMATS),
            "available": ffmpeg_ok,
        },
        "image": {
            "input": sorted(IMAGE_INPUT_FORMATS),
            "output": sorted(o for o in IMAGE_OUTPUT_FORMATS if o != "jpeg"),
            "available": True,
        },
        "document": {
            "input": sorted(DOC_INPUT_FORMATS | {"pdf"}),
            "output": sorted(DOC_OUTPUT_FORMATS | ({"png", "jpg"} if pdf_ok else set())),
            "available": lo_ok,
            "pdf_images_available": pdf_ok,
        },
        "matrix": _build_conversion_matrix(),
        "defaults": _default_output_map(),
        "limits": {
            "max_files_per_batch": MAX_FILES_PER_BATCH,
            "max_file_size_mb": MAX_FILE_SIZE_MB,
            "rate_limit_enabled": RATE_LIMIT_ENABLED,
        },
    }


@router.get("/limits")
async def get_limits(request: Request):
    """Get active conversion limits."""
    client_ip = get_client_ip(request)
    return {
        "max_files_per_request": MAX_FILES_PER_BATCH,
        "max_file_size_mb": MAX_FILE_SIZE_MB,
        "rate_limit_enabled": RATE_LIMIT_ENABLED,
        "max_conversions_per_day": MAX_CONVERSIONS_PER_DAY if RATE_LIMIT_ENABLED else None,
        "remaining_today": rate_limiter.get_remaining(client_ip) if RATE_LIMIT_ENABLED else None,
    }


@router.post("/convert")
async def convert_file(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    output_format: str = Form(...),
    quality: int = Form(90),
    max_dimension: Optional[int] = Form(None),
    strip_metadata: bool = Form(False),
    audio_bitrate: str = Form("192k"),
    audio_sample_rate: Optional[int] = Form(None),
    audio_normalize: bool = Form(False),
    video_resolution: Optional[int] = Form(None),
    pdf_dpi: int = Form(150),
):
    """Convert a single uploaded file and stream the result back from disk."""
    client_ip = get_client_ip(request)
    allowed, message = rate_limiter.check_limit(client_ip, 1)
    if not allowed:
        raise HTTPException(status_code=429, detail=message)

    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    input_format = Path(file.filename).suffix.lower().lstrip(".")
    if not input_format:
        raise HTTPException(status_code=400, detail="File has no extension")

    job_dir = TEMP_DIR / f"job_{uuid.uuid4().hex}"
    job_dir.mkdir(parents=True, exist_ok=True)
    input_path = job_dir / f"in.{input_format}"

    try:
        original_size = await save_upload_to_disk(file, input_path)

        out_path, out_filename, media_type = await _convert_single_on_disk(
            input_path=input_path,
            work_dir=job_dir,
            original_filename=file.filename,
            input_format=input_format,
            output_format=output_format,
            quality=quality,
            max_dimension=max_dimension,
            strip_metadata=strip_metadata,
            audio_bitrate=audio_bitrate,
            audio_sample_rate=audio_sample_rate,
            audio_normalize=audio_normalize,
            video_resolution=video_resolution,
            pdf_dpi=pdf_dpi,
        )
    except HTTPException:
        cleanup_path(job_dir)
        raise
    except Exception as exc:
        cleanup_path(job_dir)
        raise HTTPException(status_code=400, detail=str(exc))

    rate_limiter.record_usage(client_ip, 1)
    output_size = out_path.stat().st_size

    # Clean up job directory once response finishes streaming
    background_tasks.add_task(cleanup_path, job_dir)
    background_tasks.add_task(cleanup_old_files)

    headers = {
        "Content-Disposition": build_content_disposition(out_filename),
        "X-Output-Filename": quote(out_filename, safe=""),
        "X-Original-Size": str(original_size),
        "X-Output-Size": str(output_size),
    }
    if RATE_LIMIT_ENABLED:
        headers["X-Remaining-Conversions"] = str(rate_limiter.get_remaining(client_ip))

    return FileResponse(
        path=out_path,
        media_type=media_type,
        headers=headers,
    )


@router.post("/batch-convert")
async def batch_convert(
    request: Request,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    output_format: str = Form(...),
    quality: int = Form(90),
    max_dimension: Optional[int] = Form(None),
    strip_metadata: bool = Form(False),
    audio_bitrate: str = Form("192k"),
    audio_sample_rate: Optional[int] = Form(None),
    audio_normalize: bool = Form(False),
    video_resolution: Optional[int] = Form(None),
    pdf_dpi: int = Form(150),
):
    """
    Convert multiple files on disk and return a streamed STORE-mode ZIP archive.
    Deduplicates colliding filenames and includes an errors.txt report on partial failures.
    """
    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    client_ip = get_client_ip(request)
    allowed, message = rate_limiter.check_limit(client_ip, len(files))
    if not allowed:
        raise HTTPException(status_code=429, detail=message)

    job_dir = TEMP_DIR / f"batch_{uuid.uuid4().hex}"
    job_dir.mkdir(parents=True, exist_ok=True)

    saved_inputs: list[tuple[int, str, str, Path]] = []
    errors: list[str] = []

    try:
        for idx, upload in enumerate(files):
            fname = upload.filename or f"file_{idx + 1}"
            ext = Path(fname).suffix.lower().lstrip(".")
            if not ext:
                errors.append(f"{fname}: missing file extension")
                continue
            in_path = job_dir / f"in_{idx}.{ext}"
            try:
                await save_upload_to_disk(upload, in_path)
                saved_inputs.append((idx, fname, ext, in_path))
            except HTTPException as exc:
                errors.append(f"{fname}: {exc.detail}")

        async def _run_one(item: tuple[int, str, str, Path]):
            idx, fname, ext, in_path = item
            sub_dir = job_dir / f"item_{idx}"
            sub_dir.mkdir(exist_ok=True)
            try:
                out_path, out_name, _ = await _convert_single_on_disk(
                    input_path=in_path,
                    work_dir=sub_dir,
                    original_filename=fname,
                    input_format=ext,
                    output_format=output_format,
                    quality=quality,
                    max_dimension=max_dimension,
                    strip_metadata=strip_metadata,
                    audio_bitrate=audio_bitrate,
                    audio_sample_rate=audio_sample_rate,
                    audio_normalize=audio_normalize,
                    video_resolution=video_resolution,
                    pdf_dpi=pdf_dpi,
                )
                return True, out_path, out_name, None
            except HTTPException as exc:
                return False, None, fname, exc.detail
            except Exception as exc:
                return False, None, fname, str(exc)

        results = await asyncio.gather(*(_run_one(item) for item in saved_inputs))

        converted_items: list[tuple[Path, str]] = []
        for ok, out_path, out_name, err in results:
            if ok and out_path is not None:
                converted_items.append((out_path, out_name))
            else:
                errors.append(f"{out_name}: {err}")

        if not converted_items:
            detail = "No files could be converted"
            if errors:
                detail += f" ({errors[0]})"
            raise HTTPException(status_code=400, detail=detail)

        zip_path = job_dir / f"converted_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        used_names: set[str] = set()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for out_path, out_name in converted_items:
                arcname = _deduplicate_name(out_name, used_names)
                zf.write(out_path, arcname=arcname)
            if errors:
                zf.writestr("conversion_errors.txt", "\n".join(errors) + "\n")

    except HTTPException:
        cleanup_path(job_dir)
        raise
    except Exception as exc:
        cleanup_path(job_dir)
        raise HTTPException(status_code=500, detail=f"Batch conversion failed: {exc}")

    rate_limiter.record_usage(client_ip, len(converted_items))
    background_tasks.add_task(cleanup_path, job_dir)
    background_tasks.add_task(cleanup_old_files)

    headers = {
        "Content-Disposition": build_content_disposition(zip_path.name),
        "X-Output-Filename": quote(zip_path.name, safe=""),
        "X-Converted-Count": str(len(converted_items)),
        "X-Failed-Count": str(len(errors)),
    }
    if RATE_LIMIT_ENABLED:
        headers["X-Remaining-Conversions"] = str(rate_limiter.get_remaining(client_ip))

    return FileResponse(path=zip_path, media_type="application/zip", headers=headers)


@router.post("/merge-pdf")
async def merge_pdf_endpoint(
    request: Request,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    output_name: str = Form("merged"),
):
    """Merge multiple PDFs and/or images into a single ordered PDF."""
    if not files:
        raise HTTPException(status_code=400, detail="Upload at least one PDF or image file")

    client_ip = get_client_ip(request)
    allowed, message = rate_limiter.check_limit(client_ip, len(files))
    if not allowed:
        raise HTTPException(status_code=429, detail=message)

    job_dir = TEMP_DIR / f"merge_{uuid.uuid4().hex}"
    job_dir.mkdir(parents=True, exist_ok=True)

    try:
        entries: list[tuple[Path, str]] = []
        for idx, upload in enumerate(files):
            fname = upload.filename or f"file_{idx + 1}"
            ext = Path(fname).suffix.lower().lstrip(".")
            if ext != "pdf" and ext not in IMAGE_INPUT_FORMATS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported file for PDF merge: {fname} (only PDFs and images are supported)",
                )
            dest = job_dir / f"in_{idx:04d}.{ext}"
            await save_upload_to_disk(upload, dest)
            entries.append((dest, ext))

        stem = sanitize_stem(output_name or "merged")
        out_filename = f"{stem}.pdf"
        out_path = job_dir / "merged.pdf"
        await merge_files_to_pdf(entries, out_path)
    except HTTPException:
        cleanup_path(job_dir)
        raise
    except Exception as exc:
        cleanup_path(job_dir)
        raise HTTPException(status_code=400, detail=str(exc))

    rate_limiter.record_usage(client_ip, len(files))
    background_tasks.add_task(cleanup_path, job_dir)
    background_tasks.add_task(cleanup_old_files)

    return FileResponse(
        path=out_path,
        media_type="application/pdf",
        headers={
            "Content-Disposition": build_content_disposition(out_filename),
            "X-Output-Filename": quote(out_filename, safe=""),
            "X-Output-Size": str(out_path.stat().st_size),
        },
    )


@router.get("/health")
async def health_check():
    """Fast cached health check reporting available conversion engines."""
    ffmpeg_ok = check_ffmpeg_available()
    lo_ok = check_libreoffice_available()
    pdf_ok = check_pdftoppm_available()

    return {
        "status": "healthy",
        "version": APP_VERSION,
        "engines": {
            "pillow": True,
            "ffmpeg": ffmpeg_ok,
            "libreoffice": lo_ok,
            "poppler": pdf_ok,
        },
        # Backwards-compatible keys
        "libreoffice_available": lo_ok,
        "ffmpeg_available": ffmpeg_ok,
    }
