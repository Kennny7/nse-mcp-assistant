"""Qdrant vector store client for tool-manifest routing and symbol resolution."""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from src.config import Settings
from src.observability.logging import get_logger

logger = get_logger(__name__)
_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _hashed_embedding(text: str, dim: int = 384) -> list[float]:
    """Deterministic lexical hash embedding used when fastembed model is disabled/offline."""
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


class QdrantToolIndex:
    """Indexes discovered MCP tool schemas and canonical NSE symbol aliases in Qdrant."""

    def __init__(self, settings: Settings) -> None:
        self._url = settings.qdrant_url
        self._tools_collection = settings.qdrant_collection_tools
        self._symbols_collection = settings.qdrant_collection_symbols
        self._dim = settings.embedding_dim
        self._embedding_enabled = settings.embedding_enabled
        self._embedding_model_name = settings.embedding_model
        self._client = AsyncQdrantClient(url=self._url, timeout=5)
        self._embedder: Any = None

    def _embed(self, text: str) -> list[float]:
        if self._embedding_enabled:
            if self._embedder is None:
                try:
                    from fastembed import TextEmbedding  # type: ignore[import-not-found]

                    self._embedder = TextEmbedding(model_name=self._embedding_model_name)
                except Exception as exc:
                    logger.warning("fastembed_unavailable_using_hash_embed", error=str(exc))
                    self._embedding_enabled = False
            if self._embedder is not None:
                vectors = list(self._embedder.embed([text]))
                return [float(x) for x in vectors[0]]
        return _hashed_embedding(text, dim=self._dim)

    async def ping(self) -> bool:
        try:
            await self._client.get_collections()
            return True
        except Exception:
            return False

    async def ensure_collections(self) -> None:
        existing = {c.name for c in (await self._client.get_collections()).collections}
        for name in (self._tools_collection, self._symbols_collection):
            if name not in existing:
                await self._client.create_collection(
                    collection_name=name,
                    vectors_config=VectorParams(size=self._dim, distance=Distance.COSINE),
                )

    async def index_tools(self, tools: list[dict[str, Any]]) -> int:
        if not tools:
            return 0
        await self.ensure_collections()
        points: list[PointStruct] = []
        for tool in tools:
            server = str(tool.get("server", ""))
            name = str(tool.get("name", ""))
            desc = str(tool.get("description", ""))
            schema = tool.get("input_schema", {})
            text_blob = f"{name} {desc} {schema}"
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{server}::{name}"))
            points.append(
                PointStruct(
                    id=point_id,
                    vector=self._embed(text_blob),
                    payload={"server": server, "name": name, "description": desc},
                )
            )
        await self._client.upsert(collection_name=self._tools_collection, points=points)
        return len(points)

    async def search_tools(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        try:
            results = await self._client.query_points(
                collection_name=self._tools_collection,
                query=self._embed(query),
                limit=limit,
            )
            return [{"score": float(p.score), **(p.payload or {})} for p in results.points]
        except Exception as exc:
            logger.warning("qdrant_tool_search_failed", error=str(exc))
            return []

    async def index_symbols(self, aliases: dict[str, list[str]]) -> int:
        if not aliases:
            return 0
        await self.ensure_collections()
        points: list[PointStruct] = []
        for symbol, names in aliases.items():
            blob = f"{symbol} " + " ".join(names)
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"symbol::{symbol}"))
            points.append(
                PointStruct(
                    id=point_id,
                    vector=self._embed(blob),
                    payload={"symbol": symbol, "aliases": names},
                )
            )
        await self._client.upsert(collection_name=self._symbols_collection, points=points)
        return len(points)

    async def close(self) -> None:
        await self._client.close()
