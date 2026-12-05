"""SQLite-backed cache for computed sentence embeddings."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import numpy as np


class EmbeddingCache:
    """Persist embeddings across comparisons and process restarts."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS embeddings (
                    cache_key TEXT PRIMARY KEY,
                    dimensions INTEGER NOT NULL,
                    vector BLOB NOT NULL
                )
                """
            )

    @staticmethod
    def make_key(model_name: str, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return hashlib.sha256(f"{model_name}\0{digest}".encode("utf-8")).hexdigest()

    def get_many(self, model_name: str, texts: list[str]) -> dict[int, np.ndarray]:
        keys = [(index, self.make_key(model_name, text)) for index, text in enumerate(texts)]
        if not keys:
            return {}
        with sqlite3.connect(self.path) as connection:
            cached: dict[int, np.ndarray] = {}
            for index, key in keys:
                row = connection.execute(
                    "SELECT dimensions, vector FROM embeddings WHERE cache_key = ?",
                    (key,),
                ).fetchone()
                if row:
                    dimensions, blob = row
                    cached[index] = np.frombuffer(blob, dtype=np.float32, count=dimensions).copy()
            return cached

    def put_many(
        self, model_name: str, texts: list[str], vectors: list[np.ndarray]
    ) -> None:
        if len(texts) != len(vectors):
            raise ValueError("Text and embedding counts must match.")
        values = []
        for text, vector in zip(texts, vectors):
            normalized = np.asarray(vector, dtype=np.float32).reshape(-1)
            values.append(
                (
                    self.make_key(model_name, text),
                    int(normalized.size),
                    normalized.tobytes(),
                )
            )
        with sqlite3.connect(self.path) as connection:
            connection.executemany(
                """
                INSERT OR REPLACE INTO embeddings (cache_key, dimensions, vector)
                VALUES (?, ?, ?)
                """,
                values,
            )
