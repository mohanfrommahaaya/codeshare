"""Metadata catalog entities for governed metadata management"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict
from enum import Enum
from datetime import datetime


class EntityStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    DEPRECATED = "deprecated"
    PENDING = "pending"


@dataclass
class MetadataColumn:
    table_name: str
    column_name: str
    data_type: str
    column_description: str = ""
    business_name: Optional[str] = None
    is_primary_key: bool = False
    is_foreign_key: bool = False
    is_metric: bool = False
    is_dimension: bool = False
    is_date: bool = False
    is_sensitive: bool = False
    domain: Optional[str] = None
    workspace: Optional[str] = None
    status: EntityStatus = EntityStatus.ACTIVE
    glossary_terms: List[str] = field(default_factory=list)
    synonyms: List[str] = field(default_factory=list)
    sample_values: List[str] = field(default_factory=list)
    role: Optional[str] = None

    def to_profile(self) -> str:
        parts = [f"{self.column_name} ({self.data_type})"]
        if self.business_name:
            parts.append(self.business_name)
        if self.column_description:
            parts.append(f": {self.column_description}")
        labels = []
        if self.is_metric:
            labels.append("metric")
        if self.is_dimension:
            labels.append("dimension")
        if self.is_date:
            labels.append("date")
        if self.is_primary_key:
            labels.append("PK")
        if self.is_foreign_key:
            labels.append("FK")
        if labels:
            parts.append(f"[{', '.join(labels)}]")
        return " ".join(parts)


@dataclass
class MetadataTable:
    table_name: str
    table_description: str = ""
    domain: Optional[str] = None
    workspace: Optional[str] = None
    department: Optional[str] = None
    source_system: Optional[str] = None
    grain: Optional[str] = None
    key_dimensions: List[str] = field(default_factory=list)
    key_metrics: List[str] = field(default_factory=list)
    status: EntityStatus = EntityStatus.ACTIVE
    columns: List[MetadataColumn] = field(default_factory=list)
    glossary_terms: List[str] = field(default_factory=list)
    last_synced: Optional[datetime] = None
    synonyms: List[str] = field(default_factory=list)
    sample_questions: List[str] = field(default_factory=list)
    fully_qualified_name: Optional[str] = None

    def to_profile(self) -> str:
        parts = [f"Table: {self.table_name}"]
        if self.table_description:
            parts.append(f" - {self.table_description}")
        if self.domain:
            parts.append(f" [Domain: {self.domain}]")
        if self.workspace:
            parts.append(f" [Workspace: {self.workspace}]")
        if self.department:
            parts.append(f" [Dept: {self.department}]")
        return " ".join(parts)

    def get_profile_text(self) -> str:
        text = self.to_profile() + "\n"
        dimension_cols = [c for c in self.columns if c.is_dimension]
        metric_cols = [c for c in self.columns if c.is_metric]
        date_cols = [c for c in self.columns if c.is_date]
        if dimension_cols:
            text += f"  Dimensions: {', '.join(c.column_name for c in dimension_cols)}\n"
        if metric_cols:
            text += f"  Metrics: {', '.join(c.column_name for c in metric_cols)}\n"
        if date_cols:
            text += f"  Dates: {', '.join(c.column_name for c in date_cols)}\n"
        if self.grain:
            text += f"  Grain: {self.grain}\n"
        return text

    def get_compact_schema(self) -> str:
        lines = [f"Table: {self.table_name}"]
        if self.table_description:
            lines[0] += f" ({self.table_description})"
        labels = []
        if self.workspace:
            labels.append(f"workspace={self.workspace}")
        if self.domain:
            labels.append(f"domain={self.domain}")
        if labels:
            lines[0] += f" [{', '.join(labels)}]"
        for col in self.columns:
            parts = [f"  - {col.column_name}: {col.data_type}"]
            if col.is_primary_key:
                parts.append("[PK]")
            if col.is_foreign_key:
                parts.append("[FK]")
            if col.is_metric:
                parts.append("[metric]")
            if col.is_dimension:
                parts.append("[dimension]")
            if col.is_date:
                parts.append("[date]")
            lines.append(" ".join(parts))
        return "\n".join(lines)

    def get_column_names(self) -> List[str]:
        return [c.column_name for c in self.columns]

    def get_column_by_name(self, name: str) -> Optional[MetadataColumn]:
        for c in self.columns:
            if c.column_name == name:
                return c
        return None

    def fqn(self) -> str:
        """Fully-qualified name: [workspace].[gold].[table]"""
        if self.workspace:
            return f"[{self.workspace}].[gold].[{self.table_name}]"
        return f"[gold].[{self.table_name}]"


@dataclass
class MetadataRelationship:
    relationship_id: str
    parent_table: str
    child_table: str
    join_condition: str
    join_type: str = "LEFT JOIN"
    parent_column: Optional[str] = None
    child_column: Optional[str] = None
    business_validated: bool = False
    description: str = ""
    domain: Optional[str] = None
    cross_domain: bool = False
    parent_workspace: Optional[str] = None
    child_workspace: Optional[str] = None
    status: EntityStatus = EntityStatus.ACTIVE
    validated_by: Optional[str] = None
    validation_date: Optional[datetime] = None
    confidence: Optional[float] = None

    def to_text(self) -> str:
        if self.confidence is not None:
            validated = "✓" if self.business_validated else f"~({self.confidence:.0%})"
        else:
            validated = "✓" if self.business_validated else "✗"
        text = (
            f"[{validated}] To join {self.parent_table} with {self.child_table}: "
            f"{self.join_type} ON {self.join_condition}"
        )
        if self.cross_domain:
            text += f"  [cross-domain: {self.parent_workspace or '?'} -> {self.child_workspace or '?'}]"
        if not self.business_validated and self.description:
            text += f"  # {self.description}"
        return text


@dataclass
class MetadataGlossaryEntry:
    term: str
    definition: str = ""
    synonyms: List[str] = field(default_factory=list)
    mapped_tables: List[str] = field(default_factory=list)
    mapped_columns: List[str] = field(default_factory=list)
    domain: Optional[str] = None
    status: EntityStatus = EntityStatus.ACTIVE

    def to_profile(self) -> str:
        parts = [f"Term: {self.term}"]
        if self.definition:
            parts.append(f": {self.definition[:100]}")
        if self.synonyms:
            parts.append(f"[synonyms: {', '.join(self.synonyms)}]")
        return " ".join(parts)


@dataclass
class MetadataMeasure:
    measure_name: str
    table_name: str
    definition: str = ""
    measure_type: str = ""  # "sum", "count", "avg", "distinct_count", "formula"
    grain: Optional[str] = None
    domain: Optional[str] = None
    workspace: Optional[str] = None
    description: str = ""
    is_calculated: bool = False
    status: EntityStatus = EntityStatus.ACTIVE

    def to_text(self) -> str:
        text = f"Measure: {self.measure_name} = {self.definition}"
        if self.description:
            text += f"  # {self.description}"
        if self.grain:
            text += f"  [grain: {self.grain}]"
        return text

    def to_profile(self) -> str:
        parts = [f"{self.measure_name}"]
        if self.measure_type:
            parts.append(f"({self.measure_type})")
        if self.description:
            parts.append(f": {self.description}")
        return " ".join(parts)


@dataclass
class RLSPolicy:
    policy_id: str
    table_name: str
    column_name: Optional[str] = None
    filter_predicate: str = ""
    applies_to_roles: List[str] = field(default_factory=list)
    applies_to_departments: List[str] = field(default_factory=list)
    applies_to_regions: List[str] = field(default_factory=list)
    mask_behavior: str = ""  # "", "redact", "null", "hide"
    priority: int = 100
    status: EntityStatus = EntityStatus.ACTIVE
    description: str = ""

    def applies_to_user(self, role: Optional[str], department: Optional[str], region: Optional[str]) -> bool:
        if self.status != EntityStatus.ACTIVE:
            return False
        if self.applies_to_roles and role and role not in self.applies_to_roles:
            return False
        if self.applies_to_departments and department and department not in self.applies_to_departments:
            return False
        if self.applies_to_regions and region and region not in self.applies_to_regions:
            return False
        return True

    def to_text(self) -> str:
        parts = [f"Policy: {self.policy_id} on {self.table_name}"]
        if self.filter_predicate:
            parts.append(f"filter: {self.filter_predicate}")
        if self.column_name and self.mask_behavior:
            parts.append(f"mask {self.column_name}: {self.mask_behavior}")
        if self.applies_to_roles:
            parts.append(f"roles: {', '.join(self.applies_to_roles)}")
        return " | ".join(parts)


@dataclass
class SuggestedRelationship:
    relationship: MetadataRelationship
    match_type: str = ""  # exact_name, glossary_semantic, datatype_match
    confidence: float = 0.0
    glossary_term: Optional[str] = None


@dataclass
class MetadataCatalog:
    tables: List[MetadataTable] = field(default_factory=list)
    relationships: List[MetadataRelationship] = field(default_factory=list)
    glossary: List[MetadataGlossaryEntry] = field(default_factory=list)
    measures: List[MetadataMeasure] = field(default_factory=list)
    rls_policies: List[RLSPolicy] = field(default_factory=list)

    def replace_contents(self, other: "MetadataCatalog") -> None:
        """Swap in new metadata IN PLACE (mutate the existing lists) so every service that
        already holds a reference to this catalog object sees the refresh without the
        reference being re-assigned. Safe because all lookups scan these lists live."""
        self.tables[:] = other.tables
        self.relationships[:] = other.relationships
        self.glossary[:] = other.glossary
        self.measures[:] = other.measures
        self.rls_policies[:] = other.rls_policies

    def get_table(self, table_name: str) -> Optional[MetadataTable]:
        for t in self.tables:
            if t.table_name == table_name:
                return t
        return None

    def get_tables_by_domain(self, domain: str) -> List[MetadataTable]:
        return [t for t in self.tables if t.domain == domain]

    def get_tables_by_workspace(self, workspace: str) -> List[MetadataTable]:
        return [t for t in self.tables if t.workspace == workspace]

    def get_measures_for_tables(self, table_names: List[str]) -> List[MetadataMeasure]:
        name_set = set(table_names)
        return [m for m in self.measures if m.table_name in name_set and m.status == EntityStatus.ACTIVE]

    def get_relationships_for_tables(self, table_names: List[str]) -> List[MetadataRelationship]:
        result = []
        name_set = set(table_names)
        for rel in self.relationships:
            if rel.parent_table in name_set and rel.child_table in name_set:
                result.append(rel)
        return result

    def get_approved_relationships_for_tables(
        self, table_names: List[str]
    ) -> List[MetadataRelationship]:
        return [
            r
            for r in self.get_relationships_for_tables(table_names)
            if r.business_validated and r.status == EntityStatus.ACTIVE
        ]

    def _build_glossary_column_map(self) -> Dict[str, List[Tuple[str, str, str]]]:
        """
        Build a map from glossary term -> list of (table_name, column_name, domain).
        Used for semantic cross-domain column matching.
        """
        mapping: Dict[str, List[Tuple[str, str, str]]] = {}
        for entry in self.glossary:
            term = entry.term.lower()
            if not entry.mapped_columns:
                continue
            mappings = []
            for col_ref in entry.mapped_columns:
                parts = col_ref.split(".", 1)
                if len(parts) == 2:
                    mappings.append((parts[0], parts[1], entry.domain or ""))
            if mappings:
                mapping[term] = mappings
        return mapping

    def suggest_relationships(
        self, table_names: List[str]
    ) -> List[SuggestedRelationship]:
        """
        Auto-infer potential relationships between tables based on:
        1. Exact column name overlap (existing behavior)
        2. Glossary-backed semantic column equivalence (new - Phase 3)
        """
        suggestions: List[SuggestedRelationship] = []
        name_set = set(table_names)

        existing_pairs = set()
        for rel in self.relationships:
            existing_pairs.add((rel.parent_table, rel.child_table))
            existing_pairs.add((rel.child_table, rel.parent_table))

        tables_in_scope = [t for t in self.tables if t.table_name in name_set]

        glossary_col_map = self._build_glossary_column_map()
        semantic_equivalences = self._build_semantic_equivalences(tables_in_scope, glossary_col_map)

        pairs_processed = set()

        # Process exact column name matches
        for i in range(len(tables_in_scope)):
            for j in range(i + 1, len(tables_in_scope)):
                t1 = tables_in_scope[i]
                t2 = tables_in_scope[j]

                if (t1.table_name, t2.table_name) in existing_pairs:
                    continue

                pair_key = (t1.table_name, t2.table_name)
                pairs_processed.add(pair_key)
                pairs_processed.add((t2.table_name, t1.table_name))

                t1_cols = {c.column_name: c for c in t1.columns}
                t2_cols = {c.column_name: c for c in t2.columns}

                shared_names = set(t1_cols.keys()) & set(t2_cols.keys())

                if shared_names:
                    candidates = []
                    for col_name in shared_names:
                        c1 = t1_cols[col_name]
                        c2 = t2_cols[col_name]
                        score = self._score_join_column(col_name, c1, c2, t1, t2)
                        candidates.append((score, col_name, c1, c2, "exact_name", None))

                    candidates.sort(key=lambda x: -x[0])
                    best_score, best_col, c1, c2, mtype, gterm = candidates[0]
                    self._add_suggestion(suggestions, t1, t2, best_col, best_col,
                                         best_score, mtype, gterm)

        # Process glossary-backed semantic equivalences (independent of exact-name matches)
        # These suggest DIFFERENT join columns than what exact-name matching found
        for (t1_name, t2_name), cols in semantic_equivalences.items():

            t1 = self.get_table(t1_name)
            t2 = self.get_table(t2_name)
            if not t1 or not t2:
                continue

            if (t1_name, t2_name) in existing_pairs:
                continue

            for c1_name, c2_name, glossary_term in cols:
                c1 = t1.get_column_by_name(c1_name)
                c2 = t2.get_column_by_name(c2_name)
                if not c1 or not c2:
                    continue

                score = self._score_join_column(c2_name, c1, c2, t1, t2)
                score += 0.3  # bonus for glossary-backed semantic match

                if score > 0.3:
                    self._add_suggestion(suggestions, t1, t2, c1_name, c2_name,
                                         min(score, 1.0), "glossary_semantic", glossary_term)

        suggestions.sort(key=lambda x: -x.confidence)
        return suggestions

    def _build_semantic_equivalences(
        self,
        tables_in_scope: List[MetadataTable],
        glossary_col_map: Dict[str, List[Tuple[str, str, str]]],
    ) -> Dict[Tuple[str, str], List[Tuple[str, str, str]]]:
        """
        Find semantically equivalent columns across tables via glossary terms.
        Returns {(table1, table2): [(col1, col2, glossary_term), ...]}
        """
        equivalences: Dict[Tuple[str, str], List[Tuple[str, str, str]]] = {}
        table_names_in_scope = {t.table_name for t in tables_in_scope}

        for term, mappings in glossary_col_map.items():
            for i in range(len(mappings)):
                for j in range(i + 1, len(mappings)):
                    t1_name, c1_name, d1 = mappings[i]
                    t2_name, c2_name, d2 = mappings[j]

                    if t1_name not in table_names_in_scope or t2_name not in table_names_in_scope:
                        continue
                    if t1_name == t2_name:
                        continue

                    key = (t1_name, t2_name) if t1_name < t2_name else (t2_name, t1_name)
                    pair = (c1_name, c2_name, term) if t1_name < t2_name else (c2_name, c1_name, term)

                    if key not in equivalences:
                        equivalences[key] = []
                    equivalences[key].append(pair)

        return equivalences

    def _add_suggestion(
        self,
        suggestions: List[SuggestedRelationship],
        t1: MetadataTable,
        t2: MetadataTable,
        parent_col: str,
        child_col: str,
        confidence: float,
        match_type: str,
        glossary_term: Optional[str],
    ):
        is_cross_domain = (t1.workspace != t2.workspace) or (t1.domain != t2.domain and t1.domain and t2.domain)

        if t1.workspace or t2.workspace:
            t1_ref = f"[{t1.workspace}].[gold].[{t1.table_name}]" if t1.workspace else f"[gold].[{t1.table_name}]"
            t2_ref = f"[{t2.workspace}].[gold].[{t2.table_name}]" if t2.workspace else f"[gold].[{t2.table_name}]"
            join_condition = f"{t1_ref}.{parent_col} = {t2_ref}.{child_col}"
        else:
            join_condition = (
                f"[gold].[{t1.table_name}].{parent_col} = "
                f"[gold].[{t2.table_name}].{child_col}"
            )

        desc_parts = []
        if match_type == "glossary_semantic" and glossary_term:
            desc_parts.append(f"Glossary term '{glossary_term}' maps {t1.table_name}.{parent_col} ↔ {t2.table_name}.{child_col}")
        else:
            desc_parts.append(f"Auto-suggested via shared column '{parent_col}'")
        if is_cross_domain:
            desc_parts.append(f"Cross-domain: {t1.domain or '?'} ↔ {t2.domain or '?'}")

        rel = MetadataRelationship(
            relationship_id=f"suggested_{t1.table_name}_{t2.table_name}_{parent_col}_{child_col}",
            parent_table=t1.table_name,
            child_table=t2.table_name,
            join_condition=join_condition,
            join_type="LEFT JOIN",
            parent_column=parent_col,
            child_column=child_col,
            business_validated=False,
            description="; ".join(desc_parts),
            cross_domain=is_cross_domain,
            parent_workspace=t1.workspace,
            child_workspace=t2.workspace,
            status=EntityStatus.ACTIVE,
            confidence=confidence,
        )

        suggestions.append(SuggestedRelationship(
            relationship=rel,
            match_type=match_type,
            confidence=confidence,
            glossary_term=glossary_term,
        ))

    def _score_join_column(
        self,
        col_name: str,
        c1: MetadataColumn,
        c2: MetadataColumn,
        t1: MetadataTable,
        t2: MetadataTable,
    ) -> float:
        score = 0.0
        join_key_hints = {"ackid", "id", "eid", "ein", "code", "number", "key"}
        col_lower = col_name.lower()
        if any(hint in col_lower for hint in join_key_hints):
            score += 0.25

        if c1.is_primary_key and c2.is_foreign_key:
            score += 0.25
        elif c2.is_primary_key and c1.is_foreign_key:
            score += 0.25
        elif c1.is_primary_key and c2.is_primary_key:
            score -= 0.3
        elif c1.is_foreign_key and c2.is_foreign_key:
            score += 0.1

        if c1.data_type.lower() == c2.data_type.lower():
            score += 0.15

        if c1.is_dimension or c2.is_dimension:
            score += 0.05

        if c1.is_metric or c2.is_metric:
            score -= 0.1

        hub_score = self._detect_hub_and_spoke(col_name, t1, t2)
        score += hub_score

        # Cross-domain penalty — joining across workspaces is less likely to be valid
        if t1.workspace and t2.workspace and t1.workspace != t2.workspace:
            score -= 0.1

        return max(0.0, min(1.0, score))

    def _detect_hub_and_spoke(self, col_name: str, t1: MetadataTable, t2: MetadataTable) -> float:
        count_with_col = sum(1 for t in self.tables if col_name in [c.column_name for c in t.columns])
        if count_with_col >= 3:
            t1_has_pk = any(c.column_name == col_name and c.is_primary_key for c in t1.columns)
            t2_has_pk = any(c.column_name == col_name and c.is_primary_key for c in t2.columns)
            if t1_has_pk != t2_has_pk:
                return 0.15
        return 0.0

    def get_all_relationships_for_tables(
        self, table_names: List[str]
    ) -> Tuple[List[MetadataRelationship], List[SuggestedRelationship]]:
        approved = self.get_approved_relationships_for_tables(table_names)
        suggested = self.suggest_relationships(table_names)

        approved_pair_keys = set()
        for rel in approved:
            approved_pair_keys.add((rel.parent_table, rel.child_table))
            approved_pair_keys.add((rel.child_table, rel.parent_table))

        filtered_suggestions = [
            s for s in suggested
            if (s.relationship.parent_table, s.relationship.child_table) not in approved_pair_keys
        ]

        return approved, filtered_suggestions

    def get_rls_policies_for_table(self, table_name: str) -> List[RLSPolicy]:
        return [p for p in self.rls_policies if p.table_name == table_name and p.status == EntityStatus.ACTIVE]

    def get_rls_policies_for_user(
        self, table_name: str, role: Optional[str], department: Optional[str], region: Optional[str]
    ) -> List[RLSPolicy]:
        matched = []
        for p in self.rls_policies:
            if p.table_name != table_name or p.status != EntityStatus.ACTIVE:
                continue
            if p.applies_to_user(role, department, region):
                matched.append(p)
        matched.sort(key=lambda x: x.priority)
        return matched

    def get_glossary_matches(self, text: str) -> List[MetadataGlossaryEntry]:
        text_lower = text.lower()
        matches = []
        for entry in self.glossary:
            if entry.term.lower() in text_lower:
                matches.append(entry)
            elif any(s.lower() in text_lower for s in entry.synonyms):
                matches.append(entry)
        return matches
