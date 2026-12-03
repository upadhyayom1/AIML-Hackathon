"""Train Logistic Regression over frozen MiniLM 384-d embeddings.

Selects regularization strength C using validation Macro F1 (never tuning on
the held-out test set), evaluates once on the test set, and saves artifacts to
`models/campusvault_classifier/`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, log_loss
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import LabelEncoder

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from intelligence.embedding import EMBEDDING_DIM, MINILM_MODEL_ID, PREPROCESSING_VERSION  # noqa: E402

C_CANDIDATES = [1.0, 5.0, 10.0, 50.0, 100.0]


def _load_split_matrices(
    splits_path: Path,
    cache_dir: Path,
) -> dict[str, dict[str, Any]]:
    splits_data = json.loads(splits_path.read_text(encoding="utf-8"))
    vec_path = cache_dir / "embeddings_vectors.npz"
    if not vec_path.is_file():
        raise FileNotFoundError(f"Embedding cache not found: {vec_path}")

    with np.load(vec_path, allow_pickle=False) as data:
        vectors = {k: data[k].astype(np.float32) for k in data.files}

    buckets: dict[str, dict[str, list[Any]]] = {
        sp: {"X": [], "y": [], "groups": [], "files": []}
        for sp in ("train", "val", "test")
    }
    for rec in splits_data["records"]:
        sp = rec["split"]
        fname = rec["filename"]
        if fname not in vectors:
            raise KeyError(f"Missing cached embedding for '{fname}'. Run generate_embeddings.py first.")
        buckets[sp]["X"].append(vectors[fname])
        buckets[sp]["y"].append(rec["category"])
        buckets[sp]["groups"].append(rec["template_group"])
        buckets[sp]["files"].append(fname)

    out: dict[str, dict[str, Any]] = {}
    for sp, d in buckets.items():
        X_mat = np.asarray(d["X"], dtype=np.float32) if d["X"] else np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        out[sp] = {
            "X": X_mat,
            "y": d["y"],
            "groups": d["groups"],
            "files": d["files"],
        }
    return out


def train_and_save_classifier(
    *,
    splits_path: Path,
    cache_dir: Path,
    out_dir: Path,
    seed: int = 42,
) -> dict[str, Any]:
    """Tune C via validation / grouped CV, fit final LogisticRegression, and save artifacts."""
    data = _load_split_matrices(splits_path, cache_dir)
    X_train, y_train_raw, g_train = data["train"]["X"], data["train"]["y"], data["train"]["groups"]
    X_val, y_val_raw = data["val"]["X"], data["val"]["y"]
    X_test, y_test_raw = data["test"]["X"], data["test"]["y"]

    if len(y_train_raw) < 4 or len(set(y_train_raw)) < 2:
        raise ValueError("Training split needs at least 2 classes and 4 samples.")

    le = LabelEncoder()
    le.fit(sorted(set(y_train_raw) | set(y_val_raw) | set(y_test_raw)))
    y_train = le.transform(y_train_raw)
    y_val = le.transform(y_val_raw) if y_val_raw else np.array([], dtype=np.int64)
    y_test = le.transform(y_test_raw) if y_test_raw else np.array([], dtype=np.int64)

    # Select C using validation Macro F1 (tie-breaking by lower validation log-loss)
    best_c = 1.0
    best_score = (-1.0, float("-inf"))
    val_history: list[dict[str, Any]] = []
    all_class_indices = list(range(len(le.classes_)))

    for c_val in C_CANDIDATES:
        if len(y_val) > 0 and len(set(y_val_raw)) >= 2:
            clf = LogisticRegression(
                C=c_val,
                max_iter=2000,
                class_weight="balanced",
                solver="lbfgs",
                random_state=seed,
            )
            clf.fit(X_train, y_train)
            preds = clf.predict(X_val)
            probs = clf.predict_proba(X_val)
            macro_f1 = float(f1_score(y_val, preds, average="macro", zero_division=0))
            acc = float(accuracy_score(y_val, preds))
            v_loss = float(log_loss(y_val, probs, labels=all_class_indices))
        elif len(set(g_train)) >= 3:
            n_splits = min(3, len(set(g_train)))
            sgkf = StratifiedGroupKFold(n_splits=n_splits)
            fold_f1s: list[float] = []
            fold_accs: list[float] = []
            fold_losses: list[float] = []
            for tr_i, va_i in sgkf.split(X_train, y_train, g_train):
                if len(set(y_train[tr_i])) < 2:
                    continue
                clf_f = LogisticRegression(
                    C=c_val,
                    max_iter=2000,
                    class_weight="balanced",
                    solver="lbfgs",
                    random_state=seed,
                )
                clf_f.fit(X_train[tr_i], y_train[tr_i])
                p_f = clf_f.predict(X_train[va_i])
                pr_f = clf_f.predict_proba(X_train[va_i])
                fold_f1s.append(float(f1_score(y_train[va_i], p_f, average="macro", zero_division=0)))
                fold_accs.append(float(accuracy_score(y_train[va_i], p_f)))
                fold_losses.append(float(log_loss(y_train[va_i], pr_f, labels=list(clf_f.classes_))))
            macro_f1 = float(np.mean(fold_f1s)) if fold_f1s else 0.0
            acc = float(np.mean(fold_accs)) if fold_accs else 0.0
            v_loss = float(np.mean(fold_losses)) if fold_losses else float("inf")
        else:
            macro_f1, acc, v_loss = 0.0, 0.0, float("inf")

        val_history.append(
            {
                "C": c_val,
                "val_macro_f1": round(macro_f1, 4),
                "val_accuracy": round(acc, 4),
                "val_log_loss": round(v_loss, 4) if np.isfinite(v_loss) else None,
            }
        )
        candidate_score = (round(macro_f1, 4), -v_loss)
        if candidate_score > best_score:
            best_score = candidate_score
            best_c = c_val

    # Fit selected model on train split (keep test completely untouched during fitting)
    final_clf = LogisticRegression(
        C=best_c,
        max_iter=2000,
        class_weight="balanced",
        solver="lbfgs",
        random_state=seed,
    )
    final_clf.fit(X_train, y_train)

    val_metrics = {}
    if len(y_val) > 0:
        vp = final_clf.predict(X_val)
        val_metrics = {
            "accuracy": round(float(accuracy_score(y_val, vp)), 4),
            "macro_f1": round(float(f1_score(y_val, vp, average="macro", zero_division=0)), 4),
            "samples": int(len(y_val)),
        }

    test_metrics = {}
    if len(y_test) > 0:
        tp = final_clf.predict(X_test)
        test_metrics = {
            "accuracy": round(float(accuracy_score(y_test, tp)), 4),
            "macro_f1": round(float(f1_score(y_test, tp, average="macro", zero_division=0)), 4),
            "samples": int(len(y_test)),
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(final_clf, out_dir / "classifier.joblib")
    joblib.dump(le, out_dir / "label_encoder.joblib")

    classes = [str(c) for c in le.classes_.tolist()]
    (out_dir / "classes.json").write_text(json.dumps(classes, indent=2), encoding="utf-8")

    splits_hash = hashlib.sha256(splits_path.read_bytes()).hexdigest()
    training_config = {
        "C_candidates": C_CANDIDATES,
        "selected_C": best_c,
        "max_iter": 2000,
        "class_weight": "balanced",
        "solver": "lbfgs",
        "random_state": seed,
        "validation_search": val_history,
    }
    (out_dir / "training_config.json").write_text(json.dumps(training_config, indent=2), encoding="utf-8")

    model_metadata = {
        "model_name": "campusvault_minilm_logreg",
        "minilm_model_id": MINILM_MODEL_ID,
        "embedding_dim": EMBEDDING_DIM,
        "preprocessing_version": PREPROCESSING_VERSION,
        "classes": classes,
        "train_samples": int(len(y_train)),
        "dataset_splits_sha256": splits_hash,
        "selected_hyperparameters": {"C": best_c, "solver": "lbfgs", "class_weight": "balanced"},
        "selected_thresholds": {"top_score": 0.70, "margin": 0.15},
        "validation_metrics": val_metrics,
        "test_metrics": test_metrics,
        "trained_at": datetime.now(timezone.utc).isoformat(),
    }
    (out_dir / "model_metadata.json").write_text(json.dumps(model_metadata, indent=2), encoding="utf-8")
    return model_metadata


def main() -> None:
    parser = argparse.ArgumentParser(description="Train Logistic Regression classifier on frozen MiniLM embeddings.")
    parser.add_argument("--splits", type=Path, default=REPO_ROOT / "data" / "prepared_splits.json")
    parser.add_argument("--cache-dir", type=Path, default=REPO_ROOT / "data" / "embeddings_cache")
    parser.add_argument("--out-dir", type=Path, default=BACKEND_DIR / "models" / "campusvault_classifier")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    meta = train_and_save_classifier(
        splits_path=args.splits,
        cache_dir=args.cache_dir,
        out_dir=args.out_dir,
        seed=args.seed,
    )
    print(f"Saved classifier to {args.out_dir} (C={meta['selected_hyperparameters']['C']}, test={meta['test_metrics']})")


if __name__ == "__main__":
    main()
