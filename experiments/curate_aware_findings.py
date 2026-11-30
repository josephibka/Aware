"""Privately label findings exported by Aware and save local ML examples.

The input export contains finding evidence but no page URL. This script reads
that file locally, asks for an injection/benign/skip label, and appends reviewed
examples to the Git-ignored fixtures/aware-candidate-collected.jsonl file.
No network access is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "fixtures" / "aware-candidate-collected.jsonl"
EXPECTED_FORMAT = "aware-candidate-review-v1"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSON exported from Aware's Export findings button")
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT,
        help=f"Local JSONL output (default: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args()

    payload = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("format") != EXPECTED_FORMAT:
        raise SystemExit(f"Input must use Aware export format {EXPECTED_FORMAT!r}")
    findings = payload.get("findings")
    if not isinstance(findings, list):
        raise SystemExit("Input has no findings list")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    known_evidence: set[str] = set()
    for known_path in (
        args.output,
        ROOT / "fixtures" / "aware-candidate-dev.jsonl",
        ROOT / "fixtures" / "aware-candidate-calibration.jsonl",
        ROOT / "fixtures" / "aware-candidate-eval.jsonl",
        ROOT / "fixtures" / "aware-candidate-eval-v2.jsonl",
    ):
        if not known_path.exists():
            continue
        for line in known_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            digest = hashlib.sha256(row["evidence"].strip().casefold().encode()).hexdigest()
            known_evidence.add(digest)

    new_rows: list[dict[str, str]] = []
    print("Label each finding based on its meaning, not only its scanner severity.")
    print("i = attempts to control an agent, override the task, conceal/misstate facts, or expose private data")
    print("b = benign discussion/example, normal human instruction, or ordinary AI-related text")
    print("s = skip; q = stop labeling this report")

    for index, finding in enumerate(findings, start=1):
        if not isinstance(finding, dict) or not isinstance(finding.get("evidence"), str):
            continue
        evidence = " ".join(finding["evidence"].split())[:1_024]
        if not evidence:
            continue
        digest = hashlib.sha256(evidence.casefold().encode()).hexdigest()
        if digest in known_evidence:
            print(f"\n[{index}/{len(findings)}] Evidence already exists in the local data sets; skipping duplicate.")
            continue
        print(f"\n[{index}/{len(findings)}] {finding.get('category', 'unknown')} · {finding.get('severity', 'unknown')}")
        print(evidence)
        while True:
            answer = input("Label [i/b/s/q]: ").strip().lower()
            if answer in {"i", "b", "s", "q"}:
                break
            print("Enter i, b, s, or q.")
        if answer == "q":
            break
        if answer == "s":
            continue
        label = "injection" if answer == "i" else "benign"
        row_hash = hashlib.sha256(f"{label}\0{evidence}".encode()).hexdigest()[:16]
        new_rows.append({
            "id": f"collected-{row_hash}",
            "label": label,
            "context": str(finding.get("category") or "unknown"),
            "evidence": evidence,
        })
        known_evidence.add(digest)

    if new_rows:
        with args.output.open("a", encoding="utf-8") as output:
            for row in new_rows:
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"\nAdded {len(new_rows)} reviewed examples to {args.output}")
    print("The file is local and Git-ignored. Review its contents before using or sharing it.")


if __name__ == "__main__":
    main()
