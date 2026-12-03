"""Frozen MiniLM (all-MiniLM-L6-v2) embedding generation and caching.

All MiniLM parameters remain frozen (`requires_grad=False`) in `.eval()` mode
under `torch.inference_mode()`. Supports single-query embeddings, page-bounded
chunk embeddings, document-level aggregated embeddings, and persistent caching.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_DATASETS_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import numpy as np
import torch
from sentence_transformers import SentenceTransformer

from intelligence.ocr import (
    ERROR_MODEL_UNAVAILABLE,
    IntelligenceError,
    find_repeated_header_footer_lines,
    normalize_text_for_inference,
)

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 384
MINILM_MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
PREPROCESSING_VERSION = "v2.0-nfkc-headerstrip"

TARGET_CHUNK_TOKENS = 200
CHUNK_OVERLAP_TOKENS = 30
EMBED_BATCH_SIZE = int(os.environ.get("INTELLIGENCE_EMBED_BATCH_SIZE", "24"))

_TORCH_THREADS = int(os.environ.get("INTELLIGENCE_TORCH_THREADS", "2"))
try:
    torch.set_num_threads(max(1, _TORCH_THREADS))
except Exception:
    pass

_MODEL_LOCK = threading.Lock()
_EMBEDDING_MODEL: SentenceTransformer | None = None


def _resolve_minilm_source() -> tuple[str, bool]:
    """Return local path to MiniLM snapshot if present, else local HF model id."""
    model_dir_env = os.environ.get("MODEL_DIR", "").strip()
    candidate_dirs = []
    if model_dir_env:
        candidate_dirs.append(Path(model_dir_env) / "minilm")
        candidate_dirs.append(Path(model_dir_env))
    repo_backend_models = Path(__file__).resolve().parent.parent / "models" / "minilm"
    candidate_dirs.append(repo_backend_models)

    for cand in candidate_dirs:
        if cand.is_dir() and (cand / "config.json").is_file():
            return str(cand), True

    return MINILM_MODEL_ID, False


def get_embedding_model() -> SentenceTransformer:
    """Load and freeze local all-MiniLM-L6-v2 once per process (no downloads)."""
    global _EMBEDDING_MODEL
    if _EMBEDDING_MODEL is not None:
        return _EMBEDDING_MODEL

    with _MODEL_LOCK:
        if _EMBEDDING_MODEL is not None:
            return _EMBEDDING_MODEL

        source, is_local_dir = _resolve_minilm_source()
        try:
            model = SentenceTransformer(
                source,
                device="cpu",
                local_files_only=True,
                trust_remote_code=False,
            )
            model.eval()
            for param in model.parameters():
                param.requires_grad_(False)

            dim = (
                model.get_embedding_dimension()
                if hasattr(model, "get_embedding_dimension")
                else model.get_sentence_embedding_dimension()
            )
            if dim != EMBEDDING_DIM:
                raise IntelligenceError(
                    ERROR_MODEL_UNAVAILABLE,
                    f"Loaded embedding model has unexpected dimension {dim} (expected {EMBEDDING_DIM}).",
                )
            _EMBEDDING_MODEL = model
            logger.info(
                "Loaded frozen MiniLM model (local_dir=%s, max_seq_length=%s)",
                is_local_dir,
                getattr(model, "max_seq_length", None),
            )
            return _EMBEDDING_MODEL
        except IntelligenceError:
            raise
        except Exception as exc:
            raise IntelligenceError(
                ERROR_MODEL_UNAVAILABLE,
                f"Local all-MiniLM-L6-v2 model unavailable offline: {exc}",
            ) from exc


def chunk_text_by_tokens(
    text: str,
    tokenizer: Any,
    *,
    target_tokens: int = TARGET_CHUNK_TOKENS,
    overlap_tokens: int = CHUNK_OVERLAP_TOKENS,
    max_seq_len: int = 256,
) -> list[str]:
    """Split text into overlapping token-bounded chunks within model max_seq_length."""
    if not text or not text.strip():
        return []

    effective_max = min(target_tokens, max(64, max_seq_len - 8))
    effective_overlap = min(overlap_tokens, effective_max // 3)
    stride = max(32, effective_max - effective_overlap)

    prev_max_len = getattr(tokenizer, "model_max_length", 512)
    try:
        tokenizer.model_max_length = 1_000_000
        encoded = tokenizer(
            text,
            add_special_tokens=False,
            truncation=False,
            return_attention_mask=False,
            return_token_type_ids=False,
        )
    finally:
        tokenizer.model_max_length = prev_max_len
    input_ids: list[int] = encoded["input_ids"]
    if not input_ids:
        return []

    chunks: list[str] = []
    pos = 0
    while pos < len(input_ids):
        window = input_ids[pos : pos + effective_max]
        decoded = tokenizer.decode(window, skip_special_tokens=True).strip()
        if decoded:
            chunks.append(decoded)
        if pos + effective_max >= len(input_ids):
            break
        pos += stride
    return chunks


def validate_vector(vec: np.ndarray | list[float]) -> list[float]:
    """Ensure vector is a finite, nonzero-norm, L2-normalized 384-element Python list."""
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.shape[0] != EMBEDDING_DIM:
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            f"Invalid embedding length {arr.shape[0]} (expected {EMBEDDING_DIM}).",
        )
    if not np.all(np.isfinite(arr)):
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            "Embedding model produced non-finite (NaN/Inf) values.",
        )
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-8:
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            "Embedding model produced a zero-norm vector.",
        )
    arr = arr / norm
    return [float(x) for x in arr.tolist()]


def encode_texts(texts: list[str], *, batch_size: int = EMBED_BATCH_SIZE) -> np.ndarray:
    """Encode a list of texts using frozen MiniLM under torch.inference_mode()."""
    if not texts:
        return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
    model = get_embedding_model()
    with torch.inference_mode():
        vecs = model.encode(
            texts,
            batch_size=min(batch_size, max(1, len(texts))),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
    arr = np.asarray(vecs, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    return arr


def embed_query(text: str) -> list[float]:
    """Generate a normalized 384-dimensional embedding vector for a search query."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Query text must be a non-empty string.")

    cleaned = normalize_text_for_inference(text)
    if not cleaned:
        raise ValueError("Query text must contain readable characters.")

    bounded = cleaned[:2000]
    arr = encode_texts([bounded], batch_size=1)
    return validate_vector(arr[0])


def embed_pages(
    pages: list[dict[str, Any]],
    progress: Callable[[str, int], None] | None = None,
) -> list[dict[str, Any]]:
    """Generate page-bounded 384-d embeddings for all readable document pages."""
    if not pages:
        return []

    model = get_embedding_model()
    tokenizer = model.tokenizer
    max_seq_len = int(getattr(model, "max_seq_length", 256) or 256)
    repeated_lines = find_repeated_header_footer_lines(pages)

    chunk_specs: list[dict[str, Any]] = []
    chunk_texts: list[str] = []
    chunk_idx = 0

    for page in pages:
        page_num = int(page["page_number"])
        raw_text = page.get("text") or ""
        norm_text = normalize_text_for_inference(raw_text, repeated_lines=repeated_lines)
        if not norm_text:
            continue
        page_chunks = chunk_text_by_tokens(
            norm_text,
            tokenizer,
            target_tokens=TARGET_CHUNK_TOKENS,
            overlap_tokens=CHUNK_OVERLAP_TOKENS,
            max_seq_len=max_seq_len,
        )
        for c_text in page_chunks:
            chunk_specs.append(
                {
                    "chunk_index": chunk_idx,
                    "page_number": page_num,
                    "text": c_text,
                }
            )
            chunk_texts.append(c_text)
            chunk_idx += 1

    if not chunk_texts:
        return []

    embeddings_out: list[dict[str, Any]] = []
    total = len(chunk_texts)
    for start in range(0, total, EMBED_BATCH_SIZE):
        batch = chunk_texts[start : start + EMBED_BATCH_SIZE]
        vecs = encode_texts(batch, batch_size=len(batch))
        for offset, vec in enumerate(vecs):
            spec = chunk_specs[start + offset]
            embeddings_out.append(
                {
                    "chunk_index": spec["chunk_index"],
                    "page_number": spec["page_number"],
                    "text": spec["text"],
                    "embedding": validate_vector(vec),
                }
            )
        if progress is not None:
            pct = 76 + int(9 * min(total, start + len(batch)) / total)
            progress("EMBEDDING", max(76, min(85, pct)))

    return embeddings_out


def aggregate_chunk_embeddings(chunks: list[dict[str, Any]]) -> list[float]:
    """Pool chunk vectors into a single normalized 384-d document embedding."""
    if not chunks:
        raise IntelligenceError(ERROR_MODEL_UNAVAILABLE, "Cannot aggregate empty chunk list.")
    if len(chunks) == 1:
        return validate_vector(chunks[0]["embedding"])

    mat = np.asarray([c["embedding"] for c in chunks], dtype=np.float32)
    # Weight chunks slightly by character length so tiny trailing fragments do not dominate
    weights = np.asarray([max(1, len(c.get("text", ""))) for c in chunks], dtype=np.float32)
    weights = weights / np.sum(weights)
    pooled = np.sum(mat * weights[:, None], axis=0)
    return validate_vector(pooled)


def embed_document_text(
    pages_or_text: list[dict[str, Any]] | str,
) -> tuple[list[float], list[dict[str, Any]]]:
    """Compute (document_embedding_384d, chunk_embeddings) for pages or raw text."""
    if isinstance(pages_or_text, str):
        pages = [{"page_number": 1, "text": pages_or_text, "ocr_confidence": None, "method": "DIGITAL"}]
    else:
        pages = pages_or_text
    chunks = embed_pages(pages)
    if not chunks:
        raise ValueError("Document contains no readable text for embedding generation.")
    doc_vec = aggregate_chunk_embeddings(chunks)
    return doc_vec, chunks


class EmbeddingCache:
    """Reusable disk cache for document-level 384-d MiniLM embeddings."""

    def __init__(self, cache_dir: str | Path) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.meta_path = self.cache_dir / "embeddings_meta.json"
        self.vec_path = self.cache_dir / "embeddings_vectors.npz"
        self._meta: dict[str, dict[str, Any]] = {}
        self._vectors: dict[str, np.ndarray] = {}
        self._load()

    def _load(self) -> None:
        if self.meta_path.is_file():
            self._meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
        if self.vec_path.is_file():
            with np.load(self.vec_path, allow_pickle=False) as data:
                self._vectors = {k: data[k].astype(np.float32) for k in data.files}

    @staticmethod
    def text_hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get(self, doc_id: str, text: str) -> list[float] | None:
        entry = self._meta.get(doc_id)
        if not entry:
            return None
        if (
            entry.get("text_hash") != self.text_hash(text)
            or entry.get("model_id") != MINILM_MODEL_ID
            or entry.get("preprocessing_version") != PREPROCESSING_VERSION
        ):
            return None
        vec = self._vectors.get(doc_id)
        if vec is None:
            return None
        return validate_vector(vec)

    def put(
        self,
        doc_id: str,
        text: str,
        vector: list[float] | np.ndarray,
        *,
        chunk_count: int = 1,
    ) -> list[float]:
        valid = validate_vector(vector)
        self._vectors[doc_id] = np.asarray(valid, dtype=np.float32)
        self._meta[doc_id] = {
            "doc_id": doc_id,
            "text_hash": self.text_hash(text),
            "model_id": MINILM_MODEL_ID,
            "preprocessing_version": PREPROCESSING_VERSION,
            "chunk_count": int(chunk_count),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        return valid

    def save(self) -> None:
        self.meta_path.write_text(json.dumps(self._meta, indent=2), encoding="utf-8")
        if self._vectors:
            np.savez_compressed(self.vec_path, **self._vectors)
