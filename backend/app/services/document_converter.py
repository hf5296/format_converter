"""
Document Converter Service
Handles Office, text, Markdown, and structured data conversions.
Uses LibreOffice headless with isolated user profiles and strict concurrency/timeouts,
plus lightweight native Python converters for Markdown/CSV/JSON/YAML/XLSX.
"""

import asyncio
import csv
import io
import json
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Optional

import markdown as md_lib
import openpyxl
import yaml

from ..config import DOCUMENT_CONCURRENCY, SUBPROCESS_TIMEOUT_SECONDS

# LibreOffice-backed document formats
OFFICE_WORD_INPUTS = {"doc", "docx", "odt", "rtf", "txt", "html", "htm"}
OFFICE_SHEET_INPUTS = {"xls", "xlsx", "ods"}
OFFICE_SLIDE_INPUTS = {"ppt", "pptx", "odp"}

# Pure-Python / hybrid formats
DATA_INPUTS = {"csv", "json", "yaml", "yml", "md"}

SUPPORTED_INPUT_FORMATS = (
    OFFICE_WORD_INPUTS | OFFICE_SHEET_INPUTS | OFFICE_SLIDE_INPUTS | DATA_INPUTS
)
SUPPORTED_OUTPUT_FORMATS = {"pdf", "docx", "odt", "txt", "rtf", "html", "csv", "xlsx", "json", "yaml"}

# Explicit per-input valid output targets (keeps UI and API strictly accurate)
DOCUMENT_CONVERSION_MAP: dict[str, set[str]] = {
    "doc": {"pdf", "docx", "odt", "txt", "rtf"},
    "docx": {"pdf", "odt", "txt", "rtf"},
    "odt": {"pdf", "docx", "txt", "rtf"},
    "rtf": {"pdf", "docx", "odt", "txt"},
    "txt": {"pdf", "docx", "odt"},
    "html": {"pdf", "docx", "txt"},
    "htm": {"pdf", "docx", "txt"},
    "md": {"pdf", "html", "docx"},
    "xls": {"pdf", "xlsx", "csv"},
    "xlsx": {"pdf", "csv", "json"},
    "ods": {"pdf", "xlsx", "csv"},
    "ppt": {"pdf"},
    "pptx": {"pdf"},
    "odp": {"pdf"},
    "csv": {"xlsx", "json", "pdf"},
    "json": {"yaml", "csv"},
    "yaml": {"json"},
    "yml": {"json"},
}

_doc_semaphore: Optional[asyncio.Semaphore] = None


def _get_semaphore() -> asyncio.Semaphore:
    global _doc_semaphore
    if _doc_semaphore is None:
        _doc_semaphore = asyncio.Semaphore(DOCUMENT_CONCURRENCY)
    return _doc_semaphore


@lru_cache(maxsize=1)
def get_libreoffice_command() -> Optional[str]:
    """Locate LibreOffice binary once and cache the result."""
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in ("/usr/bin/soffice", "/usr/bin/libreoffice"):
        if Path(candidate).is_file():
            return candidate
    return None


@lru_cache(maxsize=1)
def check_libreoffice_available() -> bool:
    """Check once if LibreOffice is available on the system."""
    cmd = get_libreoffice_command()
    if not cmd:
        return False
    try:
        result = subprocess.run([cmd, "--version"], capture_output=True, timeout=10)
        return result.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def requires_libreoffice(input_format: str, output_format: str) -> bool:
    """Return True if this conversion pair needs LibreOffice."""
    pair = (input_format.lower(), output_format.lower())
    native_pairs = {
        ("md", "html"),
        ("json", "yaml"),
        ("yaml", "json"),
        ("yml", "json"),
        ("json", "csv"),
        ("csv", "json"),
        ("csv", "xlsx"),
        ("xlsx", "csv"),
        ("xlsx", "json"),
    }
    return pair not in native_pairs


def is_valid_document_conversion(input_format: str, output_format: str) -> bool:
    inp = input_format.lower().lstrip(".")
    out = output_format.lower().lstrip(".")
    return out in DOCUMENT_CONVERSION_MAP.get(inp, set())


def _render_markdown_html(md_text: str, title: str = "Document") -> str:
    body = md_lib.markdown(
        md_text,
        extensions=["tables", "fenced_code", "nl2br", "sane_lists"],
    )
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"en\"><head><meta charset=\"UTF-8\">"
        f"<title>{title}</title>"
        "<style>"
        "body{font-family:DejaVu Sans,Liberation Sans,sans-serif;max-width:820px;margin:32px auto;padding:0 20px;line-height:1.6;color:#1a1a1a;}"
        "pre,code{font-family:DejaVu Sans Mono,monospace;background:#f4f4f5;border-radius:4px;}"
        "code{padding:2px 5px;}pre{padding:12px;overflow-x:auto;}pre code{padding:0;}"
        "table{border-collapse:collapse;width:100%;margin:16px 0;}th,td{border:1px solid #d4d4d8;padding:8px 10px;text-align:left;}"
        "th{background:#f4f4f5;}blockquote{border-left:3px solid #a1a1aa;margin:0;padding-left:14px;color:#52525b;}"
        "</style></head><body>\n"
        f"{body}\n</body></html>\n"
    )


def _convert_native_sync(
    input_path: Path,
    output_path: Path,
    input_format: str,
    output_format: str,
) -> Path:
    """Fast, pure-Python conversions for Markdown, JSON, YAML, CSV, and XLSX."""
    inp = input_format.lower()
    out = output_format.lower()

    if inp == "md" and out == "html":
        text = input_path.read_text(encoding="utf-8", errors="replace")
        output_path.write_text(_render_markdown_html(text, input_path.stem), encoding="utf-8")
        return output_path

    if inp == "json" and out == "yaml":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        output_path.write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return output_path

    if inp in ("yaml", "yml") and out == "json":
        data = yaml.safe_load(input_path.read_text(encoding="utf-8"))
        output_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return output_path

    if inp == "csv" and out == "json":
        with input_path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        output_path.write_text(
            json.dumps(rows, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return output_path

    if inp == "json" and out == "csv":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise ValueError("JSON must be an object or a non-empty array of objects to convert to CSV")
        headers: list[str] = []
        seen: set[str] = set()
        for row in data:
            if isinstance(row, dict):
                for key in row.keys():
                    if key not in seen:
                        seen.add(key)
                        headers.append(str(key))
        with output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            for row in data:
                if isinstance(row, dict):
                    flat = {
                        k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                        for k, v in row.items()
                    }
                    writer.writerow(flat)
        return output_path

    if inp == "csv" and out == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        with input_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                ws.append(row)
        wb.save(output_path)
        return output_path

    if inp == "xlsx" and out == "csv":
        wb = openpyxl.load_workbook(input_path, read_only=True, data_only=True)
        ws = wb.active
        with output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            for row in ws.iter_rows(values_only=True):
                writer.writerow(["" if cell is None else cell for cell in row])
        wb.close()
        return output_path

    if inp == "xlsx" and out == "json":
        wb = openpyxl.load_workbook(input_path, read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        raw_headers = next(rows_iter, None)
        if not raw_headers:
            records = []
        else:
            headers = [str(h) if h is not None else f"col_{idx + 1}" for idx, h in enumerate(raw_headers)]
            records = [
                {headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers))}
                for row in rows_iter
            ]
        wb.close()
        output_path.write_text(
            json.dumps(records, indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8",
        )
        return output_path

    raise ValueError(f"No native converter for {inp} -> {out}")


async def convert_document_file(
    input_path: Path,
    output_path: Path,
    input_format: str,
    output_format: str = "pdf",
) -> Path:
    """Convert a document file on disk to the requested format."""
    inp = input_format.lower().lstrip(".")
    out = output_format.lower().lstrip(".")

    if not is_valid_document_conversion(inp, out):
        raise ValueError(f"Unsupported document conversion: {inp} -> {out}")

    if not requires_libreoffice(inp, out):
        return await asyncio.to_thread(_convert_native_sync, input_path, output_path, inp, out)

    lo_cmd = get_libreoffice_command()
    if not lo_cmd:
        raise RuntimeError("LibreOffice is not installed on the server")

    async with _get_semaphore():
        with tempfile.TemporaryDirectory(prefix="lo_job_") as work_dir:
            work_path = Path(work_dir)
            profile_dir = work_path / "profile"
            profile_dir.mkdir(exist_ok=True)

            # For Markdown -> PDF/DOCX, pre-render clean HTML first so formatting is preserved
            if inp == "md":
                md_text = input_path.read_text(encoding="utf-8", errors="replace")
                source_file = work_path / "input.html"
                source_file.write_text(_render_markdown_html(md_text, input_path.stem), encoding="utf-8")
            else:
                source_file = work_path / f"input.{inp}"
                shutil.copy2(input_path, source_file)

            cmd = [
                lo_cmd,
                f"-env:UserInstallation=file://{profile_dir}",
                "--headless",
                "--nologo",
                "--nodefault",
                "--nofirststartwizard",
                "--convert-to", out,
                "--outdir", str(work_path),
                str(source_file),
            ]

            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=SUBPROCESS_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                process.kill()
                await process.communicate()
                raise RuntimeError(f"Document conversion timed out after {SUBPROCESS_TIMEOUT_SECONDS}s")
            except asyncio.CancelledError:
                process.kill()
                await process.communicate()
                raise

            if process.returncode != 0:
                err_text = (stderr or stdout).decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"LibreOffice conversion failed: {err_text or 'Unknown error'}")

            produced = work_path / f"input.{out}"
            if not produced.exists():
                matches = list(work_path.glob(f"*.{out}"))
                if not matches:
                    raise RuntimeError("LibreOffice finished without producing an output file")
                produced = matches[0]

            shutil.move(str(produced), str(output_path))
            return output_path


async def convert_document(
    input_bytes: bytes,
    input_format: str,
    output_format: str = "pdf",
) -> bytes:
    """Backwards-compatible in-memory conversion helper."""
    with tempfile.TemporaryDirectory() as tmp:
        in_path = Path(tmp) / f"in.{input_format.lstrip('.')}"
        out_path = Path(tmp) / f"out.{output_format.lstrip('.')}"
        in_path.write_bytes(input_bytes)
        await convert_document_file(in_path, out_path, input_format, output_format)
        return out_path.read_bytes()
