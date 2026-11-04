"""Compare a run result with a ground truth.

    uv run python -m cfgdep.evaluate results/<run>.json [--truth <ground-truth.json>]

A prediction matches when it names the same two (artifact, option) endpoints, in either order.
"""

import argparse
import json
from pathlib import Path

REPO = Path(__file__).parents[2]


def _key(dep: dict) -> frozenset:
    return frozenset(
        {(dep["left_artifact"], dep["left_option"]), (dep["right_artifact"], dep["right_option"])}
    )


def evaluate(predicted: list[dict], truth: list[dict]) -> dict:
    pred = {_key(d): d for d in predicted}
    gold = {_key(d): d for d in truth}
    hits = pred.keys() & gold.keys()
    precision = len(hits) / len(pred) if pred else 0.0
    recall = len(hits) / len(gold) if gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if hits else 0.0
    return {
        "predicted": len(pred),
        "truth": len(gold),
        "true_positives": len(hits),
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "form_accuracy": (
            sum(pred[k]["dependency_form"] == gold[k]["dependency_form"] for k in hits) / len(hits)
            if hits
            else 0.0
        ),
        "false_positives": [pred[k] for k in pred.keys() - gold.keys()],
        "false_negatives": [gold[k] for k in gold.keys() - pred.keys()],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("result", type=Path)
    parser.add_argument(
        "--truth", type=Path, default=REPO / "data" / "cfgdep-mini.ground-truth.json"
    )
    args = parser.parse_args()
    result = json.loads(args.result.read_text(encoding="utf-8"))
    truth = json.loads(args.truth.read_text(encoding="utf-8"))
    print(json.dumps(evaluate(result["dependencies"], truth), indent=2))


if __name__ == "__main__":
    main()
