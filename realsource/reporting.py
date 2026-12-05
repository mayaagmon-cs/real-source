"""Hebrew Markdown and JSON report serialization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


ENTITY_LABELS = {
    "numbers": "מספרים",
    "dates": "תאריכים",
    "names": "שמות וישויות",
}


def report_to_markdown(report: dict[str, Any]) -> str:
    """Render a complete comparison report in Hebrew Markdown."""
    stars = "★" * report["stars"] + "☆" * (5 - report["stars"])
    lines = [
        "# דוח השוואת טקסטים",
        "",
        f"- ערוץ שנבדק: {report.get('sourceChannel') or 'טקסט א׳'}",
        f"- ערוץ להשוואה: {report.get('referenceChannel') or 'טקסט ב׳'}",
        f"- טווח תאריכים: {report.get('startDate') or 'לא צוין'} עד {report.get('endDate') or 'לא צוין'}",
        f"- ציון משוקלל: {report['score']}/100",
        f"- דירוג: {stars} ({report['stars']}/5, {report['starLabel']})",
        f"- סיווג: {report['category']}",
        f"- דמיון מילולי: {report['lexicalSimilarity']}%",
        f"- דמיון סמנטי: {report['semanticSimilarity']}%",
        f"- כיסוי מעל הסף: {report['coverage']}% (סף {report['coverageThreshold'] * 100:g}%)",
        f"- מקטעים: {report['sourceSegmentCount']} בטקסט א׳, {report['referenceSegmentCount']} בטקסט ב׳",
        "",
        "## מונחים משותפים מובילים",
    ]
    terms = report["sharedTerms"]
    lines.extend(
        [f"- {term['term']} (משקל {term['weight']})" for term in terms]
        if terms
        else ["- לא נמצאו מונחים משותפים בולטים."]
    )
    lines.extend(["", "## חמשת זוגות המקטעים הדומים ביותר"])
    pairs = report["topPairs"]
    if not pairs:
        lines.append("- לא נמצאו זוגות מקטעים תואמים באותו תאריך.")
    for index, pair in enumerate(pairs, start=1):
        lines.extend(
            [
                f"{index}. **{pair['score']}% · {pair.get('date') or 'ללא תאריך'}**",
                f"   - טקסט א׳: {pair['source']['text']}",
                f"   - טקסט ב׳: {pair['reference']['text']}",
            ]
        )
    if report["nliResults"]:
        lines.extend(["", "## בדיקת הכלה, סתירה וניטרליות (NLI)"])
        lines.extend(
            [
                f"- {item.get('date') or 'ללא תאריך'} · {item['score']}% · {item['label']}"
                + (" · הטקסט חולק למקטעים לפי מגבלת המודל" if item.get("chunked") else "")
                for item in report["nliResults"]
            ]
        )
    for key, title in (
        ("unmatchedSource", "מקטעים ללא התאמה טובה בטקסט א׳"),
        ("unmatchedReference", "מקטעים ללא התאמה טובה בטקסט ב׳"),
    ):
        lines.extend(["", f"## {title}"])
        items = report[key]
        lines.extend(
            [
                f"- {item.get('date') or 'ללא תאריך'} · {item['bestScore']}% · "
                f"{item['reason']} {item['text']}"
                for item in items
            ]
            if items
            else ["- לא נמצאו מקטעים כאלה."]
        )
    lines.extend(["", "## הבדלים במספרים, בתאריכים ובשמות"])
    for key, label in ENTITY_LABELS.items():
        difference = report["entityDifferences"][key]
        lines.append(
            f"- {label}: רק בטקסט א׳ — {', '.join(difference['only_in_a']) or 'אין'}; "
            f"רק בטקסט ב׳ — {', '.join(difference['only_in_b']) or 'אין'}"
        )
    lines.extend(["", f"> {report['disclaimer']}"])
    if report.get("chunkingWarning"):
        lines.extend(["", f"> הערת חלוקה: {report['chunkingWarning']}"])
    return "\n".join(lines)


def write_report(
    report: dict[str, Any], output_directory: Path, basename: str
) -> tuple[Path, Path]:
    """Write JSON and Markdown exports and return their paths."""
    output_directory.mkdir(parents=True, exist_ok=True)
    json_path = output_directory / f"{basename}.json"
    markdown_path = output_directory / f"{basename}.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(report_to_markdown(report) + "\n", encoding="utf-8")
    return markdown_path, json_path
