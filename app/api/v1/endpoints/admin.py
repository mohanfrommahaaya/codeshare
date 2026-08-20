"""Admin endpoints for search index management and system operations"""
from fastapi import APIRouter, HTTPException, Depends
from app.services.search_indexer_manager import SearchIndexerManager
from app.services.popularity_tracker import get_popularity_tracker
from app.dependencies import get_llm_service
from datetime import datetime
import logging

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/reindex")
async def trigger_reindex():
    """
    Trigger a full re-index of the metadata catalog to Azure AI Search.

    This rebuilds all search documents (tables, columns, glossary, measures),
    generates vector embeddings, and uploads them to the search index.

    When Azure AI Search is not configured, this returns a warning.
    """
    manager = SearchIndexerManager()

    if not manager.is_available():
        return {
            "status": "skipped",
            "message": "Azure AI Search is not configured. No action taken.",
            "timestamp": datetime.now().isoformat(),
        }

    result = manager.run_full_reindex()
    return {
        "status": "success" if result.success else "failed",
        "message": "Re-index completed" if result.success else f"Re-index failed: {result.error}",
        "details": result.to_dict(),
    }


@router.get("/reindex/status")
async def reindex_status():
    """Get the current index status and catalog information."""
    manager = SearchIndexerManager()
    return manager.get_index_status()


@router.post("/popularity/sync")
async def sync_popularity():
    """
    Sync current popularity counts to the Azure AI Search index.

    This updates the 'popularity' field on table documents so the
    scoring profile can boost frequently-accessed tables in search results.
    """
    from app.services.vector_search_service import VectorSearchService

    # Azure AI Search only — no local metadata catalog
    search_service = VectorSearchService(catalog=None)
    tracker = get_popularity_tracker()

    success = tracker.update_azure_index_popularity(search_service)
    return {
        "status": "success" if success else "failed",
        "message": "Popularity synced to Azure AI Search" if success else "Popularity sync failed",
        "timestamp": datetime.now().isoformat(),
    }


@router.get("/popularity")
async def get_popularity():
    """Get current popularity counts for all tables."""
    tracker = get_popularity_tracker()
    counts = tracker.get_all_counts()
    sorted_counts = dict(sorted(counts.items(), key=lambda x: -x[1]))
    return {
        "total_tables_tracked": len(sorted_counts),
        "counts": sorted_counts,
    }
