"""Lexical and multilingual semantic text comparison."""

from __future__ import annotations

import re
import unicodedata
import heapq
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from realsource.cache import EmbeddingCache
from realsource.config import Settings, settings
from realsource.entities import compare_entities, extract_entities
from realsource.models import (
    EmbeddingBackend,
    ModelUnavailableError,
    NliBackend,
    container_memory_mb,
    minimum_memory_for_model,
)
from realsource.scoring import (
    classify_score,
    lexical_only_score,
    star_label,
    star_rating,
    weighted_score,
)


@dataclass(frozen=True)
class Segment:
    """A sentence or token-safe chunk with optional source metadata."""

    text: str
    date: str | None = None
    url: str | None = None
    post_id: str | None = None
    index: int = 1


class ComparisonInputError(ValueError):
    """Raised when supplied text or segmentation is invalid."""


class ComparisonEngine:
    """Compare two texts with lexical, semantic, and optional NLI signals."""

    def __init__(
        self,
        config: Settings = settings,
        embedding_backend: EmbeddingBackend | None = None,
        nli_backend: NliBackend | None = None,
    ) -> None:
        self.settings = config
        self.embedding_backend = embedding_backend or EmbeddingBackend(config)
        self.nli_backend = nli_backend or NliBackend(config)
        self.embedding_cache = EmbeddingCache(config.embedding_cache_path)

    @staticmethod
    def normalize_text(text: str) -> str:
        """Normalize Unicode and whitespace without stripping Hebrew or digits."""
        normalized = unicodedata.normalize("NFKC", text)
        normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
        normalized = "".join(
            character
            for character in normalized
            if character in "\n\t" or unicodedata.category(character) not in {"Cc", "Cf"}
        )
        normalized = re.sub(r"[^\S\n]+", " ", normalized)
        normalized = re.sub(r" *\n *", "\n", normalized)
        normalized = re.sub(r"\n{3,}", "\n\n", normalized)
        return normalized.strip()

    @classmethod
    def split_text(cls, text: str) -> list[Segment]:
        """Split paragraphs into sentences, preserving Hebrew sentence punctuation."""
        normalized = cls.normalize_text(text)
        paragraphs = re.split(r"\n+", normalized)
        segments: list[Segment] = []
        for paragraph in paragraphs:
            sentences = re.split(r"(?<=[.!?؟])\s+", paragraph.strip())
            for sentence in sentences:
                clean_sentence = sentence.strip()
                if clean_sentence:
                    segments.append(Segment(text=clean_sentence, index=len(segments) + 1))
        return segments

    @classmethod
    def _segments_from_input(
        cls, text: str, supplied: list[dict[str, Any]] | None
    ) -> list[Segment]:
        if supplied is None:
            return cls.split_text(text)
        segments: list[Segment] = []
        for index, value in enumerate(supplied, start=1):
            segment_text = cls.normalize_text(str(value.get("text", "")))
            if not segment_text:
                continue
            date_value = value.get("date")
            segments.extend(
                Segment(
                    text=sentence.text,
                    date=str(date_value) if date_value else None,
                    url=str(value["url"]) if value.get("url") else None,
                    post_id=str(value["post_id"]) if value.get("post_id") else None,
                    index=index,
                )
                for sentence in cls.split_text(segment_text)
            )
        return segments

    @staticmethod
    def _vectorizer(
        analyzer: str, ngram_range: tuple[int, int]
    ) -> TfidfVectorizer:
        return TfidfVectorizer(
            analyzer=analyzer,
            ngram_range=ngram_range,
            lowercase=True,
            strip_accents=None,
            sublinear_tf=True,
            token_pattern=r"(?u)\b\w\w+\b" if analyzer == "word" else None,
            dtype=np.float32,
        )

    def _lexical_similarity(self, text_a: str, text_b: str) -> tuple[float, list[dict[str, Any]]]:
        scores: list[float] = []
        shared_terms: dict[str, float] = {}
        for analyzer, ngram_range, weight in (
            ("word", self.settings.word_ngram_range, 0.65),
            ("char_wb", self.settings.char_ngram_range, 0.35),
        ):
            vectorizer = self._vectorizer(analyzer, ngram_range)
            try:
                matrix = vectorizer.fit_transform([text_a, text_b])
            except ValueError as error:
                if "empty vocabulary" in str(error).lower():
                    scores.append(0.0)
                    continue
                raise
            scores.append(float(cosine_similarity(matrix[0], matrix[1])[0, 0]))
            names = vectorizer.get_feature_names_out()
            left = matrix[0].toarray()[0]
            right = matrix[1].toarray()[0]
            for index in np.flatnonzero((left > 0) & (right > 0)):
                term = str(names[index])
                if analyzer == "char_wb":
                    continue
                shared_terms[term] = float(min(left[index], right[index]))
        lexical_score = 0.65 * scores[0] + 0.35 * scores[1]
        top_terms = [
            {"term": term, "weight": round(weight, 5)}
            for term, weight in sorted(
                shared_terms.items(), key=lambda item: (-item[1], item[0])
            )[: self.settings.top_terms]
        ]
        return lexical_score, top_terms

    def _lexical_matrix(self, segments_a: list[Segment], segments_b: list[Segment]) -> np.ndarray:
        all_texts = [segment.text for segment in segments_a + segments_b]
        if not segments_a or not segments_b:
            return np.zeros((len(segments_a), len(segments_b)), dtype=np.float32)
        component_matrices: list[np.ndarray] = []
        for analyzer, ngram_range in (
            ("word", self.settings.word_ngram_range),
            ("char_wb", self.settings.char_ngram_range),
        ):
            vectorizer = self._vectorizer(analyzer, ngram_range)
            try:
                vectors = vectorizer.fit_transform(all_texts)
                component_matrices.append(
                    cosine_similarity(
                        vectors[: len(segments_a)],
                        vectors[len(segments_a) :],
                    ).astype(np.float32)
                )
            except ValueError as error:
                if "empty vocabulary" not in str(error).lower():
                    raise
                component_matrices.append(
                    np.zeros((len(segments_a), len(segments_b)), dtype=np.float32)
                )
        return 0.65 * component_matrices[0] + 0.35 * component_matrices[1]

    def _chunk_segment(
        self, segment: Segment, tokenizer: Any, model_limit: int, prefix_tokens: int = 0
    ) -> list[Segment]:
        token_ids = tokenizer.encode(segment.text, add_special_tokens=False, truncation=False)
        special_tokens = int(tokenizer.num_special_tokens_to_add(pair=False))
        max_tokens = model_limit - special_tokens - prefix_tokens
        if max_tokens < 1:
            raise ComparisonInputError(
                f"The configured model sequence limit ({model_limit}) is too small for its tokenizer."
            )
        if len(token_ids) <= max_tokens:
            return [segment]
        chunks: list[Segment] = []
        overlap = min(self.settings.sentence_overlap_tokens, max_tokens - 1)
        step = max_tokens - overlap
        for offset in range(0, len(token_ids), step):
            chunk_ids = token_ids[offset : offset + max_tokens]
            chunk_text = tokenizer.decode(chunk_ids, skip_special_tokens=True).strip()
            if chunk_text:
                chunks.append(
                    Segment(
                        text=chunk_text,
                        date=segment.date,
                        url=segment.url,
                        post_id=segment.post_id,
                        index=segment.index,
                    )
                )
            if offset + max_tokens >= len(token_ids):
                break
        return chunks

    def _prepare_embeddings(
        self, segments: list[Segment], model_name: str
    ) -> tuple[list[Segment], np.ndarray, int]:
        model = self.embedding_backend.load_model(model_name)
        model_limit = int(model.max_seq_length)
        prefix_tokens = (
            len(model.tokenizer.encode("passage: ", add_special_tokens=False))
            if "e5" in model_name.lower()
            else 0
        )
        expanded_segments: list[Segment] = []
        chunked_source_segments: set[tuple[str | None, int]] = set()
        for segment in segments:
            chunks = self._chunk_segment(
                segment, model.tokenizer, model_limit, prefix_tokens
            )
            if len(chunks) > 1:
                chunked_source_segments.add((segment.post_id, segment.index))
            expanded_segments.extend(chunks)
        if len(expanded_segments) > self.settings.max_segments:
            raise ComparisonInputError(
                f"Text expands to more than {self.settings.max_segments} model-safe segments. "
                "Reduce the text or increase MAX_SEGMENTS on a larger instance."
            )
        texts = [segment.text for segment in expanded_segments]
        cached = self.embedding_cache.get_many(model_name, texts)
        missing_indices = [index for index in range(len(texts)) if index not in cached]
        if missing_indices:
            missing_texts = [texts[index] for index in missing_indices]
            vectors, _ = self.embedding_backend.encode(missing_texts, model_name)
            self.embedding_cache.put_many(model_name, missing_texts, list(vectors))
            cached.update(
                {index: vectors[position] for position, index in enumerate(missing_indices)}
            )
        embeddings = (
            np.stack([cached[index] for index in range(len(texts))]).astype(np.float32)
            if texts
            else np.empty((0, 0), dtype=np.float32)
        )
        return expanded_segments, embeddings, len(chunked_source_segments)

    @staticmethod
    def _date_groups(segments: list[Segment]) -> dict[str | None, list[int]]:
        groups: dict[str | None, list[int]] = {}
        for index, segment in enumerate(segments):
            groups.setdefault(segment.date, []).append(index)
        return groups

    def compare(
        self,
        text_a: str,
        text_b: str,
        segments_a_input: list[dict[str, Any]] | None = None,
        segments_b_input: list[dict[str, Any]] | None = None,
        check_contradictions: bool = False,
        embedding_model: str | None = None,
    ) -> dict[str, Any]:
        """Compare two texts and return a camelCase report for the web client."""
        normalized_a = self.normalize_text(text_a)
        normalized_b = self.normalize_text(text_b)
        if not normalized_a or not normalized_b:
            raise ComparisonInputError("Both input texts must contain readable text.")
        if (
            len(normalized_a) > self.settings.max_text_characters
            or len(normalized_b) > self.settings.max_text_characters
        ):
            raise ComparisonInputError(
                f"Each text must be at most {self.settings.max_text_characters:,} characters."
            )
        model_name = embedding_model or self.settings.embedding_model
        allowed_models = {
            self.settings.embedding_model,
            self.settings.onnx_model,
            self.settings.mpnet_model,
        }
        if model_name not in allowed_models:
            raise ComparisonInputError("The requested embedding model is not configured.")

        segments_a = self._segments_from_input(normalized_a, segments_a_input)
        segments_b = self._segments_from_input(normalized_b, segments_b_input)
        if not segments_a or not segments_b:
            raise ComparisonInputError("Both texts must contain at least one comparable segment.")
        if len(segments_a) + len(segments_b) > self.settings.max_segments:
            raise ComparisonInputError(
                f"Comparison has more than {self.settings.max_segments} segments. "
                "Reduce the text or increase MAX_SEGMENTS on a larger instance."
            )

        lexical_score, shared_terms = self._lexical_similarity(normalized_a, normalized_b)
        semantic_enabled = container_memory_mb() >= minimum_memory_for_model(
            model_name, self.settings
        )
        runtime_warning = None
        if semantic_enabled:
            expanded_a, embedding_a, chunked_a = self._prepare_embeddings(
                segments_a, model_name
            )
            expanded_b, embedding_b, chunked_b = self._prepare_embeddings(
                segments_b, model_name
            )
        else:
            expanded_a, expanded_b = segments_a, segments_b
            embedding_a = np.empty((0, 0), dtype=np.float32)
            embedding_b = np.empty((0, 0), dtype=np.float32)
            chunked_a = chunked_b = 0
            available_memory = container_memory_mb()
            required_memory = minimum_memory_for_model(model_name, self.settings)
            runtime_warning = (
                f"הדמיון הסמנטי לא הופעל: לשירות זמינים {available_memory} MB, "
                f"ונדרשים לפחות {required_memory} MB למודל. הדוח מבוסס על השוואה "
                "מילולית בלבד; אין להתייחס אליו כאל השוואה סמנטית."
            )
        if len(expanded_a) + len(expanded_b) > self.settings.max_segments:
            raise ComparisonInputError(
                f"Chunking creates more than {self.settings.max_segments} total segments. "
                "Reduce the text or increase MAX_SEGMENTS on a larger instance."
            )
        lexical_matrix = self._lexical_matrix(expanded_a, expanded_b)
        chunked_segment_count = chunked_a + chunked_b
        semantic_matrix = (
            np.clip(embedding_a @ embedding_b.T, 0.0, 1.0)
            if embedding_a.size and embedding_b.size
            else np.zeros((len(expanded_a), len(expanded_b)), dtype=np.float32)
        )

        groups_a = self._date_groups(expanded_a)
        groups_b = self._date_groups(expanded_b)
        best_for_a: list[tuple[int | None, float]] = [(None, 0.0)] * len(expanded_a)
        best_for_b: list[tuple[int | None, float]] = [(None, 0.0)] * len(expanded_b)
        best_semantic_for_a = [0.0] * len(expanded_a)
        best_semantic_for_b = [0.0] * len(expanded_b)
        top_pair_heap: list[tuple[float, int, int, dict[str, Any]]] = []

        all_dates = sorted(set(groups_a) | set(groups_b), key=lambda value: value or "")
        for date in all_dates:
            indices_a = groups_a.get(date, [])
            indices_b = groups_b.get(date, [])
            if not indices_a or not indices_b:
                continue
            for index_a in indices_a:
                for index_b in indices_b:
                    lexical = float(lexical_matrix[index_a, index_b])
                    semantic = float(semantic_matrix[index_a, index_b])
                    pair_score = (
                        (
                            self.settings.lexical_weight * lexical
                            + self.settings.semantic_weight * semantic
                        )
                        / (self.settings.lexical_weight + self.settings.semantic_weight)
                        if semantic_enabled
                        else lexical
                    )
                    pair = {
                        "date": date,
                        "source": self._segment_dict(expanded_a[index_a]),
                        "reference": self._segment_dict(expanded_b[index_b]),
                        "lexicalScore": round(lexical * 100, 1),
                        "semanticScore": (
                            round(semantic * 100, 1) if semantic_enabled else None
                        ),
                        "score": round(pair_score * 100, 1),
                        "_rawScore": pair_score,
                    }
                    heap_item = (pair_score, index_a, index_b, pair)
                    if len(top_pair_heap) < self.settings.top_pairs:
                        heapq.heappush(top_pair_heap, heap_item)
                    elif pair_score > top_pair_heap[0][0]:
                        heapq.heapreplace(top_pair_heap, heap_item)
                    if pair_score > best_for_a[index_a][1]:
                        best_for_a[index_a] = (index_b, pair_score)
                        best_semantic_for_a[index_a] = semantic
                    if pair_score > best_for_b[index_b][1]:
                        best_for_b[index_b] = (index_a, pair_score)
                        best_semantic_for_b[index_b] = semantic

        best_scores = [score for _, score in best_for_a + best_for_b]
        coverage = (
            sum(score >= self.settings.coverage_threshold for score in best_scores)
            / len(best_scores)
            if best_scores
            else 0.0
        )
        semantic_scores = best_semantic_for_a + best_semantic_for_b
        semantic_score = (
            float(np.mean(semantic_scores)) if semantic_scores else 0.0
        ) if semantic_enabled else None
        score = (
            weighted_score(
                lexical_score,
                semantic_score or 0.0,
                coverage,
                self.settings,
            )
            if semantic_enabled
            else lexical_only_score(lexical_score, coverage, self.settings)
        )
        entities_a = extract_entities(normalized_a)
        entities_b = extract_entities(normalized_b)
        entity_differences = compare_entities(entities_a, entities_b)
        has_entity_differences = any(
            difference["only_in_a"] or difference["only_in_b"]
            for difference in entity_differences.values()
        )
        category = classify_score(score, self.settings, has_entity_differences)
        top_pairs = [
            item[3]
            for item in sorted(top_pair_heap, key=lambda item: (-item[0], item[1], item[2]))
        ]
        for pair in top_pairs:
            pair.pop("_rawScore", None)
        nli_results = self._run_nli(top_pairs, check_contradictions)

        low_match_a = self._unmatched_segments(expanded_a, best_for_a)
        low_match_b = self._unmatched_segments(expanded_b, best_for_b)
        stars = star_rating(score, self.settings.star_thresholds)
        return {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "score": round(score * 100, 1),
            "stars": stars,
            "starLabel": star_label(stars),
            "comparisonMode": (
                "semantic_and_lexical" if semantic_enabled else "lexical_only"
            ),
            "runtimeWarning": runtime_warning,
            "category": category,
            "lexicalSimilarity": round(lexical_score * 100, 1),
            "semanticSimilarity": (
                round(semantic_score * 100, 1) if semantic_score is not None else None
            ),
            "coverage": round(coverage * 100, 1),
            "coverageThreshold": self.settings.coverage_threshold,
            "sharedTerms": shared_terms,
            "topPairs": top_pairs,
            "unmatchedSource": low_match_a[: self.settings.low_match_limit],
            "unmatchedReference": low_match_b[: self.settings.low_match_limit],
            "sourceSegmentCount": len(expanded_a),
            "referenceSegmentCount": len(expanded_b),
            "chunkedSegmentCount": chunked_segment_count,
            "chunkingWarning": (
                f"{chunked_segment_count} long segment(s) were split into overlapping "
                "model-safe chunks before comparison."
                if chunked_segment_count
                else None
            ),
            "entityDifferences": entity_differences,
            "nliEnabled": check_contradictions,
            "nliResults": nli_results,
            "disclaimer": (
                (
                    "הציון משלב דמיון מילולי (TF-IDF) ודמיון סמנטי ממודל רב־לשוני מקומי, "
                    "אך אינו בדיקת אמת. דמיון גבוה אינו מוכיח הסכמה או הכלה; שני טקסטים "
                    "יכולים להיות דומים בנושא ואף לסתור זה את זה. חילוץ שמות וישויות הוא היוריסטי."
                    if semantic_enabled
                    else
                    "ההשוואה מבוססת על דמיון מילולי בלבד ואינה מנתחת משמעות, "
                    "הסכמה או סתירה. דמיון מילולי גבוה אינו מוכיח שהטענות זהות או נכונות. "
                    "חילוץ שמות וישויות הוא היוריסטי."
                )
            ),
        }

    @staticmethod
    def _segment_dict(segment: Segment) -> dict[str, Any]:
        return {
            "date": segment.date,
            "text": segment.text,
            "url": segment.url,
            "postId": segment.post_id,
            "index": segment.index,
        }

    def _unmatched_segments(
        self,
        segments: list[Segment],
        best_matches: list[tuple[int | None, float]],
    ) -> list[dict[str, Any]]:
        unmatched = []
        for segment, (match_index, score) in zip(segments, best_matches):
            if score < self.settings.coverage_threshold:
                unmatched.append(
                    {
                        **self._segment_dict(segment),
                        "bestScore": round(score * 100, 1),
                        "reason": (
                            "No same-date segment exists on the other side."
                            if match_index is None
                            else "Best match is below the configured coverage threshold."
                        ),
                    }
                )
        return unmatched

    def _run_nli(
        self, top_pairs: list[dict[str, Any]], enabled: bool
    ) -> list[dict[str, Any]]:
        if not enabled:
            return []
        if not self.settings.nli_enabled:
            raise ModelUnavailableError(
                "NLI is disabled on this service. Enable NLI_ENABLED and use an instance "
                f"with at least {self.settings.nli_minimum_memory_mb} MB RAM."
            )
        selected = top_pairs[: self.settings.max_nli_pairs]
        classifications = self.nli_backend.classify(
            [(pair["source"]["text"], pair["reference"]["text"]) for pair in selected]
        )
        return [
            {
                "date": pair["date"],
                "score": pair["score"],
                "label": label,
                "chunked": chunked,
            }
            for pair, (label, chunked) in zip(selected, classifications)
        ]


def compare_texts(
    text_a: str,
    text_b: str,
    segments_a: list[dict[str, Any]] | None = None,
    segments_b: list[dict[str, Any]] | None = None,
    check_contradictions: bool = False,
    embedding_model: str | None = None,
) -> dict[str, Any]:
    """Convenience entry point using the process-level default configuration."""
    return ComparisonEngine().compare(
        text_a,
        text_b,
        segments_a,
        segments_b,
        check_contradictions,
        embedding_model,
    )
