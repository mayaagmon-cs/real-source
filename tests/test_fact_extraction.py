from __future__ import annotations

import pytest

from realsource.fact_evaluation import evaluate_gold_dataset
from realsource.fact_extraction import (
    extract_posts_facts,
    normalize_for_matching,
    split_sentences,
)


def test_normalization_removes_nikkud_and_maps_final_letters_without_losing_prefixes() -> None:
    assert normalize_for_matching("בַּיְּרוּשָׁלַיִם, מֶלֶךְ") == "בירושלימ, מלכ"
    assert normalize_for_matching("והחברה בירושלים") == "והחברה בירושלימ"
    assert normalize_for_matching("  טקסט\n\nעם   רווחים  ") == "טקסט עם רווחים"


def test_sentence_offsets_point_to_exact_original_text() -> None:
    text = "  הפגישה תתקיים ב-3 בדצמבר 2026. מספר המשתתפים: 12.\n"
    sentences = split_sentences(text)

    assert [item["text"] for item in sentences] == [
        "הפגישה תתקיים ב-3 בדצמבר 2026.",
        "מספר המשתתפים: 12.",
    ]
    assert all(
        text[item["start_char"] : item["end_char"]] == item["text"]
        for item in sentences
    )


def test_extracts_supported_dates_amounts_places_and_verifiable_quotes() -> None:
    text = "הכנסת אישרה תקציב של 12 מיליון שקלים בירושלים ב-3 בדצמבר 2026."
    report = extract_posts_facts(
        [{"post_id": "42", "url": "https://t.me/news/42", "text": text}]
    )

    fact_types = {fact["type"] for fact in report["facts"]}
    assert {"dates", "quantities", "organizations", "locations", "events"} <= fact_types
    for fact in report["facts"]:
        assert (
            text[
                fact["position"]["quote_start_char"] : fact["position"]["quote_end_char"]
            ]
            == fact["quote"]
        )
        assert (
            fact["position"]["quote_start_char"]
            <= fact["position"]["start_char"]
            < fact["position"]["end_char"]
            <= fact["position"]["quote_end_char"]
        )
        assert fact["verification"] == "verified"
        assert fact["verification_label"] == "אומת"
        assert fact["origin"] == "stated_directly"
    assert next(fact for fact in report["facts"] if fact["type"] == "quantities")["value"] == "12 מיליון שקלים"
    assert report["method"] == "deterministic_rules"


def test_extracts_explicit_person_and_time_without_guessing_a_name() -> None:
    text = "ראש הממשלה בִּנְיָמִין   נתניהו הודיע על 12 אחוזים בשעה 14:30."
    report = extract_posts_facts([{"post_id": "43", "text": text}])
    person = next(fact for fact in report["facts"] if fact["type"] == "people")
    time_fact = next(
        fact
        for fact in report["facts"]
        if fact["type"] == "dates" and fact["value"] == "14:30"
    )

    assert person["value"] == "בִּנְיָמִין   נתניהו"
    assert (
        text[person["position"]["start_char"] : person["position"]["end_char"]]
        == person["value"]
    )
    assert person["verification"] == "verified"
    assert time_fact["action"] == "שעה שצוינה"


def test_extracts_currency_symbol_before_amount() -> None:
    report = extract_posts_facts(
        [{"post_id": "currency", "text": "התקציב הוא ₪1,200."}]
    )
    amount = next(fact for fact in report["facts"] if fact["type"] == "quantities")

    assert amount["value"] == "₪1,200"
    assert amount["verification"] == "verified"


def test_extracts_hebrew_calendar_dates_verbatim() -> None:
    text = "האירוע נקבע לכ״ה באייר תשפ״ז."
    report = extract_posts_facts([{"post_id": "44", "text": text}])
    date_fact = next(fact for fact in report["facts"] if fact["type"] == "dates")

    assert date_fact["value"] == "לכ״ה באייר"
    assert date_fact["verification"] == "verified"


def test_extracts_explicit_relation_and_flags_repeated_event_date_conflict() -> None:
    relation_report = extract_posts_facts(
        [{"post_id": "role", "text": "בנימין נתניהו הוא ראש הממשלה."}]
    )
    conflict_report = extract_posts_facts(
        [
            {
                "post_id": "conflict",
                "text": (
                    "ראש העיר דני לוי אישר את המינוי ב-1/2/2026. "
                    "ראש העיר דני לוי אישר את המינוי ב-2/2/2026."
                ),
            }
        ]
    )

    relation = next(
        fact for fact in relation_report["facts"] if fact["type"] == "relations"
    )
    assert relation["subject"] == "בנימין נתניהו"
    assert relation["value"] == "ראש הממשלה"
    assert conflict_report["contradictions"]


def test_deduplicates_overlapping_chunks_and_marks_missing_types() -> None:
    text = ("מספר המשתתפים הוא 15 אנשים. " * 200)
    report = extract_posts_facts([{"post_id": "1", "text": text}])
    matching = [
        fact
        for fact in report["facts"]
        if fact["type"] == "quantities" and fact["value"] == "15 אנשים"
    ]

    assert len(matching) == 200
    assert {item["type"] for item in report["not_found"]} >= {
        "people",
        "organizations",
        "locations",
        "dates",
        "events",
        "relations",
    }


def test_long_sentence_chunking_keeps_original_offsets() -> None:
    text = "מילה " * 850 + "42 אנשים"
    report = extract_posts_facts([{"post_id": "long", "text": text}])
    fact = next(
        item
        for item in report["facts"]
        if item["type"] == "quantities" and item["value"] == "42 אנשים"
    )

    assert (
        text[
            fact["position"]["quote_start_char"] : fact["position"]["quote_end_char"]
        ]
        == fact["quote"]
    )
    assert fact["quote"].endswith("42 אנשים")


def test_gold_evaluation_reports_precision_and_recall_per_type() -> None:
    metrics = evaluate_gold_dataset(
        {
            "examples": [
                {
                    "text": "הכנסת אישרה 12 הצעות.",
                    "facts": [
                        {"type": "organizations", "value": "הכנסת"},
                        {"type": "quantities", "value": "12"},
                        {"type": "dates", "value": "3 בדצמבר"},
                    ],
                }
            ]
        }
    )["by_type"]

    assert metrics["organizations"]["precision"] == 1
    assert metrics["organizations"]["recall"] == 1
    assert metrics["dates"]["precision"] is None
    assert metrics["dates"]["recall"] == 0


def test_gold_evaluation_rejects_malformed_fact_types() -> None:
    with pytest.raises(ValueError, match="unsupported type"):
        evaluate_gold_dataset(
            {
                "examples": [
                    {"text": "טקסט", "facts": [{"type": [], "value": "1"}]}
                ]
            }
        )
