"""Application configuration loaded from JSON and environment variables."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = Path(os.getenv("CONFIG_PATH", ROOT / "config.json"))


def _read_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as config_file:
            config = json.load(config_file)
    except FileNotFoundError as error:
        raise RuntimeError(f"Configuration file was not found: {path}") from error
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Configuration file contains invalid JSON: {path}") from error
    if not isinstance(config, dict):
        raise RuntimeError("The root value in config.json must be an object.")
    return config


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return default if value is None else float(value)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return default if value is None else int(value)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"{name} must be a boolean value.")


def _cache_path(
    environment_key: str,
    runtime_value: Any,
    cache_directory: Path,
    default_name: str,
) -> Path:
    explicit_path = os.getenv(environment_key)
    if explicit_path is not None:
        path = Path(explicit_path)
    elif os.getenv("CACHE_DIR"):
        path = cache_directory / default_name
    else:
        path = Path(runtime_value or cache_directory / default_name)
    return path if path.is_absolute() else ROOT / path


@dataclass(frozen=True)
class Settings:
    embedding_model: str
    onnx_model: str
    onnx_model_file: str
    onnx_revision: str | None
    onnx_max_seq_length: int
    mpnet_model: str
    nli_model: str
    nli_enabled: bool
    lexical_weight: float
    semantic_weight: float
    coverage_weight: float
    coverage_threshold: float
    classification_thresholds: dict[str, float]
    star_thresholds: tuple[float, ...]
    word_ngram_range: tuple[int, int]
    char_ngram_range: tuple[int, int]
    top_terms: int
    top_pairs: int
    max_segments: int
    max_text_characters: int
    max_nli_pairs: int
    low_match_limit: int
    sentence_overlap_tokens: int
    embedding_cache_path: Path
    model_cache_path: Path
    default_minimum_memory_mb: int
    onnx_minimum_memory_mb: int
    mpnet_minimum_memory_mb: int
    nli_minimum_memory_mb: int
    allowed_origins: tuple[str, ...]


def load_settings() -> Settings:
    config = _read_config()
    models = config.get("models", {})
    scoring = config.get("scoring", {})
    processing = config.get("processing", {})
    runtime = config.get("runtime", {})
    cache_dir = Path(os.getenv("CACHE_DIR", ROOT / ".cache"))
    embedding_model = os.getenv(
        "EMBEDDING_MODEL", models.get("embedding", "Xenova/multilingual-e5-small")
    )
    onnx_model = os.getenv(
        "ONNX_MODEL", models.get("onnx_model", "Xenova/multilingual-e5-small")
    )
    mpnet_model = os.getenv(
        "MPNET_MODEL",
        models.get("mpnet_alternative", "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"),
    )
    nli_model = os.getenv("NLI_MODEL", models.get("nli", "MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli"))
    star_thresholds = tuple(
        float(value)
        for value in os.getenv(
            "STAR_THRESHOLDS",
            ",".join(map(str, scoring.get("stars", [0.1, 0.2, 0.3, 0.5, 1.0]))),
        ).split(",")
    )
    settings = Settings(
        embedding_model=embedding_model,
        onnx_model=onnx_model,
        onnx_model_file=os.getenv(
            "ONNX_MODEL_FILE", models.get("onnx_model_file", "onnx/model_int8.onnx")
        ),
        onnx_revision=os.getenv("ONNX_MODEL_REVISION", models.get("onnx_revision")),
        onnx_max_seq_length=_env_int(
            "ONNX_MAX_SEQ_LENGTH", models.get("onnx_max_seq_length", 256)
        ),
        mpnet_model=mpnet_model,
        nli_model=nli_model,
        nli_enabled=_env_bool("NLI_ENABLED", False),
        lexical_weight=_env_float("LEXICAL_WEIGHT", scoring.get("lexical_weight", 0.3)),
        semantic_weight=_env_float("SEMANTIC_WEIGHT", scoring.get("semantic_weight", 0.5)),
        coverage_weight=_env_float("COVERAGE_WEIGHT", scoring.get("coverage_weight", 0.2)),
        coverage_threshold=_env_float("COVERAGE_THRESHOLD", scoring.get("coverage_threshold", 0.55)),
        classification_thresholds={
            key: float(value)
            for key, value in scoring.get("classification", {}).items()
        },
        star_thresholds=star_thresholds,
        word_ngram_range=tuple(processing.get("word_ngram_range", [1, 2])),
        char_ngram_range=tuple(processing.get("char_ngram_range", [3, 5])),
        top_terms=_env_int("TOP_TERMS", processing.get("top_terms", 10)),
        top_pairs=_env_int("TOP_PAIRS", processing.get("top_pairs", 5)),
        max_segments=_env_int("MAX_SEGMENTS", processing.get("max_segments", 1000)),
        max_text_characters=_env_int(
            "MAX_TEXT_CHARACTERS", processing.get("max_text_characters", 200000)
        ),
        max_nli_pairs=_env_int("MAX_NLI_PAIRS", processing.get("max_nli_pairs", 5)),
        low_match_limit=_env_int("LOW_MATCH_LIMIT", processing.get("low_match_limit", 50)),
        sentence_overlap_tokens=_env_int(
            "SENTENCE_OVERLAP_TOKENS", processing.get("sentence_overlap_tokens", 0)
        ),
        embedding_cache_path=_cache_path(
            "EMBEDDING_CACHE_PATH",
            runtime.get("embedding_cache_path"),
            cache_dir,
            "embeddings.sqlite3",
        ),
        model_cache_path=_cache_path(
            "MODEL_CACHE_PATH",
            runtime.get("model_cache_path"),
            cache_dir,
            "huggingface",
        ),
        default_minimum_memory_mb=_env_int(
            "DEFAULT_MINIMUM_MEMORY_MB", runtime.get("default_minimum_memory_mb", 450)
        ),
        onnx_minimum_memory_mb=_env_int(
            "ONNX_MINIMUM_MEMORY_MB", runtime.get("onnx_minimum_memory_mb", 600)
        ),
        mpnet_minimum_memory_mb=_env_int(
            "MPNET_MINIMUM_MEMORY_MB", runtime.get("mpnet_minimum_memory_mb", 1800)
        ),
        nli_minimum_memory_mb=_env_int(
            "NLI_MINIMUM_MEMORY_MB", runtime.get("nli_minimum_memory_mb", 1400)
        ),
        allowed_origins=tuple(
            origin.strip()
            for origin in os.getenv(
                "ALLOWED_ORIGINS", "https://mayaagmon-cs.github.io"
            ).split(",")
            if origin.strip()
        ),
    )
    weight_total = settings.lexical_weight + settings.semantic_weight + settings.coverage_weight
    if abs(weight_total - 1.0) > 0.001:
        raise RuntimeError("LEXICAL_WEIGHT, SEMANTIC_WEIGHT, and COVERAGE_WEIGHT must sum to 1.")
    if not 0 <= settings.coverage_threshold <= 1:
        raise RuntimeError("COVERAGE_THRESHOLD must be between 0 and 1.")
    if settings.sentence_overlap_tokens < 0:
        raise RuntimeError("SENTENCE_OVERLAP_TOKENS cannot be negative.")
    if min(
        settings.max_segments,
        settings.max_text_characters,
        settings.max_nli_pairs,
        settings.top_pairs,
        settings.onnx_max_seq_length,
    ) < 1:
        raise RuntimeError("Processing limits must be positive.")
    if settings.onnx_max_seq_length < 3:
        raise RuntimeError("ONNX_MAX_SEQ_LENGTH must be at least 3.")
    if min(
        settings.lexical_weight,
        settings.semantic_weight,
        settings.coverage_weight,
    ) < 0:
        raise RuntimeError("Scoring weights cannot be negative.")
    if settings.lexical_weight + settings.semantic_weight <= 0:
        raise RuntimeError("At least one of LEXICAL_WEIGHT or SEMANTIC_WEIGHT must be positive.")
    if len(settings.star_thresholds) != 5 or any(
        not 0 <= value <= 1 for value in settings.star_thresholds
    ) or any(
        current >= following
        for current, following in zip(settings.star_thresholds, settings.star_thresholds[1:])
    ):
        raise RuntimeError("STAR_THRESHOLDS must contain five ascending values.")
    expected_categories = (
        "unrelated",
        "partially_related",
        "same_topic_with_differences",
        "same_topic_same_claim",
    )
    if any(key not in settings.classification_thresholds for key in expected_categories):
        raise RuntimeError("Classification thresholds are missing one or more category keys.")
    category_thresholds = [
        settings.classification_thresholds[key] for key in expected_categories
    ]
    if any(not 0 <= value <= 1 for value in category_thresholds) or any(
        current >= following
        for current, following in zip(category_thresholds, category_thresholds[1:])
    ):
        raise RuntimeError("Classification thresholds must be ascending values in [0, 1].")
    return settings


settings = load_settings()
