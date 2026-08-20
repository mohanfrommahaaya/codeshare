"""SQL validation layer — validates generated SQL against the governed metadata catalog"""
import re
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Set, Tuple

from app.metadata.metadata_catalog import MetadataCatalog

logger = logging.getLogger(__name__)


@dataclass
class SQLValidationIssue:
    severity: str  # "error" or "warning"
    category: str  # "unknown_table", "unknown_column", "unqualified_column", "unvalidated_join", "missing_aggregation"
    message: str
    detail: Optional[str] = None


@dataclass
class SQLValidationResult:
    valid: bool = True
    issues: List[SQLValidationIssue] = field(default_factory=list)
    tables_found: List[str] = field(default_factory=list)
    columns_found: List[Dict[str, str]] = field(default_factory=list)
    joins_found: List[Dict[str, str]] = field(default_factory=list)

    def add_issue(self, severity: str, category: str, message: str, detail: Optional[str] = None):
        self.issues.append(SQLValidationIssue(severity, category, message, detail))
        if severity == "error":
            self.valid = False

    def has_errors(self) -> bool:
        return any(i.severity == "error" for i in self.issues)

    def has_warnings(self) -> bool:
        return any(i.severity == "warning" for i in self.issues)

    def summary(self) -> str:
        parts = []
        if self.valid:
            parts.append("SQL validation passed.")
        else:
            parts.append(f"SQL validation FAILED ({len([i for i in self.issues if i.severity == 'error'])} errors).")
        if self.issues:
            for i in self.issues:
                parts.append(f"  [{i.severity.upper()}] {i.category}: {i.message}")
        return "\n".join(parts)


class SQLValidationService:
    """
    Validates generated SQL queries against metadata.

    Supports:
    - Local catalog (legacy): pass MetadataCatalog to __init__ + validate()
    - Azure Search schema map: validate_with_table_columns() — no local JSON
    """

    def __init__(self, catalog: Optional[MetadataCatalog] = None):
        self.catalog = catalog

    def validate_with_table_columns(
        self,
        sql_query: str,
        table_columns: Dict[str, Set[str]],
    ) -> SQLValidationResult:
        """Validate SQL against a Search-derived {table: {columns}} map (case-insensitive)."""
        result = SQLValidationResult()
        if not sql_query or not sql_query.strip():
            result.add_issue("error", "empty_query", "SQL query is empty")
            return result

        # Canonical lookups (case-insensitive)
        table_lookup = {t.lower(): t for t in table_columns}
        col_lookup = {
            t.lower(): {c.lower(): c for c in cols}
            for t, cols in table_columns.items()
        }

        parsed_tables = self._extract_tables(sql_query)
        parsed_columns = self._extract_columns(sql_query)
        result.tables_found = [t["name"] for t in parsed_tables]
        result.columns_found = parsed_columns
        result.joins_found = self._extract_joins(sql_query)

        table_aliases: Dict[str, str] = {}
        for t in parsed_tables:
            # Derived table / subquery aliases are not Search index tables
            if t.get("is_subquery"):
                table_aliases[t["alias"]] = f"__subquery__:{t['alias']}"
                continue
            raw_name = self._resolve_table_name(t["name"])
            canon = table_lookup.get(raw_name.lower())
            if not canon:
                result.add_issue(
                    "error", "unknown_table",
                    f"Table '{t['name']}' not found in Azure AI Search index",
                )
            else:
                table_aliases[t["alias"]] = canon
                # Also allow referencing the real table name as qualifier
                table_aliases[canon] = canon

        for col_ref in parsed_columns:
            col_name = col_ref["column"]
            table_alias = col_ref.get("table_alias")

            if table_alias:
                resolved = table_aliases.get(table_alias) or table_aliases.get(
                    table_lookup.get(table_alias.lower(), "")
                )
                # Alias may be the table name itself with different case
                if not resolved:
                    resolved = table_lookup.get(table_alias.lower())
                if not resolved:
                    result.add_issue(
                        "error", "unknown_table",
                        f"Table alias '{table_alias}' used in '{table_alias}.{col_name}' "
                        f"is not defined in FROM/JOIN clauses",
                    )
                    continue
                # Columns projected from a subquery cannot be validated against Search
                if str(resolved).startswith("__subquery__:"):
                    continue
                cols = col_lookup.get(resolved.lower(), {})
                if cols and col_name.lower() not in cols:
                    result.add_issue(
                        "error", "unknown_column",
                        f"Column '{col_name}' not found in table '{resolved}' (Azure Search)",
                    )
                # If we have no column list for the table, skip column check (don't false-fail)
            else:
                if self._is_column_alias(col_name, sql_query):
                    continue
                if col_name.upper() in self._sql_keywords():
                    continue
                matching = [
                    table_lookup[t_lower]
                    for t_lower, cols in col_lookup.items()
                    if col_name.lower() in cols
                ]
                if not matching and any(col_lookup.values()):
                    result.add_issue(
                        "error", "unknown_column",
                        f"Column '{col_name}' not found in any queried table (Azure Search)",
                    )
                elif len(matching) > 1:
                    result.add_issue(
                        "warning", "unqualified_column",
                        f"Column '{col_name}' exists in multiple tables ({', '.join(matching)}) "
                        f"but is not qualified with a table alias.",
                    )

        if result.valid:
            logger.info(
                f"Search SQL validation passed: {len(parsed_tables)} tables, "
                f"{len(parsed_columns)} columns"
            )
        else:
            logger.warning(f"Search SQL validation found issues: {result.summary()}")
        return result

    def normalize_sql_case(
        self,
        sql_query: str,
        table_columns: Dict[str, Set[str]],
    ) -> str:
        """Rewrite table/column identifiers to the casing from Azure Search.

        Fabric collations can be case-sensitive; the LLM often emits lowercase names
        that match Search case-insensitively but fail at execution.

        Also repairs common LLM near-misses where underscores/casing differ
        (e.g. EmployeeI9Id → EmployeeI9_ID) using alphanumeric-insensitive matching.
        """
        if not sql_query or not table_columns:
            return sql_query

        table_lookup = {t.lower(): t for t in table_columns}
        col_lookup = {
            t.lower(): {c.lower(): c for c in cols}
            for t, cols in table_columns.items()
        }
        # Alphanumeric-folded map for near-miss repair (ignore _ and case)
        col_alnum_lookup = {
            t.lower(): {re.sub(r"[^a-z0-9]", "", c.lower()): c for c in cols}
            for t, cols in table_columns.items()
        }

        parsed_tables = self._extract_tables(sql_query)
        alias_to_table: Dict[str, str] = {}
        for t in parsed_tables:
            if t.get("is_subquery"):
                continue
            raw = self._resolve_table_name(t["name"])
            canon_table = table_lookup.get(raw.lower())
            if not canon_table:
                continue
            alias_to_table[t["alias"]] = canon_table
            alias_to_table[t["alias"].lower()] = canon_table
            # Fix bracketed table name casing in FROM/JOIN
            sql_query = re.sub(
                rf"(\[){re.escape(raw)}(\])",
                rf"\1{canon_table}\2",
                sql_query,
                flags=re.IGNORECASE,
            )

        def _canon_col(table: str, col: str) -> Optional[str]:
            exact = col_lookup.get(table.lower(), {}).get(col.lower())
            if exact:
                return exact
            folded = re.sub(r"[^a-z0-9]", "", col.lower())
            return col_alnum_lookup.get(table.lower(), {}).get(folded)

        def _repl_qualified(match: re.Match) -> str:
            alias, col = match.group(1), match.group(2)
            table = alias_to_table.get(alias) or alias_to_table.get(alias.lower())
            if not table:
                return match.group(0)
            canon_col = _canon_col(table, col)
            if not canon_col:
                return match.group(0)
            return f"{alias}.{canon_col}"

        sql_query = re.sub(
            r"(?<![.\w])(\w+)\.(\w+)",
            _repl_qualified,
            sql_query,
        )

        # Also repair bare identifiers that uniquely match a known column after folding
        all_folded: Dict[str, List[str]] = {}
        for _tname, cols in table_columns.items():
            for c in cols:
                all_folded.setdefault(re.sub(r"[^a-z0-9]", "", c.lower()), []).append(c)

        tokens = set(re.findall(r"(?<![.\w])([A-Za-z_][A-Za-z0-9_]*)\b", sql_query))
        for tok in tokens:
            if tok.upper() in self._sql_keywords():
                continue
            if self._is_column_alias(tok, sql_query):
                continue
            folded = re.sub(r"[^a-z0-9]", "", tok.lower())
            cands = list(dict.fromkeys(all_folded.get(folded, [])))
            if len(cands) == 1 and cands[0] != tok:
                sql_query = re.sub(
                    rf"(?<![.\w]){re.escape(tok)}\b",
                    cands[0],
                    sql_query,
                )

        return sql_query

    def validate(self, sql_query: str, table_names: List[str]) -> SQLValidationResult:
        """Legacy validation against in-memory MetadataCatalog (local JSON)."""
        if self.catalog is None:
            raise ValueError("SQLValidationService.validate() requires a MetadataCatalog")

        result = SQLValidationResult()
        sql = sql_query

        if not sql or not sql.strip():
            result.add_issue("error", "empty_query", "SQL query is empty")
            return result

        parsed_tables = self._extract_tables(sql)
        parsed_columns = self._extract_columns(sql)
        parsed_joins = self._extract_joins(sql)

        result.tables_found = [t["name"] for t in parsed_tables]
        result.columns_found = parsed_columns
        result.joins_found = parsed_joins

        # Check 1: All referenced tables exist in catalog
        table_aliases = {}
        for t in parsed_tables:
            if t.get("is_subquery"):
                table_aliases[t["alias"]] = f"__subquery__:{t['alias']}"
                continue
            table_name = self._resolve_table_name(t["name"])
            if not self.catalog.get_table(table_name):
                # Could be an alias — check if it resolves through FROM clause
                result.add_issue(
                    "error", "unknown_table",
                    f"Table '{t['name']}' not found in metadata catalog",
                )
            else:
                table_aliases[t["alias"]] = table_name

        # Check 2: All columns exist in their tables
        for col_ref in parsed_columns:
            col_name = col_ref["column"]
            table_alias = col_ref.get("table_alias")

            if table_alias:
                # Qualified reference: table.column
                resolved_table = table_aliases.get(table_alias)
                if not resolved_table:
                    result.add_issue(
                        "error", "unknown_table",
                        f"Table alias '{table_alias}' used in '{table_alias}.{col_name}' is not defined in FROM/JOIN clauses",
                    )
                    continue
                if str(resolved_table).startswith("__subquery__:"):
                    continue
                table_obj = self.catalog.get_table(resolved_table)
                if table_obj and not self._column_exists(table_obj, col_name):
                    result.add_issue(
                        "error", "unknown_column",
                        f"Column '{col_name}' not found in table '{resolved_table}'",
                    )
            else:
                # Unqualified reference — check if it exists in any of the queried tables
                # Skip if it's an alias defined in this query (appears after AS in SELECT)
                if self._is_column_alias(col_name, sql_query):
                    continue
                if col_name.upper() in self._sql_keywords():
                    continue
                matching_tables = self._find_column_in_tables(col_name, table_names)
                if len(matching_tables) == 0:
                    result.add_issue(
                        "error", "unknown_column",
                        f"Column '{col_name}' not found in any queried table",
                    )
                elif len(matching_tables) > 1:
                    result.add_issue(
                        "warning", "unqualified_column",
                        f"Column '{col_name}' exists in multiple tables ({', '.join(matching_tables)}) "
                        f"but is not qualified with a table alias. Add a prefix like 'c.{col_name}'.",
                    )

        # Check 3: JOINs reference known relationships
        pair_keys = self._build_relationship_pairs()
        for join in parsed_joins:
            parent = self._resolve_table_name(join.get("parent_table", ""))
            child = self._resolve_table_name(join.get("child_table", ""))
            if parent and child:
                pair_key = (parent, child)
                reverse_key = (child, parent)
                if pair_key not in pair_keys and reverse_key not in pair_keys:
                    # Check if it might be a valid relationship
                    rel = self._find_relationship(parent, child)
                    if rel:
                        if not rel.business_validated:
                            result.add_issue(
                                "warning", "unvalidated_join",
                                f"JOIN between '{parent}' and '{child}' uses an auto-suggested relationship "
                                f"(confidence: {rel.confidence:.0%}). Consider getting it business-validated.",
                            )
                    else:
                        result.add_issue(
                            "warning", "unknown_join",
                            f"JOIN between '{parent}' and '{child}' does not match any known relationship "
                            f"in the metadata catalog.",
                        )

        # Check 4: Basic metric aggregation check
        self._check_metric_aggregation(sql_query, parsed_tables, table_names, result)

        if result.valid:
            logger.info(f"SQL validation passed: {len(parsed_tables)} tables, {len(parsed_columns)} columns, {len(parsed_joins)} joins")
        else:
            logger.warning(f"SQL validation found issues: {result.summary()}")

        return result

    def _extract_tables(self, sql: str) -> List[Dict[str, str]]:
        """Extract table references and their aliases from FROM and JOIN clauses.
        Handles: [schema].[table], schema.table, bare table, with and without aliases,
        and one-level derived tables / subqueries: FROM (SELECT ...) [AS] alias."""
        tables = []
        skip_alias = {
            "AS", "ON", "WHERE", "GROUP", "ORDER", "HAVING", "INNER", "LEFT",
            "RIGHT", "FULL", "OUTER", "JOIN", "SELECT", "CROSS", "APPLY",
        }
        # Match: FROM [gold].[table] [AS] alias, FROM table [AS] alias, JOIN [schema].[table] [AS] alias
        pattern = r'(?:FROM|JOIN)\s+(?:\[(?:\w+)\]\.)?\[(\w+)\](?:\s+(?:AS\s+)?(\w+))?'
        for match in re.finditer(pattern, sql, re.IGNORECASE):
            table_name = match.group(1)
            alias = match.group(2) if match.lastindex >= 2 and match.group(2) else table_name
            # Skip SQL keywords accidentally captured as aliases (e.g. when AS was required)
            if alias and alias.upper() in skip_alias:
                alias = table_name
            tables.append({"name": table_name, "alias": alias})
        # Also match bare table names without brackets
        pattern2 = r'(?:FROM|JOIN)\s+(\w+)(?:\s+(?:AS\s+)?(\w+))?'
        for match in re.finditer(pattern2, sql, re.IGNORECASE):
            table_name = match.group(1)
            alias = match.group(2) if match.lastindex >= 2 and match.group(2) else table_name
            if alias and alias.upper() in skip_alias:
                alias = table_name
            # Avoid duplicating if already matched by bracket pattern
            if not any(t["name"] == table_name for t in tables):
                tables.append({"name": table_name, "alias": alias})

        # Derived tables / subqueries: FROM ( ... ) [AS] alias  (one nesting level)
        subq_pattern = r'(?:FROM|JOIN)\s*\((?:[^()]|\([^()]*\))*\)\s*(?:AS\s+)?(\w+)'
        for match in re.finditer(subq_pattern, sql, re.IGNORECASE | re.DOTALL):
            alias = match.group(1)
            if not alias or alias.upper() in skip_alias:
                continue
            if any(t.get("alias", "").lower() == alias.lower() for t in tables):
                # Prefer marking existing alias entry as subquery when applicable
                for t in tables:
                    if t.get("alias", "").lower() == alias.lower():
                        t["is_subquery"] = True
                continue
            tables.append({"name": alias, "alias": alias, "is_subquery": True})
        return tables

    @staticmethod
    def _strip_string_literals(sql: str) -> str:
        """Remove quoted string literals so values like 'Atlantic Group 1012' are not parsed as columns."""
        # Single-quoted T-SQL strings ('' is escaped quote)
        sql = re.sub(r"'(?:''|[^'])*'", "''", sql)
        # Double-quoted strings if any
        sql = re.sub(r'"(?:""|[^"])*"', '""', sql)
        return sql

    def _extract_columns(self, sql: str) -> List[Dict[str, str]]:
        """Extract column references from SELECT, WHERE, GROUP BY, ORDER BY, JOIN ON."""
        columns = []
        seen = set()
        # Ignore string literals first (fixes false "Column 'Atlantic' not found")
        sql = self._strip_string_literals(sql)

        # 1. Extract qualified references: alias.column or table.column
        for match in re.finditer(r'(?<![.\w])(\w+)\.(\w+)', sql):
            key = f"{match.group(1)}.{match.group(2)}"
            if key not in seen:
                seen.add(key)
                columns.append({
                    "table_alias": match.group(1),
                    "column": match.group(2),
                    "qualified": True,
                })

        # 2. Extract column references from inside SQL functions: SUM(col), YEAR(col), CAST(...)
        fn_pattern = (
            r'(?:SUM|AVG|COUNT|MIN|MAX|CAST|COALESCE|ISNULL|'
            r'YEAR|MONTH|DAY|DATEPART|DATENAME|GETDATE|GETUTCDATE|SYSUTCDATETIME|SYSDATETIME|'
            r'CURRENT_TIMESTAMP|DATEADD|DATEDIFF|'
            r'UPPER|LOWER|LEN|TRIM|LTRIM|RTRIM|SUBSTRING|REPLACE|ABS|ROUND)\s*\((.+?)\)'
        )
        for match in re.finditer(fn_pattern, sql, re.IGNORECASE):
            inner = match.group(1)
            # Handle nested CAST: CAST(col AS float) -> col
            inner_clean = re.sub(r'\s+AS\s+\w+\s*$', '', inner.strip())
            # Find bare column names inside (skip qualified refs like alias.col)
            for word in re.findall(r'\b([a-zA-Z_]\w*)\b', inner_clean):
                if word.upper() not in self._sql_keywords() and word not in seen:
                    # Skip words that are table aliases (followed by .column)
                    if not re.search(rf'\b{re.escape(word)}\.\w+', inner):
                        seen.add(word)
                        columns.append({
                            "table_alias": None,
                            "column": word,
                            "qualified": False,
                        })

        # 3. Extract bare column names from SELECT clause
        select_match = re.search(r'SELECT\s+(.+?)\s+FROM', sql, re.IGNORECASE | re.DOTALL)
        if select_match:
            select_clause = select_match.group(1)
            items = self._split_select_items(select_clause)
            for item in items:
                item = item.strip()
                # Skip TOP n
                item = re.sub(r'^TOP\s+\d+\s+', '', item, flags=re.IGNORECASE).strip()
                # Skip qualified references (already captured above)
                if "." in item and not item.startswith("("):
                    continue
                # Skip SQL functions
                if re.match(
                    r'^(SUM|AVG|COUNT|MIN|MAX|CAST|COALESCE|ISNULL|CASE|'
                    r'YEAR|MONTH|DAY|DATEPART|DATENAME|GETDATE|GETUTCDATE|'
                    r'SYSUTCDATETIME|SYSDATETIME|CURRENT_TIMESTAMP|DATEADD|DATEDIFF)\s*\(',
                    item,
                    re.IGNORECASE,
                ):
                    continue
                # Skip literals, numbers, alias assignment (col = ...)
                if re.match(r"^['\"]", item) or item.isdigit() or "=" in item:
                    continue
                if item and item.isidentifier() and item.upper() not in self._sql_keywords():
                    if item not in seen:
                        seen.add(item)
                        columns.append({
                            "table_alias": None,
                            "column": item,
                            "qualified": False,
                        })

        # 4. Extract bare columns from WHERE clause(s) (excluding qualified refs + function names).
        # Stop at UNION/INTERSECT/EXCEPT so multi-branch SQL does not pull FROM table/schema
        # names (e.g. [gold].[table]) into the WHERE bare-column list.
        known_tables_aliases = {
            t["name"].lower() for t in self._extract_tables(sql)
        } | {
            t["alias"].lower() for t in self._extract_tables(sql) if t.get("alias")
        }
        known_tables_aliases.add("gold")  # Fabric schema — never a column
        for where_match in re.finditer(
            r'\bWHERE\s+(.+?)(?=\s+(?:GROUP\s+BY|ORDER\s+BY|HAVING|UNION|INTERSECT|EXCEPT)\b|\s*;?\s*$)',
            sql,
            re.IGNORECASE | re.DOTALL,
        ):
            where_clause = where_match.group(1)
            # Remove function calls so YEAR/MONTH/etc. are not treated as columns
            where_bare = re.sub(
                r'\b(?:YEAR|MONTH|DAY|DATEPART|DATENAME|GETDATE|GETUTCDATE|'
                r'SYSUTCDATETIME|SYSDATETIME|CURRENT_TIMESTAMP|DATEADD|DATEDIFF|'
                r'SUM|AVG|COUNT|MIN|MAX|CAST|COALESCE|ISNULL|UPPER|LOWER|LEN|'
                r'TRIM|LTRIM|RTRIM|SUBSTRING|REPLACE|ABS|ROUND)\s*\((?:[^()]|\([^()]*\))*\)',
                '',
                where_clause,
                flags=re.IGNORECASE,
            )
            # Remove bracketed identifiers and qualified refs (schema.table / alias.col)
            where_bare = re.sub(r'\[[^\]]+\]', '', where_bare)
            where_bare = re.sub(r'\w+\.\w+', '', where_bare)
            for word in re.findall(r'\b([a-zA-Z_]\w*)\b', where_bare):
                if word.upper() in self._sql_keywords() or word in seen:
                    continue
                if word.lower() in known_tables_aliases:
                    continue
                seen.add(word)
                columns.append({
                    "table_alias": None,
                    "column": word,
                    "qualified": False,
                })

        return columns

    def _extract_joins(self, sql: str) -> List[Dict[str, str]]:
        """Extract JOIN relationships from ON clauses."""
        joins = []
        for match in re.finditer(
            r'JOIN\s+\[?(\w+(?:\.\w+)?)\]?(\s+\w+)?\s+ON\s+(.+?)(?:\s+(?:LEFT|RIGHT|INNER|OUTER|WHERE|AND|$)|\s*(?:--|$))',
            sql, re.IGNORECASE | re.DOTALL,
        ):
            child_full = match.group(1).strip("[]")
            child = child_full.split(".")[-1].strip("[]")
            on_clause = match.group(3).strip()
            parent_match = re.match(r'\[?\w+(?:\.\w+)?\]?\.(\w+)\s*=\s*\[?\w+(?:\.\w+)?\]?\.(\w+)', on_clause)
            if parent_match:
                # Determine parent by finding which table isn't the child
                col1_table = None
                col2_table = None
                joins.append({
                    "child_table": child,
                    "parent_column": parent_match.group(1),
                    "child_column": parent_match.group(2),
                    "on_clause": on_clause,
                })
        return joins

    def _build_relationship_pairs(self) -> Set[Tuple[str, str]]:
        pairs = set()
        if not self.catalog:
            return pairs
        for rel in self.catalog.relationships:
            pairs.add((rel.parent_table, rel.child_table))
            pairs.add((rel.child_table, rel.parent_table))
        return pairs

    def _find_relationship(self, table1: str, table2: str):
        if not self.catalog:
            return None
        for rel in self.catalog.relationships:
            if (rel.parent_table == table1 and rel.child_table == table2) or \
               (rel.parent_table == table2 and rel.child_table == table1):
                return rel
        return None

    def _resolve_table_name(self, name: str) -> str:
        """Strip schema prefix if present."""
        return name.split(".")[-1].strip("[]")

    def _column_exists(self, table, col_name: str) -> bool:
        # Case-insensitive — Fabric / LLM casing often differs from catalog
        target = col_name.lower()
        return any(c.column_name.lower() == target for c in table.columns)

    def _find_column_in_tables(self, col_name: str, table_names: List[str]) -> List[str]:
        matching = []
        if not self.catalog:
            return matching
        for tn in table_names:
            table = self.catalog.get_table(tn)
            if table and self._column_exists(table, col_name):
                matching.append(tn)
        return matching

    def _split_select_items(self, select_clause: str) -> List[str]:
        """Split SELECT clause into individual column expressions, respecting nested parens."""
        items = []
        depth = 0
        current = []
        for ch in select_clause:
            if ch == '(':
                depth += 1
                current.append(ch)
            elif ch == ')':
                depth -= 1
                current.append(ch)
            elif ch == ',' and depth == 0:
                items.append(''.join(current))
                current = []
            else:
                current.append(ch)
        if current:
            items.append(''.join(current))
        return [i.strip() for i in items if i.strip()]

    def _check_metric_aggregation(self, sql: str, parsed_tables, table_names, result: SQLValidationResult):
        """Check if metric columns used in GROUP BY query have proper aggregation."""
        if not self.catalog:
            return
        if not re.search(r'\bGROUP BY\b', sql, re.IGNORECASE):
            return

        select_match = re.search(r'SELECT\s+(.+?)\s+FROM', sql, re.IGNORECASE | re.DOTALL)
        if not select_match:
            return
        select_clause = select_match.group(1)

        for tn in table_names:
            table = self.catalog.get_table(tn)
            if not table:
                continue
            for col in table.columns:
                if not col.is_metric:
                    continue
                col_name = col.column_name

                # Check if column appears inside an aggregate function (possibly nested in CAST)
                if re.search(
                    rf'(?:SUM|AVG|COUNT|MIN|MAX)\s*\([^)]*{re.escape(col_name)}[^)]*\)',
                    sql, re.IGNORECASE,
                ):
                    continue

                # Check if column name appears bare (not qualified) in SELECT clause
                if re.search(rf'(?<!\.)\b{re.escape(col_name)}\b', select_clause):
                    result.add_issue(
                        "warning", "missing_aggregation",
                        f"Column '{col_name}' is tagged [metric] but appears without "
                        f"aggregation in a GROUP BY query. Add SUM/AVG/COUNT.",
                    )

    def _is_column_alias(self, col_name: str, sql: str) -> bool:
        """Check if a column name is an alias defined via AS in the SQL (any SELECT level)."""
        if not col_name:
            return False
        # Match: AS Alias  or  AS [Alias]  anywhere (covers subquery select lists)
        if re.search(rf'\bAS\s+\[?{re.escape(col_name)}\]?\b', sql, re.IGNORECASE):
            return True
        # Legacy: also check outer SELECT list proximity patterns
        select_match = re.search(r'SELECT\s+(.+?)\s+FROM', sql, re.IGNORECASE | re.DOTALL)
        if not select_match:
            return False
        select_clause = select_match.group(1)
        return bool(re.search(
            rf'(?:AS\s+|,\s*){re.escape(col_name)}\s*(?:,|FROM|ORDER|GROUP|$)',
            select_clause + ' ,',
            re.IGNORECASE,
        ))

    def _sql_keywords(self) -> set:
        return {
            "SELECT", "FROM", "WHERE", "AND", "OR", "NOT", "IN", "AS", "ON",
            "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "FULL",
            "GROUP", "BY", "ORDER", "HAVING", "TOP", "DISTINCT", "ALL",
            "UNION", "INTERSECT", "EXCEPT", "NULL", "IS", "LIKE", "BETWEEN",
            "EXISTS", "CASE", "WHEN", "THEN", "ELSE", "END", "ASC", "DESC",
            "SUM", "AVG", "COUNT", "MIN", "MAX", "CAST", "COALESCE", "ISNULL",
            "YEAR", "MONTH", "DAY", "DATEPART", "DATENAME", "GETDATE",
            "GETUTCDATE", "SYSUTCDATETIME", "SYSDATETIME", "CURRENT_TIMESTAMP",
            "DATEADD", "DATEDIFF", "UPPER", "LOWER", "LEN", "TRIM",
            "LTRIM", "RTRIM", "SUBSTRING", "REPLACE", "ABS", "ROUND",
            "FLOAT", "INT", "VARCHAR", "NVARCHAR", "DATETIME", "DATE",
            "FOR", "XML", "PATH", "OPTION", "RECOMPILE",
        }
