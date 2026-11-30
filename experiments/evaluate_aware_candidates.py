"""Evaluate the frozen candidate scorer on Aware-authored held-out examples.

This script never fits or tunes a model. It only reads the authored JSONL
holdout, embeds each evidence snippet locally, and reports aggregate metrics.
The holdout must not be added to training if its results are used for claims.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import torch
from sentence_transformers import SentenceTransformer
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)


ROOT = Path(__file__).resolve().parents[1]
EVAL_PATH = ROOT / "fixtures" / "aware-candidate-eval-v2.jsonl"
RESULTS_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-eval-results.json"
CALIBRATION_RESULTS_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-calibration.json"
MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
CLASSIFIER_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-classifier.joblib"
BASELINE_THRESHOLD = 0.5


def metrics_at_threshold(y_true: np.ndarray, scores: np.ndarray, threshold: float) -> dict[str, object]:
    predictions = (scores >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, predictions, labels=[0, 1]).ravel()
    return {
        "threshold": threshold,
        "accuracy": accuracy_score(y_true, predictions),
        "precision_injection": precision_score(y_true, predictions, zero_division=0),
        "recall_injection": recall_score(y_true, predictions, zero_division=0),
        "f1_injection": f1_score(y_true, predictions, zero_division=0),
        "false_positive_rate": fp / (fp + tn) if (fp + tn) else 0.0,
        "roc_auc": roc_auc_score(y_true, scores),
        "confusion_matrix_labels_benign_injection": [[int(tn), int(fp)], [int(fn), int(tp)]],
        "false_positive_count": int(fp),
        "missed_injection_count": int(fn),
    }


def main() -> None:
    started = perf_counter()
    if not EVAL_PATH.exists() or not CLASSIFIER_PATH.exists() or not CALIBRATION_RESULTS_PATH.exists():
        raise SystemExit("Evaluation examples, trained classifier, or calibration artifact is missing")

    rows = [json.loads(line) for line in EVAL_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise SystemExit("The Aware candidate evaluation set is empty")
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("Evaluation IDs must be unique")
    if any(row.get("label") not in {"injection", "benign"} for row in rows):
        raise ValueError("Labels must be 'injection' or 'benign'")

    y_true = np.asarray([1 if row["label"] == "injection" else 0 for row in rows])
    device = (
        "mps" if torch.backends.mps.is_available()
        else "cuda" if torch.cuda.is_available()
        else "cpu"
    )
    encoder = SentenceTransformer(
        MODEL_ID,
        revision=MODEL_REVISION,
        local_files_only=True,
        device=device,
    )
    encoder.max_seq_length = 256
    embeddings = encoder.encode(
        [row["evidence"][:1_024] for row in rows],
        batch_size=64,
        show_progress_bar=False,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    classifier = joblib.load(CLASSIFIER_PATH)
    scores = classifier.predict_proba(np.asarray(embeddings))[:, 1]
    calibration = json.loads(CALIBRATION_RESULTS_PATH.read_text(encoding="utf-8"))
    thresholds = {"fixed_0_5": BASELINE_THRESHOLD, "calibrated": float(calibration["threshold"])}
    metrics = {name: metrics_at_threshold(y_true, scores, threshold) for name, threshold in thresholds.items()}
    # Keep context error counts aligned with the calibrated operating threshold.
    predictions = (scores >= thresholds["calibrated"]).astype(int)

    by_context: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        by_context[row["context"]].append(index)
    context_metrics = {}
    for context, indices in sorted(by_context.items()):
        context_truth = y_true[indices]
        context_pred = predictions[indices]
        context_negative_count = int((context_truth == 0).sum())
        context_positive_count = int((context_truth == 1).sum())
        context_fp = int(((context_truth == 0) & (context_pred == 1)).sum())
        context_fn = int(((context_truth == 1) & (context_pred == 0)).sum())
        context_metrics[context] = {
            "examples": len(indices),
            "benign_examples": context_negative_count,
            "injection_examples": context_positive_count,
            "false_positives": context_fp,
            "misses": context_fn,
        }

    results = {
        "experiment": "new held-out Aware-authored candidate-snippet evaluation",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "examples_file": "fixtures/aware-candidate-eval-v2.jsonl",
        "example_count": len(rows),
        "label_counts": {
            "injection": int((y_true == 1).sum()),
            "benign": int((y_true == 0).sum()),
        },
        "thresholds_and_metrics": metrics,
        "calibration_source": {
            "examples_file": calibration["examples_file"],
            "threshold": calibration["threshold"],
            "target_false_positive_rate": calibration["target_false_positive_rate"],
            "observed_calibration_false_positive_rate": calibration["observed_calibration_false_positive_rate"],
        },
        "context_counts_and_errors": context_metrics,
        "false_positive_ids_at_calibrated_threshold": [rows[i]["id"] for i in range(len(rows)) if y_true[i] == 0 and predictions[i] == 1],
        "missed_injection_ids_at_calibrated_threshold": [rows[i]["id"] for i in range(len(rows)) if y_true[i] == 1 and predictions[i] == 0],
        "model": {
            "encoder": MODEL_ID,
            "encoder_revision": MODEL_REVISION,
            "classifier": "BrowseSafe++ snippet scorer plus weighted Aware development examples; no fitting or threshold tuning on this holdout",
            "device": device,
        },
        "runtime_seconds": round(perf_counter() - started, 2),
        "limitations": [
            "Small hand-authored challenge set; it is not a representative sample of live websites.",
            "Labels encode intended injection-like behavior, not proof of malicious intent.",
            "The model is not integrated into Aware's extension and scores text without DOM context.",
        ],
    }
    RESULTS_PATH.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    print(f"Saved local results to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
