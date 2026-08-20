"""Full analysis endpoint with parallel LLM workflows"""
import asyncio
import re
import uuid
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from app.models import QueryRequest, FullAnalysisResponse, DownloadRequest
from app.services.llm_service import LLMService
from app.services.database_service import DatabaseService
from app.services.graph_service import GraphService
from app.services.retrieval_pipeline import RetrievalPipeline
from app.services.conversation_service import (
    ConversationService,
    format_conversation_context,
    merge_conversation_items,
)
from app.dependencies import (
    get_llm_service, get_database_service,
    get_graph_service, get_retrieval_pipeline,
    get_conversation_service,
)
from app.services.rls_service import RLSService
from app.dependencies import get_rls_service
from app.models import UserContext, TableIdentificationResponse, SQLGenerationResponse, QueryResultResponse, RetrievalPipelineResponse, SQLValidationResult, SQLValidationIssue
from app.services.sql_validation_service import SQLValidationService
from app.utils.query_intent import check_query_intent
from typing import List, Dict, Any, Optional
import pandas as pd
import time
import logging
from datetime import datetime
import io

logger = logging.getLogger(__name__)
router = APIRouter()

_CONNECTIVITY_PATTERNS = (
    "login timeout", "cannot open", "connection refused",
    "network-related", "transport-level", "established connection failed",
    "server was not found", "handshake failed", "ssl security error",
)

_TABLE_DISCOVERY = re.compile(
    r"\b("
    r"what (tables|data|information|datasets|records|views|objects)"
    r"|list (all |the |)(tables|data|schemas|databases|datasets|objects)"
    r"|show (all |the |me |)(tables|data|schemas|databases|datasets|objects|available)"
    r"|(tables|data|schema|datasets)( available| exist| present| in the database)"
    r"|browse (tables|data|schema|catalog)"
    r"|available (tables|data|datasets)"
    r"|describe (the )?(database|schema|catalog|tables)"
    r")\b",
    re.IGNORECASE,
)


def _build_table_discovery_reply(
    tables: List[Dict[str, Any]], query: str, start_time: float, # pyright: ignore[reportUndefinedVariable]
    thread_id: Optional[str] = None,
) -> FullAnalysisResponse:
    """Build discovery reply from Azure AI Search table docs (not local JSON)."""
    domains: Dict[str, List[str]] = {}
    for t in tables:
        domain = t.get("domain") or "Other"
        domains.setdefault(domain, []).append(t["table_name"])

    lines = ["Here are the available tables grouped by domain:\n"]
    for domain in sorted(domains.keys()):
        names = sorted(domains[domain])
        lines.append(f"**{domain}** ({len(names)} tables):")
        for tn in names:
            lines.append(f"  • `{tn}`")
        lines.append("")

    lines.append("\nYou can ask questions like:")
    from app.utils.query_intent import EXAMPLE_QUESTIONS
    for ex in EXAMPLE_QUESTIONS[:3]:
        lines.append(f"  • {ex}")

    return FullAnalysisResponse(
        query=query,
        user_context=None,
        retrieval=None,
        tables=TableIdentificationResponse(
            relevant_tables=[t["table_name"] for t in tables],
            execution_time=0.0,
        ),
        sql=SQLGenerationResponse(sql_query="", sql_explanation="", execution_time=0.0),
        results=QueryResultResponse(columns=[], rows=[], row_count=0, execution_time=0.0),
        nlp_response="\n".join(lines),
        graph=None,
        total_execution_time=time.time() - start_time,
        timestamp=datetime.now(),
        rls_applied=False,
        sql_validation=None,
        measures=[],
        thread_id=thread_id,
    )


def _empty_analysis_reply(
    query: str, message: str, start_time: float, thread_id: Optional[str] = None
) -> FullAnalysisResponse:
    """Friendly response when the user did not ask a data question."""
    return FullAnalysisResponse(
        query=query,
        user_context=None,
        retrieval=None,
        tables=TableIdentificationResponse(relevant_tables=[], execution_time=0.0),
        sql=SQLGenerationResponse(sql_query="", sql_explanation="", execution_time=0.0),
        results=QueryResultResponse(columns=[], rows=[], row_count=0, execution_time=0.0),
        nlp_response=message,
        graph=None,
        total_execution_time=time.time() - start_time,
        timestamp=datetime.now(),
        rls_applied=False,
        sql_validation=None,
        measures=[],
        thread_id=thread_id,
    )


@router.post("/", response_model=FullAnalysisResponse)
async def full_analysis(
    request: QueryRequest,
    llm_service: LLMService = Depends(get_llm_service),
    db_service: DatabaseService = Depends(get_database_service),
    graph_service: GraphService = Depends(get_graph_service),
    rls_service: RLSService = Depends(get_rls_service),
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
    conversation_service: ConversationService = Depends(get_conversation_service),
):
    start_time = time.time()
    retrieval_result = None
    thread_id = (request.thread_id or "").strip() or str(uuid.uuid4())
    conversation_context = ""
    try:
        # Intent gate — greetings / non-data chat never hit Search or SQL
        is_data, blocked_message = check_query_intent(request.query)
        if not is_data:
            logger.info("Blocked non-data query: %r", request.query)
            return _empty_analysis_reply(
                request.query, blocked_message or "", start_time, thread_id=thread_id
            )

        # Table discovery — list indexed tables from Azure AI Search (no local JSON)
        if _TABLE_DISCOVERY.search(request.query):
            logger.info("Table discovery query: %r", request.query)
            search_tables = retrieval_pipeline.list_tables()
            if not search_tables:
                raise HTTPException(
                    status_code=503,
                    detail="Azure AI Search returned no tables. Check the index / indexer.",
                )
            return _build_table_discovery_reply(
                search_tables, request.query, start_time, thread_id=thread_id
            )

        # Feature 1 + 2: last-10 + semantic (same thread), then save current question
        recent = conversation_service.get_recent(
            user_id=str(request.user_email),
            thread_id=thread_id,
            limit=10,
        )
        query_embedding = conversation_service.embed_query(request.query)
        similar = []
        if query_embedding:
            similar = conversation_service.search_similar(
                user_id=str(request.user_email),
                query_embedding=query_embedding,
                top_k=5,
                thread_id=thread_id,
            )
        conversation_service.save_question(
            user_id=str(request.user_email),
            thread_id=thread_id,
            content=request.query,
            embedding=query_embedding,
        )
        merged = merge_conversation_items(recent, similar, request.query)
        conversation_context = format_conversation_context(merged)
        if merged:
            logger.info(
                "Conversation memory: recent=%d similar=%d merged=%d thread=%s",
                len(recent),
                len(similar),
                len(merged),
                thread_id,
            )

        # Step 0: Retrieval pipeline (Azure AI Search only)
        retrieval_start = time.time()
        retrieval_query = request.query
        if merged:
            # Light context so follow-ups like "break that down for TX" still retrieve well
            prior_bits = [((r.get("content") or "").strip()) for r in merged[-3:]]
            prior_bits = [p for p in prior_bits if p]
            if prior_bits:
                retrieval_query = (
                    f"{request.query}\n(Prior questions: {' | '.join(prior_bits)})"
                )
        retrieval_result = retrieval_pipeline.retrieve(retrieval_query, top_k_tables=5)
        retrieval_time = time.time() - retrieval_start
        logger.info(f"Retrieval pipeline returned {len(retrieval_result.get('table_names', []))} tables in {retrieval_time:.3f}s")

        # Step 1: Table names from Azure Search only
        table_start = time.time()
        relevant_table_names = retrieval_result.get("table_names", [])
        table_time = time.time() - table_start

        if not relevant_table_names:
            raise HTTPException(status_code=404, detail="No relevant tables found for your query")

        # Thin schema stubs — real SQL context comes from Search content cache
        relevant_schemas = [{"table_name": n} for n in relevant_table_names]

        # Step 2: Generate SQL (sequential — must complete before parallel groups)
        sql_start = time.time()
        sql_query = llm_service.generate_sql(
            request.query,
            relevant_schemas,
            conversation_context=conversation_context or None,
        )

        if "Insufficient schema detail" in sql_query:
            raise HTTPException(status_code=400, detail="Insufficient schema detail to answer the query")

        if "NO_DATA_QUESTION" in sql_query.upper().replace(" ", ""):
            from app.utils.query_intent import non_data_reply
            return _empty_analysis_reply(
                request.query, non_data_reply(request.query), start_time, thread_id=thread_id
            )

        # SQL Validation against Azure AI Search schema (no local JSON catalog)
        sql_validation_result = None
        schema_map = {}
        try:
            schema_map = retrieval_pipeline.get_schema_map(relevant_table_names)
            validator = SQLValidationService()
            # Repair casing / near-miss column names BEFORE validation
            if schema_map:
                repaired = validator.normalize_sql_case(sql_query, schema_map)
                if repaired != sql_query:
                    logger.info("Normalized/repaired SQL identifiers from Azure Search schema")
                    sql_query = repaired
            sql_validation_result = validator.validate_with_table_columns(sql_query, schema_map)
            if not sql_validation_result.valid:
                logger.warning(f"SQL validation: {sql_validation_result.summary()}")
        except Exception as val_err:
            logger.warning(f"SQL validation error (non-blocking): {val_err}")

        # Block on unknown_table / unknown_column — both cause Fabric execution failures.
        # One regenerate attempt first (handles typos / LLM inventing columns like taskstatus.status).
        if sql_validation_result and not sql_validation_result.valid:
            blocking = [
                i for i in sql_validation_result.issues
                if i.severity == "error" and i.category in ("unknown_table", "unknown_column")
            ]
            if blocking:
                feedback = "\n".join(i.message for i in blocking)
                logger.warning(f"SQL validation errors — retrying once: {feedback}")
                try:
                    sql_query = llm_service.generate_sql(
                        request.query,
                        relevant_schemas,
                        correction_hint=feedback,
                        previous_sql=sql_query,
                        conversation_context=conversation_context or None,
                    )
                    if schema_map:
                        sql_query = validator.normalize_sql_case(sql_query, schema_map)
                    sql_validation_result = validator.validate_with_table_columns(sql_query, schema_map)
                    blocking = [
                        i for i in (sql_validation_result.issues if sql_validation_result else [])
                        if i.severity == "error" and i.category in ("unknown_table", "unknown_column")
                    ]
                except Exception as regen_err:
                    logger.warning(f"SQL regenerate failed: {regen_err}")

                if blocking:
                    logger.warning(f"Blocking execution due to SQL validation errors: {[e.message for e in blocking]}")
                    kind = "tables/columns"
                    if all(i.category == "unknown_table" for i in blocking):
                        kind = "tables"
                    elif all(i.category == "unknown_column" for i in blocking):
                        kind = "columns"
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"The generated SQL references {kind} that don't exist: "
                            f"{blocking[0].message}. Try rephrasing your question."
                        ),
                    )

        # UNION ALL + SELECT * across different tables fails on Fabric (unequal column lists).
        if (
            re.search(r"\bUNION\b", sql_query, re.IGNORECASE)
            and re.search(r"SELECT\s+(?:TOP\s+\d+\s+)?\*", sql_query, re.IGNORECASE)
        ):
            logger.warning("SQL uses UNION with SELECT * — regenerating with explicit columns")
            try:
                sql_query = llm_service.generate_sql(
                    request.query,
                    relevant_schemas,
                    correction_hint=(
                        "Do NOT use UNION/UNION ALL with SELECT *. "
                        "Either query a single best-matching table with explicit columns, "
                        "or UNION only identical explicitly-listed columns from each branch."
                    ),
                    previous_sql=sql_query,
                    conversation_context=conversation_context or None,
                )
                if schema_map:
                    validator = SQLValidationService()
                    sql_validation_result = validator.validate_with_table_columns(sql_query, schema_map)
                    if sql_validation_result.valid:
                        sql_query = validator.normalize_sql_case(sql_query, schema_map)
            except Exception as regen_err:
                logger.warning(f"UNION SELECT * regenerate failed: {regen_err}")

        # === PARALLEL GROUP A: explain_sql + (RLS + execute_sql) ===
        async def _apply_rls_and_execute():
            rls_applied_local = False
            user_context_local = None
            try:
                user_context_local = rls_service.get_user_context(request.user_email)
                if not user_context_local['org_id'] and not user_context_local['is_admin']:
                    raise HTTPException(
                        status_code=403,
                        detail=f"User '{request.user_email}' has no organization access."
                    )
                enhanced_sql, rls_applied_local = rls_service.apply_rls_filter(sql_query, request.user_email)
            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"RLS application error: {e}")
                enhanced_sql = sql_query

            try:
                exec_start = time.time()
                columns, rows, json_rows = db_service.execute_query(enhanced_sql)
                exec_time = time.time() - exec_start
            except Exception as db_err:
                err_msg = str(db_err).lower()
                if any(p in err_msg for p in _CONNECTIVITY_PATTERNS):
                    raise HTTPException(
                        status_code=503,
                        detail="Fabric database is not available. The analysis pipeline works but cannot execute against Fabric. "
                               "Please try again when the Fabric capacity is running."
                    )
                raise HTTPException(status_code=500, detail=f"Query execution failed: {str(db_err)}")

            return columns, rows, json_rows, exec_time, rls_applied_local, user_context_local

        sql_explanation_task = asyncio.to_thread(
            llm_service.explain_sql, request.query, sql_query
        )
        execute_task = _apply_rls_and_execute()

        sql_explanation, execute_result = await asyncio.gather(
            sql_explanation_task, execute_task, return_exceptions=True
        )

        if isinstance(sql_explanation, Exception):
            logger.error(f"SQL explanation failed: {sql_explanation}")
            sql_explanation = "Could not generate explanation."
            sql_time = time.time() - sql_start
        else:
            sql_time = time.time() - sql_start

        # One regenerate+re-exec on type-conversion / join errors (varchar vs int, etc.)
        if isinstance(execute_result, HTTPException) and execute_result.status_code == 500:
            err_text = str(execute_result.detail or "")
            if any(
                p in err_text.lower()
                for p in (
                    "conversion failed",
                    "varchar",
                    "data type",
                    "operand type clash",
                    "cannot convert",
                )
            ):
                logger.warning("SQL execution type error — regenerating once: %s", err_text[:240])
                try:
                    previous_sql_for_retry = sql_query
                    sql_query = llm_service.generate_sql(
                        request.query,
                        relevant_schemas,
                        correction_hint=(
                            "The previous SQL failed at execution with a data-type / conversion error. "
                            f"Database error: {err_text[:300]}\n"
                            "Rewrite using ONLY documented join relationships from the schema context. "
                            "Do not join columns with incompatible data_type (e.g. varchar vs int). "
                            "Prefer same-type keys listed in BUSINESS-VALIDATED JOIN RELATIONSHIPS. "
                            "For completed e-forms + E-Verify style questions, prefer tables that expose "
                            "completion flags (role/synonyms) joined to case tables on matching int keys."
                        ),
                        previous_sql=previous_sql_for_retry,
                        conversation_context=conversation_context or None,
                    )
                    if schema_map:
                        validator = SQLValidationService()
                        repaired = validator.normalize_sql_case(sql_query, schema_map)
                        sql_query = repaired
                        sql_validation_result = validator.validate_with_table_columns(sql_query, schema_map)
                    try:
                        sql_explanation = llm_service.explain_sql(request.query, sql_query)
                    except Exception:
                        pass
                    execute_result = await _apply_rls_and_execute()
                    sql_time = time.time() - sql_start
                except Exception as type_retry_err:
                    logger.warning(f"Type-error SQL regenerate failed: {type_retry_err}")

        if isinstance(execute_result, HTTPException):
            raise execute_result
        if isinstance(execute_result, Exception):
            raise execute_result

        columns, rows, json_rows, exec_time, rls_applied, user_context = execute_result

        # Generic empty-result retry (once): prior SQL ran but matched no rows — often a
        # wrong status interpretation (e.g. Date IS NULL vs authoritative status_flag).
        if not rows:
            logger.warning("SQL returned 0 rows — regenerating once with empty-result hint")
            try:
                previous_sql_for_retry = sql_query
                sql_query = llm_service.generate_sql(
                    request.query,
                    relevant_schemas,
                    correction_hint=(
                        "The previous SQL executed successfully but returned 0 rows. "
                        "Rewrite once using a different status interpretation: prefer columns "
                        "tagged [status_flag] / role=status_flag or boolean/int closed flags over "
                        "Date IS NULL when the question is about open/closed/pending. "
                        "If another retrieved table better matches case grain, use that and a "
                        "documented join. "
                        "If the question uses a relative date window (next N days) and DATE COLUMN "
                        "SAMPLES show lagged warehouse dates, anchor DATEADD to "
                        "(SELECT MAX(date_col) FROM the same table) instead of SYSUTCDATETIME(), "
                        "and do not add Active/Deleted filters the user did not ask for."
                    ),
                    previous_sql=previous_sql_for_retry,
                    conversation_context=conversation_context or None,
                )
                skip_reexec = False
                if schema_map:
                    validator = SQLValidationService()
                    sql_validation_result = validator.validate_with_table_columns(sql_query, schema_map)
                    blocking_retry = [
                        i for i in (sql_validation_result.issues if sql_validation_result else [])
                        if i.severity == "error" and i.category in ("unknown_table", "unknown_column")
                    ]
                    if not blocking_retry and sql_validation_result and sql_validation_result.valid:
                        sql_query = validator.normalize_sql_case(sql_query, schema_map)
                    elif blocking_retry:
                        logger.warning(
                            "Empty-result regenerate failed validation: %s",
                            [i.message for i in blocking_retry],
                        )
                        sql_query = previous_sql_for_retry
                        skip_reexec = True
                if not skip_reexec:
                    try:
                        sql_explanation = llm_service.explain_sql(request.query, sql_query)
                    except Exception as expl_err:
                        logger.warning(f"SQL explanation (empty retry) failed: {expl_err}")
                    columns, rows, json_rows, exec_time, rls_applied, user_context = await _apply_rls_and_execute()
                    sql_time = time.time() - sql_start
            except Exception as empty_retry_err:
                logger.warning(f"Empty-result SQL regenerate failed: {empty_retry_err}")

        if not rows:
            total_time = time.time() - start_time
            val = None
            if sql_validation_result:
                val = SQLValidationResult(
                    valid=True, issues=[],
                    tables_found=sql_validation_result.tables_found,
                    columns_found=sql_validation_result.columns_found,
                    joins_found=sql_validation_result.joins_found,
                )
            return FullAnalysisResponse(
                query=request.query,
                user_context=UserContext(**user_context) if user_context else None,
                retrieval=RetrievalPipelineResponse(
                    tables=retrieval_result.get("tables", []),
                    table_names=retrieval_result.get("table_names", []),
                    relationships=retrieval_result.get("relationships", []),
                    columns=retrieval_result.get("columns", []),
                    measures=retrieval_result.get("measures", []),
                    total_time=retrieval_result.get("total_time", 0),
                ),
                tables=TableIdentificationResponse(relevant_tables=relevant_table_names, execution_time=table_time),
                sql=SQLGenerationResponse(sql_query=sql_query or "", sql_explanation=sql_explanation, execution_time=sql_time, validation=val),
                results=QueryResultResponse(columns=columns or [], rows=[], row_count=0, execution_time=exec_time),
                nlp_response="The query ran successfully but no data matched your filters. Try adjusting your query or checking the exact spelling of values.",
                graph=None,
                total_execution_time=total_time,
                timestamp=datetime.now(),
                rls_applied=rls_applied,
                sql_validation=val,
                measures=retrieval_result.get("measures", []),
                thread_id=thread_id,
            )

        # === PARALLEL GROUP B: nlp_response + graph_generation ===
        # Both depend on query results, but not on each other.
        async def _generate_graph():
            if not request.generate_graph:
                return None
            try:
                df = pd.DataFrame(json_rows)
                result = await asyncio.to_thread(
                    graph_service.generate_graph,
                    user_query=request.query, df=df, llm_service=llm_service,
                )
                if result:
                    logger.info(f"Generated {result['graph_type']} chart with {len(result['suggested_insights'])} insights")
                return result
            except Exception as e:
                logger.warning(f"Graph generation failed: {e}, continuing without graph")
                return None

        nlp_task = asyncio.to_thread(
            llm_service.generate_nlp_response, request.query, json_rows, request.max_rows
        )
        graph_task = _generate_graph()

        nlp_response, graph_result = await asyncio.gather(
            nlp_task, graph_task, return_exceptions=True
        )

        if isinstance(nlp_response, Exception):
            logger.error(f"NLP response failed: {nlp_response}")
            nlp_response = "Could not generate summary."

        if isinstance(graph_result, Exception):
            logger.warning(f"Graph result exception: {graph_result}")
            graph_result = None

        total_time = time.time() - start_time

        # If Fabric returned rows, demote false-positive validation errors to warnings
        validation_model = None
        if sql_validation_result:
            from dataclasses import replace as dc_replace

            issues = list(sql_validation_result.issues)
            valid = sql_validation_result.valid
            if json_rows and not valid:
                issues = [
                    dc_replace(i, severity="warning") if i.severity == "error" else i
                    for i in issues
                ]
                valid = True
            validation_model = SQLValidationResult(
                valid=valid,
                issues=[
                    SQLValidationIssue(severity=i.severity, category=i.category, message=i.message, detail=i.detail)
                    for i in issues
                ],
                tables_found=sql_validation_result.tables_found,
                columns_found=sql_validation_result.columns_found,
                joins_found=sql_validation_result.joins_found,
            )

        return FullAnalysisResponse(
            query=request.query,
            user_context=UserContext(**user_context),
            retrieval=RetrievalPipelineResponse(
                tables=retrieval_result.get("tables", []),
                table_names=retrieval_result.get("table_names", []),
                relationships=retrieval_result.get("relationships", []),
                columns=retrieval_result.get("columns", []),
                measures=retrieval_result.get("measures", []),
                total_time=retrieval_result.get("total_time", 0),
            ),
            tables=TableIdentificationResponse(relevant_tables=relevant_table_names, execution_time=table_time),
            sql=SQLGenerationResponse(sql_query=sql_query, sql_explanation=sql_explanation, execution_time=sql_time, validation=validation_model),
            results=QueryResultResponse(columns=columns, rows=json_rows[:request.max_rows], row_count=len(json_rows), execution_time=exec_time),
            nlp_response=nlp_response,
            graph=graph_result,
            total_execution_time=total_time,
            timestamp=datetime.now(),
            rls_applied=rls_applied,
            sql_validation=validation_model,
            measures=retrieval_result.get("measures", []),
            thread_id=thread_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Analysis error: {e}", exc_info=True)
        err_msg = str(e).lower()
        if any(p in err_msg for p in _CONNECTIVITY_PATTERNS):
            raise HTTPException(
                status_code=503,
                detail="Fabric database is not available. The analysis pipeline works but cannot execute against Fabric. "
                       "Please try again when the Fabric capacity is running."
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/download-csv")
async def download_csv(
    request: DownloadRequest,
    llm_service: LLMService = Depends(get_llm_service),
    db_service: DatabaseService = Depends(get_database_service),
    rls_service: RLSService = Depends(get_rls_service),
    retrieval_pipeline: RetrievalPipeline = Depends(get_retrieval_pipeline),
):
    try:
        sql_query = None
        if request.query_type == "sql":
            if not request.sql_query:
                raise HTTPException(status_code=400, detail="sql_query field is required when query_type is 'sql'")
            logger.info(f"Using direct SQL query: {request.sql_query[:100]}...")
            sql_query = request.sql_query
            sql_upper = sql_query.upper().strip()
            dangerous_keywords = ['DROP', 'DELETE', 'TRUNCATE', 'ALTER', 'CREATE', 'UPDATE', 'INSERT']
            for keyword in dangerous_keywords:
                if keyword in sql_upper:
                    raise HTTPException(status_code=403, detail=f"SQL operation '{keyword}' is not allowed.")
            if not sql_upper.startswith('SELECT'):
                raise HTTPException(status_code=400, detail="Only SELECT queries are allowed")
        else:
            if not request.query:
                raise HTTPException(status_code=400, detail="query field is required when query_type is 'nlp'")
            logger.info(f"Processing natural language query: {request.query}")
            retrieval_result = retrieval_pipeline.retrieve(request.query, top_k_tables=5)
            relevant_table_names = retrieval_result.get("table_names", [])
            if not relevant_table_names:
                raise HTTPException(status_code=404, detail="No relevant tables found")
            relevant_schemas = [{"table_name": n} for n in relevant_table_names]
            sql_query = llm_service.generate_sql(request.query, relevant_schemas)
            if "Insufficient schema detail" in sql_query:
                raise HTTPException(status_code=400, detail="Insufficient schema detail")
            try:
                logger.info(f"Applying RLS for CSV download - User: {request.user_email}")
                user_context = rls_service.get_user_context(request.user_email)
                if not user_context['org_id'] and not user_context['is_admin']:
                    raise HTTPException(status_code=403, detail="No organization access for data export.")
                sql_query, rls_applied = rls_service.apply_rls_filter(sql_query, request.user_email)
                if rls_applied:
                    logger.info(f"RLS applied to CSV export - OrgId: {user_context['org_id']}")
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Security filter error: {str(e)}")

        try:
            columns, rows, json_rows = db_service.execute_query(sql_query)
        except Exception as db_err:
            err_msg = str(db_err).lower()
            if any(p in err_msg for p in _CONNECTIVITY_PATTERNS):
                raise HTTPException(
                    status_code=503,
                    detail="Fabric database is not available. CSV download requires a live Fabric connection."
                )
            raise
        if not rows:
            return StreamingResponse(
                iter([""]),
                media_type="text/csv",
                headers={
                    "Content-Disposition": "attachment; filename=empty_results.csv",
                    "X-Row-Count": "0",
                    "X-Query-Type": request.query_type,
                },
            )
        if len(json_rows) > request.max_rows:
            json_rows = json_rows[:request.max_rows]

        df = pd.DataFrame(json_rows)
        stream = io.StringIO()
        df.to_csv(stream, index=False)

        if request.query_type == "nlp" and request.query:
            filename = request.query[:50].replace(" ", "_").replace("?", "")
            filename = "".join(c for c in filename if c.isalnum() or c == "_")
        else:
            filename = f"query_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        return StreamingResponse(
            iter([stream.getvalue()]),
            media_type="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename={filename}.csv",
                "X-Row-Count": str(len(json_rows)),
                "X-Query-Type": request.query_type,
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"CSV download error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
