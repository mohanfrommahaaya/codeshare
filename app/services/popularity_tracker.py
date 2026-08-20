"""Popularity tracking service for ranking boost in Azure AI Search"""
import json
import os
import logging
import threading
from typing import Dict, Optional
from datetime import datetime, timedelta

from app.config import settings

logger = logging.getLogger(__name__)


class PopularityTracker:
    """
    Tracks query popularity for tables to provide ranking boost signals.

    Popularity counts are stored in-memory and periodically synced to
    the Azure AI Search index. This enables the scoring profile's
    magnitude function to boost frequently-accessed tables.

    The tracker is thread-safe and persists to a JSON file for restart survival.
    """

    def __init__(self, persistence_path: Optional[str] = None):
        self._lock = threading.Lock()
        self._counts: Dict[str, int] = {}
        self._dirty = False
        self._persistence_path = persistence_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "popularity_cache.json",
        )
        self._load()

    def track_search(self, table_name: str) -> None:
        """Increment the popularity counter for a given table."""
        with self._lock:
            self._counts[table_name] = self._counts.get(table_name, 0) + 1
            self._dirty = True

    def track_searches(self, table_names: list) -> None:
        """Increment popularity counters for multiple tables."""
        with self._lock:
            for name in table_names:
                self._counts[name] = self._counts.get(name, 0) + 1
            self._dirty = True

    def get_popularity(self, table_name: str) -> int:
        """Get the current popularity count for a table."""
        with self._lock:
            return self._counts.get(table_name, 0)

    def get_all_counts(self) -> Dict[str, int]:
        """Get all popularity counts (for syncing to Azure AI Search)."""
        with self._lock:
            return dict(self._counts)

    def reset(self, table_name: Optional[str] = None) -> None:
        """Reset popularity for a specific table or all tables."""
        with self._lock:
            if table_name:
                self._counts.pop(table_name, None)
            else:
                self._counts.clear()
            self._dirty = True

    def save(self) -> None:
        """Persist popularity counts to disk for restart survival."""
        with self._lock:
            if not self._dirty:
                return
            data = {
                "counts": self._counts,
                "updated_at": datetime.now().isoformat(),
            }
            try:
                with open(self._persistence_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                self._dirty = False
                logger.debug(f"Popularity saved ({len(self._counts)} tables)")
            except Exception as e:
                logger.warning(f"Failed to persist popularity: {e}")

    def _load(self) -> None:
        """Load popularity counts from disk on startup."""
        try:
            if os.path.exists(self._persistence_path):
                with open(self._persistence_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._counts = data.get("counts", {})
                updated = data.get("updated_at", "unknown")
                logger.info(f"Loaded popularity for {len(self._counts)} tables (last synced: {updated})")
        except Exception as e:
            logger.warning(f"Failed to load popularity cache: {e}")
            self._counts = {}

    def update_azure_index_popularity(self, vector_search_service) -> bool:
        """
        Sync current popularity counts to the Azure AI Search index.

        This updates the 'popularity' field on table documents so the
        scoring profile can boost frequently-accessed tables.

        Args:
            vector_search_service: The VectorSearchService instance for Azure access

        Returns:
            True if the sync succeeded (or Azure is unavailable), False on error
        """
        if not vector_search_service.is_azure_search_available():
            logger.info("Azure AI Search not available — skipping popularity sync")
            return True

        try:
            from azure.search.documents import SearchClient
            from azure.core.credentials import AzureKeyCredential

            search_client = SearchClient(
                endpoint=settings.AI_SEARCH_ENDPOINT,
                index_name=settings.AI_SEARCH_INDEX_NAME,
                credential=AzureKeyCredential(settings.AI_SEARCH_API_KEY),
            )

            counts = self.get_all_counts()
            if not counts:
                logger.debug("No popularity data to sync")
                return True

            batch = []
            for table_name, count in counts.items():
                batch.append({
                    "id": hashlib.md5(f"table::{table_name}".encode()).hexdigest(),
                    "popularity": count,
                })

            import hashlib

            result = search_client.merge_documents(documents=batch)
            succeeded = sum(1 for r in result if r.succeeded)
            logger.info(f"Popularity sync: updated {succeeded}/{len(batch)} documents")
            self.save()
            return True

        except Exception as e:
            logger.error(f"Popularity sync to Azure failed: {e}")
            return False


_singleton: Optional[PopularityTracker] = None
_singleton_lock = threading.Lock()


def get_popularity_tracker() -> PopularityTracker:
    """Get or create the singleton PopularityTracker instance."""
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = PopularityTracker()
    return _singleton
