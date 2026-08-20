"""Table identification endpoints — Azure AI Search only"""
from fastapi import APIRouter, HTTPException, Depends
from app.models import QueryRequest, TableIdentificationResponse, RetrievalPipelineResponse, FacetedSearchResponse, FacetCount
from app.services.llm_service import LLMService
from app.services.rls_service import RLSService
from app.services.retrieval_pipeline import RetrievalPipeline
from app.dependencies import get_llm_service, get_rls_service, get_retrieval_pipeline
import time
import logging

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/identify", response_model=TableIdentificationResponse)
async def identify_tables(
    request: QueryRequest,
    llm_service: LLMService = Depends(get_llm_service),
    rls_service: RLSService = Depends(get_rls_service),
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
):
    start_time = time.time()
    try:
        try:
            user_context = rls_service.get_user_context(request.user_email)
            if not user_context['org_id'] and not user_context['is_admin']:
                raise HTTPException(status_code=403, detail=f"User '{request.user_email}' has no organization access.")
            logger.info(f"Table identification for user: {request.user_email} (OrgId: {user_context['org_id']})")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"User validation failed: {str(e)}")

        # Azure AI Search only — no local JSON catalog fallback
        relevant_tables = retrieval_pipeline.retrieve_tables_only(request.query, top_k=5)
        if not relevant_tables:
            all_tables = [
                {"table_name": t.get("table_name", t) if isinstance(t, dict) else str(t)}
                for t in retrieval_pipeline.list_tables()
            ]
            relevant_tables = llm_service.identify_tables(request.query, schemas=all_tables or None)

        execution_time = time.time() - start_time
        return TableIdentificationResponse(relevant_tables=relevant_tables or [], execution_time=execution_time)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error identifying tables: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/retrieve", response_model=RetrievalPipelineResponse)
async def retrieve_pipeline(
    request: QueryRequest,
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
    rls_service: RLSService = Depends(get_rls_service),
):
    try:
        user_context = rls_service.get_user_context(request.user_email)
        if not user_context['org_id'] and not user_context['is_admin']:
            raise HTTPException(status_code=403, detail="No organization access.")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"User validation warning: {e}")

    result = retrieval_pipeline.retrieve(request.query, top_k_tables=5)
    return RetrievalPipelineResponse(
        tables=result.get("tables", []),
        table_names=result.get("table_names", []),
        relationships=result.get("relationships", []),
        relationships_approved=result.get("relationships_approved", []),
        relationships_suggested=result.get("relationships_suggested", []),
        columns=result.get("columns", []),
        measures=result.get("measures", []),
        total_time=result.get("total_time", 0),
    )


@router.post("/facets", response_model=FacetedSearchResponse)
async def search_with_facets(
    request: QueryRequest,
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
    rls_service: RLSService = Depends(get_rls_service),
):
    """
    Search tables with faceted counts for exploratory browsing.
    Facets come from Azure AI Search when available.
    """
    start_time = time.time()
    try:
        user_context = rls_service.get_user_context(request.user_email)
        if not user_context['org_id'] and not user_context['is_admin']:
            raise HTTPException(status_code=403, detail="No organization access.")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"User validation warning: {e}")

    search_service = retrieval_pipeline.vector_search
    result = search_service.search_with_facets(request.query, top_k=20)

    facets_model = {}
    for field, counts in result.get("facets", {}).items():
        facets_model[field] = [FacetCount(value=f["value"], count=f["count"]) for f in counts]

    return FacetedSearchResponse(
        results=result.get("results", []),
        facets=facets_model,
        total_time=time.time() - start_time,
    )
