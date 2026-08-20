"""SQL generation and execution endpoints with parallel LLM workflows and validation"""
import asyncio
from fastapi import APIRouter, HTTPException, Depends
from app.models import (
    QueryRequest, SQLGenerationResponse, QueryResultResponse,
    SQLExecuteRequest, SQLValidationResult, SQLValidationIssue,
)
from app.services.llm_service import LLMService
from app.services.database_service import DatabaseService
from app.services.rls_service import RLSService
from app.services.retrieval_pipeline import RetrievalPipeline
from app.services.sql_validation_service import SQLValidationService
from app.dependencies import (
    get_llm_service, get_database_service,
    get_rls_service, get_retrieval_pipeline,
)
import time
import logging

logger = logging.getLogger(__name__)
router = APIRouter()

_CONNECTIVITY_PATTERNS = (
    "login timeout", "cannot open", "connection refused",
    "network-related", "transport-level", "established connection failed",
    "server was not found", "handshake failed", "ssl security error",
)


@router.post("/generate", response_model=SQLGenerationResponse)
async def generate_sql(
    request: QueryRequest,
    llm_service: LLMService = Depends(get_llm_service),
    rls_service: RLSService = Depends(get_rls_service),
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
):
    start_time = time.time()

    try:
        try:
            logger.info(f"Generating SQL for user: {request.user_email}")
            user_context = rls_service.get_user_context(request.user_email)
            if not user_context['org_id'] and not user_context['is_admin']:
                raise HTTPException(
                    status_code=403,
                    detail=f"User '{request.user_email}' has no organization access. Please contact administrator."
                )
            logger.info(f"User validated - OrgId: {user_context['org_id']}")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"User validation error: {e}")
            raise HTTPException(status_code=500, detail=f"User validation failed: {str(e)}")

        # Azure AI Search only — no local JSON catalog
        retrieval_result = retrieval_pipeline.retrieve(request.query, top_k_tables=5)
        relevant_table_names = retrieval_result.get("table_names", [])
        if not relevant_table_names:
            raise HTTPException(status_code=404, detail="No relevant tables found for your query")

        relevant_schemas = [{"table_name": n} for n in relevant_table_names]
        sql_query = llm_service.generate_sql(request.query, relevant_schemas)

        schema_map = retrieval_pipeline.get_schema_map(relevant_table_names)
        validator = SQLValidationService()
        validation_result = validator.validate_with_table_columns(sql_query, schema_map)
        if validation_result.valid and schema_map:
            sql_query = validator.normalize_sql_case(sql_query, schema_map)
        elif not validation_result.valid:
            logger.warning(f"SQL validation: {validation_result.summary()}")
            blocking = [
                i for i in validation_result.issues
                if i.severity == "error" and i.category in ("unknown_table", "unknown_column")
            ]
            if blocking:
                kind = "tables/columns"
                if all(i.category == "unknown_table" for i in blocking):
                    kind = "tables"
                elif all(i.category == "unknown_column" for i in blocking):
                    kind = "columns"
                raise HTTPException(
                    status_code=400,
                    detail=f"Generated SQL references unknown {kind}: "
                           f"{'; '.join(i.message for i in blocking)}",
                )

        explain_task = asyncio.to_thread(llm_service.explain_sql, request.query, sql_query)

        async def _apply_rls():
            try:
                enhanced_sql, rls_applied = rls_service.apply_rls_filter(sql_query, request.user_email)
                return enhanced_sql, rls_applied
            except Exception as e:
                logger.error(f"RLS application error: {e}")
                raise HTTPException(status_code=500, detail=f"Security filter error: {str(e)}")

        rls_task = _apply_rls()

        sql_explanation, (sql_query_final, rls_applied) = await asyncio.gather(
            explain_task, rls_task
        )

        if rls_applied and user_context.get('org_id'):
            sql_explanation += f"\n\nNote: Query is filtered to show only data for your organization (OrgId: {user_context['org_id']})."

        execution_time = time.time() - start_time

        return SQLGenerationResponse(
            sql_query=sql_query_final,
            sql_explanation=sql_explanation,
            execution_time=execution_time,
            validation=SQLValidationResult(
                valid=validation_result.valid,
                issues=[
                    SQLValidationIssue(
                        severity=i.severity,
                        category=i.category,
                        message=i.message,
                        detail=i.detail,
                    )
                    for i in validation_result.issues
                ],
                tables_found=validation_result.tables_found,
                columns_found=validation_result.columns_found,
                joins_found=validation_result.joins_found,
            ),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating SQL: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/execute", response_model=QueryResultResponse)
async def execute_sql(
    request: SQLExecuteRequest,
    db_service: DatabaseService = Depends(get_database_service),
    rls_service: RLSService = Depends(get_rls_service),
):
    """
    Execute raw SQL query with RLS validation.

    IMPORTANT: This endpoint will automatically apply RLS filtering to protect data.
    Users can only access data from their organization.
    """
    start_time = time.time()

    try:
        logger.info(f"Executing SQL for user: {request.user_email}")

        try:
            user_context = rls_service.get_user_context(request.user_email)

            if not user_context['org_id'] and not user_context['is_admin']:
                raise HTTPException(
                    status_code=403,
                    detail=f"User '{request.user_email}' has no organization access. Please contact administrator."
                )

            logger.info(f"User validated - OrgId: {user_context['org_id']}")

            sql_upper = request.sql_query.upper().strip()
            dangerous_keywords = ['DROP', 'DELETE', 'TRUNCATE', 'ALTER', 'CREATE', 'UPDATE', 'INSERT', 'EXEC', 'EXECUTE']

            for keyword in dangerous_keywords:
                if keyword in sql_upper:
                    raise HTTPException(
                        status_code=403,
                        detail=f"SQL operation '{keyword}' is not allowed. Only SELECT queries are permitted."
                    )

            if not sql_upper.startswith('SELECT'):
                raise HTTPException(
                    status_code=400,
                    detail="Only SELECT queries are allowed for execution."
                )

            enhanced_sql, rls_applied = rls_service.apply_rls_filter(request.sql_query, request.user_email)

            if rls_applied:
                logger.info("RLS applied to execute SQL")
            else:
                logger.info("RLS not applied (admin user or RLS disabled)")

            try:
                columns, rows, json_rows = db_service.execute_query(enhanced_sql)
            except Exception as db_err:
                err_msg = str(db_err).lower()
                if any(p in err_msg for p in _CONNECTIVITY_PATTERNS):
                    raise HTTPException(
                        status_code=503,
                        detail="Fabric database is not available. Please try again when the Fabric capacity is running."
                    )
                raise

            if len(json_rows) > request.max_rows:
                logger.warning(f"Limiting results from {len(json_rows)} to {request.max_rows} rows")
                json_rows = json_rows[:request.max_rows]

            execution_time = time.time() - start_time

            return QueryResultResponse(
                columns=columns,
                rows=json_rows,
                row_count=len(json_rows),
                execution_time=execution_time
            )

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"RLS or validation error: {e}")
            raise HTTPException(
                status_code=500,
                detail=f"Query execution failed: {str(e)}"
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error executing SQL: {e}")
        raise HTTPException(status_code=500, detail=str(e))
