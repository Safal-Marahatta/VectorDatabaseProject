"""Image embedders. Each one turns images into L2-normalized vectors.

Only the image encoder is used. New model families implement the Embedder protocol and
are added to create_embedder.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO, Protocol

import numpy as np
import open_clip
import torch
from PIL import Image, ImageOps

from app.config import Settings


class Embedder(Protocol):
    """Anything that can embed a batch of images."""

    dim: int

    def embed(self, images: Sequence[Image.Image]) -> np.ndarray:
        """Return an array of shape (len(images), dim) with unit-length rows."""
        ...


def prepare_image(source: Path | BinaryIO) -> Image.Image:
    """Decode an image in RGB, turned upright according to its EXIF orientation."""
    with Image.open(source) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """Scale each row to unit length. All-zero rows are left unchanged."""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(norms == 0, 1, norms)


class ClipEmbedder:
    """OpenCLIP image encoder. Loading is slow, so create one and reuse it."""

    def __init__(self, model_name: str, pretrained: str, dim: int) -> None:
        self.dim = dim
        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        model, _, self._preprocess = open_clip.create_model_and_transforms(
            model_name,
            pretrained=pretrained,
            device=self._device,
            # OpenAI trained these weights with QuickGELU. The plain ViT-B-32 config uses GELU,
            # which runs without error but produces substantially different embeddings.
            force_quick_gelu=pretrained == "openai",
        )
        self._model = model.eval()

    def embed(self, images: Sequence[Image.Image]) -> np.ndarray:
        """Embed a batch of images. See Embedder.embed."""
        if not images:
            return np.empty((0, self.dim), dtype=np.float32)
        batch = torch.stack([self._preprocess(image.convert("RGB")) for image in images])
        with torch.inference_mode():
            features = self._model.encode_image(batch.to(self._device))
        vectors = features.cpu().numpy().astype(np.float32)
        if vectors.shape[1] != self.dim:
            raise ValueError(f"Model produced {vectors.shape[1]} dims, expected {self.dim}")
        return l2_normalize(vectors)


def create_embedder(settings: Settings) -> Embedder:
    """Build the embedder selected by the configuration."""
    return ClipEmbedder(settings.model_name, settings.model_pretrained, settings.embed_dim)
