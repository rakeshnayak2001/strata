"""Create, list and revoke API keys (used by MCP clients)."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from strata.api.auth import Principal, require_writer
from strata.api.keys import create_key
from strata.db.models import ApiKey
from strata.db.session import get_session

router = APIRouter(prefix="/api-keys", tags=["api keys"])


class KeyCreate(BaseModel):
    name: str = Field("MCP client", min_length=1, max_length=100)


class KeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None


class KeyCreated(KeyOut):
    key: str = Field(description="Shown once. Store it now; only a hash is kept.")


@router.post("", response_model=KeyCreated, status_code=status.HTTP_201_CREATED)
async def create(
    body: KeyCreate,
    principal: Principal = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> KeyCreated:
    new = await create_key(session, principal.user_id, body.name)
    await session.commit()
    return KeyCreated(**KeyOut.model_validate(new.row).model_dump(), key=new.plaintext)


@router.get("", response_model=list[KeyOut])
async def list_keys(
    principal: Principal = Depends(require_writer), session: AsyncSession = Depends(get_session)
) -> list[ApiKey]:
    rows = await session.scalars(
        select(ApiKey)
        .where(ApiKey.user_id == principal.user_id, ApiKey.revoked_at.is_(None))
        .order_by(ApiKey.created_at.desc())
    )
    return list(rows)


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke(
    key_id: uuid.UUID,
    principal: Principal = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    key = await session.get(ApiKey, key_id)
    if key is None or key.user_id != principal.user_id or key.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "key not found")
    key.revoked_at = func.now()
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
