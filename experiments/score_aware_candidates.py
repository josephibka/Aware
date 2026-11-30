"""Score Aware finding evidence with the experimental local snippet model.

Input can be a ScanReport JSON object, a list of Finding objects, or a single
text snippet. No network calls are made; the model must already be in the local
Hugging Face cache. Scores are review cues, not calibrated probabilities or
maliciousness verdicts.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import torch
from sentence_transformers import SentenceTransformer


ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
CLASSIFIER_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-classifier.joblib"
CALIBRATION_RESULTS_PATH = ROOT / "data" / "browsesafe-plus-plus" / "aware-candidate-calibration.json"


def read_candidates(input_path: Path | None, texts: list[str] | None) -> list[dict[str, str]]:
    if texts:
        return [
            {"id": f"candidate-{index + 1}", "evidence": text}
            for index, text in enumerate(texts)
        ]
    if input_path is None:
        raise SystemExit("Provide --text or --input with an Aware ScanReport JSON file")

    payload = json.loads(input_path.read_text(encoding="utf-8"))
    findings = payload.get("findings", payload) if isinstance(payload, dict) else payload
    if not isinstance(findings, list):
        raise SystemExit("Input must be a list of findings or an object with a findings list")

    candidates = []
    for index, finding in enumerate(findings):
        if isinstance(finding, str):
            candidates.append({"id": f"candidate-{index + 1}", "evidence": finding})
            continue
        if not isinstance(finding, dict) or not isinstance(finding.get("evidence"), str):
            continue
        candidates.append(
            {
                "id": str(finding.get("id", f"candidate-{index + 1}")),
                "category": str(finding.get("category", "")),
                "severity": str(finding.get("severity", "")),
                "evidence": finding["evidence"],
            }
        )
    return candidates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Path to Aware scan-report JSON")
    parser.add_argument(
        "--text", action="append", help="Score a candidate evidence snippet (repeatable)"
    )
    parser.add_argument("--threshold", type=float, help="Override the calibrated review threshold")
    args = parser.parse_args()

    if not CLASSIFIER_PATH.exists() or not CALIBRATION_RESULTS_PATH.exists():
        raise SystemExit(
            "Candidate classifier not found. Run experiments/browsesafe_candidate_scoring.py first."
        )

    candidates = read_candidates(args.input, args.text)
    if not candidates:
        raise SystemExit("No findings with evidence text were found")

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
        [candidate["evidence"][:1_024] for candidate in candidates],
        batch_size=64,
        show_progress_bar=False,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    classifier = joblib.load(CLASSIFIER_PATH)
    scores = classifier.predict_proba(np.asarray(embeddings))[:, 1]
    calibration = json.loads(CALIBRATION_RESULTS_PATH.read_text(encoding="utf-8"))
    threshold = args.threshold if args.threshold is not None else float(calibration["threshold"])

    results = []
    for candidate, score in zip(candidates, scores):
        results.append(
            {
                "id": candidate["id"],
                "category": candidate.get("category", ""),
                "scanner_severity": candidate.get("severity", ""),
                "ml_review_score": round(float(score), 4),
                "over_review_threshold": bool(score >= threshold),
            }
        )

    print(
        json.dumps(
            {
                "model": MODEL_ID,
                "model_revision": MODEL_REVISION,
                "device": device,
                "threshold": threshold,
                "threshold_source": "command-line override" if args.threshold is not None else "separate Aware calibration set",
                "calibration_target_fpr": calibration["target_false_positive_rate"],
                "note": "Scores are experimental review signals, not probabilities or safety verdicts. Calibration FPR is empirical and does not guarantee live-site performance.",
                "results": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
