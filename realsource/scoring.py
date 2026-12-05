"""Match score, star rating, and Hebrew category mapping."""

from __future__ import annotations

from realsource.config import Settings


CATEGORY_LABELS = {
    "same_topic_same_claim": "אותו נושא ואותה טענה",
    "same_topic_with_differences": "אותו נושא עם הבדלים",
    "partially_related": "קשור חלקית",
    "unrelated": "לא קשור",
}
STAR_LABELS = (
    "עד 10%",
    "מעל 10% ועד 20%",
    "מעל 20% ועד 30%",
    "מעל 30% ועד 50%",
    "מעל 50% ועד 100%",
)


def star_rating(score: float, thresholds: tuple[float, ...]) -> int:
    """Map a normalized score in [0, 1] to a discrete 1–5 star rating."""
    bounded_score = max(0.0, min(1.0, score))
    return min(5, 1 + sum(bounded_score > threshold for threshold in thresholds))


def star_label(stars: int) -> str:
    """Return a short Hebrew interpretation for a 1–5 star match rating."""
    if not 1 <= stars <= len(STAR_LABELS):
        raise ValueError("Star ratings must be between 1 and 5.")
    return STAR_LABELS[stars - 1]


def classify_score(score: float, settings: Settings, has_entity_differences: bool) -> str:
    """Classify similarity conservatively when explicit entities differ."""
    thresholds = settings.classification_thresholds
    if (
        score >= thresholds["same_topic_same_claim"]
        and not has_entity_differences
    ):
        return CATEGORY_LABELS["same_topic_same_claim"]
    if score >= thresholds["same_topic_with_differences"]:
        return CATEGORY_LABELS["same_topic_with_differences"]
    if (
        has_entity_differences
        and score >= thresholds["partially_related"]
    ):
        return CATEGORY_LABELS["same_topic_with_differences"]
    if score >= thresholds["unrelated"]:
        return CATEGORY_LABELS["partially_related"]
    return CATEGORY_LABELS["unrelated"]


def weighted_score(
    lexical: float,
    semantic: float,
    coverage: float,
    settings: Settings,
) -> float:
    """Combine the normalized lexical, semantic, and coverage signals."""
    result = (
        lexical * settings.lexical_weight
        + semantic * settings.semantic_weight
        + coverage * settings.coverage_weight
    )
    return max(0.0, min(1.0, result))


def lexical_only_score(lexical: float, coverage: float, settings: Settings) -> float:
    """Score lexical-only comparisons without penalizing unavailable semantics."""
    weight_total = settings.lexical_weight + settings.coverage_weight
    if weight_total <= 0:
        return max(0.0, min(1.0, lexical))
    result = (
        lexical * settings.lexical_weight + coverage * settings.coverage_weight
    ) / weight_total
    return max(0.0, min(1.0, result))
