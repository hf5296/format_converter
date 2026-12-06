# Format Converter

Self-hosted file format converter built with FastAPI, FFmpeg, Pillow, LibreOffice, and Poppler — tuned for Raspberry Pi 5 (4 GB RAM / ARM64) and usable completely offline on your local network.

## Features

- **Audio (Bulk FFmpeg)**: Convert `M4A`, `WAV`, `FLAC`, `OGG`, `OPUS`, `AAC`, `WMA`, `AIFF`, `AMR`, `CAF` → `MP3`, `WAV`, `FLAC`, `M4A`, `OGG`, `OPUS`. Supports configurable bitrates (128k–320k), sample rate selection, EBU R128 loudness normalization, metadata preservation, and automatic fallback when unusual cover-art streams fail ID3 muxing.
- **Audio Extraction from Video**: Drop `MP4`, `MOV`, `MKV`, `AVI`, `WebM` and export directly to `MP3`, `WAV`, `M4A`, or `FLAC`.
- **Images**: Convert `HEIC/HEIF`, `PNG`, `JPG`, `WebP`, `BMP`, `GIF`, `TIFF`, `ICO` → `JPG`, `PNG`, `WebP`, `BMP`, `TIFF`, `ICO`, `PDF`. Includes automatic EXIF orientation fixing (no sideways iPhone photos), quality slider, max-dimension resizing, and optional EXIF/GPS metadata stripping.
- **Documents & Data**:
  - Office & Markdown (`DOCX`, `DOC`, `ODT`, `RTF`, `TXT`, `MD`, `HTML`, `XLSX`, `XLS`, `ODS`, `PPTX`, `PPT`, `ODP`) → `PDF` (and Office text/sheet conversions)
  - Structured data: `JSON ↔ YAML`, `CSV ↔ XLSX`, `CSV ↔ JSON`, `XLSX → JSON`, `MD → HTML`
- **PDF Tools**:
  - **PDF → PNG / JPG** (configurable DPI; multi-page PDFs returned as a ZIP)
  - **Combine to PDF**: Merge multiple PDFs and/or images (HEIC, JPG, PNG, WebP) in custom order into one PDF
- **Reliable Bulk Workflow**:
  - Drag-and-drop folders or up to 100 files at once (plus `Ctrl/Cmd+V` clipboard image paste)
  - Per-file target format overrides so mixed batches convert in one run
  - Real upload progress, cancel mid-batch, per-file error details, and 1-click retry for failed files
  - Zero-CDN offline STORE-mode ZIP packaging with UTF-8/Unicode filename support
  - Disk-streamed uploads and automatic temp cleanup to prevent OOM or SD card fill-up on a Raspberry Pi

## Updating & Restarting on Raspberry Pi 5

```bash
cd ~/Projects/format_converter
git pull origin main
docker compose up -d --build
```

The container keeps the same name (`format-converter`) and port (`8085` → `http://192.168.0.2:8085`).

> If you manage the stack in Portainer, pull the latest commits and redeploy/rebuild the stack with **Re-pull image / Build** enabled, or run `docker compose up -d --build` over SSH.

## Configuration (Environment Variables)

Configured in `docker-compose.yml` with Raspberry Pi 5 defaults:

| Variable | Default | Description |
|----------|---------|-------------|
| `AUDIO_VIDEO_CONCURRENCY` | `2` | Max simultaneous FFmpeg jobs |
| `IMAGE_CONCURRENCY` | `3` | Max simultaneous Pillow jobs |
| `DOCUMENT_CONCURRENCY` | `1` | Max simultaneous LibreOffice jobs |
| `FFMPEG_THREADS` | `2` | Threads per FFmpeg process |
| `MAX_FILE_SIZE_MB` | `500` | Max upload size per file |
| `MAX_FILES_PER_BATCH` | `100` | Max files per batch / queue |
| `SUBPROCESS_TIMEOUT_SECONDS` | `300` | Timeout for FFmpeg / LibreOffice / Poppler |
| `RATE_LIMIT_ENABLED` | `false` | Enable IP daily rate limiting (useful if exposed publicly) |
| `MAX_CONVERSIONS_PER_DAY` | `1000` | Daily limit when `RATE_LIMIT_ENABLED=true` |

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Web interface |
| `/api/health` | GET | Cached engine availability (`ffmpeg`, `pillow`, `libreoffice`, `poppler`) |
| `/api/presets` | GET | Quick conversion presets |
| `/api/formats` | GET | Full input → output format matrix and limits |
| `/api/convert` | POST | Convert a single file (disk-streamed) |
| `/api/batch-convert` | POST | Convert multiple files into a server-side ZIP |
| `/api/merge-pdf` | POST | Combine multiple PDFs and/or images into one PDF |
| `/api/limits` | GET | Active file size, batch, and rate limits |

## License

MIT
