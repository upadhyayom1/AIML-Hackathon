"""Evaluate trained Logistic Regression vs. Rule-Based, Semantic, and Hybrid baselines."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.metrics import classification_report, confusion_matrix, f1_score, accuracy_score

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from intelligence import CATEGORY_RULES, CATEGORY_TAXONOMY, _get_category_prototypes, _get_phrase_regex  # noqa: E402
from intelligence.classifier import load_trained_classifier, predict_with_trained_classifier  # noqa: E402
from intelligence.embedding import encode_texts, get_embedding_model  # noqa: E402
from intelligence.ocr import normalize_text_for_inference  # noqa: E402


def _predict_rule_only(pages: list[dict[str, Any]]) -> str:
    raw_text = "\n".join(p.get("text") or "" for p in pages)
    norm = normalize_text_for_inference(raw_text)
    scores: dict[str, float] = {}
    for cat, cfg in CATEGORY_RULES.items():
        pos = 0.0
        neg = 0.0
        for phrase, w in cfg.get("strong_phrases", []) + cfg.get("secondary_phrases", []):
            if _get_phrase_regex(phrase).search(norm):
                pos += w
        for _name, pat, w in cfg.get("regex_patterns", []):
            if pat.search(raw_text):
                pos += w
        for neg_pat, pen in cfg.get("negative_signals", []):
            if neg_pat.search(raw_text):
                neg += pen
        target = float(cfg.get("strong_evidence_target", 18.0))
        scores[cat] = max(0.0, min(1.0, (pos - neg) / max(1.0, target)))
    best_cat, best_score = max(scores.items(), key=lambda kv: kv[1])
    return best_cat if best_score >= 0.30 else "UNKNOWN"


def _predict_semantic_only(vec: np.ndarray) -> str:
    model = get_embedding_model()
    protos = _get_category_prototypes(model)
    best_cat = "UNKNOWN"
    best_sim = -1.0
    v = vec.reshape(1, -1)
    for cat, mat in protos.items():
        sim = float(np.max(v @ mat.T))
        if sim > best_sim:
            best_sim = sim
            best_cat = cat
    return best_cat


def evaluate_models(
    *,
    splits_path: Path,
    ocr_cache_path: Path,
    cache_dir: Path,
    classifier_dir: Path,
    reports_dir: Path,
) -> dict[str, Any]:
    """Run Experiments A/B/C on identical held-out test records and generate reports."""
    splits_data = json.loads(splits_path.read_text(encoding="utf-8"))
    test_records = [r for r in splits_data["records"] if r["split"] == "test"]
    if not test_records:
        raise ValueError("No held-out test records found in prepared_splits.json.")

    ocr_by_file: dict[str, dict[str, Any]] = {}
    for line in ocr_cache_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            ocr_by_file[rec["filename"]] = rec

    with np.load(cache_dir / "embeddings_vectors.npz", allow_pickle=False) as data:
        vectors = {k: data[k].astype(np.float32) for k in data.files}

    artifact = load_trained_classifier(classifier_dir)
    if artifact is None:
        raise FileNotFoundError(f"Trained classifier not found in {classifier_dir}")

    y_true = [r["category"] for r in test_records]
    all_labels = sorted(set(y_true) | set(artifact["classes"]))

    experiments: dict[str, list[str]] = {"A_rule_based": [], "B_minilm_semantic": [], "C_minilm_logreg": []}
    timings_ms: dict[str, float] = {}

    # Experiment A: Rule-based
    t0 = time.perf_counter()
    for r in test_records:
        pages = ocr_by_file[r["filename"]].get("pages") or [
            {"page_number": 1, "text": ocr_by_file[r["filename"]]["normalized_text"], "ocr_confidence": None, "method": "OCR"}
        ]
        experiments["A_rule_based"].append(_predict_rule_only(pages))
    timings_ms["A_rule_based"] = round((time.perf_counter() - t0) * 1000.0, 2)

    # Experiment B: Frozen MiniLM semantic similarity
    t0 = time.perf_counter()
    for r in test_records:
        experiments["B_minilm_semantic"].append(_predict_semantic_only(vectors[r["filename"]]))
    timings_ms["B_minilm_semantic"] = round((time.perf_counter() - t0) * 1000.0, 2)

    # Experiment C: Frozen MiniLM + Trained Logistic Regression
    lr_coverage = 0
    t0 = time.perf_counter()
    for r in test_records:
        pages = ocr_by_file[r["filename"]].get("pages") or []
        res = predict_with_trained_classifier(
            vectors[r["filename"]],
            artifact,
            category_taxonomy=CATEGORY_TAXONOMY,
            pages=pages,
        )
        # Raw top prediction for classification metrics + coverage tracking
        top_raw = max(res["category_scores"].items(), key=lambda kv: kv[1])[0]
        experiments["C_minilm_logreg"].append(top_raw)
        if res["status"] == "READY":
            lr_coverage += 1
    timings_ms["C_minilm_logreg"] = round((time.perf_counter() - t0) * 1000.0, 2)

    comparison: dict[str, Any] = {}
    for exp_name, y_pred in experiments.items():
        cls_rep = classification_report(y_true, y_pred, labels=all_labels, output_dict=True, zero_division=0)
        comparison[exp_name] = {
            "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
            "macro_precision": round(float(cls_rep["macro avg"]["precision"]), 4),
            "macro_recall": round(float(cls_rep["macro avg"]["recall"]), 4),
            "macro_f1": round(float(f1_score(y_true, y_pred, average="macro", zero_division=0)), 4),
            "inference_time_ms": timings_ms[exp_name],
            "per_category": {
                lbl: {
                    "precision": round(float(cls_rep[lbl]["precision"]), 4),
                    "recall": round(float(cls_rep[lbl]["recall"]), 4),
                    "f1": round(float(cls_rep[lbl]["f1-score"]), 4),
                    "support": int(cls_rep[lbl]["support"]),
                }
                for lbl in all_labels
            },
        }

    cm = confusion_matrix(y_true, experiments["C_minilm_logreg"], labels=all_labels)
    reports_dir.mkdir(parents=True, exist_ok=True)

    report_payload = {
        "test_samples": len(test_records),
        "labels": all_labels,
        "logreg_auto_coverage": round(lr_coverage / len(test_records), 4),
        "experiments": comparison,
        "confusion_matrix": cm.tolist(),
    }
    (reports_dir / "classification_report.json").write_text(json.dumps(report_payload, indent=2), encoding="utf-8")

    # Confusion matrix PNG
    fig, ax = plt.subplots(figsize=(max(6, len(all_labels)), max(5, len(all_labels) * 0.8)))
    im = ax.imshow(cm, interpolation="nearest", cmap="Blues")
    ax.figure.colorbar(im, ax=ax)
    ax.set(
        xticks=np.arange(len(all_labels)),
        yticks=np.arange(len(all_labels)),
        xticklabels=all_labels,
        yticklabels=all_labels,
        ylabel="True Category",
        xlabel="Predicted Category",
        title="CampusVault — MiniLM + LogisticRegression Confusion Matrix",
    )
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right", rotation_mode="anchor")
    for i in range(len(all_labels)):
        for j in range(len(all_labels)):
            ax.text(j, i, str(cm[i, j]), ha="center", va="center", color="white" if cm[i, j] > cm.max() / 2 else "black")
    fig.tight_layout()
    fig.savefig(reports_dir / "confusion_matrix.png", dpi=150)
    plt.close(fig)

    # Markdown summary
    lines = [
        "# CampusVault Classifier Evaluation Summary",
        "",
        f"- **Held-out test samples:** `{len(test_records)}`",
        f"- **LogReg auto-classification coverage:** `{report_payload['logreg_auto_coverage']:.2%}`",
        "",
        "| Experiment | Accuracy | Macro Precision | Macro Recall | Macro F1 | Inference (ms) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for exp_name, m in comparison.items():
        lines.append(
            f"| `{exp_name}` | {m['accuracy']:.4f} | {m['macro_precision']:.4f} | "
            f"{m['macro_recall']:.4f} | {m['macro_f1']:.4f} | {m['inference_time_ms']:.2f} |"
        )
    (reports_dir / "evaluation_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate CampusVault classifiers on held-out test set.")
    parser.add_argument("--splits", type=Path, default=REPO_ROOT / "data" / "prepared_splits.json")
    parser.add_argument("--ocr-cache", type=Path, default=REPO_ROOT / "data" / "ocr_cache.jsonl")
    parser.add_argument("--cache-dir", type=Path, default=REPO_ROOT / "data" / "embeddings_cache")
    parser.add_argument("--classifier-dir", type=Path, default=BACKEND_DIR / "models" / "campusvault_classifier")
    parser.add_argument("--reports-dir", type=Path, default=REPO_ROOT / "reports")
    args = parser.parse_args()

    res = evaluate_models(
        splits_path=args.splits,
        ocr_cache_path=args.ocr_cache,
        cache_dir=args.cache_dir,
        classifier_dir=args.classifier_dir,
        reports_dir=args.reports_dir,
    )
    print(json.dumps(res["experiments"]["C_minilm_logreg"], indent=2))


if __name__ == "__main__":
    main()
