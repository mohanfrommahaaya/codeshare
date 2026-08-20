"""Retrieval pipeline — all table discovery and schema context from Azure AI Search"""
import re
import time
import logging
from typing import List, Dict, Any, Optional, Set

from app.services.vector_search_service import VectorSearchService
from app.services.popularity_tracker import get_popularity_tracker

logger = logging.getLogger(__name__)

_STOPWORDS = {
    "the", "and", "for", "each", "how", "many", "much", "what", "which", "show",
    "list", "with", "from", "that", "this", "have", "are", "was", "were", "per",
    "vs", "versus", "open", "closed", "number", "count", "total", "there",
}


class RetrievalPipeline:
    """Retrieval pipeline — table search and schema context from Azure AI Search."""

    def __init__(self):
        self.vector_search = VectorSearchService(catalog=None)
        self._table_contents: Dict[str, str] = {}
        self._table_relationships: Dict[str, List[Dict[str, Any]]] = {}
        self._table_columns: Dict[str, List[Dict[str, Any]]] = {}

    def retrieve(
        self,
        query: str,
        top_k_tables: int = 5,
        domain_filter: Optional[str] = None,
        workspace_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Retrieve relevant tables via Azure AI Search (hybrid: keyword + vector + semantic).
        Returns table results with their full content from the index.
        """
        start_time = time.time()

        table_results = self.vector_search.search_tables(
            query, top_k=top_k_tables,
            domain_filter=domain_filter,
            workspace_filter=workspace_filter,
        )
        # Dynamic: if the question needs a dimension not on shortlisted tables,
        # pull related tables from Search relationships whose columns match the query.
        table_results = self._expand_related_dimension_tables(
            query, table_results, top_k_tables
        )
        table_results = self._rerank_tables_for_query(query, table_results)
        table_names = [t["table_name"] for t in table_results]

        # Cache table contents for context building (Azure Search content, with description fallback)
        self._table_contents = {
            t["table_name"]: (t.get("content") or t.get("description") or "")
            for t in table_results
        }
        self._table_relationships = self.vector_search.get_relationships_map(table_names)
        self._table_columns = self.vector_search.get_columns_map(table_names)

        if table_names:
            popularity_tracker = get_popularity_tracker()
            popularity_tracker.track_searches(table_names)

        logger.info(f"Retrieval: found {len(table_names)} tables in {time.time() - start_time:.3f}s")

        return {
            "tables": table_results,
            "table_names": table_names,
            "table_contents": self._table_contents,
            "relationships": [
                rel
                for rels in self._table_relationships.values()
                for rel in rels
            ],
            "relationships_approved": [],
            "relationships_suggested": [],
            "columns": [],
            "measures": [],
            "total_time": time.time() - start_time,
        }

    def _query_terms(self, query: str) -> Set[str]:
        """Normalized tokens/bigrams from the user question (no domain hardcoding)."""
        words = [
            w for w in re.sub(r"[^a-z0-9\s]", " ", (query or "").lower()).split()
            if len(w) > 2 and w not in _STOPWORDS
        ]
        terms: Set[str] = set(words)
        for i in range(len(words) - 1):
            terms.add(words[i] + words[i + 1])
            terms.add(words[i] + "_" + words[i + 1])
        return terms

    def _column_match_score(self, col: Dict[str, Any], terms: Set[str]) -> int:
        """Score how well a Search nested column matches query terms."""
        if not terms:
            return 0
        name = (col.get("column_name") or "").lower()
        compact = re.sub(r"[^a-z0-9]", "", name)
        business = re.sub(r"[^a-z0-9]", "", (col.get("business_name") or "").lower())
        score = 0
        for term in terms:
            variants = self._match_variants(re.sub(r"[^a-z0-9]", "", term))
            for t in variants:
                if not t:
                    continue
                if t == compact or t == business:
                    score += 4
                elif t in compact or compact in t or (business and (t in business or business in t)):
                    score += 2
                for syn in col.get("synonyms") or []:
                    s = re.sub(r"[^a-z0-9]", "", str(syn).lower())
                    if not s:
                        continue
                    if t == s:
                        score += 3
                    elif t in s or s in t:
                        score += 1
        if score and (col.get("role") or "").lower() == "dimension":
            score += 1
        return score

    @staticmethod
    def _match_variants(term: str) -> Set[str]:
        """Light morphological variants so 'completed' matches 'complete' (no domain lists)."""
        t = (term or "").strip().lower()
        if not t:
            return set()
        variants = {t}
        if len(t) > 4 and t.endswith("ed"):
            variants.add(t[:-1])   # completed -> complete
            variants.add(t[:-2])   # closed -> clos (still useful as substring)
        if len(t) > 5 and t.endswith("ing"):
            variants.add(t[:-3])
        if len(t) > 3 and t.endswith("es"):
            variants.add(t[:-2])
        elif len(t) > 3 and t.endswith("s"):
            variants.add(t[:-1])
        return variants

    def _best_column_score(
        self, columns: Optional[List[Dict[str, Any]]], terms: Set[str]
    ) -> int:
        best = 0
        for col in columns or []:
            best = max(best, self._column_match_score(col, terms))
        return best

    def _rerank_tables_for_query(
        self,
        query: str,
        table_results: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Soft re-rank shortlist using query↔table/column matches from Search metadata."""
        if len(table_results) < 2:
            return table_results
        terms = self._query_terms(query)
        names = [t.get("table_name") for t in table_results if t.get("table_name")]
        cols_map = self.vector_search.get_columns_map(names)

        def rank(t: Dict[str, Any]) -> tuple:
            tn = (t.get("table_name") or "").lower()
            content = (t.get("content") or t.get("description") or "").lower()
            col_score = self._best_column_score(cols_map.get(t.get("table_name")), terms)
            name_hits = sum(1 for term in terms if term in tn or term.replace("_", "") in tn)
            content_hits = sum(1 for term in terms if len(term) > 3 and term in content)
            snap = 1 if self._looks_like_snapshot_table(t.get("table_name") or "") else 0
            search_score = float(t.get("score") or 0)
            # Higher is better except snapshot penalty
            return (name_hits, col_score, content_hits, search_score, -snap)

        return sorted(table_results, key=rank, reverse=True)

    @staticmethod
    def _looks_like_snapshot_table(table_name: str) -> bool:
        """Heuristic for dated backup/snapshot table names (no domain hardcoding)."""
        n = (table_name or "").lower()
        if re.search(r"_\d{6,}$", n):
            return True
        if re.search(r"_bkp(_|$)", n) or "_backup" in n or "_bak" in n:
            return True
        return False

    def _expand_related_dimension_tables(
        self,
        query: str,
        table_results: List[Dict[str, Any]],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """Add related tables from the index when they supply query-matched dimensions.

        Fully driven by Azure Search nested relationships[] + columns[] — no pinned
        table names. Expansion is per shortlisted seed: if a related table matches
        query dimension terms better than that seed's own columns, include it.
        (Global shortlist matches must not block this — another table may have a
        same-named dimension while the seed fact table still needs a join.)
        """
        if not table_results:
            return table_results

        terms = self._query_terms(query)
        if not terms:
            return table_results

        shortlist_names = [t.get("table_name") for t in table_results if t.get("table_name")]
        cols_short = self.vector_search.get_columns_map(shortlist_names)
        seed_scores = {
            name: self._best_column_score(cols_short.get(name), terms)
            for name in shortlist_names
        }

        rels_map = self.vector_search.get_relationships_map(shortlist_names)
        related_names: List[str] = []
        related_to_seeds: Dict[str, List[str]] = {}
        seen = set(shortlist_names)
        for seed, rels in rels_map.items():
            for rel in rels or []:
                for key in ("related_table", "parent_table", "child_table"):
                    name = (rel.get(key) or "").strip()
                    if not name:
                        continue
                    related_to_seeds.setdefault(name, [])
                    if seed not in related_to_seeds[name]:
                        related_to_seeds[name].append(seed)
                    if name not in seen:
                        seen.add(name)
                        related_names.append(name)

        if not related_names:
            return table_results

        cols_related = self.vector_search.get_columns_map(related_names)
        scored: List[tuple] = []
        for name in related_names:
            related_best = self._best_column_score(cols_related.get(name), terms)
            if related_best < 3:
                continue
            # Must beat the linked seed's own column match for these terms
            seeds = related_to_seeds.get(name) or []
            if not seeds:
                continue
            # Strong related matches are complementary (e.g. completion flag on a
            # child table) even when the seed scores higher on entity terms like
            # "case"/"verify". Always keep related_best >= 5; otherwise require
            # beating the linked seed.
            if related_best >= 5 or any(
                related_best > seed_scores.get(seed, 0) for seed in seeds
            ):
                snap_penalty = 1 if self._looks_like_snapshot_table(name) else 0
                scored.append((related_best, snap_penalty, name))
        scored.sort(key=lambda x: (-x[0], x[1], x[2]))

        to_add: List[str] = []
        seen_bases: Set[str] = set()
        for _, _, name in scored:
            base = re.sub(r"_\d{6,}$", "", name)
            if base in seen_bases:
                continue
            # Prefer non-snapshot sibling with same base when available
            if self._looks_like_snapshot_table(name):
                live = next(
                    (
                        n
                        for __, pen, n in scored
                        if pen == 0 and re.sub(r"_\d{6,}$", "", n) == base
                    ),
                    None,
                )
                if live:
                    name = live
            if name in shortlist_names:
                seen_bases.add(base)
                continue
            to_add.append(name)
            seen_bases.add(base)
            if len(to_add) >= 2:
                break
        if not to_add:
            return table_results

        fetched = self.vector_search.get_tables_by_name(to_add)
        by_name = {t.get("table_name"): t for t in fetched if t.get("table_name")}
        extras = [by_name[n] for n in to_add if n in by_name]
        if not extras:
            return table_results

        logger.info(
            "Expanded related dimension tables from Search metadata: %s",
            [t.get("table_name") for t in extras],
        )
        # Insert expansions after their seed so SQL context sees fact+dimension together
        seed_of = {t.get("table_name"): (related_to_seeds.get(t.get("table_name")) or [None])[0] for t in extras}
        merged: List[Dict[str, Any]] = []
        placed = set()
        extras_by_seed: Dict[str, List[Dict[str, Any]]] = {}
        orphan_extras: List[Dict[str, Any]] = []
        for t in extras:
            seed = seed_of.get(t.get("table_name"))
            if seed:
                extras_by_seed.setdefault(seed, []).append(t)
            else:
                orphan_extras.append(t)
        for t in table_results:
            tn = t.get("table_name")
            merged.append(t)
            placed.add(tn)
            for extra in extras_by_seed.get(tn) or []:
                en = extra.get("table_name")
                if en and en not in placed:
                    merged.append(extra)
                    placed.add(en)
        for t in orphan_extras:
            en = t.get("table_name")
            if en and en not in placed:
                merged.append(t)
                placed.add(en)
        return merged[: max(top_k + 2, len(table_results))]

    def retrieve_tables_only(
        self,
        query: str,
        top_k: int = 5,
        domain_filter: Optional[str] = None,
        workspace_filter: Optional[str] = None,
    ) -> List[str]:
        """Quick table-only retrieval."""
        results = self.vector_search.search_tables(
            query, top_k=top_k,
            domain_filter=domain_filter,
            workspace_filter=workspace_filter,
        )
        results = self._expand_related_dimension_tables(query, results, top_k)
        results = self._rerank_tables_for_query(query, results)
        return [r["table_name"] for r in results]

    def list_tables(self, top: int = 100) -> List[Dict[str, Any]]:
        """List all indexed tables from Azure AI Search (no local catalog)."""
        return self.vector_search.list_tables(top=top)

    def get_schema_map(self, table_names: List[str]) -> Dict[str, Any]:
        """Column map from Azure AI Search for SQL validation (no local JSON)."""
        schema = self.vector_search.get_schema_map(table_names)
        # Also parse any cached table contents from the last retrieve()
        for tn in table_names:
            if schema.get(tn):
                continue
            content = self._table_contents.get(tn) or ""
            parsed = self.vector_search._parse_columns_from_content(content)
            if parsed:
                schema.setdefault(tn, set()).update(parsed)
        return schema

    def retrieve_context_for_sql(
        self, query: str, table_names: List[str]
    ) -> str:
        """Build SQL-generation context from Azure AI Search table contents."""
        return self._build_context_for_sql(query, table_names)

    def _build_context_for_sql(
        self,
        query: str,
        table_names: List[str],
    ) -> str:
        """Build detailed SQL context using table content from Azure Search."""
        parts = []

        parts.append("=== RELEVANT TABLES ===")
        for tn in table_names:
            content = self._table_contents.get(tn, "")
            if content:
                parts.append(content)
            else:
                parts.append(f"Table: {tn} (schema unavailable)")

        # Nested relationships from table docs (clean index) — join hints for SQL
        # Only include joins where both sides are in the selected table set.
        selected = set(table_names)
        rel_lines: List[str] = []
        seen = set()
        for tn in table_names:
            for rel in self._table_relationships.get(tn) or []:
                parent = (rel.get("parent_table") or "").strip()
                child = (rel.get("child_table") or "").strip()
                cond = (rel.get("join_condition") or "").strip()
                if not cond or parent not in selected or child not in selected:
                    continue
                if self._looks_like_snapshot_table(parent) or self._looks_like_snapshot_table(child):
                    continue
                key = (parent, child, cond)
                if key in seen:
                    continue
                seen.add(key)
                rel_lines.append(f"  - {parent} -> {child}: {cond}")
        if rel_lines:
            parts.append("\n=== BUSINESS-VALIDATED JOIN RELATIONSHIPS ===")
            parts.extend(rel_lines)

        # Surface strongest query↔column matches so SQL prefers real dimensions
        # over JSON/blob columns (fully driven by Search columns[] + query terms).
        terms = self._query_terms(query)
        dim_hits: List[tuple] = []
        for tn in table_names:
            for col in self._table_columns.get(tn) or []:
                score = self._column_match_score(col, terms)
                if score < 4:
                    continue
                cname = (col.get("column_name") or "").strip()
                if not cname:
                    continue
                role = (col.get("role") or "").strip() or "n/a"
                dim_hits.append((score, tn, cname, role))
        dim_hits.sort(key=lambda x: (-x[0], x[1], x[2]))
        if dim_hits:
            parts.append(
                "\n=== QUERY DIMENSION MATCHES (prefer these for GROUP BY / breakdowns) ==="
            )
            for score, tn, cname, role in dim_hits[:8]:
                parts.append(f"  - {tn}.{cname} (role={role}, match_score={score})")
            parts.append(
                "  If the primary fact table lacks these dimensions, JOIN a related table "
                "using a documented join above — do not GROUP BY JSON/text blob columns."
            )

        # Structured column roles/synonyms/types from nested columns[] (clean index)
        role_lines: List[str] = []
        date_lag_notes: List[str] = []
        for tn in table_names:
            for col in self._table_columns.get(tn) or []:
                name = (col.get("column_name") or "").strip()
                if not name:
                    continue
                role = (col.get("role") or "").strip()
                syn = col.get("synonyms") or []
                dtype = (col.get("data_type") or "").strip()
                samples = col.get("sample_values") or []
                if not role and not syn and not dtype:
                    continue
                line = f"  - {tn}.{name}: role={role or 'n/a'}"
                if dtype:
                    line += f"; data_type={dtype}"
                if syn:
                    line += f"; synonyms={list(syn)[:6]}"
                if samples:
                    line += f"; sample_values={list(samples)[:5]}"
                desc = (col.get("column_description") or "").strip()
                if desc and role == "status_flag":
                    line += f"; desc={desc[:180]}"
                role_lines.append(line)
                # Flag lagged date columns so SQL can anchor relative windows to MAX(col)
                if (role == "date" or dtype.lower() in ("date", "datetime", "timestamp")) and samples:
                    date_lag_notes.append(
                        f"  - {tn}.{name}: observed samples {list(samples)[:5]} "
                        f"(if SYSUTCDATETIME() forward windows return empty, anchor "
                        f"'next N days' to (SELECT MAX({name}) FROM [gold].[{tn}]))"
                    )
        if role_lines:
            parts.append(
                "\n=== COLUMN ROLES (prefer status_flag for open/closed/pending questions) ==="
            )
            parts.extend(role_lines)
        if date_lag_notes:
            parts.append(
                "\n=== DATE COLUMN SAMPLES (warehouse may lag wall-clock) ==="
            )
            parts.extend(date_lag_notes[:6])

        parts.append(f"\n=== USER QUERY ===")
        parts.append(f"  {query}")

        return "\n".join(parts)
