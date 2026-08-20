"""Health check endpoints"""
from fastapi import APIRouter, Depends
from app.models import HealthCheckResponse
from app.services.database_service import DatabaseService
from app.services.retrieval_pipeline import RetrievalPipeline
from app.dependencies import get_database_service, get_retrieval_pipeline
from datetime import datetime
import logging

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health", response_model=HealthCheckResponse)
async def health_check(
    db_service: DatabaseService = Depends(get_database_service),
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
):
    try:
        db_connected = db_service.test_connection()

        # Metadata readiness from Azure AI Search (no local JSON catalog)
        metadata_loaded = False
        metadata_relationships = False
        try:
            search_tables = retrieval_pipeline.list_tables()
            metadata_loaded = len(search_tables) > 0
            vs = retrieval_pipeline.vector_search
            if vs.is_azure_search_available():
                # Relationships live nested on table docs (clean index), not as
                # separate entity_type='relationship' documents.
                rel_hits = list(
                    vs._search_client.search(
                        search_text="*",
                        filter="entity_type eq 'table'",
                        select=["table_name", "relationships"],
                        top=50,
                    )
                )
                metadata_relationships = any(
                    bool(r.get("relationships")) for r in rel_hits
                )
        except Exception as e:
            logger.warning(f"Azure Search health check failed: {e}")

        status = "healthy"
        if not db_connected:
            status = "degraded"

        return HealthCheckResponse(
            status=status,
            timestamp=datetime.now(),
            database_connected=db_connected,
            llm_clients_initialized=True,
            metadata_tables_loaded=metadata_loaded,
            metadata_relationships_loaded=metadata_relationships,
            retrieval_pipeline_ready=metadata_loaded,
        )
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return HealthCheckResponse(
            status="unhealthy",
            timestamp=datetime.now(),
            database_connected=False,
            llm_clients_initialized=False,
        )


@router.get("/", response_model=HealthCheckResponse)
async def root(
    db_service: DatabaseService = Depends(get_database_service),
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
):
    return await health_check(db_service, retrieval_pipeline)
