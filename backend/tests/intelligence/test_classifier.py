"""Tests for supervised Logistic Regression training, evaluation, and backend inference."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pymupdf as fitz
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for p in (BACKEND_DIR, SCRIPTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from evaluate_document_classifier import evaluate_models  # noqa: E402
from generate_embeddings import generate_embeddings_for_splits  # noqa: E402
from intelligence import process_document, reset_classifier_cache  # noqa: E402
from prepare_training_data import load_verified_labels, prepare_dataset  # noqa: E402
from train_document_classifier import train_and_save_classifier  # noqa: E402


def _write_pdf(path: Path, text: str) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(fitz.Rect(45, 45, 550, 795), text, fontsize=11, fontname="helv")
    doc.save(str(path))
    doc.close()


def test_unverified_training_labels_rejected(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "category", "label_verified", "template_group"])
        w.writerow(["DOC-01.pdf", "RESEARCH_PAPER", "false", "T1"])
    with pytest.raises(RuntimeError, match="No verified training rows"):
        load_verified_labels(csv_path)

    # Also verify repo's unannotated data/training_labels.csv is rejected cleanly
    repo_csv = REPO_ROOT / "data" / "training_labels.csv"
    if repo_csv.is_file():
        with pytest.raises(RuntimeError, match="No verified training rows"):
            load_verified_labels(repo_csv)


def test_end_to_end_training_eval_and_inference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()

    # Build synthetic verified multi-template dataset across 4 categories (4 templates per category)
    templates = {
        "RESEARCH_PAPER": [
            "Abstract: Numerical study of waste heat recovery systems. Method and results. Conclusion. Journal Vol 12.",
            "Conference publication on robotic grippers. Presentation abstract. Proceedings ID: CONF-101.",
            "IEEE Transactions manuscript. Experimental results on neural crop monitoring. References [1].",
            "Research paper on edge quantization. Literature review, methodology, and bibliography.",
        ],
        "INTERNSHIP": [
            "Internship completion certificate for Roll No 22BTCS088 at Acme Labs from June to July.",
            "Industrial internship completion record: Student Chandani worked 6 weeks at Ember Motion.",
            "Certificate of internship: Summer training period completed successfully at CloudScale Systems.",
            "Letter confirming industrial training and internship performance under HR mentorship.",
        ],
        "GRANT_SANCTION": [
            "Sanction order DST/2025/104 approving Rs. 25,00,000 for Principal Investigator Dr. Shah.",
            "Non-recurring capital grant sanction GRT-007 for laboratory equipment procurement INR 325,000.",
            "Recurring grant allocation REC-009 for annual laboratory consumables INR 140,000.",
            "Faculty grant utilization statement for sanctioned amount INR 275,000 and balance unspent.",
        ],
        "UFM": [
            "Examination disciplinary case record SYN-UFM-012: unauthorized material recovered by invigilator.",
            "Unfair means (UFM) show-cause notice issued by disciplinary committee for exam malpractice.",
            "Strictly confidential disciplinary proceedings: student caught copying in end semester exam.",
            "Examination cell disciplinary hearing report and cancellation of paper penalty.",
        ],
    }

    labels_csv = tmp_path / "training_labels.csv"
    with labels_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "category", "label_verified", "template_group"])
        idx = 1
        for cat, texts in templates.items():
            for t_idx, txt in enumerate(texts):
                # 2 variants per template_group to test group-leakage prevention
                for variant in range(2):
                    fname = f"SYN-{idx:03d}.pdf"
                    _write_pdf(pdf_dir / fname, f"{txt}\nVariant sample note {variant}.")
                    w.writerow([fname, cat, "true", f"{cat}_TPL_{t_idx}"])
                    idx += 1

    ocr_cache = tmp_path / "ocr_cache.jsonl"
    splits_path = tmp_path / "prepared_splits.json"
    emb_cache_dir = tmp_path / "embeddings_cache"
    clf_dir = tmp_path / "models" / "campusvault_classifier"
    reports_dir = tmp_path / "reports"

    prep = prepare_dataset(
        labels_csv=labels_csv,
        source_path=pdf_dir,
        ocr_cache_path=ocr_cache,
        splits_out_path=splits_path,
        seed=42,
    )
    assert prep["usable_total"] == 32

    # Verify zero template_group leakage across train / val / test
    groups_by_split: dict[str, set[str]] = {"train": set(), "val": set(), "test": set()}
    for r in prep["records"]:
        groups_by_split[r["split"]].add(r["template_group"])
    assert not (groups_by_split["train"] & groups_by_split["test"])
    assert not (groups_by_split["train"] & groups_by_split["val"])
    assert not (groups_by_split["val"] & groups_by_split["test"])

    emb_stats = generate_embeddings_for_splits(
        splits_path=splits_path,
        ocr_cache_path=ocr_cache,
        cache_dir=emb_cache_dir,
    )
    assert emb_stats["computed"] == 32

    meta = train_and_save_classifier(
        splits_path=splits_path,
        cache_dir=emb_cache_dir,
        out_dir=clf_dir,
        seed=42,
    )
    assert (clf_dir / "classifier.joblib").is_file()
    assert (clf_dir / "label_encoder.joblib").is_file()
    assert (clf_dir / "classes.json").is_file()
    assert (clf_dir / "model_metadata.json").is_file()
    assert (clf_dir / "training_config.json").is_file()
    assert meta["embedding_dim"] == 384

    eval_res = evaluate_models(
        splits_path=splits_path,
        ocr_cache_path=ocr_cache,
        cache_dir=emb_cache_dir,
        classifier_dir=clf_dir,
        reports_dir=reports_dir,
    )
    assert (reports_dir / "classification_report.json").is_file()
    assert (reports_dir / "confusion_matrix.png").is_file()
    assert (reports_dir / "evaluation_summary.md").is_file()
    assert eval_res["experiments"]["C_minilm_logreg"]["macro_f1"] >= 0.75

    # Integrate into process_document via CAMPUSVAULT_CLASSIFIER_DIR
    reset_classifier_cache()
    monkeypatch.setenv("CAMPUSVAULT_CLASSIFIER_DIR", str(clf_dir))
    try:
        test_pdf = tmp_path / "new_internship.pdf"
        _write_pdf(
            test_pdf,
            "INTERNSHIP COMPLETION CERTIFICATE\n"
            "Student Name: Aarav Patel\nRoll No: 22BTCS088\n"
            "Successfully completed summer internship at Example Labs.\n"
            "Date of Issue: 2025-08-14\n",
        )
        res = process_document(str(test_pdf), lambda _s, _p: None, lambda _m: [])
        assert res["category"] == "INTERNSHIP", (
            f"Got {res['category']} score={res['classification_score']} "
            f"scores={res['category_scores']} reasons={res['review_reasons']} "
            f"C={meta['selected_hyperparameters']['C']}"
        )
        assert res["sensitivity"] == "RESTRICTED"
        assert "STUDENT_OWNER_CONFIRMATION" in res["review_reasons"]
    finally:
        reset_classifier_cache()
