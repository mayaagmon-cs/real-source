"""Precision and recall evaluation for manually labeled fact-extraction examples."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from realsource.fact_extraction import FACT_TYPES, extract_posts_facts, normalize_for_matching


def _fact_key(fact: dict[str, Any]) -> tuple[str, str]:
    fact_type = str(fact.get("type", ""))
    value = normalize_for_matching(str(fact.get("value", ""))).casefold().strip()
    return fact_type, value


def evaluate_gold_dataset(dataset: dict[str, Any]) -> dict[str, Any]:
    """Evaluate extraction against a JSON dataset with exact typed fact values."""
    if not isinstance(dataset, dict):
        raise ValueError("Gold dataset must be a JSON object.")
    examples = dataset.get("examples")
    if not isinstance(examples, list) or not examples:
        raise ValueError("Gold dataset must contain a non-empty 'examples' array.")

    counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"true_positive": 0, "false_positive": 0, "false_negative": 0}
    )
    for index, example in enumerate(examples):
        if not isinstance(example, dict) or not isinstance(example.get("text"), str):
            raise ValueError(f"Example {index + 1} must contain a text string.")
        expected = example.get("facts")
        if not isinstance(expected, list):
            raise ValueError(f"Example {index + 1} must contain a facts array.")
        for fact in expected:
            fact_type = fact.get("type") if isinstance(fact, dict) else None
            if not isinstance(fact_type, str) or fact_type not in FACT_TYPES:
                raise ValueError(
                    f"Example {index + 1} contains a fact with an unsupported type."
                )
            if not isinstance(fact.get("value"), str) or not fact["value"].strip():
                raise ValueError(
                    f"Example {index + 1} facts must contain a non-empty value."
                )

        predicted_report = extract_posts_facts(
            [{"post_id": str(index + 1), "text": example["text"]}]
        )
        predicted = {_fact_key(fact) for fact in predicted_report["facts"]}
        gold = {_fact_key(fact) for fact in expected}
        for fact_type in FACT_TYPES:
            predicted_of_type = {key for key in predicted if key[0] == fact_type}
            gold_of_type = {key for key in gold if key[0] == fact_type}
            counts[fact_type]["true_positive"] += len(predicted_of_type & gold_of_type)
            counts[fact_type]["false_positive"] += len(predicted_of_type - gold_of_type)
            counts[fact_type]["false_negative"] += len(gold_of_type - predicted_of_type)

    metrics = {}
    for fact_type, label in FACT_TYPES.items():
        true_positive = counts[fact_type]["true_positive"]
        false_positive = counts[fact_type]["false_positive"]
        false_negative = counts[fact_type]["false_negative"]
        precision_denominator = true_positive + false_positive
        recall_denominator = true_positive + false_negative
        metrics[fact_type] = {
            "label": label,
            "true_positive": true_positive,
            "false_positive": false_positive,
            "false_negative": false_negative,
            "precision": (
                true_positive / precision_denominator
                if precision_denominator
                else None
            ),
            "recall": true_positive / recall_denominator if recall_denominator else None,
        }
    return {"examples": len(examples), "by_type": metrics}
