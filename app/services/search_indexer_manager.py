"""Azure AI Search indexer management — automated re-indexing orchestration

This module orchestrates the full re-indexing pipeline:
  1. Reads metadata from the in-memory catalog
  2. Builds one nested SearchDocument per table (columns + relationships inside)
  3. Generates vector embeddings via Azure OpenAI
  4. Uploads documents to the Azure AI Search index
  5. Optionally runs on a schedule

When Azure AI Search is not configured, all operations silently skip.
"""
import logging
import time
from typing import Optional, List
from datetime import datetime

from app.config import settings
from app.metadata.metadata_repository import MetadataRepository
from app.services.search_index_manager import SearchIndexManager
from app.services.vector_search_service import EmbeddingService

logger = logging.getLogger(__name__)


class IndexerRunResult:
    """Result of a single indexer run."""
    def __init__(self):
        self.success: bool = False
        self.tables_indexed: int = 0
        self.columns_indexed: int = 0
        self.glossary_indexed: int = 0
        self.measures_indexed: int = 0
        self.embeddings_generated: int = 0
        self.upload_success: bool = False
        self.stale_deleted: int = 0
        self.duration_seconds: float = 0.0
        self.error: Optional[str] = None
        self.timestamp: str = ""

    def to_dict(self) -> dict:
        return {
            "success": self.success,
            "tables_indexed": self.tables_indexed,
            "columns_indexed": self.columns_indexed,
            "glossary_indexed": self.glossary_indexed,
            "measures_indexed": self.measures_indexed,
            "embeddings_generated": self.embeddings_generated,
            "upload_success": self.upload_success,
            "stale_deleted": self.stale_deleted,
            "duration_seconds": round(self.duration_seconds, 3),
            "error": self.error,
            "timestamp": self.timestamp,
        }


class SearchIndexerManager:
    """
    Orchestrates automated re-indexing of the metadata catalog to Azure AI Search.

    Workflow:
      1. Load the current metadata catalog
      2. Build one nested SearchDocument per active table
      3. Generate vector embeddings for each document
      4. Upload documents to the Azure AI Search index

    This can be triggered:
      - On demand via API (POST /admin/reindex)
      - On a schedule (via APScheduler or similar)
      - On catalog changes (via webhook or event)

    When Azure AI Search is not configured, all methods silently skip.
    """

    def __init__(self):
        self.metadata_repo = MetadataRepository()
        self.search_index_manager = SearchIndexManager()
        self.embedding_service = EmbeddingService()

    def is_available(self) -> bool:
        """Check if Azure AI Search is configured and the client is available."""
        return self.search_index_manager.is_available()

    def run_full_reindex(self, prune_stale: bool = True) -> IndexerRunResult:
        """
        Execute the full re-indexing pipeline.
        Returns a detailed run result with counts and status.

        prune_stale: when True (default), any document currently in the index that
        is no longer produced by build_documents() for the current catalog is
        deleted — e.g. a table that was removed or renamed since the last sync.
        Without this, Azure AI Search's upsert-only push API would leave stale
        entries in the index indefinitely.
        """
        result = IndexerRunResult()
        result.timestamp = datetime.now().isoformat()
        start_time = time.time()

        if not self.is_available():
            result.error = "Azure AI Search not configured — skipping re-index"
            logger.warning(result.error)
            result.duration_seconds = time.time() - start_time
            return result

        try:
            # Ensure index exists with current env-driven schema (vector dims, semantic config)
            index_result = self.search_index_manager.create_or_update_index(recreate=False)
            if not index_result.get("success"):
                result.error = f"Index create/update failed: {index_result.get('error')}"
                logger.error(result.error)
                result.duration_seconds = time.time() - start_time
                return result

            existing_ids = self.search_index_manager.get_all_document_ids() if prune_stale else []

            catalog = self.metadata_repo.get_catalog()

            documents = self.search_index_manager.build_documents(catalog)

            # Nested-only index: one doc per table; nested counts are for reporting
            result.tables_indexed = len(documents)
            result.columns_indexed = sum(len(d.columns or []) for d in documents)
            result.glossary_indexed = sum(len(d.glossary_terms or []) for d in documents)
            result.measures_indexed = sum(
                1 for m in catalog.measures if m.status.value == "active"
            )

            logger.info(
                f"Re-index: {result.tables_indexed} table docs, "
                f"{result.columns_indexed} nested columns, "
                f"{result.glossary_indexed} glossary terms folded, "
                f"{result.measures_indexed} measures folded into content"
            )

            documents_with_embeddings = self.search_index_manager.generate_embeddings(documents)
            result.embeddings_generated = sum(
                1 for d in documents_with_embeddings if d.content_vector is not None
            )

            result.upload_success = self.search_index_manager.upload_documents(documents_with_embeddings)

            if result.upload_success:
                result.success = True
                logger.info("Re-index completed successfully")

                if prune_stale and existing_ids:
                    new_ids = {d.id for d in documents_with_embeddings}
                    stale_ids = [i for i in existing_ids if i not in new_ids]
                    if stale_ids:
                        pruned = self.search_index_manager.delete_documents(stale_ids)
                        result.stale_deleted = len(stale_ids) if pruned else 0
                        logger.info(f"Pruned {result.stale_deleted} stale documents no longer in the catalog")
            else:
                result.error = "Document upload reported failures"
                logger.warning(result.error)

        except Exception as e:
            result.error = str(e)
            logger.error(f"Re-index failed: {e}")

        result.duration_seconds = time.time() - start_time
        return result

    def get_index_status(self) -> dict:
        """Get current index status information."""
        return {
            "azure_search_configured": self.is_available(),
            "embedding_service_available": self.embedding_service.is_available(),
            "index_name": settings.AI_SEARCH_INDEX_NAME if self.is_available() else None,
            "catalog_tables": len(self.metadata_repo.get_catalog().tables) if self.metadata_repo.get_catalog() else 0,
        }

    def get_index_schema_definition(self) -> dict:
        """Return the Azure AI Search index schema definition."""
        return self.search_index_manager.get_index_schema()
