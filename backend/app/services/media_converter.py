"""
Media Converter Service (Audio & Video)
Uses FFmpeg for reliable, memory-efficient disk-to-disk conversion on Raspberry Pi.
"""

import asyncio
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Optional

from ..config import AUDIO_VIDEO_CONCURRENCY, FFMPEG_THREADS, SUBPROCESS_TIMEOUT_SECONDS

AUDIO_INPUT_FORMATS = {
    "m4a", "mp3", "wav", "flac", "ogg", "opus", "aac",
    "wma", "aiff", "aif", "amr", "caf", "mka", "ac3",
}
AUDIO_OUTPUT_FORMATS = {"mp3", "wav", "flac", "m4a", "ogg", "opus"}

VIDEO_INPUT_FORMATS = {
    "mp4", "mov", "mkv", "avi", "webm", "m4v", "flv", "wmv", "ts", "3gp",
}
VIDEO_OUTPUT_FORMATS = {"mp4", "webm", "gif"}

VALID_BITRATES = {"96k", "128k", "160k", "192k", "256k", "320k"}
VALID_SAMPLE_RATES = {22050, 44100, 48000}
VALID_VIDEO_RESOLUTIONS = {480, 720, 1080}

_media_semaphore: Optional[asyncio.Semaphore] = None


def _get_semaphore() -> asyncio.Semaphore:
    global _media_semaphore
    if _media_semaphore is None:
        _media_semaphore = asyncio.Semaphore(AUDIO_VIDEO_CONCURRENCY)
    return _media_semaphore


@lru_cache(maxsize=1)
def get_ffmpeg_command() -> Optional[str]:
    """Locate ffmpeg binary once and cache the result."""
    path = shutil.which("ffmpeg")
    if path:
        return path
    for candidate in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if Path(candidate).is_file():
            return candidate
    return None


@lru_cache(maxsize=1)
def check_ffmpeg_available() -> bool:
    """Check once whether ffmpeg is installed and runnable."""
    cmd = get_ffmpeg_command()
    if not cmd:
        return False
    try:
        res = subprocess.run([cmd, "-version"], capture_output=True, timeout=5)
        return res.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def _extract_ffmpeg_error(stderr_bytes: bytes) -> str:
    text = stderr_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return "FFmpeg exited with an error"
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # Return the last couple of meaningful lines
    return " | ".join(lines[-3:])


async def _run_ffmpeg(cmd: list[str]) -> tuple[int, bytes]:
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
        return process.returncode or 0, stderr
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        raise RuntimeError(
            f"Conversion timed out after {SUBPROCESS_TIMEOUT_SECONDS}s"
        )
    except asyncio.CancelledError:
        process.kill()
        await process.communicate()
        raise


def _build_audio_cmd(
    ffmpeg: str,
    input_path: Path,
    output_path: Path,
    output_format: str,
    bitrate: str = "192k",
    sample_rate: Optional[int] = None,
    normalize: bool = False,
    preserve_cover: bool = True,
) -> list[str]:
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", str(input_path),
        "-threads", str(FFMPEG_THREADS),
        "-map_metadata", "0",
    ]

    # Map primary audio stream; optionally preserve embedded album art for MP3/M4A/FLAC
    if preserve_cover and output_format in ("mp3", "flac"):
        cmd += ["-map", "0:a:0", "-map", "0:v?"]
    else:
        cmd += ["-vn", "-map", "0:a:0"]

    if normalize:
        cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]

    if sample_rate and sample_rate in VALID_SAMPLE_RATES:
        cmd += ["-ar", str(sample_rate)]

    safe_bitrate = bitrate if bitrate in VALID_BITRATES else "192k"

    if output_format == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", safe_bitrate, "-id3v2_version", "3"]
        if preserve_cover:
            cmd += ["-c:v", "copy", "-disposition:v:0", "attached_pic"]
    elif output_format == "wav":
        cmd += ["-c:a", "pcm_s16le"]
    elif output_format == "flac":
        cmd += ["-c:a", "flac", "-compression_level", "5"]
        if preserve_cover:
            cmd += ["-c:v", "copy", "-disposition:v:0", "attached_pic"]
    elif output_format == "m4a":
        cmd += ["-c:a", "aac", "-b:a", safe_bitrate, "-movflags", "+faststart"]
    elif output_format == "ogg":
        cmd += ["-c:a", "libvorbis", "-b:a", safe_bitrate]
    elif output_format == "opus":
        cmd += ["-c:a", "libopus", "-b:a", safe_bitrate]
    else:
        raise ValueError(f"Unsupported audio output format: {output_format}")

    cmd.append(str(output_path))
    return cmd


async def convert_audio_file(
    input_path: Path,
    output_path: Path,
    output_format: str,
    bitrate: str = "192k",
    sample_rate: Optional[int] = None,
    normalize: bool = False,
    input_is_video: bool = False,
) -> Path:
    """
    Convert an audio file (or extract audio from video) to target audio format.
    Automatically retries without embedded cover art if unusual video/art streams fail muxing.
    """
    ffmpeg = get_ffmpeg_command()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed on the server")

    output_format = output_format.lower().lstrip(".")
    if output_format not in AUDIO_OUTPUT_FORMATS:
        raise ValueError(f"Unsupported audio output format: {output_format}")

    async with _get_semaphore():
        preserve_cover = not input_is_video and output_format in ("mp3", "flac")
        cmd = _build_audio_cmd(
            ffmpeg=ffmpeg,
            input_path=input_path,
            output_path=output_path,
            output_format=output_format,
            bitrate=bitrate,
            sample_rate=sample_rate,
            normalize=normalize,
            preserve_cover=preserve_cover,
        )
        rc, stderr = await _run_ffmpeg(cmd)

        # Fallback: some M4A files contain non-standard cover art streams that fail ID3 muxing.
        if rc != 0 and preserve_cover:
            if output_path.exists():
                output_path.unlink(missing_ok=True)
            fallback_cmd = _build_audio_cmd(
                ffmpeg=ffmpeg,
                input_path=input_path,
                output_path=output_path,
                output_format=output_format,
                bitrate=bitrate,
                sample_rate=sample_rate,
                normalize=normalize,
                preserve_cover=False,
            )
            rc, stderr = await _run_ffmpeg(fallback_cmd)

        if rc != 0:
            raise RuntimeError(f"Audio conversion failed: {_extract_ffmpeg_error(stderr)}")

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("Audio conversion produced an empty output file")

        return output_path


async def convert_video_file(
    input_path: Path,
    output_path: Path,
    output_format: str,
    resolution: Optional[int] = None,
) -> Path:
    """Convert a video file to MP4, WebM, or high-quality palette-optimized GIF."""
    ffmpeg = get_ffmpeg_command()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed on the server")

    output_format = output_format.lower().lstrip(".")
    if output_format not in VIDEO_OUTPUT_FORMATS:
        raise ValueError(f"Unsupported video output format: {output_format}")

    safe_res = resolution if resolution in VALID_VIDEO_RESOLUTIONS else None

    async with _get_semaphore():
        if output_format == "gif":
            max_width = min(safe_res or 640, 720)
            vf = (
                f"fps=12,scale='min({max_width},iw)':-1:flags=lanczos,"
                "split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
                "[s1][p]paletteuse=dither=bayer:bayer_scale=3"
            )
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel", "error",
                "-y",
                "-i", str(input_path),
                "-threads", str(FFMPEG_THREADS),
                "-vf", vf,
                "-loop", "0",
                str(output_path),
            ]
        elif output_format == "mp4":
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel", "error",
                "-y",
                "-i", str(input_path),
                "-threads", str(FFMPEG_THREADS),
            ]
            if safe_res:
                cmd += ["-vf", f"scale=-2:'min({safe_res},ih)'"]
            cmd += [
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "192k",
                "-movflags", "+faststart",
                str(output_path),
            ]
        elif output_format == "webm":
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel", "error",
                "-y",
                "-i", str(input_path),
                "-threads", str(FFMPEG_THREADS),
            ]
            if safe_res:
                cmd += ["-vf", f"scale=-2:'min({safe_res},ih)'"]
            cmd += [
                "-c:v", "libvpx-vp9",
                "-crf", "32",
                "-b:v", "0",
                "-deadline", "realtime",
                "-cpu-used", "6",
                "-c:a", "libopus",
                "-b:a", "128k",
                str(output_path),
            ]
        else:
            raise ValueError(f"Unsupported video output format: {output_format}")

        rc, stderr = await _run_ffmpeg(cmd)
        if rc != 0:
            raise RuntimeError(f"Video conversion failed: {_extract_ffmpeg_error(stderr)}")

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("Video conversion produced an empty output file")

        return output_path
