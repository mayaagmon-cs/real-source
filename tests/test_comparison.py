from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from realsource.cache import EmbeddingCache
from realsource.config import settings
from realsource.engine import ComparisonEngine, Segment
from realsource.entities import compare_entities, extract_entities
from realsource.models import (
    EmbeddingBackend,
    ModelUnavailableError,
    NliBackend,
    OnnxEmbeddingModel,
    OnnxTokenizer,
)
from realsource.scoring import (
    CATEGORY_LABELS,
    classify_score,
    lexical_only_score,
    star_label,
    star_rating,
    weighted_score,
)


class FakeTokenizer:
    def num_special_tokens_to_add(self, pair: bool = False) -> int:
        return 2

    def encode(
        self, text: str, add_special_tokens: bool = False, truncation: bool = False
    ) -> list[int]:
        return list(range(len(text.split())))

    def decode(self, token_ids: list[int], skip_special_tokens: bool = True) -> str:
        return " ".join(f"מילה{token_id}" for token_id in token_ids)


class FakeModel:
    max_seq_length = 8
    tokenizer = FakeTokenizer()


class FakeEmbeddingBackend:
    def __init__(self) -> None:
        self.model = FakeModel()
        self.encode_calls = 0

    def load_model(self, model_name: str) -> FakeModel:
        return self.model

    def encode(self, texts: list[str], model_name: str) -> tuple[np.ndarray, Any]:
        self.encode_calls += 1
        vectors = []
        for text in texts:
            length = len(text)
            vector = np.array([length % 11 + 1, len(text.split()) + 1, 1], dtype=np.float32)
            vector /= np.linalg.norm(vector)
            vectors.append(vector)
        return np.stack(vectors), self.model


class FakeNliBackend:
    def classify(self, pairs: list[tuple[str, str]]) -> list[tuple[str, bool]]:
        return [("ניטרלי", False) for _ in pairs]


class FakeOnnxInput:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeOnnxTokenizer:
    def __call__(self, texts: list[str], **kwargs: Any) -> dict[str, np.ndarray]:
        return {
            "input_ids": np.array([[1, 2, 0], [1, 0, 0]], dtype=np.int64),
            "attention_mask": np.array([[1, 1, 0], [1, 0, 0]], dtype=np.int64),
        }


class FakeOnnxSession:
    def get_inputs(self) -> list[FakeOnnxInput]:
        return [FakeOnnxInput("input_ids"), FakeOnnxInput("attention_mask")]

    def run(
        self, output_names: None, inputs: dict[str, np.ndarray]
    ) -> list[np.ndarray]:
        return [
            np.array(
                [
                    [[1, 0], [0, 1], [9, 9]],
                    [[0, 2], [9, 9], [9, 9]],
                ],
                dtype=np.float32,
            )
        ]


class FakeTokenizersEncoding:
    def __init__(self, ids: list[int]) -> None:
        self.ids = ids
        self.attention_mask = [1] * len(ids)
        self.type_ids = [0] * len(ids)


class FakeTokenizersBackend:
    def encode(self, text: str, **kwargs: Any) -> FakeTokenizersEncoding:
        return FakeTokenizersEncoding([1, 2] if kwargs.get("add_special_tokens") else [1])

    def encode_batch(
        self, texts: list[str], **kwargs: Any
    ) -> list[FakeTokenizersEncoding]:
        return [
            FakeTokenizersEncoding([1, 2] if text else [1])
            for text in texts
        ]

    def decode(self, token_ids: list[int], **kwargs: Any) -> str:
        return "decoded"


def build_engine(cache_path: Path) -> tuple[ComparisonEngine, FakeEmbeddingBackend]:
    config = replace(
        settings,
        embedding_cache_path=cache_path,
        max_segments=100,
        sentence_overlap_tokens=2,
    )
    backend = FakeEmbeddingBackend()
    return ComparisonEngine(config, backend, FakeNliBackend()), backend


def test_normalization_and_hebrew_sentence_segmentation() -> None:
    normalized = ComparisonEngine.normalize_text("  שלום\r\n\r\nעולם\u200f  ")
    segments = ComparisonEngine.split_text("הודעה ראשונה. הודעה שנייה؟\nפסקה שלישית")
    assert normalized == "שלום\n\nעולם"
    assert [segment.text for segment in segments] == [
        "הודעה ראשונה.",
        "הודעה שנייה؟",
        "פסקה שלישית",
    ]


def test_comparison_returns_semantic_alignment_and_caches_embeddings(tmp_path: Path) -> None:
    engine, backend = build_engine(tmp_path / "embeddings.sqlite3")
    first = engine.compare(
        "הצעה אושרה 12 קולות.",
        "הצעה אושרה 12 קולות.",
        [{"text": "הצעה אושרה 12 קולות.", "date": "2026-12-01"}],
        [{"text": "הצעה אושרה 12 קולות.", "date": "2026-12-01"}],
    )
    first_call_count = backend.encode_calls
    second = engine.compare(
        "הצעה אושרה 12 קולות.",
        "הצעה אושרה 12 קולות.",
        [{"text": "הצעה אושרה 12 קולות.", "date": "2026-12-01"}],
        [{"text": "הצעה אושרה 12 קולות.", "date": "2026-12-01"}],
    )

    assert first["score"] > 0
    assert first["sourceSegmentCount"] == first["referenceSegmentCount"] == 1
    assert first["topPairs"][0]["date"] == "2026-12-01"
    assert first["topPairs"][0]["semanticScore"] > 0
    assert backend.encode_calls == first_call_count
    assert second["score"] == first["score"]


def test_long_segments_are_chunked_without_truncation(tmp_path: Path) -> None:
    engine, _ = build_engine(tmp_path / "embeddings.sqlite3")
    text = " ".join(f"מילה{index}" for index in range(20))
    expanded, embeddings, chunked_count = engine._prepare_embeddings(
        [Segment(text=text, date="2026-12-01")],
        settings.embedding_model,
    )

    assert chunked_count == 1
    assert len(expanded) > 1
    assert embeddings.shape[0] == len(expanded)
    assert all(segment.date == "2026-12-01" for segment in expanded)


def test_nli_inputs_are_split_to_fit_pair_sequence_limit() -> None:
    tokenizer = FakeTokenizer()
    chunks = NliBackend._token_safe_chunks(
        " ".join(f"מילה{index}" for index in range(13)),
        tokenizer,
        token_budget=4,
    )

    assert len(chunks) == 4
    assert all(len(tokenizer.encode(chunk)) <= 4 for chunk in chunks)


def test_nli_chunk_alignment_avoids_cartesian_pair_growth() -> None:
    pairs = NliBackend._align_chunks(
        ["a0", "a1", "a2", "a3"],
        ["b0", "b1"],
    )

    assert pairs == [("a0", "b0"), ("a1", "b0"), ("a2", "b1"), ("a3", "b1")]


def test_onnx_embeddings_mask_padding_and_normalize() -> None:
    model = OnnxEmbeddingModel(
        tokenizer=FakeOnnxTokenizer(),
        session=FakeOnnxSession(),
        max_seq_length=3,
    )

    embeddings = EmbeddingBackend._encode_onnx(model, ["first", "second"])

    np.testing.assert_allclose(embeddings[0], [2**-0.5, 2**-0.5])
    np.testing.assert_allclose(embeddings[1], [0, 1])


def test_onnx_embedding_limit_rejects_truncation() -> None:
    model = OnnxEmbeddingModel(
        tokenizer=FakeOnnxTokenizer(),
        session=FakeOnnxSession(),
        max_seq_length=2,
    )

    with pytest.raises(ModelUnavailableError, match="not truncated"):
        EmbeddingBackend._encode_onnx(model, ["first", "second"])


def test_onnx_tokenizer_pads_fast_tokenizer_batches() -> None:
    tokenizer = OnnxTokenizer(FakeTokenizersBackend(), pad_token_id=0)

    encoded = tokenizer(
        ["first", ""],
        add_special_tokens=True,
        padding=True,
        truncation=False,
        return_tensors="np",
    )

    np.testing.assert_array_equal(encoded["input_ids"], [[1, 2], [1, 0]])
    np.testing.assert_array_equal(encoded["attention_mask"], [[1, 1], [1, 0]])
    assert tokenizer.num_special_tokens_to_add() == 2
    assert tokenizer.encode("first") == [1]


def test_onnx_encode_batches_segments_to_limit_peak_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = OnnxEmbeddingModel(
        tokenizer=FakeOnnxTokenizer(),
        session=FakeOnnxSession(),
        max_seq_length=3,
    )
    backend = EmbeddingBackend(settings)
    batch_sizes: list[int] = []

    def fake_encode_onnx(
        _model: OnnxEmbeddingModel, texts: list[str]
    ) -> np.ndarray:
        batch_sizes.append(len(texts))
        return np.ones((len(texts), 2), dtype=np.float32)

    monkeypatch.setattr(backend, "_load_model", lambda _model_name: model)
    monkeypatch.setattr(backend, "_encode_onnx", fake_encode_onnx)

    vectors, loaded_model = backend.encode(
        [f"segment {index}" for index in range(9)],
        "Xenova/multilingual-e5-small",
    )

    assert batch_sizes == [4, 4, 1]
    assert vectors.shape == (9, 2)
    assert loaded_model is model


def test_low_memory_uses_lexical_only_comparison(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = replace(
        settings,
        embedding_cache_path=tmp_path / "embeddings.sqlite3",
        onnx_minimum_memory_mb=600,
    )
    backend = FakeEmbeddingBackend()
    engine = ComparisonEngine(config, backend, FakeNliBackend())
    monkeypatch.setattr("realsource.engine.container_memory_mb", lambda: 512)

    report = engine.compare(
        "הצעה אושרה ברוב של 12 קולות.",
        "ההצעה התקבלה עם 12 קולות בעד.",
    )

    assert backend.encode_calls == 0
    assert report["comparisonMode"] == "lexical_only"
    assert report["semanticSimilarity"] is None
    assert report["runtimeWarning"]
    assert report["topPairs"][0]["semanticScore"] is None


def test_star_score_and_category_mapping() -> None:
    config = replace(settings, lexical_weight=0.3, semantic_weight=0.5, coverage_weight=0.2)
    thresholds = (0.1, 0.2, 0.3, 0.5, 1.0)
    assert star_rating(0.05, thresholds) == 1
    assert star_rating(0.1, thresholds) == 1
    assert star_rating(0.11, thresholds) == 2
    assert star_rating(0.2, thresholds) == 2
    assert star_rating(0.21, thresholds) == 3
    assert star_rating(0.3, thresholds) == 3
    assert star_rating(0.31, thresholds) == 4
    assert star_rating(0.5, thresholds) == 4
    assert star_rating(0.51, thresholds) == 5
    assert star_rating(1.0, thresholds) == 5
    assert star_label(3) == "מעל 20% ועד 30%"
    assert weighted_score(1, 0.5, 0, config) == 0.55
    assert lexical_only_score(1, 0, config) == 0.6
    assert classify_score(0.9, config, False) == CATEGORY_LABELS["same_topic_same_claim"]
    assert (
        classify_score(0.9, config, True)
        == CATEGORY_LABELS["same_topic_with_differences"]
    )
    assert classify_score(0.1, config, False) == CATEGORY_LABELS["unrelated"]
    assert classify_score(0.3, config, False) == CATEGORY_LABELS["partially_related"]
    assert (
        classify_score(0.5, config, True)
        == CATEGORY_LABELS["same_topic_with_differences"]
    )


def test_entity_extraction_and_differences() -> None:
    entities_a = extract_entities("ראש הממשלה בנימין נתניהו הציג 12 הצעות ביום 3.12.2026.")
    entities_b = extract_entities("ראש הממשלה בנימין נתניהו הציג 15 הצעות ביום 3.12.2026.")
    differences = compare_entities(entities_a, entities_b)

    assert "12" in differences["numbers"]["only_in_a"]
    assert "15" in differences["numbers"]["only_in_b"]
    assert differences["dates"]["only_in_a"] == []
    assert "בנימין נתניהו" in entities_a["names"]


def test_embedding_cache_persists_vectors(tmp_path: Path) -> None:
    path = tmp_path / "embeddings.sqlite3"
    cache = EmbeddingCache(path)
    cache.put_many("model", ["טקסט"], [np.array([0.25, 0.75], dtype=np.float32)])
    restored = EmbeddingCache(path).get_many("model", ["טקסט"])

    np.testing.assert_allclose(restored[0], np.array([0.25, 0.75], dtype=np.float32))
