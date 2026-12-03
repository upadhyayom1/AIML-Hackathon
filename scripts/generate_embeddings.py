"""Generate and cache 384-d frozen MiniLM embeddings for prepared training splits."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from intelligence.embedding import EmbeddingCache, embed_document_text  # noqa: E402


def generate_embeddings_for_splits(
    *,
    splits_path: Path,
    ocr_cache_path: Path,
    cache_dir: Path,
) -> dict[str, int]:
    """Compute and cache 384-d frozen MiniLM vectors for all prepared split records."""
    splits_data = json.loads(splits_path.read_text(encoding="utf-8"))
    ocr_by_file: dict[str, dict[str, Any]] = {}
    for line in ocr_cache_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            ocr_by_file[rec["filename"]] = rec

    cache = EmbeddingCache(cache_dir)
    hits = 0
    computed = 0

    for rec in splits_data["records"]:
        fname = rec["filename"]
        ocr_rec = ocr_by_file[fname]
        norm_text = ocr_rec.get("normalized_text") or ""
        if cache.get(fname, norm_text) is not None:
            hits += 1
            continue
        pages = ocr_rec.get("pages") or [
            {"page_number": 1, "text": norm_text, "ocr_confidence": None, "method": "OCR"}
        ]
        doc_vec, chunks = embed_document_text(pages)
        cache.put(fname, norm_text, doc_vec, chunk_count=len(chunks))
        computed += 1

    cache.save()
    return {"total": len(splits_data["records"]), "cache_hits": hits, "computed": computed}


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate frozen MiniLM embeddings for training splits.")
    parser.add_argument("--splits", type=Path, default=REPO_ROOT / "data" / "prepared_splits.json")
    parser.add_argument("--ocr-cache", type=Path, default=REPO_ROOT / "data" / "ocr_cache.jsonl")
    parser.add_argument("--cache-dir", type=Path, default=REPO_ROOT / "data" / "embeddings_cache")
    args = parser.parse_args()

    stats = generate_embeddings_for_splits(
        splits_path=args.splits,
        ocr_cache_path=args.ocr_cache,
        cache_dir=args.cache_dir,
    )
    print(f"Embeddings ready: total={stats['total']} cache_hits={stats['cache_hits']} computed={stats['computed']}")


if __name__ == "__main__":
    main()
