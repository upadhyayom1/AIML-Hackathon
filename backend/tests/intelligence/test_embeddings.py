"""Tests for frozen MiniLM embedding generation, chunking, and caching."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from intelligence.embedding import (  # noqa: E402
    EMBEDDING_DIM,
    EmbeddingCache,
    embed_document_text,
    embed_pages,
    embed_query,
    get_embedding_model,
)


def test_minilm_is_frozen_eval_and_singleton() -> None:
    m1 = get_embedding_model()
    m2 = get_embedding_model()
    assert m1 is m2
    assert not m1.training
    assert all(not p.requires_grad for p in m1.parameters())


def test_embed_query_and_reproducibility() -> None:
    v1 = embed_query("grant sanction order for mechanical engineering lab")
    v2 = embed_query("grant sanction order for mechanical engineering lab")
    assert len(v1) == EMBEDDING_DIM
    assert all(isinstance(x, float) and math.isfinite(x) for x in v1)
    norm = math.sqrt(sum(x * x for x in v1))
    assert abs(norm - 1.0) < 1e-4
    assert v1 == pytest.approx(v2, abs=1e-6)

    with pytest.raises(ValueError):
        embed_query("")
    with pytest.raises(ValueError):
        embed_query("   \n\t ")


def test_long_document_chunking_and_aggregation() -> None:
    long_text = (
        "This research paper investigates waste heat recovery systems in mechanical engineering. "
        "Experimental trials compared baseline and modified heat exchanger configurations. "
    ) * 40
    doc_vec, chunks = embed_document_text(long_text)
    assert len(chunks) >= 2
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
    assert len(doc_vec) == EMBEDDING_DIM
    assert all(math.isfinite(x) for x in doc_vec)
    assert abs(math.sqrt(sum(x * x for x in doc_vec)) - 1.0) < 1e-4


def test_embedding_cache_hit_and_invalidation(tmp_path: Path) -> None:
    cache = EmbeddingCache(tmp_path / "emb_cache")
    text = "Industrial internship completion certificate for Aarav Patel"
    vec, chunks = embed_document_text(text)
    cache.put("DOC-01.pdf", text, vec, chunk_count=len(chunks))
    cache.save()

    reloaded = EmbeddingCache(tmp_path / "emb_cache")
    hit = reloaded.get("DOC-01.pdf", text)
    assert hit is not None
    assert len(hit) == EMBEDDING_DIM
    assert reloaded.get("DOC-01.pdf", text + " modified") is None
