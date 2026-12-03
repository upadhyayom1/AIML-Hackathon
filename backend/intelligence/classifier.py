"""Trained Logistic Regression document classifier over frozen MiniLM embeddings.

Loads persisted joblib artifacts (`models/campusvault_classifier/`) once per
process for offline inference. Never retrains on document upload.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

import joblib
import numpy as np

logger = logging.getLogger(__name__)

_CLF_LOCK = threading.Lock()
_CACHED_CLF: dict[str, Any] | None = None
_CACHED_CLF_PATH: str | None = None


def resolve_classifier_dir(override_dir: str | Path | None = None) -> Path:
    """Resolve the trained classifier artifact directory."""
    if override_dir is not None:
        return Path(override_dir)
    env_dir = os.environ.get("CAMPUSVAULT_CLASSIFIER_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    model_dir = os.environ.get("MODEL_DIR", "").strip()
    if model_dir:
        return Path(model_dir) / "campusvault_classifier"
    return Path(__file__).resolve().parent.parent / "models" / "campusvault_classifier"


def reset_classifier_cache() -> None:
    """Clear the process-level cached classifier (used in unit tests)."""
    global _CACHED_CLF, _CACHED_CLF_PATH
    with _CLF_LOCK:
        _CACHED_CLF = None
        _CACHED_CLF_PATH = None


def load_trained_classifier(
    classifier_dir: str | Path | None = None,
) -> dict[str, Any] | None:
    """Load persisted LogisticRegression classifier once per process; None if absent."""
    global _CACHED_CLF, _CACHED_CLF_PATH
    target_dir = resolve_classifier_dir(classifier_dir)
    target_key = str(target_dir.resolve())

    if _CACHED_CLF is not None and _CACHED_CLF_PATH == target_key:
        return _CACHED_CLF

    with _CLF_LOCK:
        if _CACHED_CLF is not None and _CACHED_CLF_PATH == target_key:
            return _CACHED_CLF

        clf_path = target_dir / "classifier.joblib"
        if not clf_path.is_file():
            return None

        classifier = joblib.load(clf_path)
        le_path = target_dir / "label_encoder.joblib"
        label_encoder = joblib.load(le_path) if le_path.is_file() else None

        classes_path = target_dir / "classes.json"
        if classes_path.is_file():
            classes = json.loads(classes_path.read_text(encoding="utf-8"))
        elif label_encoder is not None:
            classes = [str(c) for c in label_encoder.classes_.tolist()]
        else:
            classes = [str(c) for c in getattr(classifier, "classes_", [])]

        meta_path = target_dir / "model_metadata.json"
        metadata = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}

        _CACHED_CLF = {
            "classifier": classifier,
            "label_encoder": label_encoder,
            "classes": classes,
            "metadata": metadata,
            "dir": target_key,
        }
        _CACHED_CLF_PATH = target_key
        logger.info("Loaded trained CampusVault LogisticRegression classifier from %s", target_key)
        return _CACHED_CLF


def predict_with_trained_classifier(
    doc_embedding: list[float] | np.ndarray,
    artifact: dict[str, Any],
    *,
    category_taxonomy: dict[str, dict[str, str]],
    pages: list[dict[str, Any]] | None = None,
    rule_evidence: list[dict[str, Any]] | None = None,
    unknown_cutoff: float | None = None,
    auto_threshold: float | None = None,
    margin_threshold: float | None = None,
) -> dict[str, Any]:
    """Predict document category and review decision using the trained LogisticRegression."""
    clf = artifact["classifier"]
    classes: list[str] = artifact["classes"]
    meta = artifact.get("metadata", {})
    thresholds = meta.get("selected_thresholds", {})

    top_thresh = float(auto_threshold if auto_threshold is not None else thresholds.get("top_score", 0.70))
    margin_thresh = float(margin_threshold if margin_threshold is not None else thresholds.get("margin", 0.15))

    vec = np.asarray(doc_embedding, dtype=np.float32).reshape(1, -1)
    probs = clf.predict_proba(vec)[0]

    raw_classes = [str(c) for c in getattr(clf, "classes_", range(len(probs)))]
    le = artifact.get("label_encoder")
    if le is not None:
        decoded = le.inverse_transform(np.asarray(getattr(clf, "classes_", range(len(probs)))))
        class_names = [str(c) for c in decoded.tolist()]
    elif len(classes) == len(probs):
        class_names = classes
    else:
        class_names = raw_classes

    scores_map = {
        name: round(max(0.0, min(1.0, float(prob))), 4)
        for name, prob in zip(class_names, probs)
    }
    ranked = sorted(scores_map.items(), key=lambda kv: kv[1], reverse=True)
    top_cat, top_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    margin = round(top_score - second_score, 4)

    eff_unknown_cutoff = (
        float(unknown_cutoff)
        if unknown_cutoff is not None
        else max(0.20, 1.1 / max(2, len(class_names)))
    )
    review_reasons: list[str] = []
    if top_score < eff_unknown_cutoff or top_cat not in category_taxonomy:
        chosen_cat = "UNKNOWN"
        review_reasons.append("LOW_CLASSIFICATION_SCORE")
    else:
        chosen_cat = top_cat
        if top_score < top_thresh:
            review_reasons.append("LOW_CLASSIFICATION_SCORE")
        if margin < margin_thresh:
            review_reasons.append("LOW_CLASSIFICATION_MARGIN")

    if pages:
        ocr_confs = [
            float(p["ocr_confidence"])
            for p in pages
            if p.get("method") == "OCR" and p.get("ocr_confidence") is not None
        ]
        if any(bool(p.get("ocr_failed")) for p in pages):
            review_reasons.append("PARTIAL_OCR_FAILURE")
        elif ocr_confs and (sum(ocr_confs) / len(ocr_confs)) < 0.65:
            review_reasons.append("LOW_OCR_CONFIDENCE")

    group = category_taxonomy.get(chosen_cat, {}).get("group", "UNKNOWN")
    status = "READY" if (not review_reasons and chosen_cat != "UNKNOWN") else "NEEDS_REVIEW"

    return {
        "category": chosen_cat,
        "group": group,
        "classification_score": top_score,
        "category_scores": {k: v for k, v in ranked},
        "classification_evidence": list(rule_evidence or []),
        "status": status,
        "review_reasons": review_reasons,
        "classifier_backend": "minilm_logistic_regression",
    }
