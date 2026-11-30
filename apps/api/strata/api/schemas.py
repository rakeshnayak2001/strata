"""Request/response models for the HTTP API."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from strata.ingestion.chunkers import ChunkConfig, RecursiveConfig


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(None, max_length=2000)
    chunking: ChunkConfig = Field(default_factory=RecursiveConfig)

    def slug(self) -> str:
        return re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-") or "collection"


class CollectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    chunk_strategy: str
    chunk_params: dict[str, Any]
    embedding_model: str
    is_public: bool
    created_at: datetime
    document_count: int = 0
    chunk_count: int = 0


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    collection_id: uuid.UUID
    title: str
    source_type: str
    source_uri: str | None
    status: str
    error: str | None
    tags: list[str]
    doc_date: date | None
    chunk_count: int
    created_at: datetime


class UrlIngest(BaseModel):
    url: HttpUrl
    title: str | None = Field(None, max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=20)
    doc_date: date | None = None

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, tags: list[str]) -> list[str]:
        return clean_tags(tags)


class IngestAccepted(BaseModel):
    job_id: uuid.UUID
    document_id: uuid.UUID
    events_url: str


class JobOut(BaseModel):
    job_id: str
    document_id: str | None
    status: str
    stage: str
    progress: float
    error: str | None
    result: dict[str, Any]


def clean_tags(tags: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for tag in tags:
        for part in tag.split(","):
            t = part.strip().lower()[:50]
            if t:
                seen[t] = None
    return list(seen)
