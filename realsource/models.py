"""Lazy CPU model loading with container-memory guards."""

from __future__ import annotations

import json
import os
import threading
from collections import Counter
from dataclasses import dataclass
from typing import Any

from huggingface_hub.errors import HfHubHTTPError
import numpy as np
import psutil

from realsource.config import Settings


class ModelUnavailableError(RuntimeError):
    """Raised when a configured model cannot safely be loaded or used."""


@dataclass(frozen=True)
class OnnxEmbeddingModel:
    """Quantized ONNX encoder and tokenizer used by the comparison engine."""

    tokenizer: Any
    session: Any
    max_seq_length: int


@dataclass(frozen=True)
class OnnxTokenizer:
    """Fast tokenizer wrapper that avoids importing the Transformers stack."""

    tokenizer: Any
    pad_token_id: int

    def encode(
        self,
        text: str,
        add_special_tokens: bool = False,
        truncation: bool = False,
    ) -> list[int]:
        if truncation:
            raise ValueError("ONNX tokenization does not allow silent truncation.")
        return self.tokenizer.encode(
            text, add_special_tokens=add_special_tokens
        ).ids

    def decode(self, token_ids: list[int], skip_special_tokens: bool = True) -> str:
        return self.tokenizer.decode(
            token_ids, skip_special_tokens=skip_special_tokens
        )

    def num_special_tokens_to_add(self, pair: bool = False) -> int:
        encoding = self.tokenizer.encode(
            "", pair="" if pair else None, add_special_tokens=True
        )
        return len(encoding.ids)

    def __call__(
        self,
        texts: list[str],
        add_special_tokens: bool = True,
        padding: bool = True,
        truncation: bool = False,
        return_tensors: str = "np",
    ) -> dict[str, np.ndarray]:
        if truncation:
            raise ValueError("ONNX tokenization does not allow silent truncation.")
        if not padding or return_tensors != "np":
            raise ValueError("ONNX tokenization requires padded NumPy batches.")
        encodings = self.tokenizer.encode_batch(
            texts, add_special_tokens=add_special_tokens
        )
        max_length = max((len(encoding.ids) for encoding in encodings), default=0)
        input_ids = np.full(
            (len(encodings), max_length), self.pad_token_id, dtype=np.int64
        )
        attention_mask = np.zeros((len(encodings), max_length), dtype=np.int64)
        token_type_ids = np.zeros((len(encodings), max_length), dtype=np.int64)
        for index, encoding in enumerate(encodings):
            length = len(encoding.ids)
            input_ids[index, :length] = encoding.ids
            attention_mask[index, :length] = encoding.attention_mask
            token_type_ids[index, :length] = encoding.type_ids
        return {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "token_type_ids": token_type_ids,
        }


def container_memory_mb() -> int:
    """Read the container memory limit, falling back to system memory."""
    for path in (
        "/sys/fs/cgroup/memory.max",
        "/sys/fs/cgroup/memory/memory.limit_in_bytes",
    ):
        try:
            with open(path, encoding="utf-8") as memory_file:
                value = memory_file.read().strip()
            if value != "max":
                limit = int(value)
                if limit < 1 << 60:
                    return limit // (1024 * 1024)
        except (OSError, ValueError):
            continue
    return int(psutil.virtual_memory().total // (1024 * 1024))


def minimum_memory_for_model(model_name: str, settings: Settings) -> int:
    lowered_name = model_name.lower()
    if model_name == settings.onnx_model:
        return settings.onnx_minimum_memory_mb
    if "mpnet" in lowered_name or "large" in lowered_name or "xlm-roberta" in lowered_name:
        return settings.mpnet_minimum_memory_mb
    if "e5-small" in lowered_name or "minilm-l12" in lowered_name or "distiluse" in lowered_name:
        return settings.mpnet_minimum_memory_mb
    return settings.default_minimum_memory_mb


def ensure_memory(model_name: str, minimum_mb: int) -> None:
    available_mb = container_memory_mb()
    if available_mb < minimum_mb:
        raise ModelUnavailableError(
            f"The configured model '{model_name}' needs approximately {minimum_mb} MB "
            f"of RAM; this service has a {available_mb} MB limit. Choose a smaller model "
            "or upgrade the Render instance."
        )


class EmbeddingBackend:
    """Load the selected ONNX or Sentence-Transformers encoder on demand."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model: Any | None = None
        self._model_name: str | None = None
        self._lock = threading.Lock()

    def _load_model(self, model_name: str) -> Any:
        if self._model is not None and self._model_name == model_name:
            return self._model
        with self._lock:
            if self._model is not None and self._model_name == model_name:
                return self._model
            ensure_memory(model_name, minimum_memory_for_model(model_name, self.settings))
            os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
            os.environ.setdefault("OMP_NUM_THREADS", "1")
            os.environ.setdefault("MKL_NUM_THREADS", "1")
            try:
                if model_name == self.settings.onnx_model:
                    model = self._load_onnx_model(model_name)
                else:
                    from sentence_transformers import SentenceTransformer

                    model = SentenceTransformer(
                        model_name,
                        device="cpu",
                        cache_folder=str(self.settings.model_cache_path),
                    )
                    model.max_seq_length = min(int(model.max_seq_length), 256)
            except (ImportError, HfHubHTTPError, OSError, RuntimeError, ValueError) as error:
                raise ModelUnavailableError(
                    f"Could not load embedding model '{model_name}': {error}. "
                    "Check the model name, network access, and available memory."
                ) from error
            self._model = model
            self._model_name = model_name
            return model

    def _load_onnx_model(self, model_name: str) -> OnnxEmbeddingModel:
        """Load the quantized ONNX model without importing Transformers or PyTorch."""
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        model_path = hf_hub_download(
            repo_id=model_name,
            filename=self.settings.onnx_model_file,
            cache_dir=str(self.settings.model_cache_path),
            revision=self.settings.onnx_revision,
        )
        tokenizer_path = hf_hub_download(
            repo_id=model_name,
            filename="tokenizer.json",
            cache_dir=str(self.settings.model_cache_path),
            revision=self.settings.onnx_revision,
        )
        config_path = hf_hub_download(
            repo_id=model_name,
            filename="config.json",
            cache_dir=str(self.settings.model_cache_path),
            revision=self.settings.onnx_revision,
        )
        with open(config_path, encoding="utf-8") as config_file:
            model_config = json.load(config_file)
        pad_token_id = model_config.get("pad_token_id")
        if not isinstance(pad_token_id, int):
            raise ModelUnavailableError(
                f"ONNX model '{model_name}' must define an integer pad_token_id."
            )
        tokenizer = OnnxTokenizer(
            Tokenizer.from_file(tokenizer_path),
            pad_token_id,
        )
        session_options = ort.SessionOptions()
        session_options.intra_op_num_threads = 1
        session_options.inter_op_num_threads = 1
        session_options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        session_options.enable_mem_pattern = False
        session_options.enable_cpu_mem_arena = False
        session_options.graph_optimization_level = (
            ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        )
        session = ort.InferenceSession(
            model_path,
            sess_options=session_options,
            providers=["CPUExecutionProvider"],
        )
        return OnnxEmbeddingModel(
            tokenizer=tokenizer,
            session=session,
            max_seq_length=self.settings.onnx_max_seq_length,
        )

    def load_model(self, model_name: str) -> Any:
        """Return the configured model after lazy loading and memory checks."""
        return self._load_model(model_name)

    def encode(self, texts: list[str], model_name: str) -> tuple[np.ndarray, Any]:
        model = self._load_model(model_name)
        if not texts:
            return np.empty((0, 0), dtype=np.float32), model
        prefixes = ["passage: " if "e5" in model_name.lower() else "" for _ in texts]
        try:
            model_texts = [prefix + text for prefix, text in zip(prefixes, texts)]
            if isinstance(model, OnnxEmbeddingModel):
                batch_size = 4
                embeddings = np.concatenate(
                    [
                        self._encode_onnx(model, model_texts[offset : offset + batch_size])
                        for offset in range(0, len(model_texts), batch_size)
                    ],
                    axis=0,
                )
            else:
                embeddings = model.encode(
                    model_texts,
                    batch_size=8,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                    normalize_embeddings=True,
                )
        except (HfHubHTTPError, RuntimeError, ValueError, OSError) as error:
            raise ModelUnavailableError(
                f"Embedding inference failed for '{model_name}': {error}. "
                "The model may exceed this service's memory limit."
            ) from error
        return np.asarray(embeddings, dtype=np.float32), model

    @staticmethod
    def _encode_onnx(
        model: OnnxEmbeddingModel, texts: list[str]
    ) -> np.ndarray:
        encoded = model.tokenizer(
            texts,
            add_special_tokens=True,
            padding=True,
            truncation=False,
            return_tensors="np",
        )
        inputs: dict[str, np.ndarray] = {}
        for input_info in model.session.get_inputs():
            name = input_info.name
            if name == "token_type_ids" and name not in encoded:
                encoded[name] = np.zeros_like(encoded["input_ids"])
            if name not in encoded:
                raise ModelUnavailableError(
                    f"ONNX model expects unsupported tokenizer input '{name}'."
                )
            inputs[name] = np.asarray(encoded[name], dtype=np.int64)
        input_ids = inputs.get("input_ids")
        attention_mask = inputs.get("attention_mask")
        if input_ids is None or attention_mask is None:
            raise ModelUnavailableError(
                "ONNX model must accept input_ids and attention_mask."
            )
        if input_ids.shape[1] > model.max_seq_length:
            raise ModelUnavailableError(
                "Tokenization exceeded the configured model input limit; text was not truncated."
            )
        outputs = model.session.run(None, inputs)
        if not outputs or outputs[0].ndim != 3:
            raise ModelUnavailableError(
                "ONNX model returned an invalid token-embedding output."
            )
        token_embeddings = np.asarray(outputs[0], dtype=np.float32)
        mask = attention_mask.astype(np.float32)[..., np.newaxis]
        pooled = (token_embeddings * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1.0, None)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        return pooled / np.clip(norms, 1e-12, None)


class NliBackend:
    """Load and run a multilingual NLI cross-encoder on selected segment pairs."""

    max_length = 256

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model: Any | None = None
        self._lock = threading.Lock()

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            ensure_memory(self.settings.nli_model, self.settings.nli_minimum_memory_mb)
            try:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(
                    self.settings.nli_model,
                    device="cpu",
                    max_length=self.max_length,
                    model_kwargs={"cache_dir": str(self.settings.model_cache_path)},
                )
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                raise ModelUnavailableError(
                    f"Could not load NLI model '{self.settings.nli_model}': {error}. "
                    "NLI may require a larger instance or a different configured model."
                ) from error
        return self._model

    def classify(self, pairs: list[tuple[str, str]]) -> list[tuple[str, bool]]:
        if not pairs:
            return []
        model = self._load_model()
        tokenizer = model.tokenizer
        token_budget = (
            self.max_length - int(tokenizer.num_special_tokens_to_add(pair=True))
        ) // 2
        if token_budget < 1:
            raise ModelUnavailableError("The configured NLI tokenizer has no usable input length.")

        model_pairs: list[tuple[str, str]] = []
        pair_groups: list[list[int]] = [[] for _ in pairs]
        for owner, (premise, hypothesis) in enumerate(pairs):
            premise_chunks = self._token_safe_chunks(premise, tokenizer, token_budget)
            hypothesis_chunks = self._token_safe_chunks(hypothesis, tokenizer, token_budget)
            for premise_chunk, hypothesis_chunk in self._align_chunks(
                premise_chunks, hypothesis_chunks
            ):
                pair_groups[owner].append(len(model_pairs))
                model_pairs.append((premise_chunk, hypothesis_chunk))
        try:
            predictions = np.asarray(model.predict(model_pairs, show_progress_bar=False))
            if predictions.ndim == 0:
                predictions = predictions.reshape(1)
            labels_by_id = getattr(model.model.config, "id2label", {})
        except (RuntimeError, ValueError, OSError) as error:
            raise ModelUnavailableError(
                f"NLI inference failed: {error}. The configured NLI model may exceed "
                "the service memory limit."
            ) from error

        results: list[tuple[str, bool]] = []
        for indices in pair_groups:
            group_predictions = predictions[indices]
            if group_predictions.ndim == 1:
                class_index = Counter(int(value) for value in group_predictions).most_common(1)[0][0]
            else:
                class_index = int(np.argmax(np.mean(group_predictions, axis=0)))
            label = str(labels_by_id.get(class_index, labels_by_id.get(str(class_index), ""))).lower()
            if "contradict" in label:
                results.append(("סתירה", len(indices) > 1))
            elif "entail" in label:
                results.append(("הכלה", len(indices) > 1))
            elif "neutral" in label:
                results.append(("ניטרלי", len(indices) > 1))
            else:
                raise ModelUnavailableError(
                    f"NLI model '{self.settings.nli_model}' returned an unrecognized "
                    f"class label for class index {class_index}: {label or 'missing label'}."
                )
        return results

    @staticmethod
    def _align_chunks(
        chunks_a: list[str], chunks_b: list[str]
    ) -> list[tuple[str, str]]:
        pair_count = max(len(chunks_a), len(chunks_b))
        return [
            (
                chunks_a[min(index * len(chunks_a) // pair_count, len(chunks_a) - 1)],
                chunks_b[min(index * len(chunks_b) // pair_count, len(chunks_b) - 1)],
            )
            for index in range(pair_count)
        ]

    @staticmethod
    def _token_safe_chunks(text: str, tokenizer: Any, token_budget: int) -> list[str]:
        token_ids = tokenizer.encode(text, add_special_tokens=False, truncation=False)
        if len(token_ids) <= token_budget:
            return [text]
        return [
            decoded
            for offset in range(0, len(token_ids), token_budget)
            if (decoded := tokenizer.decode(
                token_ids[offset : offset + token_budget],
                skip_special_tokens=True,
            ).strip())
        ]
