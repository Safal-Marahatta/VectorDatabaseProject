"""Image validation: decided by the file's contents, not by what the client claims."""

import hashlib
from io import BytesIO

import pytest
from fastapi import UploadFile
from PIL import Image

from app.errors import AppError
from app.services.storage import MAX_IMAGE_BYTES, read_uploads, validate_image
from tests.conftest import image_bytes


@pytest.mark.parametrize(
    ("image_format", "mime_type", "extension"),
    [("JPEG", "image/jpeg", "jpg"), ("PNG", "image/png", "png"), ("WEBP", "image/webp", "webp")],
)
def test_accepts_supported_formats(image_format: str, mime_type: str, extension: str) -> None:
    data = image_bytes(image_format=image_format, size=(30, 20))
    result = validate_image(data)
    assert (result.mime_type, result.extension) == (mime_type, extension)
    assert (result.width, result.height) == (30, 20)
    assert result.sha256 == hashlib.sha256(data).hexdigest()


def _assert_rejected(data: bytes, status_code: int, code: str) -> None:
    with pytest.raises(AppError) as caught:
        validate_image(data)
    assert (caught.value.status_code, caught.value.code) == (status_code, code)


def test_rejects_other_image_formats() -> None:
    _assert_rejected(image_bytes(image_format="GIF"), 415, "unsupported_image")


def test_rejects_files_that_are_not_images() -> None:
    _assert_rejected(b"<script>alert(1)</script>", 415, "unsupported_image")


def test_rejects_truncated_images() -> None:
    buffer = BytesIO()
    Image.effect_noise((200, 200), 80).convert("RGB").save(buffer, format="JPEG")
    data = buffer.getvalue()
    _assert_rejected(data[: len(data) // 2], 415, "unsupported_image")


def test_rejects_files_over_the_size_limit() -> None:
    _assert_rejected(image_bytes() + b"\0" * MAX_IMAGE_BYTES, 413, "image_too_large")


def test_accepts_extra_trailing_bytes_within_the_limit() -> None:
    assert validate_image(image_bytes() + b"\0" * 1024).mime_type == "image/jpeg"


def test_rejects_images_with_too_many_pixels() -> None:
    _assert_rejected(image_bytes(image_format="PNG", size=(8000, 7000)), 413, "image_too_large")


def _upload_file(data: bytes) -> UploadFile:
    return UploadFile(file=BytesIO(data), filename="photo.jpg")


def test_read_uploads_rejects_too_many_files() -> None:
    with pytest.raises(AppError) as caught:
        read_uploads([_upload_file(image_bytes())] * 3, max_images=2)
    assert caught.value.code == "too_many_images"


def test_read_uploads_detects_oversized_file_without_reading_all_of_it() -> None:
    data = BytesIO(image_bytes() + b"\0" * (MAX_IMAGE_BYTES * 2))
    with pytest.raises(AppError):
        read_uploads([UploadFile(file=data, filename="big.jpg")], max_images=1)
    assert data.tell() == MAX_IMAGE_BYTES + 1
