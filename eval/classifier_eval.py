"""Phase 1 classifier accuracy on the labelled cases in eval/classifier_cases.json (synthetic texts, one per
sample document plus look-alikes that must stay UNKNOWN). Prints every case, a confusion table and the share
the rules left unclassified; exits 1 on any wrong label, so it doubles as a regression gate.

    uv run python -m eval.classifier_eval          (* = the type reached its own threshold)
"""
import json
import sys
from collections import Counter
from pathlib import Path

from app.processing.classification.classifier import classify_text

CASES = Path(__file__).parent / "classifier_cases.json"


def main() -> None:
    cases = json.loads(CASES.read_text())
    confusion, wrong, fallback = Counter(), 0, 0
    for case in cases:
        result = classify_text(case["text"])
        ok = result.label == case["expected"]
        wrong += not ok
        fallback += result.needs_fallback
        confusion[(case["expected"], result.label)] += 1
        top = sorted(result.scores, key=lambda s: -s.total)[:2]
        print(f"{'ok ' if ok else 'BAD'} {case['name']:24} {case['expected']:14} → {result.label:14} "
              + " ".join(f"{s.document_type}={s.total}{'*' if s.eligible else ''}" for s in top) + f"  ({result.reason})")
    print(f"\naccuracy {len(cases) - wrong}/{len(cases)} · unclassified (needs_fallback) {fallback}/{len(cases)}")
    print("expected → got: " + ", ".join(f"{e}→{g}: {n}" for (e, g), n in sorted(confusion.items())))
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
