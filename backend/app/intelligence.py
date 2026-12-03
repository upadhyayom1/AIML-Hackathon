"""Re-export shim for Harsh's Document Intelligence public contract."""

from intelligence import (
    CATEGORY_TAXONOMY,
    IntelligenceError,
    build_links,
    embed_query,
    process_document,
    register_category,
)

__all__ = [
    "CATEGORY_TAXONOMY",
    "IntelligenceError",
    "build_links",
    "embed_query",
    "process_document",
    "register_category",
]
