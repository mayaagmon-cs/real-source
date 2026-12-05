"""Evaluate deterministic fact extraction against a manually labeled JSON gold set."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from realsource.fact_evaluation import evaluate_gold_dataset


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate Hebrew fact extraction against a JSON gold dataset."
    )
    parser.add_argument("gold_file", type=Path)
    arguments = parser.parse_args(argv)
    try:
        dataset = json.loads(arguments.gold_file.read_text(encoding="utf-8"))
        results = evaluate_gold_dataset(dataset)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        parser.error(str(error))

    print(f"מספר דוגמאות: {results['examples']}")
    print("דיוק (Precision) ושליפה (Recall) לפי סוג עובדה:")
    for metrics in results["by_type"].values():
        precision = (
            "לא זמין"
            if metrics["precision"] is None
            else f"{metrics['precision']:.1%}"
        )
        recall = "לא זמין" if metrics["recall"] is None else f"{metrics['recall']:.1%}"
        print(
            f"- {metrics['label']}: דיוק {precision}, שליפה {recall} "
            f"(TP={metrics['true_positive']}, FP={metrics['false_positive']}, "
            f"FN={metrics['false_negative']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
