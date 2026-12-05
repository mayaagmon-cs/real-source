"""Deterministic, source-grounded fact extraction for Hebrew Telegram posts."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any, Iterator


FACT_TYPES = {
    "people": "אנשים",
    "organizations": "ארגונים",
    "locations": "מקומות",
    "dates": "תאריכים",
    "quantities": "כמויות וסכומים",
    "events": "אירועים",
    "relations": "יחסים",
}
MAX_CHUNK_CHARACTERS = 4000
CHUNK_OVERLAP_CHARACTERS = 200
FINAL_LETTERS = str.maketrans({"ך": "כ", "ם": "מ", "ן": "נ", "ף": "פ", "ץ": "צ"})
QUOTE_TRANSLATION = str.maketrans(
    {
        "׳": "'",
        "״": '"',
        "’": "'",
        "‘": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‐": "-",
        "‑": "-",
        "–": "-",
        "—": "-",
    }
)


def normalize_for_matching(text: str) -> str:
    """Normalize Hebrew orthography for matching without removing prefixes."""
    normalized: list[str] = []
    for character in text:
        if unicodedata.category(character) == "Mn":
            continue
        normalized.append(character.translate(QUOTE_TRANSLATION).translate(FINAL_LETTERS))
    return re.sub(r"\s+", " ", "".join(normalized)).strip()


SENTENCE_BOUNDARY = re.compile(r"[.!?؟]+(?:[\"'״׳)]*)\s+|\n+")
DATE_PATTERN = re.compile(
    normalize_for_matching(
        r"(?<!\w)(?:"
        r"\d{4}-\d{1,2}-\d{1,2}"
        r"|\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?"
        r"|\d{1,2}:\d{2}"
        r"|\d{1,2}\s+(?:בינואר|בפברואר|במרץ|באפריל|במאי|ביוני|ביולי|באוגוסט|בספטמבר|באוקטובר|בנובמבר|בדצמבר|"
        r"ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר)"
        r"(?:\s+\d{4})?"
        r"|\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)"
        r"(?:\s+\d{4})?"
        r"|(?:[בכלמש])?(?:[א-ת]{1,2}\"[א-ת]|[א-ת]{1,3})\s+(?:ב)?"
        r"(?:תשרי|חשוון|חשון|כסלו|טבת|שבט|אדר|ניסן|אייר|סיוון|סיון|תמוז|אב|אלול)"
        r")\b"
    ),
    re.IGNORECASE,
)
PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+?972[- ]?|0)5\d[- ]?\d{7}(?!\d)")
NUMBER_PATTERN = re.compile(
    normalize_for_matching(
        r"(?<![\w/])(?:[$€£₪]\s*)?[-+]?\d+(?:,\d{3})*(?:\.\d+)?"
        r"(?:\s?(?:%|[$€£]|אחוזים?|שקל(?:ים)?|ש״ח|שח|₪|דולר(?:ים)?|אירו|"
        r"מיליון(?:\s+(?:שקל(?:ים)?|דולר(?:ים)?|אירו))?|"
        r"מיליארד(?:\s+(?:שקל(?:ים)?|דולר(?:ים)?|אירו))?|אלף|"
        r"קילומטרים?|ק״מ|מטרים?|טונות?|טון|אנשים|משתתפים|הרוגים|פצועים|שנים|ימים|שעות))?"
        r"(?!\w)"
    ),
    re.IGNORECASE,
)
HEBREW_WORD = r"[א-ת]{2,}(?:['\"]?[א-ת]{1,})?"
PERSON_NAME_WORD = (
    r"(?:[א-ת]{2,}(?:['\"]?[א-ת]{1,})?|[A-Za-z][A-Za-z'-]{1,})"
)
PERSON_PATTERN = re.compile(
    normalize_for_matching(
        rf"(?:ראש הממשלה|ראש העיר|נשיא המדינה|ח(?:בר|ברת) הכנסת|ח[\"']?כ|"
        rf"השר|השרה|שר|שרת|מנכ[\"']ל(?:ית)?|יו[\"']ר|דובר(?:ת)?)\s+"
        rf"({PERSON_NAME_WORD}(?:\s+{PERSON_NAME_WORD}){{0,2}})"
    )
)
ORGANIZATIONS = (
    "צה\"ל",
    "משטרת ישראל",
    "ממשלת ישראל",
    "הכנסת",
    "בית המשפט העליון",
    "משרד הבריאות",
    "משרד הביטחון",
    "משרד החוץ",
    "פיקוד העורף",
    "האיחוד האירופי",
    "האו\"ם",
    "IDF",
    "UN",
    "EU",
    "NATO",
    "United Nations",
)
LOCATIONS = (
    "ישראל",
    "ירושלים",
    "תל אביב",
    "חיפה",
    "באר שבע",
    "עזה",
    "רצועת עזה",
    "יהודה ושומרון",
    "לבנון",
    "איראן",
    "סוריה",
    "מצרים",
    "ארצות הברית",
    "ניו יורק",
    "Israel",
    "Jerusalem",
    "Tel Aviv",
    "Haifa",
    "Gaza",
    "Lebanon",
    "Iran",
    "Syria",
    "Egypt",
    "United States",
    "New York",
)
HEBREW_ACTIONS = (
    "אישר",
    "אישרה",
    "אישרו",
    "חתם",
    "חתמה",
    "חתמו",
    "הודיע",
    "הודיעה",
    "הודיעו",
    "אמר",
    "אמרה",
    "אמרו",
    "דיווח",
    "דיווחה",
    "דיווחו",
    "נפגש",
    "נפגשה",
    "נפגשו",
    "תקף",
    "תקפה",
    "תקפו",
    "נבחר",
    "נבחרה",
    "נבחרו",
    "נהרג",
    "נהרגה",
    "נהרגו",
    "נפתח",
    "נפתחה",
    "נפתחו",
    "נסגר",
    "נסגרה",
    "נסגרו",
    "התפטר",
    "התפטרה",
    "התפטרו",
    "הגיע",
    "הגיעה",
    "הגיעו",
    "החליט",
    "החליטה",
    "החליטו",
)
ACTION_PATTERN = re.compile(
    normalize_for_matching(
        r"\b("
        + "|".join(sorted(HEBREW_ACTIONS, key=len, reverse=True))
        + r")\b"
    )
)
ROLE_RELATION_PATTERN = re.compile(
    normalize_for_matching(
        rf"({HEBREW_WORD}(?:\s+{HEBREW_WORD}){{0,2}})\s+"
        rf"(?:הוא|היא|משמש(?:ת)?|מונה לתפקיד)\s+"
        rf"((?:מנהל(?:ת)?|מנכ[\"']ל(?:ית)?|יו[\"']ר|שר(?:ה|ת)?|ראש(?:ת)?|"
        rf"נשיא(?:ה)?|בעל(?:ת)?|מייסד(?:ת)?|דובר(?:ת)?|תושב(?:ת)?|חבר(?:ת)?)"
        rf"(?:\s+{HEBREW_WORD}){{0,2}})(?=[,;.!?؟]|$)"
    )
)
NON_NAME_WORDS = set(HEBREW_ACTIONS) | {
    "הודעה",
    "הודיעו",
    "החליט",
    "החליטה",
    "החליטו",
    "ישראל",
    "היום",
    "אתמול",
    "מחר",
}
NON_NAME_WORDS = {normalize_for_matching(word) for word in NON_NAME_WORDS}


def _normalized_with_offsets(text: str) -> tuple[str, list[int], list[int]]:
    normalized: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for index, character in enumerate(text):
        if unicodedata.category(character) == "Mn":
            continue
        if character.isspace():
            if not normalized:
                continue
            if normalized[-1] == " ":
                ends[-1] = index + 1
                continue
            normalized.append(" ")
            starts.append(index)
            ends.append(index + 1)
            continue
        normalized.append(character.translate(QUOTE_TRANSLATION).translate(FINAL_LETTERS))
        starts.append(index)
        ends.append(index + 1)
    if normalized and normalized[-1] == " ":
        normalized.pop()
        starts.pop()
        ends.pop()
    return "".join(normalized), starts, ends


def split_sentences(text: str) -> list[dict[str, Any]]:
    """Split text while retaining source character offsets for each sentence."""
    sentences: list[dict[str, Any]] = []
    start = 0
    for boundary in SENTENCE_BOUNDARY.finditer(text):
        end = boundary.start() + len(boundary.group(0).rstrip())
        trimmed_start = start
        while trimmed_start < end and text[trimmed_start].isspace():
            trimmed_start += 1
        trimmed_end = end
        while trimmed_end > trimmed_start and text[trimmed_end - 1].isspace():
            trimmed_end -= 1
        if trimmed_start < trimmed_end:
            sentences.append(
                {
                    "text": text[trimmed_start:trimmed_end],
                    "start_char": trimmed_start,
                    "end_char": trimmed_end,
                }
            )
        start = boundary.end()
    trimmed_start = start
    while trimmed_start < len(text) and text[trimmed_start].isspace():
        trimmed_start += 1
    trimmed_end = len(text)
    while trimmed_end > trimmed_start and text[trimmed_end - 1].isspace():
        trimmed_end -= 1
    if trimmed_start < trimmed_end:
        sentences.append(
            {
                "text": text[trimmed_start:trimmed_end],
                "start_char": trimmed_start,
                "end_char": trimmed_end,
            }
        )
    return sentences


def _iter_chunks(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + MAX_CHUNK_CHARACTERS, end)
        if chunk_end < end:
            whitespace = text.rfind(" ", cursor, chunk_end)
            if whitespace > cursor:
                chunk_end = whitespace
        yield cursor, chunk_end
        if chunk_end >= end:
            break
        cursor = max(cursor + 1, chunk_end - CHUNK_OVERLAP_CHARACTERS)


def _normalized_value(text: str) -> str:
    return normalize_for_matching(text).casefold().strip()


def _source_span(
    match_start: int,
    match_end: int,
    source_start: int,
    starts: list[int],
    ends: list[int],
) -> tuple[int, int]:
    return source_start + starts[match_start], source_start + ends[match_end - 1]


def _make_fact(
    *,
    source_text: str,
    fact_type: str,
    subject: str,
    action: str,
    value: str,
    date: str | None,
    quote: str,
    post_id: str,
    post_url: str | None,
    start_char: int,
    end_char: int,
    quote_start_char: int,
    quote_end_char: int,
    sentence_start_char: int,
    sentence_end_char: int,
    confidence: float,
) -> dict[str, Any]:
    quote_is_exact = (
        0 <= quote_start_char <= quote_end_char <= len(source_text)
        and source_text[quote_start_char:quote_end_char] == quote
        and quote_start_char <= start_char <= end_char <= quote_end_char
    )
    normalized_quote = _normalized_value(quote)
    value_is_supported = not value or _normalized_value(value) in normalized_quote
    subject_is_supported = not subject or _normalized_value(subject) in normalized_quote
    date_is_supported = not date or _normalized_value(date) in normalized_quote
    verified = (
        quote_is_exact
        and value_is_supported
        and subject_is_supported
        and date_is_supported
    )
    return {
        "type": fact_type,
        "type_label": FACT_TYPES[fact_type],
        "subject": subject,
        "action": action,
        "value": value,
        "date": date,
        "quote": quote,
        "position": {
            "start_char": start_char,
            "end_char": end_char,
            "quote_start_char": quote_start_char,
            "quote_end_char": quote_end_char,
            "sentence_start_char": sentence_start_char,
            "sentence_end_char": sentence_end_char,
        },
        "confidence": confidence,
        "origin": "stated_directly",
        "origin_label": "נאמר ישירות",
        "verification": "verified" if verified else "unverified",
        "verification_label": "אומת" if verified else "לא אומת",
        "post_id": post_id,
        "post_url": post_url,
    }


def _lexicon_matches(
    text: str,
    phrases: tuple[str, ...],
    *,
    prefix: bool = False,
) -> list[re.Match[str]]:
    matches: list[re.Match[str]] = []
    for phrase in phrases:
        matches.extend(_lexicon_pattern(phrase, prefix).finditer(text))
    selected: list[re.Match[str]] = []
    for match in sorted(
        matches, key=lambda item: (item.start(), -(item.end() - item.start()))
    ):
        if any(
            match.start() < previous.end() and match.end() > previous.start()
            for previous in selected
        ):
            continue
        selected.append(match)
    return selected


@lru_cache(maxsize=64)
def _lexicon_pattern(phrase: str, prefix: bool) -> re.Pattern[str]:
    normalized_phrase = normalize_for_matching(phrase)
    phrase_variant = (
        normalized_phrase[1:]
        if prefix and normalized_phrase.startswith("ה")
        else normalized_phrase
    )
    prefix_pattern = r"[בכלמש]?" if prefix else ""
    article_pattern = r"(?:ה)?" if prefix else ""
    return re.compile(
        rf"(?<![א-ת]){prefix_pattern}{article_pattern}"
        rf"{re.escape(phrase_variant)}(?![א-ת])",
        re.IGNORECASE,
    )


def _extract_sentence_facts(
    source_text: str,
    sentence_start: int,
    sentence_end: int,
    post: dict[str, Any],
) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    sentence_text = source_text[sentence_start:sentence_end]
    if "?" in sentence_text or "؟" in sentence_text:
        return facts
    for chunk_start, chunk_end in _iter_chunks(
        source_text, sentence_start, sentence_end
    ):
        normalized, starts, ends = _normalized_with_offsets(
            source_text[chunk_start:chunk_end]
        )
        chunk_facts: list[dict[str, Any]] = []
        quote_start = (
            chunk_start
            if sentence_end - sentence_start > MAX_CHUNK_CHARACTERS
            else sentence_start
        )
        quote_end = (
            chunk_end
            if sentence_end - sentence_start > MAX_CHUNK_CHARACTERS
            else sentence_end
        )
        quote = source_text[quote_start:quote_end]
        date_matches = list(DATE_PATTERN.finditer(normalized))
        dates: list[str] = []
        for date_match in date_matches:
            date_start, date_end = _source_span(
                date_match.start(), date_match.end(), chunk_start, starts, ends
            )
            dates.append(source_text[date_start:date_end])
        for match in date_matches:
            start_char, end_char = _source_span(
                match.start(), match.end(), chunk_start, starts, ends
            )
            value = source_text[start_char:end_char]
            chunk_facts.append(
                _make_fact(
                    source_text=source_text,
                    fact_type="dates",
                    subject="",
                    action="שעה שצוינה" if ":" in value else "תאריך שצוין",
                    value=value,
                    date=value,
                    quote=quote,
                    post_id=post["post_id"],
                    post_url=post.get("url"),
                    start_char=start_char,
                    end_char=end_char,
                    quote_start_char=quote_start,
                    quote_end_char=quote_end,
                    sentence_start_char=sentence_start,
                    sentence_end_char=sentence_end,
                    confidence=0.98,
                )
            )

        phone_matches = list(PHONE_PATTERN.finditer(normalized))
        quantity_matches = phone_matches.copy()
        quantity_matches.extend(
            match
            for match in NUMBER_PATTERN.finditer(normalized)
            if not any(
                match.start() < phone.end() and match.end() > phone.start()
                for phone in phone_matches
            )
        )
        for match in quantity_matches:
            if any(
                match.start() < date.end() and match.end() > date.start()
                for date in date_matches
            ):
                continue
            start_char, end_char = _source_span(
                match.start(), match.end(), chunk_start, starts, ends
            )
            value = source_text[start_char:end_char]
            chunk_facts.append(
                _make_fact(
                    source_text=source_text,
                    fact_type="quantities",
                    subject="",
                    action="כמות, סכום או מספר שצוינו",
                    value=value,
                    date=dates[0] if dates else None,
                    quote=quote,
                    post_id=post["post_id"],
                    post_url=post.get("url"),
                    start_char=start_char,
                    end_char=end_char,
                    quote_start_char=quote_start,
                    quote_end_char=quote_end,
                    sentence_start_char=sentence_start,
                    sentence_end_char=sentence_end,
                    confidence=0.96,
                )
            )

        for match in PERSON_PATTERN.finditer(normalized):
            name_start = match.start(1)
            words = list(re.finditer(PERSON_NAME_WORD, match.group(1)))
            while words and _normalized_value(words[-1].group()) in NON_NAME_WORDS:
                words.pop()
            if not words or any(
                _normalized_value(word.group()) in NON_NAME_WORDS for word in words
            ):
                continue
            name_end = name_start + words[-1].end()
            start_char, end_char = _source_span(
                name_start, name_end, chunk_start, starts, ends
            )
            chunk_facts.append(
                _make_fact(
                    source_text=source_text,
                    fact_type="people",
                    subject="",
                    action="אדם שמוזכר בתפקיד",
                    value=source_text[start_char:end_char],
                    date=dates[0] if dates else None,
                    quote=quote,
                    post_id=post["post_id"],
                    post_url=post.get("url"),
                    start_char=start_char,
                    end_char=end_char,
                    quote_start_char=quote_start,
                    quote_end_char=quote_end,
                    sentence_start_char=sentence_start,
                    sentence_end_char=sentence_end,
                    confidence=0.7,
                )
            )

        for match in _lexicon_matches(normalized, ORGANIZATIONS, prefix=True):
            start_char, end_char = _source_span(
                match.start(), match.end(), chunk_start, starts, ends
            )
            chunk_facts.append(
                _make_fact(
                    source_text=source_text,
                    fact_type="organizations",
                    subject="",
                    action="ארגון שמוזכר במפורש",
                    value=source_text[start_char:end_char],
                    date=dates[0] if dates else None,
                    quote=quote,
                    post_id=post["post_id"],
                    post_url=post.get("url"),
                    start_char=start_char,
                    end_char=end_char,
                    quote_start_char=quote_start,
                    quote_end_char=quote_end,
                    sentence_start_char=sentence_start,
                    sentence_end_char=sentence_end,
                    confidence=0.95,
                )
            )

        for match in _lexicon_matches(normalized, LOCATIONS, prefix=True):
            start_char, end_char = _source_span(
                match.start(), match.end(), chunk_start, starts, ends
            )
            chunk_facts.append(
                _make_fact(
                    source_text=source_text,
                    fact_type="locations",
                    subject="",
                    action="מקום שמוזכר במפורש",
                    value=source_text[start_char:end_char],
                    date=dates[0] if dates else None,
                    quote=quote,
                    post_id=post["post_id"],
                    post_url=post.get("url"),
                    start_char=start_char,
                    end_char=end_char,
                    quote_start_char=quote_start,
                    quote_end_char=quote_end,
                    sentence_start_char=sentence_start,
                    sentence_end_char=sentence_end,
                    confidence=0.9,
                )
            )

        action_match = ACTION_PATTERN.search(normalized)
        if action_match:
            action_start, action_end = _source_span(
                action_match.start(), action_match.end(), chunk_start, starts, ends
            )
            action = source_text[action_start:action_end]
            subject_match = re.match(
                r"\s*(.{1,60}?)\s+(?:" + re.escape(action) + r")\b",
                quote,
            )
            subject = subject_match.group(1).strip(" ,:׳״\"'") if subject_match else ""
            chunk_facts.append(
                _make_fact(
                    source_text=source_text,
                    fact_type="events",
                    subject=subject,
                    action=action,
                    value=quote,
                    date=dates[0] if dates else None,
                    quote=quote,
                    post_id=post["post_id"],
                    post_url=post.get("url"),
                    start_char=action_start,
                    end_char=action_end,
                    quote_start_char=quote_start,
                    quote_end_char=quote_end,
                    sentence_start_char=sentence_start,
                    sentence_end_char=sentence_end,
                    confidence=0.72 if subject else 0.62,
                )
            )

        for match in ROLE_RELATION_PATTERN.finditer(normalized):
            start_char, end_char = _source_span(
                match.start(2), match.end(2), chunk_start, starts, ends
            )
            relation_value = source_text[start_char:end_char].strip()
            subject_start, subject_end = _source_span(
                match.start(1), match.end(1), chunk_start, starts, ends
            )
            chunk_facts.append(
                _make_fact(
                    source_text=source_text,
                    fact_type="relations",
                    subject=source_text[subject_start:subject_end],
                    action="יחס או תפקיד שצוינו",
                    value=relation_value,
                    date=dates[0] if dates else None,
                    quote=quote,
                    post_id=post["post_id"],
                    post_url=post.get("url"),
                    start_char=start_char,
                    end_char=end_char,
                    quote_start_char=quote_start,
                    quote_end_char=quote_end,
                    sentence_start_char=sentence_start,
                    sentence_end_char=sentence_end,
                    confidence=0.58,
                )
            )
        facts.extend(chunk_facts)
    return facts


def _find_contradictions(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events: dict[tuple[str, str, str], set[str]] = {}
    for fact in facts:
        if fact["type"] != "events" or not fact["subject"] or not fact["date"]:
            continue
        key = (
            fact["post_id"],
            _normalized_value(fact["subject"]),
            _normalized_value(fact["action"]),
        )
        events.setdefault(key, set()).add(fact["date"])
    contradictions = []
    for (post_id, subject, action), dates in events.items():
        if len(dates) > 1:
            contradictions.append(
                {
                    "post_id": post_id,
                    "subject": subject,
                    "action": action,
                    "conflicting_dates": sorted(dates),
                    "label": "חשד לסתירה בתאריכים; נדרשת בדיקה אנושית",
                }
            )
    return contradictions


def extract_posts_facts(posts: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract source-grounded candidate facts from each post."""
    all_facts: list[dict[str, Any]] = []
    post_summaries: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for index, post in enumerate(posts):
        text = post["text"]
        post_id = str(post.get("post_id") or index + 1)
        normalized_post = {
            "post_id": post_id,
            "date": post.get("date"),
            "url": post.get("url"),
            "text": text,
        }
        post_facts: list[dict[str, Any]] = []
        for sentence in split_sentences(text):
            post_facts.extend(
                _extract_sentence_facts(
                    text,
                    sentence["start_char"],
                    sentence["end_char"],
                    normalized_post,
                )
            )
        for fact in post_facts:
            identity = (
                fact["post_id"],
                fact["type"],
                _normalized_value(fact["value"]),
                _normalized_value(fact["action"]),
                fact["position"]["start_char"],
                fact["position"]["end_char"],
            )
            if identity not in seen:
                seen.add(identity)
                all_facts.append(fact)
        post_summaries.append(
            {
                "post_id": post_id,
                "date": post.get("date"),
                "url": post.get("url"),
                "text_characters": len(text),
                "facts_found": sum(fact["post_id"] == post_id for fact in all_facts),
            }
        )

    post_order = {
        summary["post_id"]: index for index, summary in enumerate(post_summaries)
    }
    all_facts.sort(
        key=lambda fact: (
            post_order[fact["post_id"]],
            fact["position"]["start_char"],
            fact["position"]["end_char"],
            fact["type"],
        )
    )
    found_types = {fact["type"] for fact in all_facts}
    return {
        "method": "deterministic_rules",
        "facts": all_facts,
        "posts": post_summaries,
        "not_found": [
            {"type": fact_type, "label": label}
            for fact_type, label in FACT_TYPES.items()
            if fact_type not in found_types
        ],
        "contradictions": _find_contradictions(all_facts),
        "limitations": [
            "החילוץ מבוסס על כללים ורשימות מוגדרות, ללא מודל NER או מודל שפה.",
            "ציטוט ומספר נבדקים מול הטקסט המקורי; בדיקה זו אינה מאמתת שהטענה נכונה בעולם.",
            "שמות, מקומות ויחסים מזוהים רק בתבניות מפורשות ומוגבלות. מידע מרומז או לא מוכר לא ינוחש.",
            "חשד לסתירה מבוסס על כללי התאמה ואינו בדיקת סתירות סמנטית.",
        ],
    }
