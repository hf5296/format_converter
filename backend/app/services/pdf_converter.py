"""
PDF Tools Service
Handles PDF -> PNG/JPG rendering via poppler (pdftoppm) and
merging multiple PDFs / images into a single ordered PDF via pypdf.
"""

import asyncio
import io
import shutil
import subprocess
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pypdf import PdfReader, PdfWriter

from ..config import IMAGE_CONCURRENCY, SUBPROCESS_TIMEOUT_SECONDS
from .image_converter import SUPPORTED_INPUT_FORMATS as IMAGE_INPUT_FORMATS, image_to_pdf_bytes_sync

PDF_OUTPUT_IMAGE_FORMATS = {"png", "jpg", "jpeg"}
VALID_DPI = {100, 150, 200, 300}

_pdf_semaphore: Optional[asyncio.Semaphore] = None


def _get_semaphore() -> asyncio.Semaphore:
    global _pdf_semaphore
    if _pdf_semaphore is None:
        _pdf_semaphore = asyncio.Semaphore(min(2, IMAGE_CONCURRENCY))
    return _pdf_semaphore


@lru_cache(maxsize=1)
def get_pdftoppm_command() -> Optional[str]:
    found = shutil.which("pdftoppm")
    if found:
        return found
    for candidate in ("/usr/bin/pdftoppm", "/usr/local/bin/pdftoppm"):
        if Path(candidate).is_file():
            return candidate
    return None


@lru_cache(maxsize=1)
def check_pdftoppm_available() -> bool:
    cmd = get_pdftoppm_command()
    if not cmd:
        return False
    try:
        res = subprocess.run([cmd, "-v"], capture_output=True, timeout=5)
        return res.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


async def pdf_to_images_file(
    input_path: Path,
    output_dir: Path,
    base_name: str,
    output_format: str = "png",
    dpi: int = 150,
) -> tuple[Path, str, str]:
    """
    Render PDF pages to PNG or JPG using pdftoppm.
    Returns (result_path, download_filename, media_type).
    Single-page PDFs return the image directly; multi-page PDFs return a ZIP archive.
    """
    pdftoppm = get_pdftoppm_command()
    if not pdftoppm:
        raise RuntimeError("poppler-utils (pdftoppm) is not installed on the server")

    fmt = output_format.lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("png", "jpg"):
        raise ValueError(f"Unsupported PDF image output format: {output_format}")

    safe_dpi = dpi if dpi in VALID_DPI else 150
    flag = "-png" if fmt == "png" else "-jpeg"

    async with _get_semaphore():
        with tempfile.TemporaryDirectory(prefix="pdf_img_") as work_dir:
            work_path = Path(work_dir)
            prefix = work_path / "page"

            cmd = [pdftoppm, flag, "-r", str(safe_dpi), str(input_path), str(prefix)]
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=SUBPROCESS_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                process.kill()
                await process.communicate()
                raise RuntimeError(f"PDF rendering timed out after {SUBPROCESS_TIMEOUT_SECONDS}s")
            except asyncio.CancelledError:
                process.kill()
                await process.communicate()
                raise

            if process.returncode != 0:
                err = stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"PDF rendering failed: {err or 'Unknown error'}")

            pages = sorted(work_path.glob(f"page-*.{fmt}"))
            if not pages:
                raise RuntimeError("PDF contained no renderable pages")

            if len(pages) == 1:
                out_file = output_dir / f"{base_name}.{fmt}"
                shutil.move(str(pages[0]), str(out_file))
                media_type = "image/png" if fmt == "png" else "image/jpeg"
                return out_file, f"{base_name}.{fmt}", media_type

            zip_path = output_dir / f"{base_name}_pages.zip"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
                pad = max(2, len(str(len(pages))))
                for idx, page_path in enumerate(pages, start=1):
                    arcname = f"{base_name}_page_{idx:0{pad}d}.{fmt}"
                    zf.write(page_path, arcname=arcname)

            return zip_path, f"{base_name}_pages.zip", "application/zip"


def merge_files_to_pdf_sync(file_entries: list[tuple[Path, str]], output_path: Path) -> Path:
    """
    Merge an ordered list of PDF and/or image files into a single PDF.
    file_entries: list of (file_path, extension)
    """
    writer = PdfWriter()
    added_pages = 0

    for file_path, ext in file_entries:
        ext_clean = ext.lower().lstrip(".")
        if ext_clean == "pdf":
            reader = PdfReader(str(file_path))
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception as exc:
                    raise ValueError(f"Cannot merge password-protected PDF: {file_path.name}") from exc
            for page in reader.pages:
                writer.add_page(page)
                added_pages += 1
        elif ext_clean in IMAGE_INPUT_FORMATS:
            pdf_bytes = image_to_pdf_bytes_sync(file_path)
            reader = PdfReader(io.BytesIO(pdf_bytes))
            for page in reader.pages:
                writer.add_page(page)
                added_pages += 1
        else:
            raise ValueError(f"Unsupported file type for PDF merge: .{ext_clean}")

    if added_pages == 0:
        raise ValueError("No valid PDF or image pages to merge")

    with output_path.open("wb") as out_f:
        writer.write(out_f)

    return output_path


async def merge_files_to_pdf(file_entries: list[tuple[Path, str]], output_path: Path) -> Path:
    """Async wrapper for PDF/image merging."""
    async with _get_semaphore():
        return await asyncio.to_thread(merge_files_to_pdf_sync, file_entries, output_path)
