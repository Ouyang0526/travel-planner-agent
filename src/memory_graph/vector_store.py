"""Persistent vector memory backed by a local Chroma store.

Memory (TravelProfile / TripMemory) is embedded with the configured Qwen
embedding endpoint and upserted into Chroma, which persists to the directory
given by ``MEMORY_VECTOR_PATH`` (default ``<project>/.memories/chroma``).
Semantic recall reads from the same collection, so memories survive process
restarts and LangGraph server restarts. No dependency on the in-memory
LangGraph Store.

Collections are filtered by ``user_id`` (metadata), preserving the same
per-user isolation as the previous store-based design.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

import chromadb

from memory_graph.configuration import embed_texts

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MEMORY_PATH = PROJECT_ROOT / ".memories" / "chroma"
COLLECTION_NAME = "travel_memories"

_client: chromadb.ClientAPI | None = None
_collection: Any = None


def _memory_path() -> str:
    """Return the configured Chroma persistence directory."""
    return os.environ.get("MEMORY_VECTOR_PATH") or str(DEFAULT_MEMORY_PATH)


def get_collection() -> Any:
    """Return the application-scoped Chroma collection (lazy singleton)."""
    global _client, _collection
    if _collection is None:
        _client = chromadb.PersistentClient(path=_memory_path())
        _collection = _client.get_or_create_collection(
            COLLECTION_NAME, metadata={"hnsw:space": "cosine"}
        )
    return _collection


def _item_id(user_id: str, memory_type: str, *, patch: bool) -> str:
    """Stable id for patch memories (in-place update) or unique id for inserts."""
    if patch:
        return f"{user_id}:{memory_type}:current"
    return f"{user_id}:{memory_type}:{uuid.uuid4().hex[:12]}"


def _rows(result: dict[str, Any]) -> list[tuple[Any, Any, Any]]:
    """Normalize flat (get) and nested (query) Chroma result rows."""
    ids = result.get("ids") or []
    metadatas = result.get("metadatas") or []
    documents = result.get("documents") or []
    if ids and isinstance(ids[0], list):
        ids = ids[0]
        metadatas = metadatas[0]
        documents = documents[0]
    return list(zip(ids, metadatas, documents))


def _to_items(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert a Chroma query/get result into plain memory dicts."""
    items: list[dict[str, Any]] = []
    for item_id, metadata, document in _rows(result):
        meta = metadata or {}
        content = meta.get("content")
        items.append(
            {
                "id": item_id,
                "memory_type": meta.get("memory_type"),
                "text": document or "",
                "content": json.loads(content) if content else {},
                "created_at": meta.get("created_at", ""),
            }
        )
    return items


async def upsert_memory(
    user_id: str,
    memory_type: str,
    text: str,
    content: dict[str, Any],
    *,
    patch: bool = False,
) -> str:
    """Embed and upsert one memory item; returns its id."""
    vectors = await embed_texts([text])
    item_id = _item_id(user_id, memory_type, patch=patch)
    get_collection().upsert(
        ids=[item_id],
        embeddings=vectors,
        documents=[text],
        metadatas=[
            {
                "user_id": user_id,
                "memory_type": memory_type,
                "content": json.dumps(content, ensure_ascii=False),
                "created_at": uuid.uuid4().hex[:8],
            }
        ],
    )
    return item_id


async def search_memories(
    user_id: str, query: str, limit: int = 10
) -> list[dict[str, Any]]:
    """Semantically retrieve the most relevant memories for one user."""
    if limit <= 0:
        return []
    vectors = await embed_texts([query])
    result = get_collection().query(
        query_embeddings=vectors,
        n_results=limit,
        where={"user_id": user_id},
    )
    return _to_items(result)

