"""
Image Converter Service
Handles conversion between image formats with EXIF auto-orientation,
safe color mode conversion, optional resizing, metadata stripping,
ICO generation, and image-to-PDF export.
"""

import asyncio
import io
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps
import pillow_heif

from ..config import IMAGE_CONCURRENCY

# Register HEIF/HEIC opener with Pillow
pillow_heif.register_heif_opener()

SUPPORTED_INPUT_FORMATS = {
    "png", "jpg", "jpeg", "heic", "heif", "webp",
    "bmp", "gif", "tiff", "tif", "ico",
}
SUPPORTED_OUTPUT_FORMATS = {
    "jpg", "jpeg", "png", "webp", "bmp", "tiff", "ico", "pdf",
}

FORMAT_MAP = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "png": "PNG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "tif": "TIFF",
    "ico": "ICO",
    "pdf": "PDF",
}

_image_semaphore: Optional[asyncio.Semaphore] = None


def _get_semaphore() -> asyncio.Semaphore:
    global _image_semaphore
    if _image_semaphore is None:
        _image_semaphore = asyncio.Semaphore(IMAGE_CONCURRENCY)
    return _image_semaphore


def get_output_format(format_str: str) -> str:
    """Get Pillow format string from extension."""
    return FORMAT_MAP.get(format_str.lower(), format_str.upper())


def _prepare_rgb(image: Image.Image) -> Image.Image:
    """Convert any Pillow image mode safely to RGB, compositing transparency onto white."""
    if image.mode == "RGB":
        return image
    if image.mode in ("RGBA", "LA", "PA"):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode == "P":
        if "transparency" in image.info:
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
        return image.convert("RGB")
    if image.mode.startswith("I;16"):
        # Downscale 16-bit grayscale cleanly to 8-bit
        scaled = image.point(lambda i: i * (1.0 / 256.0)).convert("L")
        return scaled.convert("RGB")
    return image.convert("RGB")


def _prepare_rgba(image: Image.Image) -> Image.Image:
    """Convert image safely for alpha-capable formats (PNG, WebP, ICO)."""
    if image.mode in ("RGB", "RGBA", "L", "LA"):
        return image
    if image.mode == "P":
        return image.convert("RGBA" if "transparency" in image.info else "RGB")
    if image.mode.startswith("I;16"):
        return image.point(lambda i: i * (1.0 / 256.0)).convert("L")
    return image.convert("RGBA" if "A" in image.getbands() else "RGB")


def convert_image_file_sync(
    input_path: Path,
    output_path: Path,
    input_format: str,
    output_format: str,
    quality: int = 90,
    max_dimension: Optional[int] = None,
    strip_metadata: bool = False,
) -> Path:
    """Convert an image on disk to another format."""
    input_format = input_format.lower().lstrip(".")
    output_format = output_format.lower().lstrip(".")

    if input_format not in SUPPORTED_INPUT_FORMATS:
        raise ValueError(f"Unsupported input image format: {input_format}")
    if output_format not in SUPPORTED_OUTPUT_FORMATS:
        raise ValueError(f"Unsupported output image format: {output_format}")

    quality = max(1, min(100, int(quality)))

    with Image.open(input_path) as raw_img:
        # Fix iPhone / camera EXIF orientation before doing anything else
        image = ImageOps.exif_transpose(raw_img)

        # Preserve EXIF if requested and available (after transpose, orientation is already applied)
        exif_bytes = None
        if not strip_metadata:
            exif = image.getexif()
            if exif:
                # Reset Orientation tag to 1 since pixels are already transposed
                exif[274] = 1
                exif_bytes = exif.tobytes()

        # Optional downscaling (never upscale)
        if max_dimension and max_dimension > 0:
            if max(image.width, image.height) > max_dimension:
                image = image.copy()
                image.thumbnail(
                    (max_dimension, max_dimension),
                    Image.Resampling.LANCZOS,
                )

        if output_format in ("jpg", "jpeg", "bmp", "pdf"):
            image = _prepare_rgb(image)
        elif output_format == "ico":
            image = _prepare_rgba(image).convert("RGBA")
        else:
            image = _prepare_rgba(image)

        pillow_format = get_output_format(output_format)
        save_kwargs: dict = {"format": pillow_format}

        if output_format in ("jpg", "jpeg"):
            save_kwargs["quality"] = quality
            save_kwargs["optimize"] = True
            save_kwargs["progressive"] = True
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
        elif output_format == "webp":
            save_kwargs["quality"] = quality
            save_kwargs["method"] = 4
            if exif_bytes:
                save_kwargs["exif"] = exif_bytes
        elif output_format == "png":
            save_kwargs["optimize"] = True
        elif output_format == "ico":
            sizes = [(s, s) for s in (16, 32, 48, 64, 128, 256) if s <= max(image.width, image.height)]
            save_kwargs["sizes"] = sizes or [(32, 32)]
        elif output_format == "pdf":
            save_kwargs["resolution"] = 150.0

        image.save(output_path, **save_kwargs)

    return output_path


async def convert_image_file(
    input_path: Path,
    output_path: Path,
    input_format: str,
    output_format: str,
    quality: int = 90,
    max_dimension: Optional[int] = None,
    strip_metadata: bool = False,
) -> Path:
    """Async wrapper offloading Pillow work to a thread pool with bounded concurrency."""
    async with _get_semaphore():
        return await asyncio.to_thread(
            convert_image_file_sync,
            input_path,
            output_path,
            input_format,
            output_format,
            quality,
            max_dimension,
            strip_metadata,
        )


def convert_image(
    input_bytes: bytes,
    input_format: str,
    output_format: str,
    quality: int = 90,
) -> bytes:
    """Backwards-compatible in-memory conversion helper."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        in_path = Path(tmp) / f"in.{input_format.lstrip('.')}"
        out_path = Path(tmp) / f"out.{output_format.lstrip('.')}"
        in_path.write_bytes(input_bytes)
        convert_image_file_sync(in_path, out_path, input_format, output_format, quality)
        return out_path.read_bytes()


def image_to_pdf_bytes_sync(input_path: Path) -> bytes:
    """Convert a single image file into a single-page PDF in memory."""
    with Image.open(input_path) as raw_img:
        img = _prepare_rgb(ImageOps.exif_transpose(raw_img))
        buf = io.BytesIO()
        img.save(buf, format="PDF", resolution=150.0)
        return buf.getvalue()
