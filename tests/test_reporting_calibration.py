from __future__ import annotations

import json
from pathlib import Path

import pytest

from calibrate import normalize_label, read_labeled_pairs
from realsource.reporting import report_to_markdown, write_report


MINIMAL_REPORT = {
    "generatedAt": "2026-12-01T00:00:00+00:00",
    "score": 73.2,
    "stars": 4,
    "starLabel": "התאמה גבוהה",
    "category": "אותו נושא עם הבדלים",
    "lexicalSimilarity": 60.0,
    "semanticSimilarity": 80.0,
    "coverage": 75.0,
    "coverageThreshold": 0.55,
    "sharedTerms": [{"term": "הצעה", "weight": 0.5}],
    "topPairs": [
        {
            "date": "2026-12-01",
            "score": 81.0,
            "lexicalScore": 70.0,
            "semanticScore": 90.0,
            "source": {"text": "טקסט א", "url": "https://t.me/a/1"},
            "reference": {"text": "טקסט ב", "url": "https://t.me/b/1"},
        }
    ],
    "unmatchedSource": [],
    "unmatchedReference": [],
    "sourceSegmentCount": 1,
    "referenceSegmentCount": 1,
    "entityDifferences": {
        "numbers": {"only_in_a": ["12"], "only_in_b": ["15"]},
        "dates": {"only_in_a": [], "only_in_b": []},
        "names": {"only_in_a": [], "only_in_b": []},
    },
    "nliResults": [],
    "disclaimer": "דמיון אינו מוכיח הסכמה.",
    "chunkingWarning": None,
}


def test_report_markdown_and_json_export(tmp_path: Path) -> None:
    markdown_path, json_path = write_report(MINIMAL_REPORT, tmp_path, "sample")
    markdown = report_to_markdown(MINIMAL_REPORT)

    assert markdown_path.exists()
    assert "דוח השוואת טקסטים" in markdown
    assert "הצעה" in markdown
    assert "רק בטקסט א׳ — 12" in markdown
    assert json.loads(json_path.read_text(encoding="utf-8"))["score"] == 73.2


def test_calibration_csv_requires_headers_and_normalizes_hebrew_labels(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "pairs.csv"
    csv_path.write_text(
        "text_a,text_b,label\nשלום,שלום,אותו נושא ואותה טענה\n",
        encoding="utf-8",
    )

    assert normalize_label("אותו נושא ואותה טענה") == "same_topic_same_claim"
    assert read_labeled_pairs(csv_path)[0]["text_a"] == "שלום"


def test_calibration_csv_rejects_missing_columns(tmp_path: Path) -> None:
    csv_path = tmp_path / "bad.csv"
    csv_path.write_text("left,right\nא,ב\n", encoding="utf-8")

    with pytest.raises(ValueError, match="missing required columns"):
        read_labeled_pairs(csv_path)
