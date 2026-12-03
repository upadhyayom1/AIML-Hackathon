"""Document ingestion, validation, image preprocessing, and Tesseract OCR.

Supports PDF, PNG, JPEG, multipage TIFF, and WEBP with strict file validation,
fast-path digital PDF extraction, conservative OpenCV preprocessing, and
word-level Tesseract OCR confidence reconstruction.
"""

from __future__ import annotations

import logging
import math
import os
import re
import shutil
import tempfile
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf as fitz
import pytesseract
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

logger = logging.getLogger(__name__)

# Error codes agreed with backend contract
ERROR_INVALID_FILE = "INVALID_FILE"
ERROR_ENCRYPTED_PDF = "ENCRYPTED_PDF"
ERROR_OCR_TIMEOUT = "OCR_TIMEOUT"
ERROR_MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
ERROR_NO_READABLE_TEXT = "NO_READABLE_TEXT"

SUPPORTED_FORMATS = {"PDF", "PNG", "JPEG", "TIFF", "WEBP"}

DEFAULT_MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_BYTES", str(50 * 1024 * 1024)))
DEFAULT_MAX_PAGES = int(os.environ.get("MAX_PAGES", "200"))
DEFAULT_MAX_IMAGE_PIXELS = int(os.environ.get("MAX_IMAGE_PIXELS", "25000000"))
DEFAULT_OCR_DPI = int(os.environ.get("OCR_DPI", "250"))
DEFAULT_PAGE_TIMEOUT_SECONDS = float(os.environ.get("OCR_PAGE_TIMEOUT_SECONDS", "45"))
DEFAULT_TOTAL_TIMEOUT_SECONDS = float(os.environ.get("OCR_TOTAL_TIMEOUT_SECONDS", "600"))
DEFAULT_OCR_LANG = os.environ.get("OCR_LANG", "eng")

MIN_DIGITAL_CHARS = 50
MIN_DIGITAL_CHARS_WITH_IMAGE = 120
MIN_DIGITAL_ALNUM_RATIO = 0.45
MAX_REPLACEMENT_RATIO = 0.05
MAX_CID_RATIO = 0.10
DIFFICULT_PAGE_CONF_THRESHOLD = 0.65
DIFFICULT_PAGE_MIN_CHARS = 25


class IntelligenceError(ValueError):
    """Typed intelligence exception carrying a safe, machine-readable error code."""

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}


def _resolve_tesseract_cmd() -> str | None:
    """Locate the Tesseract executable without invoking any shell."""
    env_cmd = os.environ.get("TESSERACT_CMD", "").strip()
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd
    which_cmd = shutil.which("tesseract")
    if which_cmd:
        return which_cmd
    candidates = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        str(Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR" / "tesseract.exe"),
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def _configure_tesseract() -> str:
    """Ensure pytesseract points to a valid local Tesseract executable."""
    cmd = _resolve_tesseract_cmd()
    if not cmd:
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            "Tesseract OCR executable not found on PATH or standard install locations.",
        )
    pytesseract.pytesseract.tesseract_cmd = cmd
    return cmd


def detect_file_format(path: Path, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES) -> str:
    """Validate existence, byte size, and magic bytes; return canonical format name."""
    if not isinstance(path, Path):
        path = Path(path)

    if not path.exists() or not path.is_file():
        raise IntelligenceError(ERROR_INVALID_FILE, "Document file does not exist or is not a file.")

    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise IntelligenceError(ERROR_INVALID_FILE, "Unable to inspect document size.") from exc

    if file_size <= 0:
        raise IntelligenceError(ERROR_INVALID_FILE, "Document file is empty.")
    if file_size > max_file_bytes:
        raise IntelligenceError(
            ERROR_INVALID_FILE,
            f"Document exceeds maximum allowed size of {max_file_bytes} bytes.",
            {"max_file_bytes": max_file_bytes},
        )

    try:
        with path.open("rb") as fh:
            header = fh.read(1024)
    except OSError as exc:
        raise IntelligenceError(ERROR_INVALID_FILE, "Unable to read document file.") from exc

    if len(header) < 4:
        raise IntelligenceError(ERROR_INVALID_FILE, "Document file is truncated or too small.")

    if b"%PDF-" in header[:1024]:
        return "PDF"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if header.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if header[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "TIFF"
    if header[:4] == b"RIFF" and len(header) >= 12 and header[8:12] == b"WEBP":
        return "WEBP"

    raise IntelligenceError(
        ERROR_INVALID_FILE,
        "Unsupported or unrecognized file format (expected PDF, PNG, JPEG, TIFF, or WEBP).",
    )


def evaluate_text_quality(text: str) -> dict[str, Any]:
    """Assess whether extracted text is readable and free of heavy encoding corruption."""
    if not text:
        return {
            "adequate": False,
            "score": 0.0,
            "non_ws_chars": 0,
            "alnum_ratio": 0.0,
            "replacement_ratio": 0.0,
            "cid_ratio": 0.0,
        }

    non_ws = [ch for ch in text if not ch.isspace()]
    non_ws_count = len(non_ws)
    if non_ws_count == 0:
        return {
            "adequate": False,
            "score": 0.0,
            "non_ws_chars": 0,
            "alnum_ratio": 0.0,
            "replacement_ratio": 0.0,
            "cid_ratio": 0.0,
        }

    alnum_count = sum(1 for ch in non_ws if ch.isalnum())
    bad_count = sum(
        1
        for ch in non_ws
        if ch == "\ufffd" or (ord(ch) < 32 and ch not in ("\n", "\r", "\t"))
    )
    alnum_ratio = alnum_count / non_ws_count
    replacement_ratio = bad_count / non_ws_count

    tokens = text.split()
    cid_tokens = sum(1 for tok in tokens if tok.startswith("(cid:") and tok.endswith(")"))
    cid_ratio = cid_tokens / max(len(tokens), 1)

    adequate = (
        non_ws_count >= MIN_DIGITAL_CHARS
        and alnum_ratio >= MIN_DIGITAL_ALNUM_RATIO
        and replacement_ratio <= MAX_REPLACEMENT_RATIO
        and cid_ratio <= MAX_CID_RATIO
    )

    length_factor = min(1.0, non_ws_count / 300.0)
    score = max(
        0.0,
        min(
            1.0,
            0.45 * alnum_ratio
            + 0.45 * length_factor
            + 0.10 * (1.0 - min(1.0, replacement_ratio * 10.0 + cid_ratio * 5.0)),
        ),
    )

    return {
        "adequate": adequate,
        "score": round(score, 4),
        "non_ws_chars": non_ws_count,
        "alnum_ratio": round(alnum_ratio, 4),
        "replacement_ratio": round(replacement_ratio, 4),
        "cid_ratio": round(cid_ratio, 4),
    }


def _estimate_skew_angle(gray: np.ndarray) -> float:
    """Estimate document skew angle in degrees within [-15, 15]; returns 0.0 if unreliable."""
    h, w = gray.shape[:2]
    if h < 100 or w < 100:
        return 0.0

    # Downsample for fast skew estimation
    scale = min(1.0, 1000.0 / max(h, w))
    if scale < 1.0:
        small = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        small = gray

    blurred = cv2.GaussianBlur(small, (5, 5), 0)
    _, thresh = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # Connect horizontal text lines using a wide horizontal kernel
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
    dilated = cv2.dilate(thresh, kernel, iterations=1)

    edges = cv2.Canny(dilated, 50, 150, apertureSize=3)
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 180.0,
        threshold=max(40, int(small.shape[1] * 0.12)),
        minLineLength=max(40, int(small.shape[1] * 0.12)),
        maxLineGap=15,
    )
    if lines is None or len(lines) < 3:
        return 0.0

    angles: list[float] = []
    for line in lines.reshape(-1, 4):
        x1, y1, x2, y2 = line
        dx = x2 - x1
        dy = y2 - y1
        if abs(dx) < 10:
            continue
        angle = math.degrees(math.atan2(dy, dx))
        if -15.0 <= angle <= 15.0:
            angles.append(angle)

    if len(angles) < 3:
        return 0.0

    median_angle = float(np.median(angles))
    mad = float(np.median(np.abs(np.array(angles) - median_angle)))
    if mad > 2.5 or abs(median_angle) < 0.6:
        return 0.0
    return median_angle


def _rotate_bound_white(image: np.ndarray, angle_deg: float) -> np.ndarray:
    """Rotate image by angle_deg (counter-clockwise) without cropping corners, white fill."""
    h, w = image.shape[:2]
    cx, cy = w / 2.0, h / 2.0
    matrix = cv2.getRotationMatrix2D((cx, cy), angle_deg, 1.0)
    cos_val = abs(matrix[0, 0])
    sin_val = abs(matrix[0, 1])
    new_w = int((h * sin_val) + (w * cos_val))
    new_h = int((h * cos_val) + (w * sin_val))
    matrix[0, 2] += (new_w / 2.0) - cx
    matrix[1, 2] += (new_h / 2.0) - cy
    border_val = 255 if image.ndim == 2 else (255, 255, 255)
    return cv2.warpAffine(
        image,
        matrix,
        (new_w, new_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border_val,
    )


def preprocess_for_ocr(
    rgb_image: np.ndarray,
    *,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    compute_binary: bool = True,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Apply conservative preprocessing for OCR.

    Returns (preprocessed_gray, adaptive_binary_or_none) without mutating the input array.
    """
    if rgb_image.ndim == 2:
        gray = rgb_image.copy()
    elif rgb_image.shape[2] == 4:
        gray = cv2.cvtColor(rgb_image, cv2.COLOR_RGBA2GRAY)
    else:
        gray = cv2.cvtColor(rgb_image, cv2.COLOR_RGB2GRAY)

    h, w = gray.shape[:2]
    total_pixels = h * w
    if total_pixels > max_pixels:
        scale = math.sqrt(max_pixels / float(total_pixels))
        gray = cv2.resize(
            gray,
            (max(1, int(w * scale)), max(1, int(h * scale))),
            interpolation=cv2.INTER_AREA,
        )
    elif min(h, w) < 700 and total_pixels < 1_500_000:
        # Upscale small low-resolution scans to aid Tesseract character segmentation
        gray = cv2.resize(gray, (w * 2, h * 2), interpolation=cv2.INTER_CUBIC)

    # Mild noise reduction only when high-frequency noise is elevated
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if lap_var > 2500.0:
        gray = cv2.medianBlur(gray, 3)

    # Apply CLAHE only when dynamic range is genuinely compressed (avoid hurting clean white scans)
    p1, p99 = np.percentile(gray, [1, 99])
    if (p99 - p1) < 150 or p99 < 200:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)

    skew_angle = _estimate_skew_angle(gray)
    if skew_angle != 0.0:
        gray = _rotate_bound_white(gray, skew_angle)

    if not compute_binary:
        return gray, None

    # Adaptive threshold candidate (used only as fallback on difficult pages)
    binary = cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )
    return gray, binary


def _reconstruct_ocr_result(data: dict[str, list[Any]]) -> tuple[str, float]:
    """Reconstruct reading-order lines and weighted confidence in [0, 1] from image_to_data."""
    n_items = len(data.get("text", []))
    if n_items == 0:
        return "", 0.0

    lines: dict[tuple[int, int, int], list[str]] = {}
    weighted_conf_sum = 0.0
    total_weight = 0

    blocks = data.get("block_num", [0] * n_items)
    pars = data.get("par_num", [0] * n_items)
    line_nums = data.get("line_num", [0] * n_items)
    confs = data.get("conf", ["-1"] * n_items)
    texts = data.get("text", [""] * n_items)

    for idx in range(n_items):
        raw_word = str(texts[idx] or "").strip()
        if not raw_word:
            continue

        try:
            conf_val = float(confs[idx])
        except (TypeError, ValueError):
            conf_val = -1.0

        key = (int(blocks[idx]), int(pars[idx]), int(line_nums[idx]))
        lines.setdefault(key, []).append(raw_word)

        if conf_val >= 0.0:
            norm_conf = max(0.0, min(1.0, conf_val / 100.0))
            weight = max(1, len(raw_word))
            weighted_conf_sum += norm_conf * weight
            total_weight += weight

    if not lines:
        return "", 0.0

    reconstructed_lines: list[str] = []
    prev_block: tuple[int, int] | None = None
    for (block_num, par_num, _line_num) in sorted(lines.keys()):
        if prev_block is not None and prev_block != (block_num, par_num):
            reconstructed_lines.append("")
        reconstructed_lines.append(" ".join(lines[(block_num, par_num, _line_num)]))
        prev_block = (block_num, par_num)

    text = "\n".join(reconstructed_lines).strip()
    if not text or total_weight == 0:
        return text, 0.0

    confidence = max(0.0, min(1.0, weighted_conf_sum / total_weight))
    return text, round(confidence, 4)


def _run_tesseract_data(
    image: np.ndarray,
    *,
    lang: str,
    psm: int,
    timeout: float,
) -> tuple[str, float]:
    """Execute pytesseract.image_to_data and return (text, confidence)."""
    config = f"--oem 3 --psm {psm}"
    try:
        data = pytesseract.image_to_data(
            image,
            lang=lang,
            config=config,
            output_type=pytesseract.Output.DICT,
            timeout=timeout,
        )
    except pytesseract.TesseractNotFoundError as exc:
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            "Tesseract OCR executable is not installed or unavailable.",
        ) from exc
    except RuntimeError as exc:
        if "timeout" in str(exc).lower():
            raise IntelligenceError(
                ERROR_OCR_TIMEOUT,
                f"Tesseract OCR timed out after {timeout:.1f}s.",
            ) from exc
        raise IntelligenceError(ERROR_INVALID_FILE, f"OCR engine error: {exc}") from exc
    except pytesseract.TesseractError as exc:
        if "timeout" in str(exc).lower():
            raise IntelligenceError(
                ERROR_OCR_TIMEOUT,
                f"Tesseract OCR timed out after {timeout:.1f}s.",
            ) from exc
        raise IntelligenceError(ERROR_INVALID_FILE, f"Tesseract failed: {exc}") from exc

    return _reconstruct_ocr_result(data)


def _detect_osd_rotation(image: np.ndarray, timeout: float) -> int:
    """Use Tesseract OSD to detect 90/180/270 rotation on difficult pages."""
    try:
        osd = pytesseract.image_to_osd(
            image,
            output_type=pytesseract.Output.DICT,
            timeout=min(10.0, timeout),
        )
        rotate = int(osd.get("rotate", 0))
        if rotate in (90, 180, 270):
            return rotate
    except Exception:
        return 0
    return 0


def _rotate_90_steps(image: np.ndarray, clockwise_deg: int) -> np.ndarray:
    """Rotate image by 90, 180, or 270 degrees clockwise."""
    if clockwise_deg == 90:
        return cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
    if clockwise_deg == 180:
        return cv2.rotate(image, cv2.ROTATE_180)
    if clockwise_deg == 270:
        return cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return image


def _remove_table_lines(gray: np.ndarray) -> np.ndarray | None:
    """Suppress light-gray horizontal/vertical table borders without erasing dark text strokes.

    Returns a cleaned grayscale image if long table borders were detected, else None.
    """
    h, w = gray.shape[:2]
    if h < 200 or w < 200:
        return None

    _, inv = cv2.threshold(gray, 226, 255, cv2.THRESH_BINARY_INV)
    h_len = max(100, w // 14)
    v_len = max(65, h // 25)
    h_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (h_len, 1))
    v_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_len))
    h_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, h_kern)
    v_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, v_kern)
    line_mask = cv2.bitwise_or(h_lines, v_lines)

    if int(np.count_nonzero(line_mask)) < 250:
        return None

    # Only whiten light/mid-gray border pixels so intersecting dark glyph strokes stay intact
    cleaned = gray.copy()
    cleaned[(line_mask > 0) & (gray >= 115)] = 255
    return cleaned


def ocr_rgb_image(
    rgb_image: np.ndarray,
    *,
    lang: str = DEFAULT_OCR_LANG,
    page_timeout: float = DEFAULT_PAGE_TIMEOUT_SECONDS,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> tuple[str, float]:
    """Run OCR on an RGB numpy array with table-border cleanup and difficult-page fallback."""
    _configure_tesseract()
    gray, _ = preprocess_for_ocr(rgb_image, max_pixels=max_pixels, compute_binary=False)

    # Primary fast pass with standard PSM 3
    best_text, best_conf = _run_tesseract_data(gray, lang=lang, psm=3, timeout=page_timeout)
    best_quality = evaluate_text_quality(best_text)

    # If the page has light-gray table gridlines, PSM 3 can skip cells inside bordered tables.
    table_cleaned = _remove_table_lines(gray)
    if table_cleaned is not None:
        for psm in (3, 6, 11):
            cand_text, cand_conf = _run_tesseract_data(
                table_cleaned, lang=lang, psm=psm, timeout=page_timeout
            )
            cand_q = evaluate_text_quality(cand_text)
            if _is_better_ocr(cand_text, cand_conf, cand_q, best_text, best_conf, best_quality):
                best_text, best_conf, best_quality = cand_text, cand_conf, cand_q

    is_difficult = (
        best_conf < DIFFICULT_PAGE_CONF_THRESHOLD
        or best_quality["non_ws_chars"] < DIFFICULT_PAGE_MIN_CHARS
    )
    if not is_difficult:
        return best_text, best_conf

    base_gray = table_cleaned if table_cleaned is not None else gray
    binary = cv2.adaptiveThreshold(
        base_gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )

    # Difficult page: check orientation via OSD first
    osd_rot = _detect_osd_rotation(base_gray, timeout=page_timeout)
    if osd_rot:
        rot_gray = _rotate_90_steps(base_gray, osd_rot)
        rot_bin = _rotate_90_steps(binary, osd_rot)
        cand_text, cand_conf = _run_tesseract_data(
            rot_gray, lang=lang, psm=3, timeout=page_timeout
        )
        cand_q = evaluate_text_quality(cand_text)
        if _is_better_ocr(cand_text, cand_conf, cand_q, best_text, best_conf, best_quality):
            best_text, best_conf, best_quality = cand_text, cand_conf, cand_q
            base_gray, binary = rot_gray, rot_bin

    # Try adaptive-thresholded image and sparse segmentation modes (PSM 6, PSM 11)
    candidates: list[tuple[np.ndarray, int]] = [
        (binary, 3),
        (base_gray, 6),
        (binary, 11),
    ]
    for img_variant, psm in candidates:
        if best_conf >= 0.80 and best_quality["non_ws_chars"] >= 80:
            break
        cand_text, cand_conf = _run_tesseract_data(
            img_variant, lang=lang, psm=psm, timeout=page_timeout
        )
        cand_q = evaluate_text_quality(cand_text)
        if _is_better_ocr(cand_text, cand_conf, cand_q, best_text, best_conf, best_quality):
            best_text, best_conf, best_quality = cand_text, cand_conf, cand_q

    # Last-resort 90/180/270 rotation trial only when page is still nearly unreadable
    if best_quality["non_ws_chars"] < 20 or best_conf < 0.45:
        for deg in (90, 180, 270):
            if deg == osd_rot:
                continue
            rot_gray = _rotate_90_steps(base_gray, deg)
            cand_text, cand_conf = _run_tesseract_data(
                rot_gray, lang=lang, psm=6, timeout=page_timeout
            )
            cand_q = evaluate_text_quality(cand_text)
            if _is_better_ocr(cand_text, cand_conf, cand_q, best_text, best_conf, best_quality):
                best_text, best_conf, best_quality = cand_text, cand_conf, cand_q

    return best_text, best_conf


def _is_better_ocr(
    cand_text: str,
    cand_conf: float,
    cand_q: dict[str, Any],
    best_text: str,
    best_conf: float,
    best_q: dict[str, Any],
) -> bool:
    """Compare two OCR results using combined text quality, confidence, and recovered text volume."""
    cand_chars = cand_q["non_ws_chars"]
    best_chars = best_q["non_ws_chars"]
    if cand_chars == 0:
        return False
    if best_chars == 0:
        return True

    # Prefer candidates that recover substantially more readable text (e.g. bordered tables)
    # without sacrificing confidence into garbage.
    cand_score = (
        0.35 * cand_conf
        + 0.25 * cand_q["score"]
        + 0.40 * min(1.0, cand_chars / 750.0)
    )
    best_score = (
        0.35 * best_conf
        + 0.25 * best_q["score"]
        + 0.40 * min(1.0, best_chars / 750.0)
    )
    return cand_score > best_score


def _emit_ocr_progress(
    progress: Callable[[str, int], None] | None,
    page_idx: int,
    total_pages: int,
) -> None:
    """Report monotonic OCR progress in [10, 55] without swallowing callback errors."""
    if progress is None or total_pages <= 0:
        return
    pct = 10 + int(45 * (page_idx + 1) / total_pages)
    pct = max(10, min(55, pct))
    progress("OCR", pct)


def _pdf_page_has_large_image(page: fitz.Page) -> bool:
    """Detect if a PDF page contains a large embedded scan covering most of the page."""
    try:
        page_area = abs(page.rect.width * page.rect.height)
        if page_area <= 0:
            return False
        for img_info in page.get_images(full=True):
            xref = img_info[0]
            for bbox in page.get_image_rects(xref):
                img_area = abs(bbox.width * bbox.height)
                if img_area / page_area >= 0.45:
                    return True
    except Exception:
        return False
    return False


def _render_pdf_page_rgb(
    page: fitz.Page,
    *,
    dpi: int,
    max_pixels: int,
) -> np.ndarray:
    """Render a PDF page to an RGB numpy array, capping DPI to stay within pixel budget."""
    rect = page.rect
    width_in = max(0.1, rect.width / 72.0)
    height_in = max(0.1, rect.height / 72.0)
    effective_dpi = float(dpi)
    est_pixels = (width_in * effective_dpi) * (height_in * effective_dpi)
    if est_pixels > max_pixels:
        effective_dpi *= math.sqrt(max_pixels / est_pixels)
    effective_dpi = max(72.0, effective_dpi)
    zoom = effective_dpi / 72.0

    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    try:
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        if pix.n == 1:
            return cv2.cvtColor(arr, cv2.COLOR_GRAY2RGB)
        if pix.n == 4:
            return cv2.cvtColor(arr, cv2.COLOR_RGBA2RGB)
        return arr.copy()
    finally:
        pix = None


def _pil_frame_to_rgb(frame: Image.Image, max_pixels: int) -> np.ndarray:
    """Convert a PIL image frame (handling EXIF and transparency) to RGB numpy array."""
    w, h = frame.size
    if w <= 0 or h <= 0:
        raise IntelligenceError(ERROR_INVALID_FILE, "Image has invalid zero dimensions.")
    if w * h > max_pixels * 4:
        raise IntelligenceError(
            ERROR_INVALID_FILE,
            f"Image dimensions ({w}x{h}) exceed safe decoding limit.",
        )

    transposed = ImageOps.exif_transpose(frame)
    if transposed.mode in ("RGBA", "LA") or (
        transposed.mode == "P" and "transparency" in transposed.info
    ):
        rgba = transposed.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        rgb_img = bg
    else:
        rgb_img = transposed.convert("RGB")

    if rgb_img.width * rgb_img.height > max_pixels:
        scale = math.sqrt(max_pixels / float(rgb_img.width * rgb_img.height))
        rgb_img = rgb_img.resize(
            (max(1, int(rgb_img.width * scale)), max(1, int(rgb_img.height * scale))),
            Image.Resampling.LANCZOS,
        )

    return np.asarray(rgb_img, dtype=np.uint8)


def read_pages(
    path: str | Path,
    progress: Callable[[str, int], None] | None = None,
    *,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    ocr_dpi: int = DEFAULT_OCR_DPI,
    lang: str = DEFAULT_OCR_LANG,
    page_timeout: float = DEFAULT_PAGE_TIMEOUT_SECONDS,
    total_timeout: float = DEFAULT_TOTAL_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Extract per-page text and OCR confidence for PDF or image files.

    Returns a list of dicts:
        {"page_number": int, "text": str, "ocr_confidence": float | None, "method": "DIGITAL" | "OCR"}
    (plus internal "ocr_failed": True only if an individual page failed non-fatally).
    """
    file_path = Path(path)
    fmt = detect_file_format(file_path, max_file_bytes=max_file_bytes)
    start_ts = time.monotonic()
    pages_out: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="campusvault_ocr_") as _tmp_dir:
        if fmt == "PDF":
            try:
                doc = fitz.open(str(file_path))
            except Exception as exc:
                raise IntelligenceError(
                    ERROR_INVALID_FILE,
                    "Unable to open PDF; file may be corrupted or truncated.",
                ) from exc

            with doc:
                if doc.is_encrypted or getattr(doc, "needs_pass", False):
                    raise IntelligenceError(
                        ERROR_ENCRYPTED_PDF,
                        "PDF is encrypted or password-protected.",
                    )

                total_pages = doc.page_count
                if total_pages <= 0:
                    raise IntelligenceError(ERROR_INVALID_FILE, "PDF contains no pages.")
                if total_pages > max_pages:
                    raise IntelligenceError(
                        ERROR_INVALID_FILE,
                        f"PDF exceeds maximum allowed page limit ({total_pages} > {max_pages}).",
                        {"page_count": total_pages, "max_pages": max_pages},
                    )

                for page_idx in range(total_pages):
                    elapsed = time.monotonic() - start_ts
                    if elapsed > total_timeout:
                        raise IntelligenceError(
                            ERROR_OCR_TIMEOUT,
                            f"Total OCR processing deadline ({total_timeout:.1f}s) exceeded.",
                        )

                    page = doc.load_page(page_idx)
                    digital_text = (page.get_text("text", sort=True) or "").strip()
                    quality = evaluate_text_quality(digital_text)
                    has_large_img = _pdf_page_has_large_image(page)

                    use_digital = quality["adequate"] and (
                        not has_large_img or quality["non_ws_chars"] >= MIN_DIGITAL_CHARS_WITH_IMAGE
                    )

                    if use_digital:
                        pages_out.append(
                            {
                                "page_number": page_idx + 1,
                                "text": digital_text,
                                "ocr_confidence": None,
                                "method": "DIGITAL",
                            }
                        )
                    else:
                        remaining = max(1.0, total_timeout - (time.monotonic() - start_ts))
                        effective_timeout = min(page_timeout, remaining)
                        rgb = _render_pdf_page_rgb(page, dpi=ocr_dpi, max_pixels=max_pixels)
                        try:
                            ocr_text, ocr_conf = ocr_rgb_image(
                                rgb,
                                lang=lang,
                                page_timeout=effective_timeout,
                                max_pixels=max_pixels,
                            )
                        except IntelligenceError as exc:
                            if exc.code in (ERROR_MODEL_UNAVAILABLE, ERROR_OCR_TIMEOUT):
                                raise
                            if total_pages == 1:
                                raise
                            pages_out.append(
                                {
                                    "page_number": page_idx + 1,
                                    "text": digital_text,
                                    "ocr_confidence": 0.0,
                                    "method": "OCR",
                                    "ocr_failed": True,
                                }
                            )
                            _emit_ocr_progress(progress, page_idx, total_pages)
                            continue
                        finally:
                            del rgb

                        ocr_quality = evaluate_text_quality(ocr_text)
                        if (
                            digital_text
                            and quality["score"] > ocr_quality["score"] + 0.15
                            and quality["non_ws_chars"] > ocr_quality["non_ws_chars"]
                        ):
                            pages_out.append(
                                {
                                    "page_number": page_idx + 1,
                                    "text": digital_text,
                                    "ocr_confidence": None,
                                    "method": "DIGITAL",
                                }
                            )
                        else:
                            pages_out.append(
                                {
                                    "page_number": page_idx + 1,
                                    "text": ocr_text,
                                    "ocr_confidence": ocr_conf,
                                    "method": "OCR",
                                }
                            )

                    _emit_ocr_progress(progress, page_idx, total_pages)

        else:
            # Image / multipage TIFF
            prev_limit = Image.MAX_IMAGE_PIXELS
            Image.MAX_IMAGE_PIXELS = max(max_pixels * 4, 100_000_000)
            try:
                with Image.open(str(file_path)) as img:
                    total_frames = getattr(img, "n_frames", 1)
                    if total_frames <= 0:
                        raise IntelligenceError(ERROR_INVALID_FILE, "Image contains no frames.")
                    if total_frames > max_pages:
                        raise IntelligenceError(
                            ERROR_INVALID_FILE,
                            f"Image exceeds maximum page limit ({total_frames} > {max_pages}).",
                            {"page_count": total_frames, "max_pages": max_pages},
                        )

                    for frame_idx, frame in enumerate(ImageSequence.Iterator(img)):
                        if frame_idx >= max_pages:
                            raise IntelligenceError(
                                ERROR_INVALID_FILE,
                                f"Image exceeds maximum page limit ({max_pages}).",
                            )
                        elapsed = time.monotonic() - start_ts
                        if elapsed > total_timeout:
                            raise IntelligenceError(
                                ERROR_OCR_TIMEOUT,
                                f"Total OCR processing deadline ({total_timeout:.1f}s) exceeded.",
                            )

                        rgb = _pil_frame_to_rgb(frame, max_pixels=max_pixels)
                        remaining = max(1.0, total_timeout - (time.monotonic() - start_ts))
                        effective_timeout = min(page_timeout, remaining)
                        try:
                            ocr_text, ocr_conf = ocr_rgb_image(
                                rgb,
                                lang=lang,
                                page_timeout=effective_timeout,
                                max_pixels=max_pixels,
                            )
                        except IntelligenceError as exc:
                            if exc.code in (ERROR_MODEL_UNAVAILABLE, ERROR_OCR_TIMEOUT):
                                raise
                            if total_frames == 1:
                                raise
                            pages_out.append(
                                {
                                    "page_number": frame_idx + 1,
                                    "text": "",
                                    "ocr_confidence": 0.0,
                                    "method": "OCR",
                                    "ocr_failed": True,
                                }
                            )
                            _emit_ocr_progress(progress, frame_idx, total_frames)
                            continue
                        finally:
                            del rgb

                        pages_out.append(
                            {
                                "page_number": frame_idx + 1,
                                "text": ocr_text,
                                "ocr_confidence": ocr_conf,
                                "method": "OCR",
                            }
                        )
                        _emit_ocr_progress(progress, frame_idx, total_frames)
            except IntelligenceError:
                raise
            except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
                raise IntelligenceError(
                    ERROR_INVALID_FILE,
                    "Unable to decode image; file may be corrupted, truncated, or too large.",
                ) from exc
            finally:
                Image.MAX_IMAGE_PIXELS = prev_limit

    readable_chars = sum(len((p.get("text") or "").strip()) for p in pages_out)
    if readable_chars == 0:
        raise IntelligenceError(
            ERROR_NO_READABLE_TEXT,
            "No readable text could be extracted from the document.",
        )

    return pages_out


def normalize_text_for_inference(
    text: str,
    *,
    repeated_lines: set[str] | None = None,
) -> str:
    """Normalize text (NFKC, collapse whitespace, strip repeated boilerplate lines) for NLP/ML.

    Preserves hyphens and slashes inside identifiers; never mutates raw page text.
    """
    if not text:
        return ""
    norm = unicodedata.normalize("NFKC", text)
    lines: list[str] = []
    for raw_line in norm.splitlines():
        cleaned = re.sub(r"[ \t\r\f\v]+", " ", raw_line).strip()
        if not cleaned:
            continue
        if repeated_lines and cleaned.casefold() in repeated_lines:
            continue
        lines.append(cleaned)
    return "\n".join(lines)


def find_repeated_header_footer_lines(pages: list[dict[str, Any]]) -> set[str]:
    """Identify short header/footer lines repeated across >= 3 pages (or >= 60% of pages >= 3)."""
    if len(pages) < 3:
        return set()
    line_page_counts: Counter[str] = Counter()
    for page in pages:
        raw = unicodedata.normalize("NFKC", page.get("text") or "")
        seen_on_page: set[str] = set()
        raw_lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines() if ln.strip()]
        # Check top 3 and bottom 3 lines of each page
        edge_lines = raw_lines[:3] + raw_lines[-3:]
        for line in edge_lines:
            cf = line.casefold()
            if 4 <= len(cf) <= 90 and cf not in seen_on_page:
                seen_on_page.add(cf)
                line_page_counts[cf] += 1

    threshold = max(3, int(math.ceil(len(pages) * 0.6)))
    return {line for line, count in line_page_counts.items() if count >= threshold}
