"""Compatibility re-export for callers importing `app.intelligence`.

The canonical intelligence implementation resides in `intelligence`
(`backend/intelligence/__init__.py` and `backend/intelligence/ocr.py`).
"""

from intelligence import (
    CATEGORY_RULES,
    CATEGORY_TAXONOMY,
    EMBEDDING_DIM,
    ERROR_ENCRYPTED_PDF,
    ERROR_INVALID_FILE,
    ERROR_MODEL_UNAVAILABLE,
    ERROR_NO_READABLE_TEXT,
    ERROR_OCR_TIMEOUT,
    IntelligenceError,
    assemble_result,
    build_links,
    classify,
    detect_sensitivity,
    embed_pages,
    embed_query,
    extract_entities,
    extract_metadata,
    process_document,
    read_pages,
    register_category,
    validate_result,
)

__all__ = [
    "CATEGORY_RULES",
    "CATEGORY_TAXONOMY",
    "EMBEDDING_DIM",
    "ERROR_ENCRYPTED_PDF",
    "ERROR_INVALID_FILE",
    "ERROR_MODEL_UNAVAILABLE",
    "ERROR_NO_READABLE_TEXT",
    "ERROR_OCR_TIMEOUT",
    "IntelligenceError",
    "assemble_result",
    "build_links",
    "classify",
    "detect_sensitivity",
    "embed_pages",
    "embed_query",
    "extract_entities",
    "extract_metadata",
    "process_document",
    "read_pages",
    "register_category",
    "validate_result",
]
