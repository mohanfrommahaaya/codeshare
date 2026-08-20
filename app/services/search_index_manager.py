"""Azure AI Search index management — create, populate, and refresh the search index"""
import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.config import settings
from app.metadata.metadata_catalog import MetadataCatalog
from app.services.vector_search_service import EmbeddingService

logger = logging.getLogger(__name__)


@dataclass
class SearchDocument:
    """One Azure AI Search document = one table (nested columns + relationships).

    Matches the clean index schema: no root-level column_name / parent_table /
    join_* fields and no separate entity_type=column|relationship documents.
    """
    id: str
    entity_type: str  # always "table" for index uploads
    table_name: str
    domain: Optional[str] = None
    workspace: Optional[str] = None
    content: str = ""
    content_vector: Optional[List[float]] = None
    business_validated: bool = False
    status: str = "active"
    last_updated: Optional[str] = None
    glossary_terms: List[str] = field(default_factory=list)
    columns: List[Dict[str, Any]] = field(default_factory=list)
    relationships: List[Dict[str, Any]] = field(default_factory=list)


class SearchIndexManager:
    """Manages the Azure AI Search index schema and document population.

    When Azure AI Search is not configured, all methods silently skip —
    the system falls back to local search.
    """

    def __init__(self):
        self.embedding_service = EmbeddingService()
        self._search_client = None
        self._index_client = None
        self._init_client()

    def _init_client(self):
        if settings.AI_SEARCH_ENABLED and settings.AI_SEARCH_ENDPOINT and settings.AI_SEARCH_API_KEY:
            try:
                from azure.search.documents import SearchClient
                from azure.search.documents.indexes import SearchIndexClient
                from azure.core.credentials import AzureKeyCredential
                credential = AzureKeyCredential(settings.AI_SEARCH_API_KEY)
                # Large 3072-dim vector uploads need longer network timeouts
                client_kwargs = {
                    "credential": credential,
                    "connection_timeout": 60,
                    "read_timeout": 300,
                }
                self._index_client = SearchIndexClient(
                    endpoint=settings.AI_SEARCH_ENDPOINT,
                    **client_kwargs,
                )
                self._search_client = SearchClient(
                    endpoint=settings.AI_SEARCH_ENDPOINT,
                    index_name=settings.AI_SEARCH_INDEX_NAME,
                    **client_kwargs,
                )
                logger.info("Azure AI Search client initialized for index management")
            except Exception as e:
                logger.warning(f"Failed to initialize Azure AI Search client: {e}")

    def is_available(self) -> bool:
        return self._search_client is not None and self._index_client is not None

    def create_or_update_index(self, recreate: bool = False) -> Dict[str, Any]:
        """
        Create or update the Azure AI Search index from env-driven settings.

        Tenant migration: change AI_SEARCH_* and EMBEDDING_DIMENSIONS in .env, then re-run.
        """
        if not self._index_client:
            return {
                "success": False,
                "error": "Azure AI Search not configured (set AI_SEARCH_ENABLED, AI_SEARCH_ENDPOINT, AI_SEARCH_API_KEY)",
            }

        try:
            from azure.search.documents.indexes.models import (
                SearchIndex,
                SimpleField,
                SearchableField,
                SearchField,
                ComplexField,
                SearchFieldDataType,
                VectorSearch,
                HnswAlgorithmConfiguration,
                VectorSearchProfile,
                SemanticSearch,
                SemanticConfiguration,
                SemanticPrioritizedFields,
                SemanticField,
                ScoringProfile,
                TextWeights,
                FreshnessScoringFunction,
                FreshnessScoringParameters,
                MagnitudeScoringFunction,
                MagnitudeScoringParameters,
                ScoringFunctionInterpolation,
            )

            index_name = settings.AI_SEARCH_INDEX_NAME

            if recreate:
                try:
                    self._index_client.delete_index(index_name)
                    logger.info(f"Deleted existing index '{index_name}'")
                except Exception as e:
                    logger.info(f"Index delete skipped (may not exist): {e}")

            # One document per table: column/relationship details live in the
            # nested complex collections below, NOT in flat root fields.
            fields = [
                SimpleField(name="id", type=SearchFieldDataType.String, key=True, filterable=False, sortable=False, facetable=False),
                SimpleField(name="entity_type", type=SearchFieldDataType.String, filterable=True, facetable=True),
                SearchableField(name="table_name", type=SearchFieldDataType.String, filterable=True, facetable=True),
                SearchableField(name="domain", type=SearchFieldDataType.String, filterable=True, facetable=True),
                SearchableField(name="workspace", type=SearchFieldDataType.String, filterable=True, facetable=True),
                SearchableField(name="content", type=SearchFieldDataType.String),
                SearchField(
                    name="content_vector",
                    type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                    searchable=True,
                    vector_search_dimensions=settings.EMBEDDING_DIMENSIONS,
                    vector_search_profile_name="default",
                ),
                SimpleField(name="business_validated", type=SearchFieldDataType.Boolean, filterable=True, sortable=True),
                SimpleField(name="status", type=SearchFieldDataType.String, filterable=True, facetable=True),
                SimpleField(name="popularity", type=SearchFieldDataType.Int32, filterable=True, sortable=True),
                SimpleField(name="last_updated", type=SearchFieldDataType.DateTimeOffset, filterable=True, sortable=True),
                SearchField(
                    name="glossary_terms",
                    type=SearchFieldDataType.Collection(SearchFieldDataType.String),
                    searchable=True,
                    filterable=False,
                    facetable=False,
                ),
                ComplexField(
                    name="columns",
                    collection=True,
                    fields=[
                        SearchableField(name="column_name", type=SearchFieldDataType.String, filterable=True),
                        SearchableField(name="business_name", type=SearchFieldDataType.String),
                        SimpleField(name="data_type", type=SearchFieldDataType.String, filterable=True),
                        SearchableField(name="column_description", type=SearchFieldDataType.String),
                        SimpleField(name="role", type=SearchFieldDataType.String, filterable=True),
                        SearchField(
                            name="synonyms",
                            type=SearchFieldDataType.Collection(SearchFieldDataType.String),
                            searchable=True,
                        ),
                        SimpleField(
                            name="sample_values",
                            type=SearchFieldDataType.Collection(SearchFieldDataType.String),
                        ),
                    ],
                ),
                ComplexField(
                    name="relationships",
                    collection=True,
                    fields=[
                        SimpleField(name="relationship_id", type=SearchFieldDataType.String, filterable=True),
                        SimpleField(name="role", type=SearchFieldDataType.String, filterable=True),
                        SearchableField(name="related_table", type=SearchFieldDataType.String, filterable=True),
                        SearchableField(name="parent_table", type=SearchFieldDataType.String, filterable=True),
                        SearchableField(name="child_table", type=SearchFieldDataType.String, filterable=True),
                        SimpleField(name="parent_column", type=SearchFieldDataType.String, filterable=True),
                        SimpleField(name="child_column", type=SearchFieldDataType.String, filterable=True),
                        SimpleField(name="join_type", type=SearchFieldDataType.String, filterable=True),
                        SearchableField(name="join_condition", type=SearchFieldDataType.String),
                        SearchableField(name="description", type=SearchFieldDataType.String),
                        SimpleField(name="source", type=SearchFieldDataType.String, filterable=True),
                    ],
                ),
            ]

            vector_search = VectorSearch(
                algorithms=[HnswAlgorithmConfiguration(name="default")],
                profiles=[VectorSearchProfile(name="default", algorithm_configuration_name="default")],
            )

            semantic_search = SemanticSearch(
                configurations=[
                    SemanticConfiguration(
                        name="default",
                        prioritized_fields=SemanticPrioritizedFields(
                            title_field=SemanticField(field_name="table_name"),
                            content_fields=[
                                SemanticField(field_name="content"),
                            ],
                            keywords_fields=[
                                SemanticField(field_name="glossary_terms"),
                            ],
                        ),
                    )
                ]
            )

            scoring_profiles = [
                ScoringProfile(
                    name=settings.AI_SEARCH_SCORING_PROFILE,
                    text_weights=TextWeights(
                        weights={
                            "table_name": 5.0,
                            "content": 1.0,
                            "glossary_terms": 3.0,
                        }
                    ),
                    functions=[
                        FreshnessScoringFunction(
                            field_name="last_updated",
                            boost=1.5,
                            parameters=FreshnessScoringParameters(boosting_duration="P30D"),
                            interpolation=ScoringFunctionInterpolation.LINEAR,
                        ),
                        MagnitudeScoringFunction(
                            field_name="popularity",
                            boost=2.0,
                            parameters=MagnitudeScoringParameters(
                                boosting_range_start=0,
                                boosting_range_end=1000,
                                should_boost_beyond_range_by_constant=True,
                            ),
                            interpolation=ScoringFunctionInterpolation.LINEAR,
                        ),
                    ],
                )
            ]

            index = SearchIndex(
                name=index_name,
                fields=fields,
                vector_search=vector_search,
                semantic_search=semantic_search,
                scoring_profiles=scoring_profiles,
            )

            result = self._index_client.create_or_update_index(index)
            logger.info(f"Index '{result.name}' created/updated successfully")
            return {
                "success": True,
                "index_name": result.name,
                "fields": len(result.fields or []),
                "vector_dimensions": settings.EMBEDDING_DIMENSIONS,
                "semantic_config": "default",
                "endpoint": settings.AI_SEARCH_ENDPOINT,
            }
        except Exception as e:
            logger.error(f"Failed to create/update index: {e}")
            return {"success": False, "error": str(e)}

    def get_index_schema(self) -> Dict[str, Any]:
        """Return the Azure AI Search index schema definition."""
        return {
            "name": settings.AI_SEARCH_INDEX_NAME,
            "fields": [
                {"name": "id", "type": "Edm.String", "key": True, "searchable": False, "filterable": False, "sortable": False, "facetable": False},
                {"name": "entity_type", "type": "Edm.String", "searchable": False, "filterable": True, "facetable": True},
                {"name": "table_name", "type": "Edm.String", "searchable": True, "filterable": True, "sortable": False, "facetable": True},
                {"name": "domain", "type": "Edm.String", "searchable": True, "filterable": True, "facetable": True},
                {"name": "workspace", "type": "Edm.String", "searchable": True, "filterable": True, "facetable": True},
                {"name": "content", "type": "Edm.String", "searchable": True, "filterable": False},
                {"name": "content_vector", "type": "Collection(Edm.Single)", "searchable": True, "dimensions": settings.EMBEDDING_DIMENSIONS, "vector_search_profile": "default"},
                {"name": "business_validated", "type": "Edm.Boolean", "filterable": True, "sortable": True},
                {"name": "status", "type": "Edm.String", "filterable": True, "facetable": True},
                {"name": "popularity", "type": "Edm.Int32", "sortable": True, "filterable": True},
                {"name": "last_updated", "type": "Edm.DateTimeOffset", "sortable": True, "filterable": True},
                {"name": "glossary_terms", "type": "Collection(Edm.String)", "searchable": True},
                {
                    "name": "columns",
                    "type": "Collection(Edm.ComplexType)",
                    "fields": [
                        {"name": "column_name", "type": "Edm.String", "searchable": True, "filterable": True},
                        {"name": "business_name", "type": "Edm.String", "searchable": True},
                        {"name": "data_type", "type": "Edm.String", "filterable": True},
                        {"name": "column_description", "type": "Edm.String", "searchable": True},
                        {"name": "role", "type": "Edm.String", "filterable": True},
                        {"name": "synonyms", "type": "Collection(Edm.String)", "searchable": True},
                        {"name": "sample_values", "type": "Collection(Edm.String)"},
                    ],
                },
                {
                    "name": "relationships",
                    "type": "Collection(Edm.ComplexType)",
                    "fields": [
                        {"name": "relationship_id", "type": "Edm.String", "filterable": True},
                        {"name": "role", "type": "Edm.String", "filterable": True},
                        {"name": "related_table", "type": "Edm.String", "searchable": True, "filterable": True},
                        {"name": "parent_table", "type": "Edm.String", "searchable": True, "filterable": True},
                        {"name": "child_table", "type": "Edm.String", "searchable": True, "filterable": True},
                        {"name": "parent_column", "type": "Edm.String", "filterable": True},
                        {"name": "child_column", "type": "Edm.String", "filterable": True},
                        {"name": "join_type", "type": "Edm.String", "filterable": True},
                        {"name": "join_condition", "type": "Edm.String", "searchable": True},
                        {"name": "description", "type": "Edm.String", "searchable": True},
                        {"name": "source", "type": "Edm.String", "filterable": True},
                    ],
                },
            ],
            "vector_search": {
                "algorithms": [
                    {"name": "default", "kind": "hnsw", "hnsw_parameters": {"m": 4, "ef_construction": 400, "ef_search": 500}}
                ],
                "profiles": [
                    {"name": "default", "algorithm": "default"}
                ]
            },
            "semantic": {
                "configurations": [
                    {
                        "name": "default",
                        "prioritized_fields": {
                            "title_field": "table_name",
                            "content_fields": ["content"],
                            "keywords_fields": ["glossary_terms"],
                        }
                    }
                ]
            },
            "scoringProfiles": [
                {
                    "name": settings.AI_SEARCH_SCORING_PROFILE,
                    "text": {
                        "weights": {
                            "table_name": 5.0,
                            "content": 1.0,
                            "glossary_terms": 3.0
                        }
                    },
                    "functions": [
                        {
                            "type": "freshness",
                            "fieldName": "last_updated",
                            "boost": 1.5,
                            "interpolation": "linear",
                            "freshness": {
                                "boostingDuration": "P30D"
                            }
                        },
                        {
                            "type": "magnitude",
                            "fieldName": "popularity",
                            "boost": 2.0,
                            "interpolation": "linear",
                            "magnitude": {
                                "boostingRangeStart": 0,
                                "boostingRangeEnd": 1000,
                                "constantBoostBeyondRange": True
                            }
                        }
                    ]
                }
            ],
        }

    def build_documents(self, catalog: MetadataCatalog) -> List[SearchDocument]:
        """Build one Search document per active table (nested columns + relationships).

        Glossary terms and measures that map to a table are folded into that table's
        content / glossary_terms — they are not separate index documents.
        """
        documents: List[SearchDocument] = []

        # Pre-index relationships by table involvement (nested on each side)
        rels_by_table: Dict[str, List[Dict[str, Any]]] = {}
        for relationship in catalog.relationships:
            if relationship.status.value != "active":
                continue
            base = {
                "relationship_id": relationship.relationship_id,
                "parent_table": relationship.parent_table,
                "child_table": relationship.child_table,
                "parent_column": relationship.parent_column or "",
                "child_column": relationship.child_column or "",
                "join_type": relationship.join_type or "LEFT JOIN",
                "join_condition": relationship.join_condition or "",
                "description": relationship.description or "",
                "source": "catalog",
            }
            rels_by_table.setdefault(relationship.parent_table, []).append({
                **base,
                "role": "parent",
                "related_table": relationship.child_table,
            })
            rels_by_table.setdefault(relationship.child_table, []).append({
                **base,
                "role": "child",
                "related_table": relationship.parent_table,
            })

        glossary_by_table: Dict[str, List[str]] = {}
        glossary_text_by_table: Dict[str, List[str]] = {}
        for entry in catalog.glossary:
            if entry.status.value != "active":
                continue
            terms = [entry.term] + list(entry.synonyms or [])
            blurb = f"{entry.term}: {entry.definition or ''}".strip()
            for tn in entry.mapped_tables or []:
                glossary_by_table.setdefault(tn, []).extend(terms)
                glossary_text_by_table.setdefault(tn, []).append(blurb)

        measures_by_table: Dict[str, List[str]] = {}
        for measure in catalog.measures:
            if measure.status.value != "active":
                continue
            measures_by_table.setdefault(measure.table_name, []).append(
                f"{measure.measure_name} = {measure.definition} ({measure.description or ''})".strip()
            )

        for table in catalog.tables:
            if table.status.value != "active":
                continue

            nested_columns: List[Dict[str, Any]] = []
            col_lines: List[str] = []
            for col in table.columns:
                role = col.role
                if not role:
                    if col.is_primary_key:
                        role = "pk"
                    elif col.is_foreign_key:
                        role = "fk"
                    elif col.is_metric:
                        role = "metric"
                    elif col.is_dimension:
                        role = "dimension"
                    elif col.is_date:
                        role = "date"
                    else:
                        role = ""
                nested_columns.append({
                    "column_name": col.column_name,
                    "business_name": col.business_name or "",
                    "data_type": col.data_type or "",
                    "column_description": col.column_description or "",
                    "role": role or "",
                    "synonyms": list(col.synonyms or []),
                    "sample_values": [str(v) for v in (col.sample_values or [])][:5],
                })
                line = f"{col.column_name} ({col.data_type})"
                if col.column_description:
                    line += f": {col.column_description}"
                if role:
                    line += f" [{role}]"
                col_lines.append(line)

            g_terms = list(dict.fromkeys(
                list(table.glossary_terms or []) + glossary_by_table.get(table.table_name, [])
            ))
            rel_payloads = rels_by_table.get(table.table_name, [])
            measure_lines = measures_by_table.get(table.table_name, [])
            glossary_lines = glossary_text_by_table.get(table.table_name, [])

            content_parts = [
                f"Table: {table.table_name}.",
                table.table_description or "",
                f"Domain: {table.domain or ''}. Workspace: {table.workspace or ''}.",
                f"Department: {table.department or ''}. Grain: {table.grain or ''}.",
                f"Columns: {'; '.join(col_lines)}." if col_lines else "",
                f"Key Dimensions: {', '.join(table.key_dimensions)}." if table.key_dimensions else "",
                f"Key Metrics: {', '.join(table.key_metrics)}." if table.key_metrics else "",
            ]
            if measure_lines:
                content_parts.append("Measures: " + " | ".join(measure_lines) + ".")
            if glossary_lines:
                content_parts.append("Glossary: " + " | ".join(glossary_lines) + ".")
            if rel_payloads:
                join_bits = [
                    f"{r.get('join_type')} {r.get('parent_table')}->{r.get('child_table')} ON {r.get('join_condition')}"
                    for r in rel_payloads
                ]
                content_parts.append("Joins: " + " ; ".join(join_bits) + ".")

            content = " ".join(p for p in content_parts if p).strip()

            documents.append(SearchDocument(
                id=self._table_doc_id(table.table_name),
                entity_type="table",
                table_name=table.table_name,
                domain=table.domain,
                workspace=table.workspace,
                content=content,
                business_validated=True,
                status=table.status.value,
                glossary_terms=g_terms,
                columns=nested_columns,
                relationships=rel_payloads,
            ))

        return documents

    def generate_embeddings(self, documents: List[SearchDocument]) -> List[SearchDocument]:
        """Generate vector embeddings for document content."""
        if not self.embedding_service.is_available():
            logger.warning("Embedding service not available — skipping vector generation")
            return documents

        texts = [d.content for d in documents]
        embeddings = self.embedding_service.generate_embeddings_batch(texts)
        for doc, emb in zip(documents, embeddings):
            doc.content_vector = emb
        return documents

    def get_all_document_ids(self) -> List[str]:
        """Return every document id currently in the index (paginated automatically
        by the SDK). Used to reconcile the index against a freshly built document set
        and find stale documents that no longer correspond to any source entity."""
        if not self.is_available():
            return []
        ids: List[str] = []
        results = self._search_client.search(search_text="*", select=["id"], include_total_count=False)
        for r in results:
            ids.append(r["id"])
        return ids

    def delete_documents(self, doc_ids: List[str]) -> bool:
        """Delete documents from the index by id (e.g. stale entries no longer
        produced by build_documents())."""
        if not doc_ids:
            return True
        if not self.is_available():
            logger.warning("Azure AI Search not configured — skipping index delete")
            return False
        try:
            batch_size = 100
            total_failed = 0
            for i in range(0, len(doc_ids), batch_size):
                batch = doc_ids[i:i + batch_size]
                result = self._search_client.delete_documents(documents=[{"id": doc_id} for doc_id in batch])
                total_failed += sum(1 for r in result if not r.succeeded)
            logger.info(f"Deleted {len(doc_ids) - total_failed}/{len(doc_ids)} stale documents")
            return total_failed == 0
        except Exception as e:
            logger.error(f"Document deletion failed: {e}")
            return False

    def upload_documents(self, documents: List[SearchDocument]) -> bool:
        """Upload documents to the Azure AI Search index."""
        if not self.is_available():
            logger.warning("Azure AI Search not configured — skipping index upload")
            return False

        try:
            now = datetime.now(timezone.utc).isoformat()
            docs_json = []
            for d in documents:
                docs_json.append({
                    "id": d.id,
                    "entity_type": d.entity_type or "table",
                    "table_name": d.table_name or "",
                    "domain": d.domain,
                    "workspace": d.workspace,
                    "content": d.content or "",
                    "content_vector": d.content_vector,
                    "business_validated": bool(d.business_validated),
                    "status": d.status or "active",
                    "popularity": 0,
                    "last_updated": d.last_updated or now,
                    "glossary_terms": d.glossary_terms or [],
                    "columns": d.columns or [],
                    "relationships": d.relationships or [],
                })

            # Small batches: each doc carries a 3072-float vector (~12KB+); large batches time out
            batch_size = 8
            total_succeeded = 0
            total_failed = 0
            for i in range(0, len(docs_json), batch_size):
                batch = docs_json[i:i + batch_size]
                batch_num = i // batch_size + 1
                total_batches = (len(docs_json) + batch_size - 1) // batch_size
                try:
                    result = self._search_client.upload_documents(documents=batch)
                    total_succeeded += sum(1 for r in result if r.succeeded)
                    total_failed += sum(1 for r in result if not r.succeeded)
                    logger.info(f"Upload batch {batch_num}/{total_batches}: ok")
                except Exception as batch_err:
                    logger.error(f"Upload batch {batch_num}/{total_batches} failed: {batch_err}")
                    # Retry once with even smaller half-batch
                    half = max(1, len(batch) // 2)
                    for j in range(0, len(batch), half):
                        sub = batch[j:j + half]
                        try:
                            result = self._search_client.upload_documents(documents=sub)
                            total_succeeded += sum(1 for r in result if r.succeeded)
                            total_failed += sum(1 for r in result if not r.succeeded)
                        except Exception as sub_err:
                            logger.error(f"Sub-batch upload failed: {sub_err}")
                            total_failed += len(sub)

            logger.info(f"Index upload: {total_succeeded} succeeded, {total_failed} failed out of {len(docs_json)}")
            return total_failed == 0
        except Exception as e:
            logger.error(f"Index upload failed: {e}")
            return False

    def _table_doc_id(self, table_name: str) -> str:
        """Stable Azure Search key matching Fabric automation (`table_<name>`)."""
        safe = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in table_name)
        return f"table_{safe}"
