"""
Application configuration with sensible Raspberry Pi 5 defaults.
All settings can be overridden via environment variables in docker-compose.yml.
"""

import os
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


APP_VERSION = "2.0.0"

# Temporary storage for in-flight uploads and conversions
TEMP_DIR = Path(os.getenv("TEMP_DIR", "/tmp/format_converter"))
FILE_EXPIRY_MINUTES = _env_int("FILE_EXPIRY_MINUTES", 30)

# Upload and batch limits
MAX_FILE_SIZE_MB = _env_int("MAX_FILE_SIZE_MB", 500)
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
MAX_FILES_PER_BATCH = _env_int("MAX_FILES_PER_BATCH", 100)

# Concurrency pools tuned for Raspberry Pi 5 (4 cores, 4 GB RAM)
AUDIO_VIDEO_CONCURRENCY = max(1, _env_int("AUDIO_VIDEO_CONCURRENCY", 2))
IMAGE_CONCURRENCY = max(1, _env_int("IMAGE_CONCURRENCY", 3))
DOCUMENT_CONCURRENCY = max(1, _env_int("DOCUMENT_CONCURRENCY", 1))
FFMPEG_THREADS = max(1, _env_int("FFMPEG_THREADS", 2))

# Subprocess execution timeout (seconds)
SUBPROCESS_TIMEOUT_SECONDS = max(30, _env_int("SUBPROCESS_TIMEOUT_SECONDS", 300))

# Optional IP rate limiting (off by default for self-hosted LAN usage)
RATE_LIMIT_ENABLED = _env_bool("RATE_LIMIT_ENABLED", False)
MAX_CONVERSIONS_PER_DAY = _env_int("MAX_CONVERSIONS_PER_DAY", 1000)
