"""Heuristic extraction and comparison of dates, numbers, and names."""

from __future__ import annotations

import re
from typing import Iterable


DATE_PATTERN = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\b"
    r"|(?:ב?)(?:ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר)\s+\d{1,2}",
    re.IGNORECASE,
)
NUMBER_PATTERN = re.compile(r"(?<![\w])\d+(?:[.,]\d+)*(?:\s*%|\s+אחוז)?", re.UNICODE)
HEBREW_NAME_PATTERN = re.compile(
    r"(?:ראש הממשלה|נשיא(?:ת)?|ראש(?:ת)?|שר(?:ת)?|השר|השרה|יו״ר|יו\"ר|"
    r"ד״ר|ד\"ר|מר|גב׳|גב'|מפקד|אלוף|גנרל)\s+"
    r"([\u0590-\u05FF][\u0590-\u05FF'״׳-]*(?:\s+[\u0590-\u05FF][\u0590-\u05FF'״׳-]*){0,1})"
)
LATIN_NAME_PATTERN = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b")


def extract_entities(text: str) -> dict[str, list[str]]:
    """Extract recognizable dates, numeric values, and likely names."""
    dates = sorted(set(DATE_PATTERN.findall(text)))
    without_dates = DATE_PATTERN.sub(" ", text)
    numbers = sorted(
        {
            re.sub(r"\s+", " ", match.strip())
            for match in NUMBER_PATTERN.findall(without_dates)
        }
    )
    names = {
        match.group(1).strip()
        for match in HEBREW_NAME_PATTERN.finditer(text)
    }
    names.update(match.group(0).strip() for match in LATIN_NAME_PATTERN.finditer(text))
    return {"dates": dates, "numbers": numbers, "names": sorted(names)}


def compare_values(left: Iterable[str], right: Iterable[str]) -> dict[str, list[str]]:
    """Return unique values present on only one side."""
    left_values = set(left)
    right_values = set(right)
    return {
        "only_in_a": sorted(left_values - right_values),
        "only_in_b": sorted(right_values - left_values),
    }


def compare_entities(
    entities_a: dict[str, list[str]], entities_b: dict[str, list[str]]
) -> dict[str, dict[str, list[str]]]:
    """Compare extracted entities while preserving their categories."""
    return {
        entity_type: compare_values(entities_a[entity_type], entities_b[entity_type])
        for entity_type in ("numbers", "dates", "names")
    }
