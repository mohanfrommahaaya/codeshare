"""Cosmos DB conversation memory — Feature 1 (last 10) + Feature 2 (embeddings / semantic)."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    from app.services.vector_search_service import EmbeddingService

logger = logging.getLogger(__name__)

# Existing Azure container uses partition key /tenantId (not /user_id).
# For Feature 1 we set tenantId = user email so queries stay per-user.
_PARTITION_FIELD = "tenantId"

# Cosmos cosine VectorDistance is a distance (lower = closer). Skip near-duplicates.
_NEAR_DUP_DISTANCE = 0.02


class ConversationService:
    """Save user questions and retrieve recent + semantic history. Never raises to callers."""

    def __init__(self, embedding_service: Optional["EmbeddingService"] = None) -> None:
        self._container = None
        self._init_attempted = False
        self._embedding_service = embedding_service

    @property
    def enabled(self) -> bool:
        return bool(
            settings.COSMOS_ENABLED
            and settings.COSMOS_ENDPOINT
            and settings.COSMOS_KEY
        )

    def _vector_embedding_policy(self) -> Dict[str, Any]:
        return {
            "vectorEmbeddings": [
                {
                    "path": "/embedding",
                    "dataType": "float32",
                    "dimensions": int(settings.EMBEDDING_DIMENSIONS),
                    "distanceFunction": "cosine",
                }
            ]
        }

    def _indexing_policy(self) -> Dict[str, Any]:
        return {
            "indexingMode": "consistent",
            "automatic": True,
            "includedPaths": [{"path": "/*"}],
            "excludedPaths": [{"path": "/\"_etag\"/?"}],
            "vectorIndexes": [
                {"path": "/embedding", "type": "quantizedFlat"},
            ],
        }

    def _get_container(self):
        if not self.enabled:
            return None
        if self._container is not None:
            return self._container
        if self._init_attempted:
            return None
        self._init_attempted = True
        try:
            from azure.cosmos import CosmosClient, PartitionKey

            client = CosmosClient(settings.COSMOS_ENDPOINT, credential=settings.COSMOS_KEY)
            try:
                db = client.get_database_client(settings.COSMOS_DATABASE)
                container = db.get_container_client(settings.COSMOS_CONTAINER)
                # Touch container so bad endpoint/key fail fast
                list(container.query_items(
                    query="SELECT TOP 1 c.id FROM c",
                    enable_cross_partition_query=True,
                    max_item_count=1,
                ))
                self._container = container
            except Exception:
                db = client.create_database_if_not_exists(id=settings.COSMOS_DATABASE)
                self._container = db.create_container_if_not_exists(
                    id=settings.COSMOS_CONTAINER,
                    partition_key=PartitionKey(path=f"/{_PARTITION_FIELD}"),
                    vector_embedding_policy=self._vector_embedding_policy(),
                    indexing_policy=self._indexing_policy(),
                )
            logger.info(
                "Cosmos conversation container ready: %s/%s",
                settings.COSMOS_DATABASE,
                settings.COSMOS_CONTAINER,
            )
            return self._container
        except Exception as exc:
            logger.warning("Cosmos init failed (conversation memory disabled): %s", exc)
            self._container = None
            return None

    def embed_query(self, text: str) -> Optional[List[float]]:
        """Embed text via shared EmbeddingService. Returns None if unavailable."""
        if not text or not self._embedding_service:
            return None
        try:
            return self._embedding_service.generate_embedding(text)
        except Exception as exc:
            logger.warning("embed_query failed (non-blocking): %s", exc)
            return None

    def save_question(
        self,
        user_id: str,
        thread_id: str,
        content: str,
        embedding: Optional[List[float]] = None,
    ) -> Optional[str]:
        """Persist one user question. Returns item id or None on skip/failure."""
        container = self._get_container()
        if container is None:
            return None
        item_id = str(uuid.uuid4())
        owner = user_id.strip().lower()
        doc: Dict[str, Any] = {
            "id": item_id,
            _PARTITION_FIELD: owner,  # required partition key on existing container
            "user_id": owner,
            "thread_id": thread_id,
            "content": content,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        vector = embedding
        if vector is None:
            vector = self.embed_query(content)
        if vector:
            doc["embedding"] = vector
        try:
            container.create_item(body=doc)
            logger.info(
                "Saved conversation question id=%s user=%s thread=%s has_embedding=%s",
                item_id,
                owner,
                thread_id,
                bool(vector),
            )
            return item_id
        except Exception as exc:
            logger.warning("Cosmos save_question failed (non-blocking): %s", exc)
            return None

    def get_recent(
        self,
        user_id: str,
        thread_id: str,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Return up to `limit` prior questions for this user+thread (oldest → newest)."""
        container = self._get_container()
        if container is None:
            return []
        try:
            owner = user_id.strip().lower()
            top_n = max(1, min(int(limit), 50))
            query = (
                f"SELECT TOP {top_n} c.id, c.user_id, c.thread_id, c.content, c.created_at "
                f"FROM c WHERE c.{_PARTITION_FIELD} = @tenant_id AND c.thread_id = @thread_id "
                "ORDER BY c.created_at DESC"
            )
            params = [
                {"name": "@tenant_id", "value": owner},
                {"name": "@thread_id", "value": thread_id},
            ]
            items = list(
                container.query_items(
                    query=query,
                    parameters=params,
                    partition_key=owner,
                )
            )
            # Reverse so LLM sees chronological order (oldest first)
            items.reverse()
            return items
        except Exception as exc:
            logger.warning("Cosmos get_recent failed (non-blocking): %s", exc)
            return []

    def search_similar(
        self,
        user_id: str,
        query_embedding: List[float],
        top_k: int = 5,
        thread_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Semantic search over past questions (same thread by default). Non-blocking."""
        container = self._get_container()
        if container is None or not query_embedding:
            return []
        try:
            owner = user_id.strip().lower()
            k = max(1, min(int(top_k), 20))
            # Fetch extra so we can drop near-duplicates of the current query
            fetch_n = min(k + 5, 30)
            where = f"c.{_PARTITION_FIELD} = @tenant_id AND IS_DEFINED(c.embedding)"
            params: List[Dict[str, Any]] = [
                {"name": "@tenant_id", "value": owner},
                {"name": "@embedding", "value": query_embedding},
            ]
            if thread_id:
                where += " AND c.thread_id = @thread_id"
                params.append({"name": "@thread_id", "value": thread_id})

            query = (
                f"SELECT TOP {fetch_n} c.id, c.user_id, c.thread_id, c.content, c.created_at, "
                f"VectorDistance(c.embedding, @embedding) AS distance "
                f"FROM c WHERE {where} "
                "ORDER BY VectorDistance(c.embedding, @embedding)"
            )
            items = list(
                container.query_items(
                    query=query,
                    parameters=params,
                    partition_key=owner,
                )
            )
            results: List[Dict[str, Any]] = []
            for item in items:
                distance = item.get("distance")
                if distance is not None and float(distance) < _NEAR_DUP_DISTANCE:
                    # Near-identical to the query embedding — skip
                    continue
                results.append(item)
                if len(results) >= k:
                    break
            return results
        except Exception as exc:
            logger.warning(
                "Cosmos search_similar failed (non-blocking; "
                "recreate Conversation with vector policy if missing): %s",
                exc,
            )
            return []


def merge_conversation_items(
    recent: List[Dict[str, Any]],
    similar: List[Dict[str, Any]],
    current_query: str,
) -> List[Dict[str, Any]]:
    """Merge last-10 + semantic hits; dedupe by content against each other and current query."""
    seen = set()
    current = (current_query or "").strip().lower()
    if current:
        seen.add(current)

    merged: List[Dict[str, Any]] = []
    for item in list(recent or []) + list(similar or []):
        text = (item.get("content") or "").strip()
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


def format_conversation_context(recent: List[Dict[str, Any]]) -> str:
    """Build a short prompt block from prior user questions."""
    if not recent:
        return ""
    lines = [
        "Prior questions in this conversation (recent and related, oldest-first where ordered):"
    ]
    for i, item in enumerate(recent, 1):
        text = (item.get("content") or "").strip()
        if text:
            lines.append(f"{i}. {text}")
    lines.append(
        "Use these only to resolve follow-ups or references "
        "(e.g. 'that', 'same breakdown', 'for TX only'). "
        "The current user question is authoritative."
    )
    return "\n".join(lines)
