"""Validate uploaded images and store them under the media directory."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from app.errors import AppError

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 50_000_000

_ACCEPTED_DECODERS = ("JPEG", "PNG", "WEBP")
# MPO is the JPEG variant many phone cameras produce. Pillow reports it under its own name.
_FORMAT_DETAILS = {
    "JPEG": ("image/jpeg", "jpg"),
    "MPO": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}


@dataclass(frozen=True)
class ValidatedImage:
    """An upload that decoded successfully, with the facts stored in the photo table."""

    data: bytes
    sha256: str
    mime_type: str
    extension: str
    width: int
    height: int


def _invalid_image() -> AppError:
    return AppError(415, "unsupported_image", "Each photo must be a valid JPEG, PNG or WebP image")


def _too_many_pixels() -> AppError:
    return AppError(413, "image_too_large", "Each photo must be at most 50 megapixels")


def validate_image(data: bytes) -> ValidatedImage:
    """Decode the image and describe it. Trusts the bytes, never the client's content type."""
    if len(data) > MAX_IMAGE_BYTES:
        raise AppError(413, "image_too_large", "Each photo must be at most 10 MB")
    try:
        with Image.open(BytesIO(data), formats=_ACCEPTED_DECODERS) as image:
            width, height = image.size
            if width * height > MAX_IMAGE_PIXELS:
                raise _too_many_pixels()
            image_format = image.format
            image.load()  # Decoding the pixels catches truncated and corrupt files.
    except Image.DecompressionBombError as exc:
        raise _too_many_pixels() from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise _invalid_image() from exc

    if image_format not in _FORMAT_DETAILS:
        raise _invalid_image()
    mime_type, extension = _FORMAT_DETAILS[image_format]
    return ValidatedImage(
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        mime_type=mime_type,
        extension=extension,
        width=width,
        height=height,
    )


def read_uploads(uploads: Sequence[UploadFile], max_images: int) -> list[ValidatedImage]:
    """Check the number of files, then read and validate each one."""
    if len(uploads) > max_images:
        raise AppError(422, "too_many_images", f"Upload at most {max_images} photos")
    # One byte past the limit is enough to know a file is too big without reading it all.
    return [validate_image(upload.file.read(MAX_IMAGE_BYTES + 1)) for upload in uploads]


def media_url(relative_path: str) -> str:
    """Return the public URL of a file in the media directory."""
    return f"/media/{relative_path}"


def media_path(media_root: Path, url: str) -> Path:
    """Return where the file behind a /media/... URL is stored."""
    return media_root / url.removeprefix("/media/")


def write_media_file(media_root: Path, relative_path: str, data: bytes) -> None:
    """Write a file into the media directory, creating folders as needed."""
    destination = media_root / relative_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
