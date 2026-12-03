"""Prepare verified training, validation, and test splits with OCR caching.

Strictly requires `label_verified=true` in `data/training_labels.csv` and never
fabricates labels from filenames or unverified classifier predictions.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sklearn.model_selection import GroupShuffleSplit, StratifiedGroupKFold

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from intelligence import CATEGORY_TAXONOMY  # noqa: E402
from intelligence.ocr import normalize_text_for_inference, read_pages  # noqa: E402


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_verified_labels(labels_csv: Path) -> list[dict[str, str]]:
    """Load only human-verified rows from training_labels.csv."""
    if not labels_csv.is_file():
        raise FileNotFoundError(f"Labels file not found: {labels_csv}")

    verified: list[dict[str, str]] = []
    valid_categories = {k for k in CATEGORY_TAXONOMY if k != "UNKNOWN"}

    with labels_csv.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            is_verified = str(row.get("label_verified", "")).strip().lower() == "true"
            if not is_verified:
                continue
            fname = str(row.get("filename", "")).strip()
            cat = str(row.get("category", "")).strip().upper()
            tpl = str(row.get("template_group", "")).strip() or f"SINGLE_{fname}"
            if not fname:
                raise ValueError("Verified row missing filename.")
            if not cat or cat not in valid_categories:
                raise ValueError(
                    f"Verified row '{fname}' has invalid/missing category '{cat}'. "
                    f"Allowed: {sorted(valid_categories)}"
                )
            verified.append(
                {
                    "filename": fname,
                    "category": cat,
                    "template_group": tpl,
                }
            )

    if not verified:
        raise RuntimeError(
            "No verified training rows found (label_verified=true). "
            "Annotate data/training_labels.csv with verified categories before running training."
        )
    return verified


def _load_ocr_cache(cache_path: Path) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = {}
    if cache_path.is_file():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            cache[rec["filename"]] = rec
    return cache


def _save_ocr_cache(cache_path: Path, cache: dict[str, dict[str, Any]]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("w", encoding="utf-8") as fh:
        for fname in sorted(cache):
            fh.write(json.dumps(cache[fname], ensure_ascii=False) + "\n")


def _extract_pdf_text(
    filename: str,
    pdf_bytes: bytes,
    cache: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    file_hash = _sha256_bytes(pdf_bytes)
    cached = cache.get(filename)
    if cached and cached.get("file_sha256") == file_hash and not cached.get("ocr_error"):
        return cached

    with tempfile.TemporaryDirectory(prefix="cv_prep_") as tmp_dir:
        tmp_pdf = Path(tmp_dir) / Path(filename).name
        tmp_pdf.write_bytes(pdf_bytes)
        try:
            pages = read_pages(tmp_pdf)
            norm_text = "\n\n".join(
                normalize_text_for_inference(p.get("text") or "") for p in pages
            ).strip()
            ocr_confs = [
                float(p["ocr_confidence"])
                for p in pages
                if p.get("ocr_confidence") is not None
            ]
            avg_conf = (sum(ocr_confs) / len(ocr_confs)) if ocr_confs else None
            rec = {
                "filename": filename,
                "file_sha256": file_hash,
                "text_sha256": hashlib.sha256(norm_text.encode("utf-8")).hexdigest(),
                "pages": pages,
                "normalized_text": norm_text,
                "avg_ocr_confidence": avg_conf,
                "ocr_error": None,
            }
        except Exception as exc:
            rec = {
                "filename": filename,
                "file_sha256": file_hash,
                "text_sha256": None,
                "pages": [],
                "normalized_text": "",
                "avg_ocr_confidence": 0.0,
                "ocr_error": str(exc),
            }
    cache[filename] = rec
    return rec


def assign_grouped_splits(
    records: list[dict[str, Any]],
    *,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Split verified records into train/val/test keeping template_groups & duplicates together."""
    if len(records) < 6:
        raise ValueError(f"At least 6 verified samples are required to split (got {len(records)}).")

    # Merge exact duplicate text hashes into the same group to prevent leakage
    text_to_group: dict[str, str] = {}
    groups: list[str] = []
    labels: list[str] = []
    for rec in records:
        t_hash = rec.get("text_sha256") or rec["filename"]
        base_grp = rec["template_group"]
        if t_hash in text_to_group:
            grp = text_to_group[t_hash]
        else:
            grp = base_grp
            text_to_group[t_hash] = grp
        groups.append(grp)
        labels.append(rec["category"])

    unique_groups = set(groups)
    if len(unique_groups) < 3:
        raise ValueError(
            f"Need at least 3 independent template_groups for train/val/test split (got {len(unique_groups)})."
        )

    indices = list(range(len(records)))
    # First split off 15% (or min 1 group) for test
    try:
        sgkf_test = StratifiedGroupKFold(n_splits=6, shuffle=True, random_state=seed)
        train_val_idx, test_idx = next(sgkf_test.split(indices, labels, groups))
    except Exception:
        gss_test = GroupShuffleSplit(n_splits=1, test_size=0.15, random_state=seed)
        train_val_idx, test_idx = next(gss_test.split(indices, labels, groups))

    tv_indices = list(train_val_idx)
    tv_labels = [labels[i] for i in tv_indices]
    tv_groups = [groups[i] for i in tv_indices]

    if len(set(tv_groups)) >= 2:
        try:
            sgkf_val = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=seed)
            tr_rel, val_rel = next(sgkf_val.split(tv_indices, tv_labels, tv_groups))
        except Exception:
            gss_val = GroupShuffleSplit(n_splits=1, test_size=0.18, random_state=seed)
            tr_rel, val_rel = next(gss_val.split(tv_indices, tv_labels, tv_groups))
        train_idx = [tv_indices[i] for i in tr_rel]
        val_idx = [tv_indices[i] for i in val_rel]
    else:
        train_idx = tv_indices
        val_idx = []

    split_map: dict[int, str] = {}
    for i in train_idx:
        split_map[i] = "train"
    for i in val_idx:
        split_map[i] = "val"
    for i in test_idx:
        split_map[i] = "test"

    out: list[dict[str, Any]] = []
    for i, rec in enumerate(records):
        out.append(
            {
                "filename": rec["filename"],
                "category": rec["category"],
                "template_group": groups[i],
                "split": split_map[i],
                "text_sha256": rec["text_sha256"],
                "avg_ocr_confidence": rec["avg_ocr_confidence"],
            }
        )
    return out


def prepare_dataset(
    *,
    labels_csv: Path,
    source_path: Path,
    ocr_cache_path: Path,
    splits_out_path: Path,
    seed: int = 42,
) -> dict[str, Any]:
    """Run OCR preparation and grouped splitting for verified labeled documents."""
    verified = load_verified_labels(labels_csv)
    ocr_cache = _load_ocr_cache(ocr_cache_path)

    zip_index: dict[str, str] = {}
    zf: zipfile.ZipFile | None = None
    if source_path.is_file() and source_path.suffix.lower() == ".zip":
        zf = zipfile.ZipFile(source_path, "r")
        for info in zf.infolist():
            if not info.is_dir():
                zip_index[Path(info.filename).name] = info.filename

    usable_records: list[dict[str, Any]] = []
    failed_records: list[dict[str, Any]] = []
    try:
        for row in verified:
            fname = row["filename"]
            if zf is not None:
                member = zip_index.get(fname)
                if not member:
                    failed_records.append({"filename": fname, "error": "MISSING_IN_ZIP"})
                    continue
                pdf_bytes = zf.read(member)
            else:
                pdf_file = source_path / fname
                if not pdf_file.is_file():
                    failed_records.append({"filename": fname, "error": "MISSING_FILE"})
                    continue
                pdf_bytes = pdf_file.read_bytes()

            rec = _extract_pdf_text(fname, pdf_bytes, ocr_cache)
            if rec.get("ocr_error") or not rec.get("normalized_text"):
                failed_records.append({"filename": fname, "error": rec.get("ocr_error") or "EMPTY_TEXT"})
                continue
            rec["category"] = row["category"]
            rec["template_group"] = row["template_group"]
            usable_records.append(rec)
    finally:
        if zf is not None:
            zf.close()

    _save_ocr_cache(ocr_cache_path, ocr_cache)
    split_records = assign_grouped_splits(usable_records, seed=seed)

    summary = {
        "verified_total": len(verified),
        "usable_total": len(split_records),
        "failed_total": len(failed_records),
        "failed_records": failed_records,
        "split_counts": dict(Counter(r["split"] for r in split_records)),
        "class_counts_by_split": {
            sp: dict(Counter(r["category"] for r in split_records if r["split"] == sp))
            for sp in ("train", "val", "test")
        },
        "records": split_records,
    }
    splits_out_path.parent.mkdir(parents=True, exist_ok=True)
    splits_out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare verified CampusVault training splits.")
    parser.add_argument("--labels", type=Path, default=REPO_ROOT / "data" / "training_labels.csv")
    parser.add_argument("--source", type=Path, required=True, help="Path to PDF directory or ZIP archive")
    parser.add_argument("--ocr-cache", type=Path, default=REPO_ROOT / "data" / "ocr_cache.jsonl")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "data" / "prepared_splits.json")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    summary = prepare_dataset(
        labels_csv=args.labels,
        source_path=args.source,
        ocr_cache_path=args.ocr_cache,
        splits_out_path=args.out,
        seed=args.seed,
    )
    print(
        f"Prepared {summary['usable_total']} verified docs "
        f"(splits={summary['split_counts']}, failed={summary['failed_total']})"
    )


if __name__ == "__main__":
    main()
