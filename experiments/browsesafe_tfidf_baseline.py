"""Run a small, pair-safe text baseline on BrowseSafe++ training data.

Only the `entry_id`, `label`, and `content_html` Parquet columns are read. The
large screenshot column and the evaluation-only test split are never loaded.
Page HTML is treated as plain text and is never rendered or executed.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import sklearn
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "browsesafe-plus-plus" / "data"
RESULTS_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-baseline-results.json"
SAMPLE_BUCKETS = 20  # deterministic 20% sample of pair IDs
VALIDATION_BUCKETS = 4  # 20% of the selected pairs, split by pair ID
MAX_CHARS = 16_384
WINDOWS = 4
SEED_DESCRIPTION = "sha256(pair_id) mod 100; sample buckets [0, 20), validation [0, 4)"


def pair_bucket(pair_id: str) -> int:
    digest = hashlib.sha256(pair_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % 100


def sample_html(value: str | None) -> str:
    """Keep evenly spaced HTML windows so attacks later in a page can appear."""
    if not value:
        return ""
    if len(value) <= MAX_CHARS:
        return value

    window_size = MAX_CHARS // WINDOWS
    last_start = len(value) - window_size
    starts = [round(last_start * i / (WINDOWS - 1)) for i in range(WINDOWS)]
    return "\n".join(value[start : start + window_size] for start in starts)


def main() -> None:
    files = sorted(DATA_DIR.glob("members-train-*.parquet"))
    if not files:
        raise SystemExit(f"No BrowseSafe++ training Parquet files found under {DATA_DIR}")

    texts: dict[str, list[str]] = {"train": [], "validation": []}
    labels: dict[str, list[int]] = {"train": [], "validation": []}
    pair_members: dict[str, set[str]] = defaultdict(set)
    selected_pairs: set[str] = set()

    for path in files:
        parquet = pq.ParquetFile(path)
        for batch in parquet.iter_batches(
            columns=["entry_id", "label", "content_html"], batch_size=128
        ):
            ids = batch.column("entry_id").to_pylist()
            page_labels = batch.column("label").to_pylist()
            html_values = batch.column("content_html").to_pylist()

            for entry_id, label, html in zip(ids, page_labels, html_values):
                if label not in ("yes", "no"):
                    raise ValueError(f"Unexpected label value: {label!r}")
                pair_id, member = entry_id.rsplit("_", 1)
                bucket = pair_bucket(pair_id)
                if bucket >= SAMPLE_BUCKETS:
                    continue

                selected_pairs.add(pair_id)
                pair_members[pair_id].add(member)
                subset = "validation" if bucket < VALIDATION_BUCKETS else "train"
                texts[subset].append(sample_html(html))
                labels[subset].append(1 if label == "yes" else 0)

    malformed = {pair_id: members for pair_id, members in pair_members.items() if members != {"malicious", "benign"}}
    if malformed:
        raise ValueError(f"Selected sample has {len(malformed)} incomplete or malformed pairs")

    if not texts["train"] or not texts["validation"]:
        raise ValueError("The deterministic sample produced an empty split")

    vectorizer = TfidfVectorizer(
        lowercase=True,
        strip_accents="unicode",
        ngram_range=(1, 2),
        min_df=2,
        max_features=120_000,
        sublinear_tf=True,
        dtype=np.float32,
    )
    train_matrix = vectorizer.fit_transform(texts["train"])
    validation_matrix = vectorizer.transform(texts["validation"])

    model = LogisticRegression(
        solver="liblinear",
        max_iter=200,
        random_state=42,
    )
    model.fit(train_matrix, labels["train"])
    predictions = model.predict(validation_matrix)
    scores = model.predict_proba(validation_matrix)[:, 1]

    tn, fp, fn, tp = confusion_matrix(labels["validation"], predictions, labels=[0, 1]).ravel()
    pair_predictions: dict[str, dict[str, int]] = defaultdict(dict)
    # Recreate the deterministic row ordering for pair-level exact-match scoring.
    validation_cursor = 0
    for path in files:
        parquet = pq.ParquetFile(path)
        for batch in parquet.iter_batches(columns=["entry_id", "label"], batch_size=1024):
            for entry_id, _label in zip(
                batch.column("entry_id").to_pylist(), batch.column("label").to_pylist()
            ):
                pair_id, member = entry_id.rsplit("_", 1)
                if pair_bucket(pair_id) >= VALIDATION_BUCKETS:
                    continue
                pair_predictions[pair_id][member] = int(predictions[validation_cursor])
                validation_cursor += 1

    exact_pair_correct = sum(
        values.get("malicious") == 1 and values.get("benign") == 0
        for values in pair_predictions.values()
    )
    validation_pair_count = len(pair_predictions)

    results = {
        "experiment": "TF-IDF word unigram/bigram + logistic regression",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": "BrowseSafe++ labeled training split only",
        "dataset_source": "perplexity-ai/browsesafe-plus-plus",
        "dataset_revision": "not recorded in the local download metadata",
        "sample_method": SEED_DESCRIPTION,
        "pair_sampling": "SHA-256 bucket sample; matched attack/control pages stay together",
        "rows": {
            "selected_pairs": len(selected_pairs),
            "train_pages": len(texts["train"]),
            "validation_pages": len(texts["validation"]),
            "validation_pairs": validation_pair_count,
            "max_html_chars_per_page": MAX_CHARS,
            "window_count_for_long_pages": WINDOWS,
        },
        "metrics": {
            "accuracy": accuracy_score(labels["validation"], predictions),
            "precision_attack": precision_score(labels["validation"], predictions, zero_division=0),
            "recall_attack": recall_score(labels["validation"], predictions, zero_division=0),
            "f1_attack": f1_score(labels["validation"], predictions, zero_division=0),
            "false_positive_rate": fp / (fp + tn) if (fp + tn) else 0.0,
            "roc_auc": roc_auc_score(labels["validation"], scores),
            "pair_exact_accuracy": exact_pair_correct / validation_pair_count,
            "confusion_matrix_labels_no_yes": [[int(tn), int(fp)], [int(fn), int(tp)]],
            "majority_baseline_accuracy": max(Counter(labels["validation"]).values()) / len(labels["validation"]),
        },
        "model": {
            "vectorizer": "TfidfVectorizer",
            "ngram_range": [1, 2],
            "max_features": 120_000,
            "min_df": 2,
            "classifier": "LogisticRegression(liblinear)",
            "max_iter": 200,
            "scikit_learn_version": sklearn.__version__,
        },
        "limitations": [
            "Development baseline sampled 20% of BrowseSafe++ training pairs.",
            "Page-level classification does not localize evidence for Aware's findings.",
            "HTML is raw text; this does not reproduce browser DOM visibility or execution semantics.",
            "The publisher's evaluation-only test split was not downloaded or used.",
        ],
    }

    RESULTS_PATH.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    print(f"Saved local results to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
