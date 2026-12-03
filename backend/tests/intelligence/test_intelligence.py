"""Comprehensive test suite for CampusVault Document Intelligence Engine."""

from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf as fitz
import pytest
from PIL import Image, ImageDraw

# Ensure backend/ is on sys.path so both `intelligence` and `app.intelligence` import cleanly.
BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.intelligence import (  # noqa: E402
    build_links as shim_build_links,
    embed_query as shim_embed_query,
    process_document as shim_process_document,
)
from intelligence import (  # noqa: E402
    CATEGORY_TAXONOMY,
    EMBEDDING_DIM,
    ERROR_ENCRYPTED_PDF,
    ERROR_INVALID_FILE,
    ERROR_NO_READABLE_TEXT,
    ERROR_OCR_TIMEOUT,
    IntelligenceError,
    build_links,
    classify,
    detect_sensitivity,
    embed_pages,
    embed_query,
    extract_entities,
    extract_metadata,
    process_document,
    read_pages,
    validate_result,
)
from intelligence.ocr import _resolve_tesseract_cmd, preprocess_for_ocr  # noqa: E402


# ---------------------------------------------------------------------------
# Synthetic Test Fixture Helpers (No real PII or confidential dataset data)
# ---------------------------------------------------------------------------

def _make_digital_pdf(path: Path, pages_text: list[str]) -> Path:
    doc = fitz.open()
    for text in pages_text:
        page = doc.new_page(width=595, height=842)
        rect = fitz.Rect(45, 45, 550, 795)
        page.insert_textbox(rect, text, fontsize=11, fontname="helv")
    doc.save(str(path))
    doc.close()
    return path


def _make_scanned_image(path: Path, lines: list[str], *, fmt: str = "PNG", rotate_deg: int = 0, add_noise: bool = False) -> Path:
    img = Image.new("RGB", (1400, 1800), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 100
    for line in lines:
        draw.text((90, y), line, fill=(15, 15, 15))
        y += 46
    if add_noise:
        arr = np.asarray(img, dtype=np.int16)
        rng = np.random.default_rng(42)
        noise = rng.normal(0, 12, arr.shape)
        arr = np.clip(arr + noise, 0, 255).astype(np.uint8)
        img = Image.fromarray(arr)
    if rotate_deg:
        img = img.rotate(rotate_deg, expand=True, fillcolor=(255, 255, 255))
    img.save(str(path), format=fmt)
    return path


def _make_scanned_pdf(path: Path, tmp_dir: Path, pages_lines: list[list[str]]) -> Path:
    doc = fitz.open()
    for idx, lines in enumerate(pages_lines):
        img_path = _make_scanned_image(tmp_dir / f"_scan_{idx}.png", lines)
        page = doc.new_page(width=595, height=842)
        page.insert_image(fitz.Rect(0, 0, 595, 842), filename=str(img_path))
    doc.save(str(path))
    doc.close()
    return path


def _synthetic_labeled_corpus() -> list[tuple[str, str, list[str]]]:
    """Synthetic held-out evaluation corpus spanning all 8 verified categories."""
    return [
        (
            "paper_1",
            "RESEARCH_PAPER",
            [
                "Transformer-Based Agricultural Crop Monitoring Using Sentinel Imagery\n"
                "Authors: Dr. Kavita Rao, Rohan Verma\n"
                "DOI: 10.1109/TGRS.2025.991234\n"
                "Keywords: Remote Sensing, Deep Learning, Crop Yield\n"
                "Abstract\n"
                "This research paper presents a multi-spectral neural architecture for seasonal yield estimation. "
                "Experimental results across three regional benchmarks outperform baseline methods.\n"
                "1. Introduction\n"
                "Satellite monitoring enables scalable precision agriculture.\n"
                "Methodology and Conclusion\n"
                "Acknowledgment: The authors gratefully acknowledge financial support under grant DST/2025/104.\n"
                "References\n[1] Smith et al., IEEE Transactions on Geoscience, 2024."
            ],
        ),
        (
            "paper_2_cites_patent",
            "RESEARCH_PAPER",
            [
                "Efficient Edge Quantization for TinyML Microcontrollers\n"
                "Dr. Sanjay Kulkarni, Neha Joshi\n"
                "Published in Proceedings of the International Conference on Embedded Systems\n"
                "DOI: 10.1145/3612345.3612999\n"
                "Abstract\n"
                "In this research paper we study integer-only inference. Earlier patent literature (e.g., US10987654) "
                "explored fixed-point multipliers, whereas our methodology introduces dynamic layer scaling.\n"
                "Experimental results show 2.4x speedup. Conclusion and References follow.\n"
                "References\n[1] Lee et al., 2023. [2] Patent US10987654 cited in Section 2."
            ],
        ),
        (
            "patent_1",
            "PATENT",
            [
                "PATENT APPLICATION\n"
                "Patent Office of India - Complete Specification\n"
                "Application No: IN202511045678\n"
                "Filing Date: 12/08/2025\n"
                "Title of Invention: Low-Power Soil Moisture Sensor Node\n"
                "Inventor: Prof. Arvind Menon\n"
                "Field of the Invention\n"
                "The present invention relates to IoT capacitive sensing.\n"
                "What is claimed is:\n"
                "1. A capacitive probe embodiment with temperature compensation circuit."
            ],
        ),
        (
            "patent_2",
            "PATENT",
            [
                "LETTERS PATENT - PATENT PUBLICATION\n"
                "Patent No: IN448821\n"
                "Title of Invention: Adaptive Ultrasonic Water Flow Meter\n"
                "Inventors: Dr. Priya Nair, Prof. Vikram Sen\n"
                "IPC: G01F 1/66\n"
                "Filing Date: 2025-05-19\n"
                "Abstract of Invention: A dual-transducer ultrasonic meter. Prior art suffers from drift.\n"
                "Claims: 1. An ultrasonic housing comprising..."
            ],
        ),
        (
            "grant_1",
            "GRANT_SANCTION",
            [
                "GOVERNMENT OF INDIA\n"
                "SANCTION ORDER - GRANT SANCTION\n"
                "Funding Agency: Department of Science and Technology (DST)\n"
                "Sanction Order No: DST/2025/104\n"
                "Sanction Date: 14 August 2025\n"
                "Project Title: Autonomous Vision Lab for Campus Accessibility\n"
                "Principal Investigator: Dr. Meera Shah\n"
                "Sanctioned Amount: Rs. 25,00,000\n"
                "Requested Amount: Rs. 30,00,000\n"
                "Release of grant-in-aid is hereby approved for recurring and non-recurring equipment grant heads."
            ],
        ),
        (
            "grant_2",
            "GRANT_SANCTION",
            [
                "FINANCIAL SANCTION & RELEASE OF GRANT\n"
                "Funding Agency: Science and Engineering Research Board\n"
                "Grant Ref: SERB/CRG/2024/008812\n"
                "Dated: 03/07/2025\n"
                "Sponsored Research Project Title: Distributed Federated Healthcare Analytics\n"
                "Principal Investigator: Prof. Rajeshwari Iyer\n"
                "Sanctioned Amount: ₹ 12.5 Lakhs\n"
                "Duration of project: 36 months. Utilization certificate due annually."
            ],
        ),
        (
            "notice_1",
            "OFFICIAL_NOTICE",
            [
                "DEPARTMENT OF COMPUTER SCIENCE & ENGINEERING\n"
                "OFFICIAL NOTICE / CIRCULAR\n"
                "Circular No: CSE/2025/08/19\n"
                "Date: 06/08/2025\n"
                "Subject: Odd Semester Mid-Term Practical Examination Timetable\n"
                "It is hereby notified for all concerned faculty and students that laboratory evaluations "
                "will commence from 18/08/2025 with the approval of competent authority.\n"
                "Head of Department\nCopy to: Dean Academics, All Notice Boards"
            ],
        ),
        (
            "notice_2",
            "OFFICIAL_NOTICE",
            [
                "OFFICE OF THE REGISTRAR\n"
                "OFFICE ORDER / MEMORANDUM\n"
                "Office Order No: REG/EST/2025/311\n"
                "Dated: 2025-07-22\n"
                "It is hereby informed to all concerned departments that the revised academic calendar "
                "takes effect immediately. Ensure compliance across all departmental offices."
            ],
        ),
        (
            "internship_1",
            "INTERNSHIP",
            [
                "INTERNSHIP COMPLETION CERTIFICATE\n"
                "Date of Issue: 14/08/2025\n"
                "To Whomsoever It May Concern\n"
                "This is to certify that Mr. Aarav Patel, Roll No: 22BTCS088, "
                "has successfully completed his summer internship at Acme Robotics Labs "
                "from 01 June 2025 to 31 July 2025.\n"
                "During this training period, his performance was sincere and hardworking.\n"
                "HR Manager, Acme Robotics Labs"
            ],
        ),
        (
            "internship_2",
            "INTERNSHIP",
            [
                "CERTIFICATE OF INTERNSHIP\n"
                "Completion Date: 2025-07-30\n"
                "Student Name: Ananya Deshmukh\n"
                "Enrollment No: 22BTCS041\n"
                "Worked as an intern at CloudScale Systems Pvt Ltd under industrial training program "
                "for a duration of 8 weeks with monthly stipend Rs. 25,000.\n"
                "Human Resources Department"
            ],
        ),
        (
            "scholarship_1",
            "SCHOLARSHIP",
            [
                "MERIT-CUM-MEANS SCHOLARSHIP APPLICATION & AWARD\n"
                "Scholarship ID: NSP/2025/UP/44120\n"
                "Date: 11/08/2025\n"
                "Student Name: Kabir Malhotra\n"
                "Roll No: 23BTEC019\n"
                "Scholarship Amount: Rs. 75,000\n"
                "Tuition fee waiver and financial assistance sanctioned based on CGPA 9.12 "
                "and annual family income certificate verification."
            ],
        ),
        (
            "scholarship_2",
            "SCHOLARSHIP",
            [
                "INSTITUTE MERIT SCHOLARSHIP FORM\n"
                "Scholar Name: Riya Sengupta\n"
                "Roll Number: 22BTCS105\n"
                "Dated: August 2025\n"
                "Application for freeship / financial assistance and scholarship disbursement "
                "for academic session 2025-26."
            ],
        ),
        (
            "bt_project_1",
            "BT_PROJECT",
            [
                "B.TECH PROJECT REPORT\n"
                "Project Title: Smart Campus Document Archival Engine\n"
                "Submitted in partial fulfillment of the requirements for the award of the degree of "
                "Bachelor of Technology in Computer Science and Engineering.\n"
                "Submitted by: Aarav Patel (Roll No: 22BTCS088)\n"
                "Under the supervision of: Dr. Meera Shah\n"
                "Declaration by the Student & Bonafide Certificate\n"
                "Table of Contents\nChapter 1: Introduction"
            ],
        ),
        (
            "bt_project_2",
            "BT_PROJECT",
            [
                "MAJOR PROJECT REPORT\n"
                "Bachelor of Technology\n"
                "Title of Project: Autonomous Drone Path Planning in Cluttered Halls\n"
                "Submitted by: Ishaan Gupta, Roll No: 21ME045\n"
                "Project Supervisor: Prof. Vikram Sen\n"
                "Under the guidance of Department of Mechanical Engineering.\n"
                "Date: 2025-05-15"
            ],
        ),
        (
            "ufm_1",
            "UFM",
            [
                "CONFIDENTIAL — EXAMINATION CELL\n"
                "UNFAIR MEANS (UFM) CASE REPORT\n"
                "Case No: UFM/2025/ODD/017\n"
                "Dated: 29/07/2025\n"
                "Student Name: Vivek Tiwari\n"
                "Roll No: 22BTCS099\n"
                "Show-cause notice issued by the Disciplinary Committee regarding examination malpractice "
                "and incriminating material recovered by the invigilator.\n"
                "Recommended penalty: cancellation of paper and disciplinary hearing."
            ],
        ),
        (
            "ufm_2",
            "UFM",
            [
                "STRICTLY CONFIDENTIAL\n"
                "DISCIPLINARY PROCEEDINGS — EXAMINATION MALPRACTICE\n"
                "Ref No: EXAM/DISC/2025/092\n"
                "Date: 2025-08-04\n"
                "Student caught copying in End Semester Examination. Unfair means committee "
                "recommended debarred from examination for one semester."
            ],
        ),
    ]


# ---------------------------------------------------------------------------
# 1. Ingestion & OCR Tests
# ---------------------------------------------------------------------------

def test_digital_pdf_avoids_ocr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf_path = _make_digital_pdf(
        tmp_path / "digital_grant.pdf",
        [
            "SANCTION ORDER - GRANT SANCTION\nSanction Order No: DST/2025/104\n"
            "Principal Investigator: Dr. Meera Shah\nSanctioned Amount: Rs. 25,00,000\n"
            "Date: 14 August 2025\nFunding Agency: Department of Science and Technology"
        ],
    )

    def _fail_if_ocr_called(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("OCR should NOT run on readable digital PDF pages.")

    monkeypatch.setattr("intelligence.ocr.ocr_rgb_image", _fail_if_ocr_called)
    stages: list[tuple[str, int]] = []
    pages = read_pages(pdf_path, progress=lambda s, p: stages.append((s, p)))

    assert len(pages) == 1
    assert pages[0]["method"] == "DIGITAL"
    assert pages[0]["ocr_confidence"] is None
    assert "DST/2025/104" in pages[0]["text"]
    assert stages[-1] == ("OCR", 55)


def test_scanned_pdf_and_images_ocr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify scanned PDF, PNG, JPEG, WEBP, and multipage TIFF ingestion."""
    sample_lines = [
        "INTERNSHIP COMPLETION CERTIFICATE",
        "Student Name: Aarav Patel",
        "Roll No: 22BTCS088",
        "Date of Issue: 14/08/2025",
    ]
    scanned_pdf = _make_scanned_pdf(tmp_path / "scan.pdf", tmp_path, [sample_lines, ["Page 2 Continuation"]])
    png_file = _make_scanned_image(tmp_path / "scan.png", sample_lines, fmt="PNG")
    jpg_file = _make_scanned_image(tmp_path / "scan.jpg", sample_lines, fmt="JPEG")
    webp_file = _make_scanned_image(tmp_path / "scan.webp", sample_lines, fmt="WEBP")

    # Multipage TIFF with 2 frames
    f1 = Image.new("RGB", (900, 1100), (255, 255, 255))
    f2 = Image.new("RGB", (900, 1100), (255, 255, 255))
    ImageDraw.Draw(f1).text((50, 50), "Page 1 TIFF", fill=(0, 0, 0))
    ImageDraw.Draw(f2).text((50, 50), "Page 2 TIFF", fill=(0, 0, 0))
    tiff_file = tmp_path / "multipage.tiff"
    f1.save(str(tiff_file), format="TIFF", save_all=True, append_images=[f2])

    has_tesseract = _resolve_tesseract_cmd() is not None
    if not has_tesseract:
        # Mock only the pytesseract subprocess call while executing all real PyMuPDF, PIL,
        # OpenCV preprocessing, pixel capping, and line reconstruction logic.
        monkeypatch.setattr("intelligence.ocr._resolve_tesseract_cmd", lambda: "mock-tesseract")

        def _fake_image_to_data(img: Any, **_kwargs: Any) -> dict[str, list[Any]]:
            assert isinstance(img, np.ndarray)
            return {
                "block_num": [1, 1, 1, 1],
                "par_num": [1, 1, 1, 1],
                "line_num": [1, 1, 2, 2],
                "conf": ["95", "92", "90", "94"],
                "text": ["INTERNSHIP", "CERTIFICATE", "Roll No:", "22BTCS088"],
            }

        monkeypatch.setattr("intelligence.ocr.pytesseract.image_to_data", _fake_image_to_data)

    for artifact in (scanned_pdf, png_file, jpg_file, webp_file, tiff_file):
        pages = read_pages(artifact)
        assert len(pages) >= 1
        assert all(p["method"] == "OCR" for p in pages)
        assert all(0.0 <= p["ocr_confidence"] <= 1.0 for p in pages)

    tiff_pages = read_pages(tiff_file)
    assert len(tiff_pages) == 2
    assert [p["page_number"] for p in tiff_pages] == [1, 2]


def test_preprocess_handles_rotated_and_noisy_scan() -> None:
    rng = np.random.default_rng(7)
    base = np.full((800, 1000, 3), 235, dtype=np.uint8)
    cv2.putText(base, "CampusVault Noisy Scan", (100, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (30, 30, 30), 3)
    noise = rng.integers(-20, 21, size=base.shape, dtype=np.int16)
    noisy = np.clip(base.astype(np.int16) + noise, 0, 255).astype(np.uint8)

    gray, binary = preprocess_for_ocr(noisy)
    assert gray.ndim == 2
    assert binary.ndim == 2
    assert set(np.unique(binary).tolist()).issubset({0, 255})


def test_file_validation_errors(tmp_path: Path) -> None:
    # Corrupted / invalid file
    bad_file = tmp_path / "corrupt.pdf"
    bad_file.write_bytes(b"NOT_A_VALID_PDF_CONTENT_12345")
    with pytest.raises(IntelligenceError) as exc_bad:
        read_pages(bad_file)
    assert exc_bad.value.code == ERROR_INVALID_FILE

    # Empty file
    empty_file = tmp_path / "empty.pdf"
    empty_file.write_bytes(b"")
    with pytest.raises(IntelligenceError) as exc_empty:
        read_pages(empty_file)
    assert exc_empty.value.code == ERROR_INVALID_FILE

    # Encrypted PDF
    enc_pdf = tmp_path / "encrypted.pdf"
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "Secret")
    doc.save(
        str(enc_pdf),
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="owner123",
        user_pw="user123",
    )
    doc.close()
    with pytest.raises(IntelligenceError) as exc_enc:
        read_pages(enc_pdf)
    assert exc_enc.value.code == ERROR_ENCRYPTED_PDF

    # Max page limit
    three_pages = _make_digital_pdf(tmp_path / "three.pdf", ["Page 1 " * 20, "Page 2 " * 20, "Page 3 " * 20])
    with pytest.raises(IntelligenceError) as exc_pages:
        read_pages(three_pages, max_pages=2)
    assert exc_pages.value.code == ERROR_INVALID_FILE


def test_ocr_timeout_and_empty_document(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blank_png = tmp_path / "blank.png"
    Image.new("RGB", (800, 1000), (255, 255, 255)).save(str(blank_png))

    monkeypatch.setattr("intelligence.ocr._resolve_tesseract_cmd", lambda: "mock-tesseract")
    monkeypatch.setattr(
        "intelligence.ocr.pytesseract.image_to_data",
        lambda *_a, **_kw: {"text": [""], "conf": ["-1"], "block_num": [1], "par_num": [1], "line_num": [1]},
    )
    with pytest.raises(IntelligenceError) as exc_empty:
        read_pages(blank_png)
    assert exc_empty.value.code == ERROR_NO_READABLE_TEXT

    def _timeout_ocr(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("Tesseract process timeout")

    monkeypatch.setattr("intelligence.ocr.pytesseract.image_to_data", _timeout_ocr)
    with pytest.raises(IntelligenceError) as exc_to:
        read_pages(blank_png, page_timeout=1.0)
    assert exc_to.value.code == ERROR_OCR_TIMEOUT


# ---------------------------------------------------------------------------
# 2. Hybrid Classification & Quantitative Evaluation Tests
# ---------------------------------------------------------------------------

def test_hybrid_classification_evaluation_metrics() -> None:
    """Measure real accuracy, macro F1, review rate, and confusion on synthetic held-out fixtures."""
    corpus = _synthetic_labeled_corpus()
    labels = sorted({true_cat for _, true_cat, _ in corpus})
    confusion: dict[str, dict[str, int]] = {t: {p: 0 for p in labels + ["UNKNOWN"]} for t in labels}

    correct = 0
    auto_classified = 0
    auto_correct = 0

    for _doc_id, true_cat, page_texts in corpus:
        pages = [
            {"page_number": i + 1, "text": txt, "ocr_confidence": None, "method": "DIGITAL"}
            for i, txt in enumerate(page_texts)
        ]
        res = classify(pages)
        # Top predicted score category (or UNKNOWN)
        pred_cat = res["category"]
        if pred_cat == true_cat:
            correct += 1
        if res["status"] == "READY":
            auto_classified += 1
            if pred_cat == true_cat:
                auto_correct += 1
        confusion[true_cat][pred_cat if pred_cat in confusion[true_cat] else "UNKNOWN"] += 1

    # Compute macro F1 across the 8 evaluated categories
    f1s: list[float] = []
    for cat in labels:
        tp = confusion[cat][cat]
        fp = sum(confusion[other][cat] for other in labels if other != cat)
        fn = sum(confusion[cat][pred] for pred in labels + ["UNKNOWN"] if pred != cat)
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        f1s.append(f1)

    macro_f1 = sum(f1s) / len(f1s)
    accuracy = correct / len(corpus)
    coverage = auto_classified / len(corpus)

    print(
        f"\n[EVALUATION] samples={len(corpus)} accuracy={accuracy:.3f} "
        f"macro_f1={macro_f1:.3f} auto_coverage={coverage:.3f} "
        f"auto_precision={auto_correct / max(1, auto_classified):.3f}"
    )

    assert accuracy >= 0.85
    assert macro_f1 >= 0.85
    # Paper citing a patent must NOT be misclassified as PATENT
    assert confusion["RESEARCH_PAPER"]["PATENT"] == 0


def test_low_score_falls_back_to_unknown_and_needs_review() -> None:
    pages = [
        {
            "page_number": 1,
            "text": "Random miscellaneous memo about cafeteria snacks and seating layout on Tuesday.",
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    res = classify(pages)
    assert res["category"] == "UNKNOWN"
    assert res["group"] == "UNKNOWN"
    assert res["status"] == "NEEDS_REVIEW"
    assert "LOW_CLASSIFICATION_SCORE" in res["review_reasons"]
    assert len(res["category_scores"]) == len(CATEGORY_TAXONOMY) - 1


# ---------------------------------------------------------------------------
# 3. Metadata Extraction & Evidence Verification Tests
# ---------------------------------------------------------------------------

def test_metadata_extraction_and_evidence_grounding() -> None:
    pages = [
        {
            "page_number": 1,
            "text": (
                "SANCTION ORDER\n"
                "Sanction Order No: DST/2025/104\n"
                "Sanction Date: 14/08/2025\n"
                "Funding Agency: Department of Science and Technology\n"
                "Project Title: Vision Lab for Document Accessibility\n"
                "Principal Investigator: Dr. Meera Shah\n"
                "Requested Amount: Rs. 32,00,000\n"
                "Sanctioned Amount: ₹ 25,00,000\n"
            ),
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    meta, evidence, reasons = extract_metadata(pages, "GRANT_SANCTION")
    assert meta["reference_number"] == "DST/2025/104"
    assert meta["document_date"] == "2025-08-14"
    assert meta["amount"] == "2500000.00"
    assert meta["currency"] == "INR"
    assert "Meera Shah" in meta["faculty_name"]
    assert "Vision Lab" in meta["project_title"]
    assert meta["student_roll"] is None
    assert not reasons

    # Verify every evidence snippet is genuinely grounded in page 1
    collapsed_page = re.sub(r"\s+", " ", pages[0]["text"])
    for _field, ev in evidence.items():
        assert ev["page_number"] == 1
        excerpt = ev["text"].removesuffix("...")
        assert excerpt in collapsed_page


def test_indian_amounts_and_month_only_date() -> None:
    pages = [
        {
            "page_number": 1,
            "text": (
                "MERIT SCHOLARSHIP AWARD\n"
                "Student Name: Ananya Verma\n"
                "Roll No: 22BTCS088\n"
                "Dated: August 2025\n"
                "Sanctioned Amount: INR 1.5 Crore\n"
            ),
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    meta, evidence, reasons = extract_metadata(pages, "SCHOLARSHIP")
    assert meta["student_roll"] == "22BTCS088"
    assert meta["amount"] == "15000000.00"
    assert meta["currency"] == "INR"
    # Month-only date must NEVER fabricate a day!
    assert meta["document_date"] is None
    assert meta["document_date_partial"] == "2025-08"
    assert meta["document_date_precision"] == "MONTH"
    assert evidence["document_date"]["value"] == "2025-08"
    assert "MONTH_ONLY_DATE" in reasons


def test_conflicting_roll_numbers_trigger_review() -> None:
    pages = [
        {
            "page_number": 1,
            "text": "B.Tech Project Report\nSubmitted by Roll No: 22BTCS088 and Roll No: 22BTCS091",
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    meta, evidence, reasons = extract_metadata(pages, "BT_PROJECT")
    assert "CONFLICTING_STUDENT_ROLL" in reasons
    assert set(evidence["student_roll"]["candidates"]) == {"22BTCS088", "22BTCS091"}


# ---------------------------------------------------------------------------
# 4. Security & Sensitivity Tests (Mandatory)
# ---------------------------------------------------------------------------

def test_adversarial_internship_with_ufm_on_last_page(tmp_path: Path) -> None:
    """Page 1 looks like Internship Certificate; final page contains UFM notice."""
    pdf_path = _make_digital_pdf(
        tmp_path / "adversarial_mixed.pdf",
        [
            "INTERNSHIP COMPLETION CERTIFICATE\n"
            "Date of Issue: 14/08/2025\n"
            "To Whomsoever It May Concern\n"
            "This is to certify that Aarav Patel, Roll No: 22BTCS088, has successfully completed "
            "his summer internship at Example Robotics Labs.",
            "Training Evaluation Summary\nGood technical performance in backend engineering.",
            "CONFIDENTIAL — EXAMINATION DISCIPLINARY RECORD\n"
            "Unfair Means (UFM) Show-Cause Notice\n"
            "The Disciplinary Committee reports examination malpractice for Roll No: 22BTCS088.",
        ],
    )
    progress_events: list[tuple[str, int]] = []
    res = process_document(
        str(pdf_path),
        progress=lambda s, p: progress_events.append((s, p)),
        candidates=lambda _m: [],
    )
    assert res["sensitivity"] == "CONFIDENTIAL"
    assert res["status"] == "NEEDS_REVIEW"
    assert any("UFM" in r for r in res["review_reasons"])
    assert any(f["page_number"] == 3 for f in res["sensitivity_flags"])
    assert "student_visible" not in res


def test_partial_ocr_failure_fails_closed() -> None:
    pages = [
        {
            "page_number": 1,
            "text": "Internship completion certificate for Roll No: 22BTCS088",
            "ocr_confidence": 0.90,
            "method": "OCR",
        },
        {
            "page_number": 2,
            "text": "",
            "ocr_confidence": 0.0,
            "method": "OCR",
            "ocr_failed": True,
        },
    ]
    sens = detect_sensitivity(pages, {"INTERNSHIP": 0.91}, {"student_roll": "22BTCS088"})
    assert sens["sensitivity"] == "UNKNOWN"
    assert "SENSITIVITY_UNKNOWN" in sens["review_reasons"]


# ---------------------------------------------------------------------------
# 5. Embeddings & Semantic Search Tests
# ---------------------------------------------------------------------------

def test_embeddings_format_and_semantic_paraphrase_retrieval() -> None:
    q_vec = embed_query("funded research grant approved by department of science")
    assert isinstance(q_vec, list)
    assert len(q_vec) == EMBEDDING_DIM
    assert all(isinstance(x, float) and math.isfinite(x) for x in q_vec)
    norm = math.sqrt(sum(x * x for x in q_vec))
    assert abs(norm - 1.0) < 1e-4

    with pytest.raises(ValueError):
        embed_query("   ")

    grant_pages = [
        {
            "page_number": 1,
            "text": "Sanction Order DST/2025/104 approving financial support of Rs. 25 Lakhs for Vision Lab research.",
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    ufm_pages = [
        {
            "page_number": 1,
            "text": "Examination disciplinary proceedings for unfair means and possession of unauthorized notes.",
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    grant_embs = embed_pages(grant_pages)
    ufm_embs = embed_pages(ufm_pages)
    assert len(grant_embs) == 1
    assert len(grant_embs[0]["embedding"]) == EMBEDDING_DIM

    sim_grant = sum(a * b for a, b in zip(q_vec, grant_embs[0]["embedding"]))
    sim_ufm = sum(a * b for a, b in zip(q_vec, ufm_embs[0]["embedding"]))
    assert sim_grant > sim_ufm


# ---------------------------------------------------------------------------
# 6. Knowledge Graph Entity Resolution & Relationship Tests
# ---------------------------------------------------------------------------

def test_knowledge_graph_cross_doc_grant_and_name_safety() -> None:
    # Document 1: Grant Sanction Letter
    grant_pages = [
        {
            "page_number": 1,
            "text": (
                "SANCTION ORDER\n"
                "Sanction Order No: DST/2025/104\n"
                "Funding Agency: Department of Science and Technology\n"
                "Project Title: Vision Lab Accessibility\n"
                "Principal Investigator: Dr. Meera Shah\n"
                "Sanctioned Amount: Rs. 25,00,000\n"
            ),
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    g_meta, g_ev, _ = extract_metadata(grant_pages, "GRANT_SANCTION")
    g_mentions = extract_entities(grant_pages, g_meta, g_ev, category="GRANT_SANCTION")
    g_graph = build_links(
        g_mentions,
        g_meta,
        candidates=[
            {
                "id": "ent-grant-104",
                "type": "GRANT",
                "canonical_name": "Grant DST/2025/104",
                "normalized_name": "grant dst/2025/104",
                "identifier": "DST/2025/104",
                "context": "Department of Science and Technology",
            },
            # Same-name faculty without corroborating context -> must NOT confirm merge
            {
                "id": "ent-fac-other",
                "type": "FACULTY",
                "canonical_name": "Dr. Meera Shah",
                "normalized_name": "meera shah",
                "identifier": None,
                "context": "Civil Engineering Hydraulics Lab",
            },
        ],
    )
    grant_ent = next(e for e in g_graph["entities"] if e["type"] == "GRANT")
    fac_ent = next(e for e in g_graph["entities"] if e["type"] == "FACULTY")
    assert grant_ent["existing_id"] == "ent-grant-104"
    assert grant_ent["status"] == "CONFIRMED"
    # Similar name without corroborating context must NOT auto-merge
    assert fac_ent["existing_id"] is None

    rel_types = {(r["relation_type"], r["status"]) for r in g_graph["relationships"]}
    assert ("FUNDS", "CONFIRMED") in rel_types
    assert ("AWARDED_BY", "CONFIRMED") in rel_types
    assert ("LEADS", "CONFIRMED") in rel_types

    # Document 2: Research Paper acknowledging the exact same Grant ID
    paper_pages = [
        {
            "page_number": 1,
            "text": (
                "Project Title: Robust Campus OCR\n"
                "Author: Dr. Meera Shah\n"
                "Keywords: Document Intelligence, OCR\n"
                "Acknowledgment: Supported by grant DST/2025/104.\n"
            ),
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    p_meta, p_ev, _ = extract_metadata(paper_pages, "RESEARCH_PAPER")
    p_mentions = extract_entities(paper_pages, p_meta, p_ev, category="RESEARCH_PAPER")
    p_graph = build_links(
        p_mentions,
        p_meta,
        candidates=[
            {
                "id": "ent-grant-104",
                "type": "GRANT",
                "canonical_name": "Grant DST/2025/104",
                "normalized_name": "grant dst/2025/104",
                "identifier": "DST/2025/104",
                "context": "DST",
            }
        ],
    )
    ack_grant = next(e for e in p_graph["entities"] if e["type"] == "GRANT")
    assert ack_grant["existing_id"] == "ent-grant-104"
    p_rels = {r["relation_type"]: r for r in p_graph["relationships"]}
    assert "ACKNOWLEDGES_GRANT" in p_rels
    assert p_rels["ACKNOWLEDGES_GRANT"]["status"] == "CONFIRMED"
    # RELATED_TO topic edges must remain SUGGESTED, never CONFIRMED
    if "RELATED_TO" in p_rels:
        assert p_rels["RELATED_TO"]["status"] == "SUGGESTED"


# ---------------------------------------------------------------------------
# 7. End-to-End Integration, Callback Cancellation & Contract Tests
# ---------------------------------------------------------------------------

def test_end_to_end_process_document_contract_and_cancellation(tmp_path: Path) -> None:
    pdf_path = _make_digital_pdf(
        tmp_path / "internship.pdf",
        [
            "INTERNSHIP COMPLETION CERTIFICATE\n"
            "Date of Issue: 2025-08-14\n"
            "To Whomsoever It May Concern\n"
            "This is to certify that Mr. Aarav Patel, Roll No: 22BTCS088, "
            "has successfully completed his summer internship at Example Labs "
            "from 01 June 2025 to 31 July 2025."
        ],
    )

    recorded_progress: list[tuple[str, int]] = []
    candidate_calls: list[list[dict[str, Any]]] = []

    def _progress(stage: str, pct: int) -> None:
        recorded_progress.append((stage, pct))

    def _candidates(mentions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        candidate_calls.append(mentions)
        return [
            {
                "id": "student-uuid-088",
                "type": "STUDENT",
                "canonical_name": "Aarav Patel",
                "normalized_name": "aarav patel",
                "identifier": "22BTCS088",
                "context": "B.Tech CSE",
            }
        ]

    result = shim_process_document(str(pdf_path), _progress, _candidates)
    validate_result(result)
    json.dumps(result, allow_nan=False)

    assert result["category"] == "INTERNSHIP"
    assert result["group"] == "STUDENT"
    assert result["sensitivity"] == "RESTRICTED"
    assert result["status"] == "READY"
    assert result["metadata"]["student_roll"] == "22BTCS088"
    assert result["metadata"]["document_date"] == "2025-08-14"
    assert len(candidate_calls) == 1

    # Verify monotonic progress reporting
    pcts = [p for _, p in recorded_progress]
    assert pcts == sorted(pcts)
    assert pcts[0] == 5 and pcts[-1] == 95

    # Verify student entity linked to backend-provided candidate ID and INTERNED_AT edge exists
    stu_ent = next(e for e in result["entities"] if e["type"] == "STUDENT")
    assert stu_ent["existing_id"] == "student-uuid-088"
    assert stu_ent["status"] == "CONFIRMED"
    assert any(r["relation_type"] == "INTERNED_AT" for r in result["relationships"])

    # Verify shim functions match canonical functions
    assert len(shim_embed_query("internship certificate")) == EMBEDDING_DIM
    assert "entities" in shim_build_links([], {}, [])

    # Verify progress callback exceptions (e.g. lease lost) propagate without suppression
    class LeaseLostError(RuntimeError):
        pass

    def _abort_on_classify(stage: str, _pct: int) -> None:
        if stage == "CLASSIFYING":
            raise LeaseLostError("worker lease expired")

    with pytest.raises(LeaseLostError):
        process_document(str(pdf_path), _abort_on_classify, lambda _m: [])


def test_bt_project_and_patent_relationships_and_extensibility() -> None:
    proj_pages = [
        {
            "page_number": 1,
            "text": (
                "B.TECH PROJECT REPORT\n"
                "Project Title: Smart Campus Archival Engine\n"
                "Submitted by: Aarav Patel\n"
                "Roll No: 22BTCS088\n"
                "Under the supervision of: Dr. Meera Shah\n"
            ),
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    meta, ev, _ = extract_metadata(proj_pages, "BT_PROJECT")
    mentions = extract_entities(proj_pages, meta, ev, category="BT_PROJECT")
    graph = build_links(mentions, meta, [])
    rels = {r["relation_type"] for r in graph["relationships"]}
    assert "SUPERVISES" in rels
    assert "WORKED_ON" in rels

    pat_pages = [
        {
            "page_number": 1,
            "text": (
                "PATENT APPLICATION\n"
                "Application No: IN202511045678\n"
                "Title of Invention: Low-Power Soil Sensor\n"
                "Inventor: Prof. Arvind Menon\n"
            ),
            "ocr_confidence": None,
            "method": "DIGITAL",
        }
    ]
    p_meta, p_ev, _ = extract_metadata(pat_pages, "PATENT")
    p_mentions = extract_entities(pat_pages, p_meta, p_ev, category="PATENT")
    p_graph = build_links(p_mentions, p_meta, [])
    assert any(r["relation_type"] == "INVENTED" for r in p_graph["relationships"])


def test_mixed_digital_and_scanned_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = fitz.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_textbox(
        fitz.Rect(45, 45, 550, 795),
        "OFFICIAL NOTICE\nCircular No: CSE/2025/09\nDated: 14/08/2025\n"
        "It is hereby notified to all concerned that semester registration closes soon.",
        fontsize=11,
        fontname="helv",
    )
    img_path = _make_scanned_image(tmp_path / "p2.png", ["Page 2 Scanned Attachment"])
    p2 = doc.new_page(width=595, height=842)
    p2.insert_image(fitz.Rect(0, 0, 595, 842), filename=str(img_path))
    mixed_pdf = tmp_path / "mixed.pdf"
    doc.save(str(mixed_pdf))
    doc.close()

    if _resolve_tesseract_cmd() is None:
        monkeypatch.setattr("intelligence.ocr._resolve_tesseract_cmd", lambda: "mock-tesseract")
        monkeypatch.setattr(
            "intelligence.ocr.pytesseract.image_to_data",
            lambda *_a, **_kw: {
                "block_num": [1],
                "par_num": [1],
                "line_num": [1],
                "conf": ["88"],
                "text": ["Schedule Annexure"],
            },
        )

    pages = read_pages(mixed_pdf)
    assert len(pages) == 2
    assert pages[0]["method"] == "DIGITAL" and pages[0]["ocr_confidence"] is None
    assert pages[1]["method"] == "OCR" and pages[1]["ocr_confidence"] is not None


def test_dataset_observed_academic_and_ufm_structures() -> None:
    """Verify optimized extraction, classification, sensitivity, and KG on dataset-observed layouts."""
    paper_pages = [
        {
            "page_number": 1,
            "text": (
                "SYNTHETIC SAMPLE - NOT AN OFFICIAL RECORD\n"
                "Meridian Institute of Engineering (fictional)\n"
                "Department of Mechanical Engineering\n"
                "Numerical modelling of waste heat recovery systems: experimental study\n"
                "Document reference: DOC-11-01\n"
                "Date: 2025-09-11\n"
                "Faculty: Rudra Agate (FAC-011)\n"
                "Project reference: PRJ-011\n"
                "Journal: Synthetic Journal of Mechanical Systems\n"
                "Volume / issue: 21 / 2\n"
                "Abstract\n"
                "This fictional study investigates numerical modelling of waste heat recovery systems.\n"
                "Method and results\n"
                "Baseline and modified configurations were tested.\n"
                "Conclusion\n"
                "Further validation is recommended."
            ),
            "ocr_confidence": 0.94,
            "method": "OCR",
        }
    ]
    cls_res = classify(paper_pages)
    assert cls_res["category"] == "RESEARCH_PAPER"
    meta, ev, _ = extract_metadata(paper_pages, "RESEARCH_PAPER")
    assert meta["document_reference"] == "DOC-11-01"
    assert meta["faculty_name"] == "Rudra Agate"
    assert meta["faculty_id"] == "FAC-011"
    assert meta["project_reference"] == "PRJ-011"
    assert meta["journal_name"] == "Synthetic Journal of Mechanical Systems"
    assert meta["volume"] == "21" and meta["issue"] == "2"
    assert meta["department"] == "Department of Mechanical Engineering"
    assert "Numerical modelling" in meta["project_title"]
    assert "waste heat recovery" in meta["abstract"]

    mentions = extract_entities(paper_pages, meta, ev, category="RESEARCH_PAPER")
    graph = build_links(
        mentions,
        meta,
        candidates=[
            {
                "id": "fac-uuid-011",
                "type": "FACULTY",
                "canonical_name": "Rudra Agate",
                "normalized_name": "rudra agate",
                "identifier": "FAC-011",
                "context": "Department of Mechanical Engineering",
            },
            {
                "id": "prj-uuid-011",
                "type": "PROJECT",
                "canonical_name": "Project PRJ-011",
                "normalized_name": "project prj-011",
                "identifier": "PRJ-011",
                "context": "Mechanical Engineering",
            },
        ],
    )
    fac_ent = next(e for e in graph["entities"] if e["type"] == "FACULTY")
    prj_ent = next(e for e in graph["entities"] if e["type"] == "PROJECT")
    assert fac_ent["existing_id"] == "fac-uuid-011" and fac_ent["status"] == "CONFIRMED"
    assert prj_ent["existing_id"] == "prj-uuid-011" and prj_ent["status"] == "CONFIRMED"

    # Dataset-observed UFM / disciplinary case record
    ufm_pages = [
        {
            "page_number": 1,
            "text": (
                "Examination disciplinary case record\n"
                "Document reference: DOC-12-15\n"
                "Date: 2023-09-12\n"
                "Case ID: SYN-UFM-012\n"
                "Student ID: SYN-CASE-STU-012\n"
                "Incident\n"
                "A suspected unauthorized material incident was recorded by the invigilator.\n"
                "Committee finding\n"
                "Written warning issued in fictional proceedings."
            ),
            "ocr_confidence": 0.93,
            "method": "OCR",
        }
    ]
    ufm_cls = classify(ufm_pages)
    assert ufm_cls["category"] == "UFM"
    ufm_sens = detect_sensitivity(ufm_pages, ufm_cls["category_scores"], {})
    assert ufm_sens["sensitivity"] == "CONFIDENTIAL"
    assert "CONFIDENTIAL_UFM_DETECTED" in ufm_sens["review_reasons"]


def test_supervised_ml_minilm_logreg_comparison() -> None:
    """Evaluate MiniLM + LogisticRegression vs Hybrid classifier on template-separated fixtures."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedKFold

    corpus = _synthetic_labeled_corpus()
    texts = [pages[0] for _, _, pages in corpus]
    labels = [cat for _, cat, _ in corpus]
    # 2 distinct templates per class -> 2-fold stratified split without template overlap
    skf = StratifiedKFold(n_splits=2, shuffle=False)
    vecs = np.asarray([embed_query(t) for t in texts], dtype=np.float32)

    lr_correct = 0
    hyb_correct = 0
    for train_idx, test_idx in skf.split(vecs, labels):
        clf = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42)
        clf.fit(vecs[train_idx], [labels[i] for i in train_idx])
        preds = clf.predict(vecs[test_idx])
        for pos, idx in enumerate(test_idx):
            if preds[pos] == labels[idx]:
                lr_correct += 1
            hyb = classify([{"page_number": 1, "text": texts[idx], "ocr_confidence": None, "method": "DIGITAL"}])
            if hyb["category"] == labels[idx]:
                hyb_correct += 1

    lr_acc = lr_correct / len(corpus)
    hyb_acc = hyb_correct / len(corpus)
    print(f"\n[MODEL_COMPARISON] minilm_logreg_acc={lr_acc:.3f} hybrid_acc={hyb_acc:.3f}")
    assert hyb_acc >= 0.85
    assert lr_acc >= 0.50


def test_14_category_taxonomy_and_metadata_boundaries() -> None:
    """Confirm all 14 official categories, GRANT_SANCTION->FACULTY, and clean name/title extraction."""
    official_cats = [k for k in CATEGORY_TAXONOMY if k != "UNKNOWN"]
    assert len(official_cats) == 14
    assert CATEGORY_TAXONOMY["GRANT_SANCTION"]["group"] == "FACULTY"
    assert CATEGORY_TAXONOMY["RECURRING_GRANT"]["group"] == "DEPARTMENT"

    samples = [
        (
            "PROJECT_PROPOSAL",
            "Research project proposal: Solar air heater\nDate: 2024-09-01\nFaculty: Nidra Vaidya (FAC-001)\nProject reference: PRJ-001\nGrant reference: GRT-001\nDuration: 18 months\nBudget: INR 175,000\nObjectives\nMilestones\nDeliverables",
        ),
        (
            "GRANT_UTILIZATION",
            "Faculty grant utilization statement\nDocument reference: DOC-01-05\nDate: 2024-09-01\nGrant reference: GRT-001\nPrincipal investigator: Nidra Vaidya\nSanctioned amount: INR 175,000\nExpenditure: INR 87,500\nUtilization\nBalance INR 87,500 remains unspent.",
        ),
        (
            "SUPERVISION_REGISTER",
            "Professor supervision register\nDocument reference: DOC-01-06\nDate: 2024-09-01\nFaculty: Nidra Vaidya (FAC-001)\nBTech scholar: Mekhala Samra (SYN-BT-001)\nMTech scholar: SYN-MT-001\nPhD scholar: SYN-PHD-001\nSupervision record",
        ),
        (
            "PHD_PROGRESS",
            "PhD research progress: Solar air heaters\nDocument reference: DOC-01-07\nDate: 2024-09-01\nFaculty: Nidra Vaidya (FAC-001)\nScholar ID: SYN-PHD-001\nProgramme: PhD\nReview stage: Progress seminar",
        ),
        (
            "MBA_RECORD",
            "MBA semester and work experience record\nDocument reference: DOC-01-08\nDate: 2024-09-01\nStudent ID: SYN-MBA-001\nPrevious employer: Granite Automation Labs\nSubjects\nOperations Management; Business Analytics; Financial Management.\nTutorials and practicals",
        ),
        (
            "RECURRING_GRANT",
            "Recurring grant allocation\nDocument reference: DOC-01-09\nDate: 2024-09-01\nAllocation ID: REC-001\nFinancial year: 2024-25\nAmount: INR 60,000\nPurpose\nAnnual laboratory consumables, calibration services and routine maintenance.",
        ),
    ]
    for expected_cat, text in samples:
        res = classify([{"page_number": 1, "text": text, "ocr_confidence": 0.94, "method": "OCR"}])
        assert res["category"] == expected_cat, f"Expected {expected_cat}, got {res}"

    # Ensure single-line Principal Investigator capture does not swallow next-line labels
    grant_pages = [
        {
            "page_number": 1,
            "text": (
                "Non-recurring capital grant sanction\n"
                "Document reference: DOC-01-10\n"
                "Date: 2024-09-01\n"
                "Grant reference: GRT-001\n"
                "Principal investigator: Nidra Vaidya\n"
                "Sanctioned amount: INR 175,000\n"
            ),
            "ocr_confidence": 0.92,
            "method": "OCR",
        }
    ]
    g_meta, _, _ = extract_metadata(grant_pages, "GRANT_SANCTION")
    assert g_meta["faculty_name"] == "Nidra Vaidya"
    assert g_meta["document_date"] == "2024-09-01"
    assert g_meta["reference_number"] == "GRT-001"
    assert g_meta["amount"] == "175000.00"


