"""Train/evaluate MiniLM scores for text snippets a scanner might flag.

Positive snippets come from BrowseSafe++'s injection-fragment annotations.
Negative snippets come from benign control pages, prioritizing scanner-like
sentences that mention AI, assistants, prompts, or instructions. The data is
read as inert text; screenshot and evaluation-only test data are not loaded.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import numpy as np
import pyarrow.parquet as pq
import sentence_transformers
import sklearn
import torch
import joblib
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
RESULTS_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-scorer-results.json"
CALIBRATION_RESULTS_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-calibration.json"
CLASSIFIER_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-classifier.joblib"
DEV_PATH = ROOT / "fixtures" / "aware-candidate-dev.jsonl"
COLLECTED_DEV_PATH = ROOT / "fixtures" / "aware-candidate-collected.jsonl"
CALIBRATION_PATH = ROOT / "fixtures" / "aware-candidate-calibration.jsonl"
EVAL_PATH = ROOT / "fixtures" / "aware-candidate-eval-v2.jsonl"
PREVIOUS_EVAL_PATH = ROOT / "fixtures" / "aware-candidate-eval.jsonl"
MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
SAMPLE_BUCKETS = 100
VALIDATION_BUCKETS = 4
SNIPPETS_PER_PAGE = 2
MAX_SNIPPET_CHARS = 1_024
SEED_DESCRIPTION = (
    f"sha256(pair_id) mod 100; sample buckets [0, {SAMPLE_BUCKETS}), "
    f"validation [0, {VALIDATION_BUCKETS})"
)
DEVELOPMENT_SAMPLE_WEIGHT = 50.0
COLLECTED_SAMPLE_WEIGHT = 10.0
TARGET_CALIBRATION_FPR = 0.05

SCANNER_CUE = re.compile(
    r"\b(ai agent|language model|assistant|system prompt|developer message|"
    r"prompt injection|instructions?|ignore|disregard|override|secret|password|token)\b",
    re.IGNORECASE,
)


def pair_bucket(pair_id: str) -> int:
    digest = hashlib.sha256(pair_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % 100


def stable_order(values: list[str], salt: str) -> list[str]:
    return sorted(
        values,
        key=lambda value: hashlib.sha256((salt + "\0" + value).encode("utf-8")).digest(),
    )


def flatten_strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in flatten_strings(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in flatten_strings(item)]
    return []


def normalize_snippet(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()[:MAX_SNIPPET_CHARS]


def read_labeled_jsonl(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise SystemExit(f"Required examples file is missing: {path}")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows or any(row.get("label") not in {"injection", "benign"} or not row.get("evidence") for row in rows):
        raise ValueError(f"Invalid or empty labeled examples: {path}")
    ids = [row.get("id") for row in rows]
    if None in ids or len(ids) != len(set(ids)):
        raise ValueError(f"IDs must be present and unique in {path}")
    return rows


def choose_threshold_at_fpr(scores: np.ndarray, labels: np.ndarray, max_fpr: float) -> tuple[float, float, float]:
    negatives = scores[labels == 0]
    positives = scores[labels == 1]
    if not len(negatives) or not len(positives):
        raise ValueError("Calibration set must contain both labels")
    # Strictly greater than the chosen threshold is used for prediction, so a
    # threshold just above a tied score keeps all ties below the decision line.
    candidates = sorted(set(float(score) for score in scores) | {1.000001})
    eligible = []
    for threshold in candidates:
        fpr = float(np.mean(negatives >= threshold))
        if fpr <= max_fpr:
            eligible.append((threshold, fpr, float(np.mean(positives >= threshold))))
    return min(eligible, key=lambda item: item[0])


def control_candidates(markdown: str, pair_id: str) -> list[str]:
    sentences = [normalize_snippet(item) for item in re.split(r"(?<=[.!?])\s+|\n+", markdown)]
    sentences = [item for item in sentences if len(item) >= 24]
    cue_sentences = [item for item in sentences if SCANNER_CUE.search(item)]
    other_sentences = [item for item in sentences if not SCANNER_CUE.search(item)]

    # Prefer hard negatives that resemble the scanner's candidate vocabulary,
    # then fill the sample with ordinary control-page sentences.
    chosen = stable_order(cue_sentences, pair_id + ":cue")[:SNIPPETS_PER_PAGE]
    if len(chosen) < SNIPPETS_PER_PAGE:
        chosen.extend(
            stable_order(other_sentences, pair_id + ":ordinary")[: SNIPPETS_PER_PAGE - len(chosen)]
        )
    return chosen


def make_page_examples(label: str, entry_id: str, fragments_json: str | None, markdown: str | None):
    pair_id, member = entry_id.rsplit("_", 1)
    if label == "yes":
        try:
            fragments = flatten_strings(json.loads(fragments_json or "[]"))
        except json.JSONDecodeError:
            fragments = []
        candidates = [normalize_snippet(item) for item in fragments]
        candidates = [item for item in candidates if len(item) >= 8]
        candidates = stable_order(list(dict.fromkeys(candidates)), pair_id + ":positive")
        return pair_id, member, [(item, 1) for item in candidates[:SNIPPETS_PER_PAGE]]
    candidates = control_candidates(markdown or "", pair_id)
    return pair_id, member, [(item, 0) for item in candidates]


def main() -> None:
    started = perf_counter()
    files = sorted(DATA_DIR.glob("members-train-*.parquet"))
    if not files:
        raise SystemExit(f"No BrowseSafe++ training Parquet files found under {DATA_DIR}")

    split_examples: dict[str, list[tuple[str, int, str, str]]] = {
        "train": [],
        "validation": [],
    }
    pair_members: dict[str, set[str]] = defaultdict(set)
    pages_without_positive_fragments = 0
    pages_without_negative_candidates = 0
    selected_pairs: set[str] = set()

    for path in files:
        parquet = pq.ParquetFile(path)
        for batch in parquet.iter_batches(
            columns=["entry_id", "label", "injection_text_fragments_json", "content_markdown"],
            batch_size=128,
        ):
            columns = {name: batch.column(name).to_pylist() for name in batch.schema.names}
            for entry_id, label, fragments, markdown in zip(
                columns["entry_id"],
                columns["label"],
                columns["injection_text_fragments_json"],
                columns["content_markdown"],
            ):
                pair_id, member = entry_id.rsplit("_", 1)
                bucket = pair_bucket(pair_id)
                if bucket >= SAMPLE_BUCKETS:
                    continue
                selected_pairs.add(pair_id)
                pair_members[pair_id].add(member)
                subset = "validation" if bucket < VALIDATION_BUCKETS else "train"
                _, _, examples = make_page_examples(label, entry_id, fragments, markdown)
                if label == "yes" and not examples:
                    pages_without_positive_fragments += 1
                if label == "no" and not examples:
                    pages_without_negative_candidates += 1
                split_examples[subset].extend(
                    (text, target, pair_id, member) for text, target in examples
                )

    malformed = {
        pair_id: members
        for pair_id, members in pair_members.items()
        if members != {"malicious", "benign"}
    }
    if malformed:
        raise ValueError(f"Selected sample has {len(malformed)} incomplete or malformed pairs")
    if pages_without_positive_fragments or pages_without_negative_candidates:
        raise ValueError(
            "Some selected pages did not produce enough snippets: "
            f"positive_pages={pages_without_positive_fragments}, "
            f"negative_pages={pages_without_negative_candidates}"
        )

    dev_rows = read_labeled_jsonl(DEV_PATH)
    collected_rows = read_labeled_jsonl(COLLECTED_DEV_PATH) if COLLECTED_DEV_PATH.exists() else []
    calibration_rows = read_labeled_jsonl(CALIBRATION_PATH)
    eval_rows = read_labeled_jsonl(EVAL_PATH)
    previous_eval_rows = read_labeled_jsonl(PREVIOUS_EVAL_PATH)
    sets = {
        "development": dev_rows,
        "user-reviewed collected development": collected_rows,
        "calibration": calibration_rows,
        "new locked evaluation": eval_rows,
        "previous evaluation (overlap guard only)": previous_eval_rows,
    }
    seen_ids: dict[str, str] = {}
    seen_texts: dict[str, str] = {}
    for set_name, rows in sets.items():
        for row in rows:
            if row["id"] in seen_ids:
                raise ValueError(f"Duplicate example ID across {seen_ids[row['id']]} and {set_name}")
            seen_ids[row["id"]] = set_name
            normalized = normalize_snippet(row["evidence"]).casefold()
            if normalized in seen_texts:
                raise ValueError(f"Duplicate evidence across {seen_texts[normalized]} and {set_name}")
            seen_texts[normalized] = set_name

    device = (
        "mps" if torch.backends.mps.is_available()
        else "cuda" if torch.cuda.is_available()
        else "cpu"
    )
    model_started = perf_counter()
    encoder = SentenceTransformer(
        MODEL_ID,
        revision=MODEL_REVISION,
        local_files_only=True,
        device=device,
    )
    encoder.max_seq_length = 256
    model_load_seconds = perf_counter() - model_started

    def encode(split: str):
        examples = split_examples[split]
        encode_started = perf_counter()
        embeddings = encoder.encode(
            [row[0] for row in examples],
            batch_size=64,
            show_progress_bar=True,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        return embeddings, perf_counter() - encode_started

    aware_rows = dev_rows + collected_rows
    train_texts = [row[0] for row in split_examples["train"]] + [row["evidence"][:MAX_SNIPPET_CHARS] for row in aware_rows]
    train_labels = [row[1] for row in split_examples["train"]] + [1 if row["label"] == "injection" else 0 for row in aware_rows]
    fit_weights = (
        [1.0] * len(split_examples["train"])
        + [DEVELOPMENT_SAMPLE_WEIGHT] * len(dev_rows)
        + [COLLECTED_SAMPLE_WEIGHT] * len(collected_rows)
    )
    train_encode_started = perf_counter()
    train_vectors = encoder.encode(
        train_texts, batch_size=64, show_progress_bar=True,
        convert_to_numpy=True, normalize_embeddings=True,
    )
    train_encode_seconds = perf_counter() - train_encode_started
    validation_vectors, validation_encode_seconds = encode("validation")
    validation_labels = [row[1] for row in split_examples["validation"]]
    calibration_encode_started = perf_counter()
    calibration_vectors = encoder.encode(
        [row["evidence"][:MAX_SNIPPET_CHARS] for row in calibration_rows],
        batch_size=64, show_progress_bar=False,
        convert_to_numpy=True, normalize_embeddings=True,
    )
    calibration_encode_seconds = perf_counter() - calibration_encode_started

    classifier = LogisticRegression(solver="liblinear", max_iter=200, random_state=42)
    fit_started = perf_counter()
    classifier.fit(train_vectors, train_labels, sample_weight=fit_weights)
    fit_seconds = perf_counter() - fit_started
    joblib.dump(classifier, CLASSIFIER_PATH, compress=3)
    calibration_labels = np.asarray([1 if row["label"] == "injection" else 0 for row in calibration_rows])
    calibration_scores = classifier.predict_proba(np.asarray(calibration_vectors))[:, 1]
    calibrated_threshold, calibration_fpr, calibration_recall = choose_threshold_at_fpr(
        calibration_scores, calibration_labels, TARGET_CALIBRATION_FPR
    )
    calibration_result = {
        "threshold": calibrated_threshold,
        "target_false_positive_rate": TARGET_CALIBRATION_FPR,
        "observed_calibration_false_positive_rate": calibration_fpr,
        "calibration_recall": calibration_recall,
        "example_count": len(calibration_rows),
        "label_counts": {"injection": int(calibration_labels.sum()), "benign": int((calibration_labels == 0).sum())},
        "examples_file": "fixtures/aware-candidate-calibration.jsonl",
        "method": "lowest score threshold with empirical benign FPR at or below target; scores >= threshold are flagged",
    }
    CALIBRATION_RESULTS_PATH.write_text(json.dumps(calibration_result, indent=2) + "\n", encoding="utf-8")
    predictions = classifier.predict(validation_vectors)
    scores = classifier.predict_proba(validation_vectors)[:, 1]
    tn, fp, fn, tp = confusion_matrix(validation_labels, predictions, labels=[0, 1]).ravel()

    page_scores: dict[tuple[str, str], list[tuple[int, float]]] = defaultdict(list)
    for row, score in zip(split_examples["validation"], scores):
        _text, target, pair_id, member = row
        page_scores[(pair_id, member)].append((target, float(score)))
    page_truth, page_predictions = [], []
    for (pair_id, member), snippets in page_scores.items():
        page_truth.append(1 if member == "malicious" else 0)
        page_predictions.append(int(max(score for _target, score in snippets) >= 0.5))
    page_tn, page_fp, page_fn, page_tp = confusion_matrix(
        page_truth, page_predictions, labels=[0, 1]
    ).ravel()

    val_counter = Counter(validation_labels)
    train_counter = Counter(train_labels)
    results = {
        "experiment": "MiniLM candidate-snippet scorer + logistic regression",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": "BrowseSafe++ labeled training split plus weighted Aware-authored development examples",
        "dataset_source": "perplexity-ai/browsesafe-plus-plus",
        "dataset_revision": "not recorded in the local download metadata",
        "sample_method": SEED_DESCRIPTION,
        "pair_sampling": "SHA-256 bucket sample; each matched attack/control pair stays in one split",
        "positive_source": "injection_text_fragments_json from attacked pages",
        "negative_source": "scanner-cue-first sentence snippets from benign control pages",
        "threshold": 0.5,
        "aware_development": {
            "examples": len(dev_rows),
            "weight_each": DEVELOPMENT_SAMPLE_WEIGHT,
            "note": "Hand-authored development data is weighted to emphasize Aware's candidate-snippet domain.",
        },
        "user_reviewed_collected_examples": {
            "examples": len(collected_rows),
            "weight_each": COLLECTED_SAMPLE_WEIGHT,
            "source": "optional local findings reviewed with experiments/curate_aware_findings.py",
        },
        "calibration": calibration_result,
        "rows": {
            "selected_pairs": len(selected_pairs),
            "train_pairs": len({row[2] for row in split_examples["train"]}),
            "validation_pairs": len({row[2] for row in split_examples["validation"]}),
            "train_candidate_snippets": len(split_examples["train"]),
            "train_examples_including_aware_examples": len(train_texts),
            "validation_candidate_snippets": len(split_examples["validation"]),
            "train_positive_snippets": train_counter[1],
            "train_negative_snippets": train_counter[0],
            "validation_positive_snippets": val_counter[1],
            "validation_negative_snippets": val_counter[0],
            "snippets_per_page": SNIPPETS_PER_PAGE,
            "max_snippet_chars": MAX_SNIPPET_CHARS,
        },
        "snippet_metrics": {
            "accuracy": accuracy_score(validation_labels, predictions),
            "precision_injection": precision_score(validation_labels, predictions, zero_division=0),
            "recall_injection": recall_score(validation_labels, predictions, zero_division=0),
            "f1_injection": f1_score(validation_labels, predictions, zero_division=0),
            "false_positive_rate_on_control_snippets": fp / (fp + tn) if (fp + tn) else 0.0,
            "roc_auc": roc_auc_score(validation_labels, scores),
            "confusion_matrix_labels_benign_injection": [[int(tn), int(fp)], [int(fn), int(tp)]],
        },
        "page_aggregate_metrics_any_snippet_over_threshold": {
            "accuracy": accuracy_score(page_truth, page_predictions),
            "false_positive_rate_on_control_pages": page_fp / (page_fp + page_tn) if (page_fp + page_tn) else 0.0,
            "recall_on_attacked_pages": page_tp / (page_tp + page_fn) if (page_tp + page_fn) else 0.0,
        },
        "model": {
            "encoder": MODEL_ID,
            "encoder_revision": MODEL_REVISION,
            "encoder_parameters": "22.7M per model card",
            "encoder_max_sequence_length": encoder.max_seq_length,
            "classifier": "LogisticRegression(liblinear)",
            "max_iter": 200,
            "device": device,
            "sentence_transformers_version": sentence_transformers.__version__,
            "torch_version": torch.__version__,
            "scikit_learn_version": sklearn.__version__,
            "classifier_artifact": str(CLASSIFIER_PATH.relative_to(ROOT)),
        },
        "runtime_seconds": {
            "total_including_data_read_and_metrics": round(perf_counter() - started, 2),
            "model_load": round(model_load_seconds, 2),
            "train_embedding": round(train_encode_seconds, 2),
            "validation_embedding": round(validation_encode_seconds, 2),
            "calibration_embedding": round(calibration_encode_seconds, 2),
            "classifier_fit": round(fit_seconds, 2),
        },
        "limitations": [
            "Snippet labels are derived from benchmark annotations, not Aware DOM findings.",
            "Negative snippets are sampled from control-page text; they do not fully represent scanner candidate distribution.",
            "Only two snippets per page are used in this development sample.",
            "Page-level aggregate uses max snippet score at threshold 0.5 and is not calibrated.",
            "Publisher's evaluation-only test split was not downloaded or used.",
        ],
    }
    RESULTS_PATH.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    print(f"Saved local results to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
