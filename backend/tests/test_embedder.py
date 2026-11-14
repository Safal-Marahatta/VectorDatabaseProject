"""Vector normalization, image preparation, and the real CLIP encoder."""

import warnings
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from app.services.embedder import ClipEmbedder, l2_normalize, prepare_image


def test_l2_normalize_gives_unit_rows() -> None:
    result = l2_normalize(np.array([[3.0, 4.0], [0.0, 2.0]]))
    assert np.allclose(np.linalg.norm(result, axis=1), 1.0)
    assert np.allclose(result[0], [0.6, 0.8])


def test_l2_normalize_leaves_zero_vectors_alone() -> None:
    assert np.array_equal(l2_normalize(np.zeros((1, 3))), np.zeros((1, 3)))


def _image_file(image: Image.Image, **save_options: object) -> BytesIO:
    buffer = BytesIO()
    image.save(buffer, format="JPEG", **save_options)
    buffer.seek(0)
    return buffer


def test_prepare_image_applies_exif_rotation() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 degrees to display"
    image = prepare_image(_image_file(Image.new("RGB", (40, 20)), exif=exif))
    assert image.size == (20, 40)


def test_prepare_image_converts_to_rgb() -> None:
    buffer = BytesIO()
    Image.new("RGBA", (8, 8)).save(buffer, format="PNG")
    buffer.seek(0)
    assert prepare_image(buffer).mode == "RGB"


def _gradient(flip: bool = False, gain: float = 1.0) -> Image.Image:
    x = np.linspace(0, 1, 224)
    y = np.linspace(0, 1, 224)
    red, green = np.meshgrid(x, y)
    pixels = np.stack([red, green, (red + green) / 2], axis=2)
    if flip:
        pixels = 1 - pixels[::-1, ::-1, ::-1]
    return Image.fromarray((np.clip(pixels * gain, 0, 1) * 255).astype(np.uint8))


def _checkerboard() -> Image.Image:
    cells = (np.indices((224, 224)).sum(axis=0) // 16) % 2
    return Image.fromarray((np.stack([cells] * 3, axis=2) * 255).astype(np.uint8))


@pytest.fixture(scope="module")
def clip() -> ClipEmbedder:
    return ClipEmbedder("ViT-B-32", "openai", 512)


@pytest.mark.model
def test_clip_returns_normalized_512_dim_vectors(clip: ClipEmbedder) -> None:
    vectors = clip.embed([_gradient(), _checkerboard()])
    assert vectors.shape == (2, 512)
    assert vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)


@pytest.mark.model
def test_clip_handles_an_empty_batch(clip: ClipEmbedder) -> None:
    assert clip.embed([]).shape == (0, 512)


@pytest.mark.model
def test_clip_is_deterministic(clip: ClipEmbedder) -> None:
    assert np.allclose(clip.embed([_gradient()]), clip.embed([_gradient()]), atol=1e-5)


@pytest.mark.model
def test_clip_batching_does_not_change_results(clip: ClipEmbedder) -> None:
    together = clip.embed([_gradient(), _checkerboard()])
    separate = np.vstack([clip.embed([_gradient()]), clip.embed([_checkerboard()])])
    assert np.allclose(together, separate, atol=1e-4)


@pytest.mark.model
def test_clip_scores_a_near_copy_above_a_different_image(clip: ClipEmbedder) -> None:
    original, near_copy, different = clip.embed(
        [_gradient(), _gradient(gain=0.95), _checkerboard()]
    )
    assert float(original @ near_copy) > float(original @ different)


@pytest.mark.model
def test_openai_weights_are_loaded_with_their_training_activation() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        ClipEmbedder("ViT-B-32", "openai", 512)
    assert not [w for w in caught if "QuickGELU" in str(w.message)]


@pytest.mark.model
def test_clip_rejects_a_wrong_dimension_setting() -> None:
    wrong = ClipEmbedder("ViT-B-32", "openai", 384)
    with pytest.raises(ValueError, match="512 dims, expected 384"):
        wrong.embed([_gradient()])
