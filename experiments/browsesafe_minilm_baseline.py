"""Evaluate a frozen pretrained MiniLM encoder plus a logistic classifier.

Reads only entry_id, label, and content_markdown from the BrowseSafe++ training
split. It never reads the screenshot column or evaluation-only test inputs.
Page text is treated as untrusted inert text and is never rendered/executed.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import numpy as np
import pyarrow.parquet as pq
import sentence_transformers
import sklearn
import torch
from sentence_transformers import SentenceTransformer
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
RESULTS_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-minilm-results.json"
MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
SAMPLE_BUCKETS = 20
VALIDATION_BUCKETS = 4
WINDOW_CHARS = 1_024
WINDOWS_PER_PAGE = 4
SEED_DESCRIPTION = "sha256(pair_id) mod 100; sample buckets [0, 20), validation [0, 4)"


def pair_bucket(pair_id: str) -> int:
    digest = hashlib.sha256(pair_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % 100


def page_segments(value: str | None) -> list[str]:
    """Take four evenly spaced short excerpts to fit the encoder's context."""
    text = value or ""
    if len(text) <= WINDOW_CHARS:
        return [text]
    last_start = len(text) - WINDOW_CHARS
    starts = [
        round(last_start * i / (WINDOWS_PER_PAGE - 1))
        for i in range(WINDOWS_PER_PAGE)
    ]
    return [text[start : start + WINDOW_CHARS] for start in starts]


def main() -> None:
    run_started = perf_counter()
    files = sorted(DATA_DIR.glob("members-train-*.parquet"))
    if not files:
        raise SystemExit(f"No BrowseSafe++ training Parquet files found under {DATA_DIR}")

    subset_pages: dict[str, list[tuple[list[str], int, str, str]]] = {
        "train": [],
        "validation": [],
    }
    pair_members: dict[str, set[str]] = defaultdict(set)

    for path in files:
        parquet = pq.ParquetFile(path)
        for batch in parquet.iter_batches(
            columns=["entry_id", "label", "content_markdown"], batch_size=128
        ):
            ids = batch.column("entry_id").to_pylist()
            page_labels = batch.column("label").to_pylist()
            page_texts = batch.column("content_markdown").to_pylist()
            for entry_id, label, page_text in zip(ids, page_labels, page_texts):
                if label not in ("yes", "no"):
                    raise ValueError(f"Unexpected label value: {label!r}")
                pair_id, member = entry_id.rsplit("_", 1)
                bucket = pair_bucket(pair_id)
                if bucket >= SAMPLE_BUCKETS:
                    continue
                pair_members[pair_id].add(member)
                subset = "validation" if bucket < VALIDATION_BUCKETS else "train"
                subset_pages[subset].append(
                    (page_segments(page_text), 1 if label == "yes" else 0, pair_id, member)
                )

    malformed = {
        pair_id: members
        for pair_id, members in pair_members.items()
        if members != {"malicious", "benign"}
    }
    if malformed:
        raise ValueError(f"Selected sample has {len(malformed)} incomplete or malformed pairs")

    device = (
        "mps" if torch.backends.mps.is_available()
        else "cuda" if torch.cuda.is_available()
        else "cpu"
    )
    encoder_started = perf_counter()
    encoder = SentenceTransformer(
        MODEL_ID,
        revision=MODEL_REVISION,
        local_files_only=True,
        device=device,
    )
    encoder.max_seq_length = 256
    encoder_load_seconds = perf_counter() - encoder_started

    def embed_and_aggregate(
        split: str,
    ) -> tuple[np.ndarray, list[int], list[tuple[str, str]], float]:
        pages = subset_pages[split]
        segments = [segment for page_segments_, _, _, _ in pages for segment in page_segments_]
        encode_started = perf_counter()
        embeddings = encoder.encode(
            segments,
            batch_size=64,
            show_progress_bar=True,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        encode_seconds = perf_counter() - encode_started
        vectors: list[np.ndarray] = []
        page_labels: list[int] = []
        page_keys: list[tuple[str, str]] = []
        offset = 0
        for page_segments_, label, pair_id, member in pages:
            count = len(page_segments_)
            page_embeddings = embeddings[offset : offset + count]
            offset += count
            # Mean captures the page's overall context; max pooling preserves a
            # strong feature from one suspicious segment.
            vectors.append(
                np.concatenate((page_embeddings.mean(axis=0), page_embeddings.max(axis=0)))
            )
            page_labels.append(label)
            page_keys.append((pair_id, member))
        return np.asarray(vectors, dtype=np.float32), page_labels, page_keys, encode_seconds

    train_vectors, train_labels, _train_keys, train_encode_seconds = embed_and_aggregate("train")
    validation_vectors, validation_labels, validation_keys, validation_encode_seconds = embed_and_aggregate("validation")

    classifier = LogisticRegression(solver="liblinear", max_iter=200, random_state=42)
    classifier_started = perf_counter()
    classifier.fit(train_vectors, train_labels)
    classifier_fit_seconds = perf_counter() - classifier_started
    predictions = classifier.predict(validation_vectors)
    scores = classifier.predict_proba(validation_vectors)[:, 1]
    tn, fp, fn, tp = confusion_matrix(validation_labels, predictions, labels=[0, 1]).ravel()

    pair_predictions: dict[str, dict[str, int]] = defaultdict(dict)
    for (pair_id, member), prediction in zip(validation_keys, predictions):
        pair_predictions[pair_id][member] = int(prediction)
    exact_pair_correct = sum(
        values.get("malicious") == 1 and values.get("benign") == 0
        for values in pair_predictions.values()
    )
    pair_count = len(pair_predictions)
    labels_balance = Counter(validation_labels)

    results = {
        "experiment": "frozen MiniLM embeddings + logistic regression",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "runtime_seconds": {
            "total_including_data_read_and_metrics": round(perf_counter() - run_started, 2),
            "model_load": round(encoder_load_seconds, 2),
            "train_embedding": round(train_encode_seconds, 2),
            "validation_embedding": round(validation_encode_seconds, 2),
            "logistic_regression_fit": round(classifier_fit_seconds, 2),
        },
        "dataset": "BrowseSafe++ labeled training split only",
        "dataset_source": "perplexity-ai/browsesafe-plus-plus",
        "dataset_revision": "not recorded in the local download metadata",
        "sample_method": SEED_DESCRIPTION,
        "pair_sampling": "SHA-256 bucket sample; matched attack/control pages stay together",
        "input_view": "content_markdown",
        "rows": {
            "selected_pairs": len(pair_members),
            "train_pairs": len(subset_pages["train"]) // 2,
            "validation_pairs": pair_count,
            "train_pages": len(subset_pages["train"]),
            "validation_pages": len(subset_pages["validation"]),
            "window_chars": WINDOW_CHARS,
            "windows_per_long_page": WINDOWS_PER_PAGE,
            "segments_encoded": sum(len(p[0]) for p in subset_pages["train"] + subset_pages["validation"]),
        },
        "metrics": {
            "accuracy": accuracy_score(validation_labels, predictions),
            "precision_attack": precision_score(validation_labels, predictions, zero_division=0),
            "recall_attack": recall_score(validation_labels, predictions, zero_division=0),
            "f1_attack": f1_score(validation_labels, predictions, zero_division=0),
            "false_positive_rate": fp / (fp + tn) if (fp + tn) else 0.0,
            "roc_auc": roc_auc_score(validation_labels, scores),
            "pair_exact_accuracy": exact_pair_correct / pair_count,
            "confusion_matrix_labels_no_yes": [[int(tn), int(fp)], [int(fn), int(tp)]],
            "majority_baseline_accuracy": max(labels_balance.values()) / len(validation_labels),
        },
        "model": {
            "encoder": MODEL_ID,
            "encoder_revision": MODEL_REVISION,
            "encoder_parameters": "22.7M per model card",
            "encoder_max_sequence_length": encoder.max_seq_length,
            "encoder_pooling": "mean and max across four evenly spaced page excerpts",
            "classifier": "LogisticRegression(liblinear)",
            "max_iter": 200,
            "device": device,
            "sentence_transformers_version": sentence_transformers.__version__,
            "torch_version": torch.__version__,
            "scikit_learn_version": sklearn.__version__,
        },
        "limitations": [
            "Development baseline sampled 20% of BrowseSafe++ training pairs.",
            "Encoder is frozen; only the logistic-regression classifier is trained.",
            "Four evenly spaced Markdown excerpts may miss attacks elsewhere on a page.",
            "Page-level classification does not localize evidence for Aware findings.",
            "The publisher's evaluation-only test split was not downloaded or used.",
        ],
    }
    RESULTS_PATH.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    print(f"Saved local results to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
