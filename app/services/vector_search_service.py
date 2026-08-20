"""Vector search service for embedding-based table and column retrieval"""
# import json
import logging
from typing import List, Dict, Optional, Any, Set
import re

from app.config import settings
from app.metadata.metadata_catalog import MetadataCatalog, MetadataTable, MetadataGlossaryEntry
# from app.services.popularity_tracker import get_popularity_tracker

try:
    from azure.search.documents.models import VectorizedQuery
except ImportError:
    VectorizedQuery = None

logger = logging.getLogger(__name__)


class EmbeddingService:
    """Generates embeddings using Azure OpenAI embedding models"""

    def __init__(self):
        self._client = None
        self._initialized = False
        self._init_client()

    def _init_client(self):
        try:
            if settings.ENDPOINT_URL_EMBED and settings.AZURE_OPENAI_API_KEY_EMBED:
                from openai import AzureOpenAI
                self._client = AzureOpenAI(
                    azure_endpoint=settings.ENDPOINT_URL_EMBED,
                    api_key=settings.AZURE_OPENAI_API_KEY_EMBED,
                    api_version="2025-01-01-preview",
                )
                self._initialized = True
                logger.info("Embedding service initialized")
            else:
                logger.warning("Embedding endpoint not configured, embeddings disabled")
        except Exception as e:
            logger.warning(f"Failed to initialize embedding client: {e}")

    def is_available(self) -> bool:
        return self._initialized and self._client is not None

    def generate_embedding(self, text: str) -> Optional[List[float]]:
        if not self.is_available():
            return None
        try:
            response = self._client.embeddings.create(
                model=settings.DEPLOYMENT_NAME_EMBED,
                input=text,
                dimensions=settings.EMBEDDING_DIMENSIONS,
            )
            return response.data[0].embedding
        except Exception as e:
            logger.error(f"Embedding generation failed: {e}")
            return None

    def generate_embeddings_batch(self, texts: List[str]) -> List[Optional[List[float]]]:
        if not self.is_available():
            return [None] * len(texts)
        results = []
        for text in texts:
            results.append(self.generate_embedding(text))
        return results


class LocalVectorSearch:
    """
    Local fallback vector search when Azure AI Search is not available.
    Uses simple keyword matching and scoring based on glossary terms.
    """

    def __init__(self, catalog: MetadataCatalog):
        self.catalog = catalog
        self._build_index()

    def _build_index(self):
        self._table_profiles = []
        for table in self.catalog.tables:
            profile_text = self._build_table_profile(table)
            self._table_profiles.append({
                "table_name": table.table_name,
                "domain": table.domain or "",
                "description": table.table_description or "",
                "profile": profile_text,
                "glossary_terms": table.glossary_terms,
            })

    def _build_table_profile(self, table: MetadataTable) -> str:
        text = f"{table.table_name}: {table.table_description or ''}"
        text += f" domain: {table.domain or ''}"
        text += f" workspace: {table.workspace or ''}"
        text += f" department: {table.department or ''}"
        col_parts = []
        for c in table.columns:
            if c.is_metric or c.is_dimension or c.is_date:
                entry = c.column_name
                if c.column_description:
                    entry += f" ({c.column_description})"
                col_parts.append(entry)
        if col_parts:
            text += " columns: " + ", ".join(col_parts)
        if table.key_dimensions:
            text += " dimensions: " + ", ".join(table.key_dimensions)
        if table.key_metrics:
            text += " metrics: " + ", ".join(table.key_metrics)
        return text

    def search_tables(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        query_lower = query.lower().strip()
        stop_words = {"a", "an", "the", "is", "are", "was", "were", "be", "been",
                      "by", "for", "of", "in", "on", "at", "to", "with", "and",
                      "or", "but", "not", "all", "show", "get", "give", "list",
                      "me", "my", "your", "each", "every", "some", "any", "do",
                      "does", "did", "has", "have", "had", "can", "could",
                      "will", "would", "shall", "should", "may", "might"}

        words = [w for w in query_lower.split()
                 if w not in stop_words and len(w) > 1]
        query_terms = set(words)

        scored = []
        for profile in self._table_profiles:
            score = 0.0
            profile_text_lower = profile["profile"].lower()
            table_name_lower = profile["table_name"].lower()
            domain_lower = profile["domain"].lower()

            # 1. Exact table name match — highest confidence
            if query_lower == table_name_lower:
                score += 3.0
            elif table_name_lower in query_lower or query_lower in table_name_lower:
                score += 2.0

            # 2. Phrase match — check if the cleaned query (minus stop words)
            #    appears as a substring in the profile
            cleaned_query = " ".join(words)
            if len(cleaned_query) > 3 and cleaned_query in profile_text_lower:
                score += 1.5

            # 3. Individual term matching against full profile
            for qt in query_terms:
                if qt in profile_text_lower:
                    score += 0.3
                if qt in table_name_lower:
                    score += 0.5
                if qt in domain_lower:
                    score += 0.4
                for gt in profile["glossary_terms"]:
                    if qt in gt.lower():
                        score += 0.6

            # 4. Glossary term and synonym matching against the raw query
            for entry in self.catalog.glossary:
                if profile["table_name"] in entry.mapped_tables:
                    if entry.term.lower() in query_lower:
                        score += 0.8
                    for syn in entry.synonyms:
                        if syn.lower() in query_lower:
                            score += 0.7

            if score > 0:
                scored.append((score, profile))

        scored.sort(key=lambda x: -x[0])
        return [
            {
                "table_name": s["table_name"],
                "domain": s["domain"],
                "description": s["description"],
                "score": round(score, 3),
            }
            for score, s in scored[:top_k]
        ]

    def search_columns(self, query: str, table_names: List[str], top_k: int = 10) -> List[Dict[str, Any]]:
        query_lower = query.lower()
        query_terms = set(query_lower.split())

        scored = []
        for table in self.catalog.tables:
            if table.table_name not in table_names:
                continue
            for col in table.columns:
                score = 0.0
                col_text = f"{col.column_name} {col.column_description}".lower()
                for qt in query_terms:
                    if qt in col_text:
                        score += 0.3
                    if qt in col.column_name.lower():
                        score += 0.5
                if col.is_metric:
                    score += 0.1
                if col.is_dimension:
                    score += 0.1
                if score > 0:
                    scored.append((score, col, table.table_name))

        scored.sort(key=lambda x: -x[0])
        return [
            {
                "table_name": table_name,
                "column_name": col.column_name,
                "data_type": col.data_type,
                "description": col.column_description,
                "is_metric": col.is_metric,
                "is_dimension": col.is_dimension,
                "is_date": col.is_date,
                "score": round(score, 3),
            }
            for score, col, table_name in scored[:top_k]
        ]


class VectorSearchService:
    """
    Vector search service that uses Azure AI Search as the primary source.
    Falls back to local keyword search only when a catalog is provided.
    """

    def __init__(self, catalog: Optional[MetadataCatalog] = None):
        self.catalog = catalog
        self.embedding_service = EmbeddingService()
        self.local_search = LocalVectorSearch(catalog) if catalog else None
        self._search_client = None
        self._init_azure_search()

    def _init_azure_search(self):
        if settings.AI_SEARCH_ENABLED and settings.AI_SEARCH_ENDPOINT and settings.AI_SEARCH_API_KEY:
            try:
                from azure.search.documents import SearchClient
                from azure.core.credentials import AzureKeyCredential
                self._search_client = SearchClient(
                    endpoint=settings.AI_SEARCH_ENDPOINT,
                    index_name=settings.AI_SEARCH_INDEX_NAME,
                    credential=AzureKeyCredential(settings.AI_SEARCH_API_KEY),
                )
                logger.info("Azure AI Search client initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize Azure AI Search: {e}")
                self._search_client = None
        else:
            logger.info("Azure AI Search not configured, using local search fallback")

    def is_azure_search_available(self) -> bool:
        return self._search_client is not None

    def search_tables(
        self, query: str, top_k: int = 5,
        domain_filter: Optional[str] = None,
        workspace_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:

        if self.is_azure_search_available():
            return self._azure_search_tables(query, top_k, domain_filter, workspace_filter)
        if self.local_search:
            result = self.local_search.search_tables(query, top_k)
            if domain_filter or workspace_filter:
                filtered = []
                for r in result:
                    if domain_filter and r.get("domain") != domain_filter:
                        continue
                    if workspace_filter and r.get("workspace") != workspace_filter:
                        continue
                    filtered.append(r)
                result = filtered
            return result
        return []

    def get_schema_map(self, table_names: List[str]) -> Dict[str, Set[str]]:
        """Fetch column names per table from Azure AI Search (for SQL validation).

        Returns {table_name: {column_name, ...}} using the structured `columns`
        collection nested on each table document. Falls back to parsing table
        `content` when the nested collection is empty.
        """
        if not table_names:
            return {}

        schema: Dict[str, Set[str]] = {t: set() for t in table_names}
        lower_to_canon = {t.lower(): t for t in table_names}

        if not self.is_azure_search_available():
            return schema

        try:
            table_filter = " or ".join(f"table_name eq '{t}'" for t in table_names)

            table_results = self._search_client.search(
                search_text="*",
                filter=f"entity_type eq 'table' and ({table_filter})",
                select=["table_name", "columns/column_name", "content"],
                top=len(table_names),
            )
            for r in table_results:
                tn = r.get("table_name")
                canon = lower_to_canon.get((tn or "").lower())
                if not canon:
                    continue
                # Structured truth: nested columns[] on the table doc
                for col in r.get("columns") or []:
                    cn = (col or {}).get("column_name")
                    if cn:
                        schema[canon].add(cn)
                # Fallback for docs indexed before the nested fields existed
                if not schema[canon]:
                    parsed = self._parse_columns_from_content(r.get("content") or "")
                    if parsed:
                        schema[canon].update(parsed)

            logger.info(
                "Search schema map: %s",
                {t: len(cols) for t, cols in schema.items()},
            )
            return schema
        except Exception as e:
            logger.error(f"Azure Search get_schema_map failed: {e}")
            return schema

    @staticmethod
    def _parse_columns_from_content(content: str) -> Set[str]:
        """Extract column names from indexed table content text.

        Supports:
        - New: Columns: col (Biz): desc [e.g. a, b]; col2 (Biz): desc ...
        - Legacy: Columns: col: desc, col2: desc. Key Dimensions: ...
        """
        m = re.search(
            r"Columns:\s*(.+?)(?:\.\s*Key Dimensions|\.\s*Key Metrics|Also called:|$)",
            content,
            re.IGNORECASE | re.DOTALL,
        )
        if not m:
            return set()
        chunk = m.group(1).strip().rstrip(".")
        cols: Set[str] = set()

        # Semicolon-separated column blocks (current per-table index format)
        if ";" in chunk:
            for part in chunk.split(";"):
                part = part.strip()
                if not part:
                    continue
                cm = re.match(r"^([A-Za-z_][\w]*)\b", part)
                if cm:
                    cols.add(cm.group(1))
            if cols:
                return cols

        # Legacy comma / "name: desc" format
        for part in re.finditer(r"(?:^|,)\s*([A-Za-z_][\w]*)\s*(?::|,|$)", chunk):
            cols.add(part.group(1))
        return cols

    def get_tables_by_name(self, table_names: List[str]) -> List[Dict[str, Any]]:
        """Fetch specific table docs by exact name (for intent pinning)."""
        if not table_names or not self.is_azure_search_available():
            return []
        try:
            filt = "entity_type eq 'table' and (" + " or ".join(
                f"table_name eq '{t}'" for t in table_names
            ) + ")"
            results = self._search_client.search(
                search_text="*",
                filter=filt,
                select=["id", "entity_type", "table_name", "domain", "workspace", "content"],
                top=len(table_names),
            )
            return [
                {
                    "table_name": r["table_name"],
                    "domain": r.get("domain", ""),
                    "workspace": r.get("workspace", ""),
                    "content": r.get("content", ""),
                    "description": r.get("content", ""),
                    "score": r.get("@search.score", 0),
                }
                for r in results
                if r.get("table_name")
            ]
        except Exception as e:
            logger.error(f"Azure Search get_tables_by_name failed: {e}")
            return []

    def get_relationships_map(
        self, table_names: List[str]
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Nested relationships[] per table from the clean index."""
        out: Dict[str, List[Dict[str, Any]]] = {t: [] for t in table_names}
        if not table_names or not self.is_azure_search_available():
            return out
        try:
            filt = "entity_type eq 'table' and (" + " or ".join(
                f"table_name eq '{t}'" for t in table_names
            ) + ")"
            results = self._search_client.search(
                search_text="*",
                filter=filt,
                select=["table_name", "relationships"],
                top=len(table_names),
            )
            for r in results:
                tn = r.get("table_name")
                if not tn:
                    continue
                out[tn] = list(r.get("relationships") or [])
            return out
        except Exception as e:
            logger.error(f"Azure Search get_relationships_map failed: {e}")
            return out

    def get_columns_map(
        self, table_names: List[str]
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Nested columns[] (role/synonyms/description) per table from the clean index."""
        out: Dict[str, List[Dict[str, Any]]] = {t: [] for t in table_names}
        if not table_names or not self.is_azure_search_available():
            return out
        try:
            filt = "entity_type eq 'table' and (" + " or ".join(
                f"table_name eq '{t}'" for t in table_names
            ) + ")"
            results = self._search_client.search(
                search_text="*",
                filter=filt,
                select=["table_name", "columns"],
                top=len(table_names),
            )
            for r in results:
                tn = r.get("table_name")
                if not tn:
                    continue
                out[tn] = list(r.get("columns") or [])
            return out
        except Exception as e:
            logger.error(f"Azure Search get_columns_map failed: {e}")
            return out

    def list_tables(self, top: int = 100) -> List[Dict[str, Any]]:
        """List all table documents from Azure AI Search (for discovery / browsing)."""
        if self.is_azure_search_available():
            try:
                results = self._search_client.search(
                    search_text="*",
                    filter="entity_type eq 'table'",
                    select=["table_name", "domain", "workspace"],
                    top=top,
                )
                tables: List[Dict[str, Any]] = []
                seen = set()
                for r in results:
                    name = r.get("table_name")
                    if not name or name in seen:
                        continue
                    seen.add(name)
                    tables.append({
                        "table_name": name,
                        "domain": r.get("domain") or "Other",
                        "workspace": r.get("workspace") or "",
                    })
                tables.sort(key=lambda t: (t["domain"].lower(), t["table_name"].lower()))
                return tables
            except Exception as e:
                logger.error(f"Azure Search list_tables failed: {e}")
                return []

        if self.catalog:
            return sorted(
                [
                    {
                        "table_name": t.table_name,
                        "domain": t.domain or "Other",
                        "workspace": getattr(t, "workspace", None) or "",
                    }
                    for t in self.catalog.tables
                ],
                key=lambda t: (t["domain"].lower(), t["table_name"].lower()),
            )
        return []

    def search_columns(self, query: str, table_names: List[str], top_k: int = 10) -> List[Dict[str, Any]]:
        if self.is_azure_search_available():
            return self._azure_search_columns(query, table_names, top_k)
        return self.local_search.search_columns(query, table_names, top_k) if self.local_search else []

    def search_with_facets(
        self, query: str, top_k: int = 5,
        domain_filter: Optional[str] = None,
        workspace_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search tables and return results with facet counts for exploratory browsing.

        Facets provide aggregate counts per field (domain, status)
        so users can narrow their search before typing.
        """
        results = self.search_tables(query, top_k, domain_filter, workspace_filter)

        if self.is_azure_search_available():
            return self._azure_search_with_facets(query, top_k, domain_filter, workspace_filter)

        facets = self._compute_local_facets(query, domain_filter, workspace_filter)
        return {"results": results, "facets": facets}

    def _compute_local_facets(
        self, query: str,
        domain_filter: Optional[str] = None,
        workspace_filter: Optional[str] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Compute facet counts from the in-memory metadata catalog (local fallback)."""
        if not self.catalog:
            return {}
        facets = {}

        domain_counts: Dict[str, int] = {}
        department_counts: Dict[str, int] = {}
        status_counts: Dict[str, int] = {}

        for table in self.catalog.tables:
            domain = table.domain or "unknown"
            department = table.department or "unknown"
            status = table.status.value if table.status else "unknown"

            domain_counts[domain] = domain_counts.get(domain, 0) + 1
            department_counts[department] = department_counts.get(department, 0) + 1
            status_counts[status] = status_counts.get(status, 0) + 1

        facets["domain"] = [{"value": k, "count": v} for k, v in sorted(domain_counts.items(), key=lambda x: -x[1])]
        facets["department"] = [{"value": k, "count": v} for k, v in sorted(department_counts.items(), key=lambda x: -x[1])]
        facets["status"] = [{"value": k, "count": v} for k, v in sorted(status_counts.items(), key=lambda x: -x[1])]

        return facets

    def _azure_search_with_facets(
        self, query: str, top_k: int = 5,
        domain_filter: Optional[str] = None,
        workspace_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search Azure AI Search with facet counts for exploratory browsing."""
        try:
            vector = self.embedding_service.generate_embedding(query)
            filter_parts = ["entity_type eq 'table'"]
            if domain_filter:
                filter_parts.append(f"domain eq '{domain_filter}'")
            if workspace_filter:
                filter_parts.append(f"workspace eq '{workspace_filter}'")
            filter_expr = " and ".join(filter_parts) if len(filter_parts) > 1 else filter_parts[0]

            results = self._search_client.search(
                search_text=query,
                vector_queries=[VectorizedQuery(vector=vector, k_nearest_neighbors=top_k, fields="content_vector", exhaustive=True)] if vector and VectorizedQuery else None,
                filter=filter_expr,
                facets=["domain", "status"],
                select=["id", "entity_type", "table_name", "domain", "workspace", "content"],
                top=top_k,
                query_type="semantic" if settings.AI_SEARCH_ENABLED else "simple",
                semantic_configuration_name="default" if settings.AI_SEARCH_ENABLED else None,
                scoring_profile=settings.AI_SEARCH_SCORING_PROFILE,
            )

            table_results = [
                {
                    "table_name": r["table_name"],
                    "domain": r.get("domain", ""),
                    "workspace": r.get("workspace", ""),
                    "content": r.get("content", ""),
                    "description": r.get("content", ""),
                    "score": r["@search.score"],
                }
                for r in results
            ]

            facet_results = results.get_facets() if hasattr(results, 'get_facets') else {}
            facets = {}
            for field, facet_list in facet_results.items():
                facets[field] = [{"value": f["value"], "count": f["count"]} for f in facet_list]

            return {"results": table_results, "facets": facets}

        except Exception as e:
            logger.error(f"Azure faceted search failed: {e}, falling back to local facets")
            results = self.local_search.search_tables(query, top_k) if self.local_search else []
            facets = self._compute_local_facets(query, domain_filter, workspace_filter)
            return {"results": results, "facets": facets}

    def _azure_search_tables(
        self, query: str, top_k: int = 5,
        domain_filter: Optional[str] = None,
        workspace_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        try:
            vector = self.embedding_service.generate_embedding(query)
            filter_parts = ["entity_type eq 'table'"]
            if domain_filter:
                filter_parts.append(f"domain eq '{domain_filter}'")
            if workspace_filter:
                filter_parts.append(f"workspace eq '{workspace_filter}'")
            filter_expr = " and ".join(filter_parts) if len(filter_parts) > 1 else filter_parts[0]

            results = self._search_client.search(
                search_text=query,
                vector_queries=[VectorizedQuery(vector=vector, k_nearest_neighbors=top_k, fields="content_vector", exhaustive=True)] if vector and VectorizedQuery else None,
                filter=filter_expr,
                select=["id", "entity_type", "table_name", "domain", "workspace", "content"],
                top=top_k,
                query_type="semantic" if settings.AI_SEARCH_ENABLED else "simple",
                semantic_configuration_name="default" if settings.AI_SEARCH_ENABLED else None,
                scoring_profile=settings.AI_SEARCH_SCORING_PROFILE,
            )
            return [
                {
                    "table_name": r["table_name"],
                    "domain": r.get("domain", ""),
                    "workspace": r.get("workspace", ""),
                    "content": r.get("content", ""),
                    "description": r.get("content", ""),
                    "score": r["@search.score"],
                }
                for r in results
            ]
        except Exception as e:
            logger.error(f"Azure Search failed: {e}, falling back to local search")
            return self.local_search.search_tables(query, top_k) if self.local_search else []

    def _azure_search_columns(self, query: str, table_names: List[str], top_k: int = 10) -> List[Dict[str, Any]]:
        """Rank columns for the query using the nested `columns` collection on table docs.

        The index holds one document per table (~30 docs); columns live in the
        structured `columns[]` field, so we fetch those and score client-side.
        """
        try:
            filter_expr = "entity_type eq 'table' and (" + " or ".join(
                f"table_name eq '{t}'" for t in table_names
            ) + ")"
            results = self._search_client.search(
                search_text="*",
                filter=filter_expr,
                select=["table_name", "columns"],
                top=len(table_names),
            )

            query_terms = [t for t in re.split(r"\W+", query.lower()) if len(t) > 2]
            scored: List[Dict[str, Any]] = []
            for r in results:
                tn = r.get("table_name") or ""
                for col in r.get("columns") or []:
                    col = col or {}
                    name = col.get("column_name") or ""
                    desc = col.get("column_description") or ""
                    business = col.get("business_name") or ""
                    haystack = f"{name} {business} {desc}".lower()
                    score = 0.0
                    for qt in query_terms:
                        if qt in name.lower():
                            score += 0.5
                        if qt in haystack:
                            score += 0.3
                    if score > 0:
                        scored.append(
                            {
                                "table_name": tn,
                                "column_name": name,
                                "description": desc,
                                "score": score,
                            }
                        )
            scored.sort(key=lambda c: -c["score"])
            return scored[:top_k]
        except Exception as e:
            logger.error(f"Azure Search columns failed: {e}, falling back to local search")
            return self.local_search.search_columns(query, table_names, top_k) if self.local_search else []
