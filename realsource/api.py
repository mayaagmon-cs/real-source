"""FastAPI routes for the local-model comparison service."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, model_validator

from realsource.config import settings
from realsource.engine import ComparisonEngine, ComparisonInputError
from realsource.fact_extraction import extract_posts_facts
from realsource.models import ModelUnavailableError


app = FastAPI(
    title="Real Source comparison API",
    version="1.0.0",
    description="Local multilingual text comparison for Hebrew and mixed Hebrew-English text.",
)
logger = logging.getLogger(__name__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)

engine = ComparisonEngine()
inference_semaphore = asyncio.Semaphore(1)
fact_extraction_semaphore = asyncio.Semaphore(1)


class SegmentInput(BaseModel):
    """Optional metadata for sentence segmentation and Telegram date alignment."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=200000)
    date: str | None = Field(default=None, max_length=32)
    url: str | None = Field(default=None, max_length=2048)
    post_id: str | None = Field(default=None, max_length=64)


class ComparisonRequest(BaseModel):
    """Validated request body for a two-text comparison."""

    model_config = ConfigDict(extra="forbid")
    text_a: str = Field(min_length=1, max_length=200000)
    text_b: str = Field(min_length=1, max_length=200000)
    segments_a: list[SegmentInput] | None = Field(default=None, max_length=1000)
    segments_b: list[SegmentInput] | None = Field(default=None, max_length=1000)
    check_contradictions: bool = False
    embedding_model: str | None = Field(default=None, max_length=200)
    source_channel: str | None = Field(default=None, max_length=128)
    reference_channel: str | None = Field(default=None, max_length=128)
    start_date: str | None = Field(default=None, max_length=32)
    end_date: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def validate_request_size(self) -> "ComparisonRequest":
        for label, text, segments in (
            ("Text A", self.text_a, self.segments_a),
            ("Text B", self.text_b, self.segments_b),
        ):
            segment_chars = sum(len(segment.text) for segment in segments or [])
            if max(len(text), segment_chars) > settings.max_text_characters:
                raise ValueError(
                    f"{label} must contain at most {settings.max_text_characters:,} characters."
                )
        total_segments = len(self.segments_a or []) + len(self.segments_b or [])
        if total_segments > settings.max_segments:
            raise ValueError(
                f"Comparison can contain at most {settings.max_segments} supplied segments."
            )
        return self


class ComparisonResponse(BaseModel):
    """Typed response envelope; report keys remain camelCase for the browser UI."""

    report: dict[str, Any]


class FactPostInput(BaseModel):
    """Telegram post supplied for deterministic fact extraction."""

    model_config = ConfigDict(extra="forbid")
    post_id: str | None = Field(default=None, max_length=64)
    date: str | None = Field(default=None, max_length=32)
    url: str | None = Field(default=None, max_length=2048)
    text: str = Field(min_length=1, max_length=200000)


class FactExtractionRequest(BaseModel):
    """Validated request containing already-fetched Telegram posts."""

    model_config = ConfigDict(extra="forbid")
    posts: list[FactPostInput] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def validate_request_size(self) -> "FactExtractionRequest":
        if any(not post.text.strip() for post in self.posts):
            raise ValueError("Each post must contain non-whitespace text.")
        total_characters = sum(len(post.text) for post in self.posts)
        if total_characters > settings.max_text_characters:
            raise ValueError(
                f"Posts must contain at most {settings.max_text_characters:,} characters in total."
            )
        return self


@app.get("/healthz")
async def health_check() -> dict[str, str]:
    """Report service readiness without loading a machine-learning model."""
    return {
        "status": "ok",
        "embedding_model": settings.embedding_model,
        "nli_enabled": str(settings.nli_enabled).lower(),
    }


@app.post("/extract-facts")
async def extract_facts(request: FactExtractionRequest) -> dict[str, Any]:
    """Extract explicitly stated facts from existing posts using local rules."""
    try:
        await fact_extraction_semaphore.acquire()
    except asyncio.CancelledError:
        raise
    try:
        extraction_task = asyncio.create_task(
            asyncio.to_thread(
                extract_posts_facts,
                [post.model_dump() for post in request.posts],
            )
        )
        try:
            result = await asyncio.shield(extraction_task)
        except asyncio.CancelledError:
            try:
                await asyncio.shield(extraction_task)
            except Exception:
                logger.exception("Fact extraction worker failed after its request was cancelled.")
            raise
    except MemoryError as error:
        raise HTTPException(
            status_code=503,
            detail="Fact extraction exceeded available memory. Use fewer or shorter posts.",
        ) from error
    finally:
        fact_extraction_semaphore.release()
    return {"result": result}


@app.post("/compare", response_model=ComparisonResponse)
async def compare(request: ComparisonRequest) -> ComparisonResponse:
    """Run model inference outside the event loop, with bounded concurrency."""
    try:
        await inference_semaphore.acquire()
    except asyncio.CancelledError:
        raise
    try:
        inference_task = asyncio.create_task(
            asyncio.to_thread(
                engine.compare,
                request.text_a,
                request.text_b,
                [segment.model_dump() for segment in request.segments_a]
                if request.segments_a is not None
                else None,
                [segment.model_dump() for segment in request.segments_b]
                if request.segments_b is not None
                else None,
                request.check_contradictions,
                request.embedding_model,
            )
        )
        try:
            report = await asyncio.shield(inference_task)
        except asyncio.CancelledError:
            try:
                await asyncio.shield(inference_task)
            except Exception:
                logger.exception("Comparison worker failed after its request was cancelled.")
            raise
        report.update(
            {
                "sourceChannel": request.source_channel,
                "referenceChannel": request.reference_channel,
                "startDate": request.start_date,
                "endDate": request.end_date,
            }
        )
    except ComparisonInputError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ModelUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except MemoryError as error:
        raise HTTPException(
            status_code=503,
            detail="Comparison exceeded available memory. Use shorter texts or a smaller model.",
        ) from error
    except (ValueError, OSError) as error:
        raise HTTPException(
            status_code=500,
            detail=f"Comparison failed: {error}",
        ) from error
    finally:
        inference_semaphore.release()
    return ComparisonResponse(report=report)
