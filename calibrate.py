"""Evaluate comparison thresholds and weights from a labeled UTF-8 CSV."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path
from typing import Any

from dataclasses import replace

from realsource.config import settings
from realsource.engine import compare_texts
from realsource.scoring import CATEGORY_LABELS, classify_score


LABEL_ALIASES = {
    **{key: key for key in CATEGORY_LABELS},
    **{value: key for key, value in CATEGORY_LABELS.items()},
    "same_claim": "same_topic_same_claim",
    "same_topic": "same_topic_with_differences",
    "partial": "partially_related",
    "related": "partially_related",
    "different": "same_topic_with_differences",
}
LABEL_ORDER = (
    "unrelated",
    "partially_related",
    "same_topic_with_differences",
    "same_topic_same_claim",
)


def normalize_label(label: str) -> str:
    """Map supported English identifiers and Hebrew labels to canonical IDs."""
    normalized = label.strip().lower()
    if normalized in LABEL_ALIASES:
        return LABEL_ALIASES[normalized]
    normalized = normalized.replace("-", "_").replace(" ", "_")
    if normalized not in LABEL_ALIASES:
        raise ValueError(f"Unsupported label {label!r}. Expected one of: {', '.join(LABEL_ORDER)}.")
    return LABEL_ALIASES[normalized]


def read_labeled_pairs(path: Path) -> list[dict[str, str]]:
    """Read CSV records containing text_a, text_b, and label columns."""
    with path.open(newline="", encoding="utf-8-sig") as csv_file:
        reader = csv.DictReader(csv_file)
        required = {"text_a", "text_b", "label"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV is missing required columns: {', '.join(sorted(missing))}.")
        rows = [
            {
                "text_a": row["text_a"],
                "text_b": row["text_b"],
                "label": normalize_label(row["label"]),
            }
            for row in reader
            if row.get("text_a", "").strip() and row.get("text_b", "").strip()
        ]
    if not rows:
        raise ValueError("CSV contains no labeled text pairs.")
    return rows


def _entity_mismatch(report: dict[str, Any]) -> bool:
    return any(
        values["only_in_a"] or values["only_in_b"]
        for values in report["entityDifferences"].values()
    )


def _macro_f1(actual: list[str], predicted: list[str]) -> float:
    classes = set(actual) | set(predicted)
    class_scores = []
    for label in classes:
        true_positive = sum(a == label and p == label for a, p in zip(actual, predicted))
        false_positive = sum(a != label and p == label for a, p in zip(actual, predicted))
        false_negative = sum(a == label and p != label for a, p in zip(actual, predicted))
        precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0
        recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0
        class_scores.append(
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0
        )
    return sum(class_scores) / len(class_scores) if class_scores else 0


def _best_weights(rows: list[dict[str, Any]]) -> tuple[float, float, float, float]:
    """Grid-search normalized weights against the current configured categories."""
    best: tuple[float, float, float, float, float] | None = None
    for lexical_tenths in range(0, 11):
        lexical_weight = lexical_tenths / 10
        for semantic_tenths in range(0, 11 - lexical_tenths):
            semantic_weight = semantic_tenths / 10
            coverage_weight = round(1 - lexical_weight - semantic_weight, 1)
            candidate_settings = replace(
                settings,
                lexical_weight=lexical_weight,
                semantic_weight=semantic_weight,
                coverage_weight=coverage_weight,
            )
            predicted = []
            for row in rows:
                report = row["report"]
                score = (
                    report["lexicalSimilarity"] / 100 * lexical_weight
                    + report["semanticSimilarity"] / 100 * semantic_weight
                    + report["coverage"] / 100 * coverage_weight
                )
                predicted.append(
                    classify_score(score, candidate_settings, row["entity_mismatch"])
                )
            actual = [row["label"] for row in rows]
            canonical_predictions = [
                next(key for key, value in CATEGORY_LABELS.items() if value == label)
                for label in predicted
            ]
            accuracy = sum(a == p for a, p in zip(actual, canonical_predictions)) / len(actual)
            macro_f1 = _macro_f1(actual, canonical_predictions)
            weight_distance = (
                abs(lexical_weight - settings.lexical_weight)
                + abs(semantic_weight - settings.semantic_weight)
                + abs(coverage_weight - settings.coverage_weight)
            )
            result = (accuracy, macro_f1, -weight_distance, lexical_weight, semantic_weight)
            if best is None or result[:3] > best[:3]:
                best = result
    assert best is not None
    return best[3], best[4], round(1 - best[3] - best[4], 1), best[0]


def _threshold_suggestions(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Suggest category boundaries using midpoints of adjacent observed means."""
    by_label: dict[str, list[float]] = defaultdict(list)
    entity_conflict_scores: list[float] = []
    for row in rows:
        report = row["report"]
        score = (
            settings.lexical_weight * report["lexicalSimilarity"] / 100
            + settings.semantic_weight * report["semanticSimilarity"] / 100
            + settings.coverage_weight * report["coverage"] / 100
        )
        by_label[row["label"]].append(score)
        if (
            row["label"] == "same_topic_with_differences"
            and row["entity_mismatch"]
            and score < settings.classification_thresholds["same_topic_with_differences"]
        ):
            entity_conflict_scores.append(score)
    if not all(by_label[label] for label in LABEL_ORDER):
        return {}
    means = {
        label: sum(scores) / len(scores)
        for label, scores in by_label.items()
    }
    if any(means[left] >= means[right] for left, right in zip(LABEL_ORDER, LABEL_ORDER[1:])):
        return {}
    suggestions = {
        "unrelated": (means["unrelated"] + means["partially_related"]) / 2,
        "same_topic_with_differences": (
            means["partially_related"] + means["same_topic_with_differences"]
        )
        / 2,
        "same_topic_same_claim": (
            means["same_topic_with_differences"] + means["same_topic_same_claim"]
        )
        / 2,
    }
    partial_threshold = settings.classification_thresholds["partially_related"]
    if entity_conflict_scores:
        partial_threshold = min(entity_conflict_scores)
    lower_bound = suggestions["unrelated"] + 0.001
    upper_bound = suggestions["same_topic_with_differences"] - 0.001
    suggestions["partially_related"] = max(
        lower_bound,
        min(partial_threshold, upper_bound),
    )
    suggestions = {
        key: round(max(0.0, min(1.0, value)), 3)
        for key, value in suggestions.items()
    }
    return suggestions


def calibrate(path: Path) -> None:
    rows = read_labeled_pairs(path)
    evaluated = []
    print(f"משווה {len(rows)} זוגות מתויגים; נדרשת טעינת מודל מקומי בפעם הראשונה.")
    for index, row in enumerate(rows, start=1):
        report = compare_texts(row["text_a"], row["text_b"])
        evaluated.append(
            {
                **row,
                "report": report,
                "entity_mismatch": _entity_mismatch(report),
            }
        )
        print(f"נותחו {index}/{len(rows)} זוגות")

    labels = [row["label"] for row in evaluated]
    predicted = [
        next(key for key, value in CATEGORY_LABELS.items() if value == row["report"]["category"])
        for row in evaluated
    ]
    accuracy = sum(a == p for a, p in zip(labels, predicted)) / len(labels)
    print(
        f"\nמדדים לפי הסיווג הנוכחי: דיוק {accuracy:.1%}, "
        f"Macro-F1 {_macro_f1(labels, predicted):.3f}"
    )
    scores_by_label: dict[str, list[float]] = defaultdict(list)
    for row in evaluated:
        scores_by_label[row["label"]].append(row["report"]["score"])
    for label in LABEL_ORDER:
        scores = scores_by_label[label]
        if scores:
            print(
                f"- {CATEGORY_LABELS[label]}: n={len(scores)}, "
                f"ממוצע={sum(scores) / len(scores):.1f}, "
                f"טווח={min(scores):.1f}–{max(scores):.1f}"
            )

    lexical, semantic, coverage, tuned_accuracy = _best_weights(evaluated)
    print("\nהצעת משקלים לפי חיפוש רשת (צעדים של 0.1):")
    print(
        f'{{"lexical_weight": {lexical:.1f}, "semantic_weight": {semantic:.1f}, '
        f'"coverage_weight": {coverage:.1f}}} · דיוק מדגם: {tuned_accuracy:.1%}'
    )
    thresholds = _threshold_suggestions(evaluated)
    if thresholds:
        print("\nספי קטגוריות מוצעים לפי אמצעי התפלגות סמוכים:")
        print(", ".join(f"{key}={value:.3f}" for key, value in thresholds.items()))
    else:
        print("\nלא נמצאו מספיק דוגמאות מקטגוריות סמוכות להצעת ספים.")
    print("ההצעות תלויות באיכות ובאיזון של התיוגים; יש לאמת אותן במדגם נפרד.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=Path, help="CSV with text_a,text_b,label columns.")
    args = parser.parse_args()
    calibrate(args.csv_file)


if __name__ == "__main__":
    main()
