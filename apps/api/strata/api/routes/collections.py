from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strata.api.auth import Principal, get_principal, require_writer
from strata.api.deps import owned_collection, readable_collection
from strata.api.schemas import CollectionCreate, CollectionOut
from strata.db.models import Chunk, Collection, Document
from strata.db.session import get_session
from strata.providers.factory import get_embeddings

router = APIRouter(prefix="/collections", tags=["collections"])


def _counts_query() -> Select[Collection, int, int]:
    docs = (
        select(Document.collection_id, func.count().label("n"))
        .group_by(Document.collection_id)
        .subquery()
    )
    chunks = (
        select(Chunk.collection_id, func.count().label("n"))
        .group_by(Chunk.collection_id)
        .subquery()
    )
    return (
        select(
            Collection,
            func.coalesce(docs.c.n, 0).label("document_count"),
            func.coalesce(chunks.c.n, 0).label("chunk_count"),
        )
        .outerjoin(docs, docs.c.collection_id == Collection.id)
        .outerjoin(chunks, chunks.c.collection_id == Collection.id)
    )


def _out(collection: Collection, documents: int, chunks: int) -> CollectionOut:
    out = CollectionOut.model_validate(collection)
    out.document_count, out.chunk_count = documents, chunks
    return out


@router.get("", response_model=list[CollectionOut])
async def list_collections(
    principal: Principal = Depends(get_principal), session: AsyncSession = Depends(get_session)
) -> list[CollectionOut]:
    query = (
        _counts_query()
        .where(or_(Collection.user_id == principal.user_id, Collection.is_public))
        .order_by(Collection.is_public.desc(), Collection.created_at)
    )
    rows = (await session.execute(query)).all()
    return [_out(c, d, n) for c, d, n in rows]


@router.post("", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(
    body: CollectionCreate,
    principal: Principal = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> CollectionOut:
    config = body.chunking
    collection = Collection(
        user_id=principal.user_id,
        name=body.name,
        slug=body.slug(),
        description=body.description,
        chunk_strategy=config.strategy,
        chunk_params=config.model_dump(exclude={"strategy"}),
        embedding_model=get_embeddings().model,
        is_public=False,
    )
    session.add(collection)
    try:
        await session.commit()
    except IntegrityError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"you already have a collection called {body.name!r}"
        ) from exc
    return _out(collection, 0, 0)


@router.get("/{collection_id}", response_model=CollectionOut)
async def get_collection(
    collection: Collection = Depends(readable_collection),
    session: AsyncSession = Depends(get_session),
) -> CollectionOut:
    row = (await session.execute(_counts_query().where(Collection.id == collection.id))).one()
    return _out(row[0], row[1], row[2])


@router.delete("/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(
    collection: Collection = Depends(owned_collection),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await session.delete(collection)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
