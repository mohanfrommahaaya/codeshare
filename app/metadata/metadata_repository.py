"""Metadata repository for loading and persisting the governed metadata catalog"""
import json
import os
import threading
from typing import Optional
from datetime import datetime

from app.config import settings
from app.metadata.metadata_catalog import (
    MetadataCatalog,
    MetadataTable,
    MetadataColumn,
    MetadataRelationship,
    MetadataGlossaryEntry,
    MetadataMeasure,
    RLSPolicy,
    EntityStatus,
)
import logging

logger = logging.getLogger(__name__)


class MetadataRepository:
    """Loads and persists the metadata catalog from JSON files"""

    # Shared, process-wide catalog for onelake mode so every service holds ONE object that a
    # background refresh can update in place. (Local mode keeps today's per-instance load.)
    _shared_catalog: Optional[MetadataCatalog] = None
    _shared_lock = threading.Lock()

    def __init__(self, catalog_path: Optional[str] = None):
        # An explicit path (scripts/tests) is honored as-is and skips the split-file source.
        # The app uses MetadataRepository() with no arg -> loads the per-table split files.
        self._explicit_path = catalog_path is not None
        self.catalog_path = catalog_path or settings.METADATA_CATALOG_FILE
        self._catalog: Optional[MetadataCatalog] = None

    def load_catalog(self) -> MetadataCatalog:
        if self._catalog is not None:
            return self._catalog

        # onelake source: download the split files from OneLake into RAM (single physical
        # source of truth for indexer/tooling). Shared across all services; falls back to
        # local files on failure. Runtime NL→SQL uses Azure AI Search, not this catalog.
        if not self._explicit_path and settings.METADATA_SOURCE.lower() == "onelake":
            with MetadataRepository._shared_lock:
                if MetadataRepository._shared_catalog is None:
                    MetadataRepository._shared_catalog = self._load_onelake_or_fallback()
                self._catalog = MetadataRepository._shared_catalog
            return self._catalog

        # Optional local split files (legacy / offline tooling / indexer).
        # Falls through to the monolithic catalog when the split dir isn't present.
        if not self._explicit_path:
            split = self._load_from_split_files()
            if split is not None:
                self._catalog = split
                return self._catalog

        path = self._resolve_path()
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._catalog = self._parse_catalog(data)
                logger.info(
                    f"Loaded local metadata catalog: {len(self._catalog.tables)} tables, "
                    f"{len(self._catalog.relationships)} relationships, "
                    f"{len(self._catalog.glossary)} glossary entries"
                )
                return self._catalog
            except Exception as e:
                logger.warning(f"Local metadata catalog unreadable ({e}); using empty catalog")

        logger.info(
            "No local metadata JSON found — runtime schema comes from Azure AI Search. "
            "Returning empty in-memory catalog for legacy callers."
        )
        self._catalog = MetadataCatalog(
            tables=[], relationships=[], glossary=[], measures=[], rls_policies=[]
        )
        return self._catalog

    def _resolve_path(self) -> Optional[str]:
        if os.path.exists(self.catalog_path):
            return self.catalog_path
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        alt_path = os.path.join(project_root, self.catalog_path)
        if os.path.exists(alt_path):
            return alt_path
        schema_folder = os.path.join(project_root, settings.SCHEMA_FOLDER)
        alt_path2 = os.path.join(schema_folder, "metadata_catalog.json")
        if os.path.exists(alt_path2):
            return alt_path2
        return None

    def _resolve_split_dir(self) -> Optional[str]:
        """Return the split-metadata dir if it exists and has a tables/ subfolder."""
        d = getattr(settings, "METADATA_SPLIT_DIR", None) or "output/metadata"
        if os.path.isdir(os.path.join(d, "tables")):
            return d
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        alt = os.path.join(project_root, d)
        if os.path.isdir(os.path.join(alt, "tables")):
            return alt
        return None

    def _load_from_split_files(self, split_dir: Optional[str] = None) -> Optional[MetadataCatalog]:
        """Load the catalog from per-table files + shared relationship/glossary/measure files
        (the production source of truth — the same files the AI Search index uses). Pass an
        explicit split_dir (e.g. the OneLake cache) to load from there; otherwise it resolves
        METADATA_SPLIT_DIR. Returns None when the dir is absent, so the caller can fall back."""
        import glob as _glob
        if split_dir is None:
            split_dir = self._resolve_split_dir()
        if not split_dir or not os.path.isdir(os.path.join(split_dir, "tables")):
            return None
        table_files = _glob.glob(os.path.join(split_dir, "tables", "*.json"))
        if not table_files:
            return None
        try:
            tables = []
            for tf in sorted(table_files):
                with open(tf, "r", encoding="utf-8") as fh:
                    t = json.load(fh)
                # Split files carry `role` instead of the is_* booleans (dropped at build time).
                # Derive the flags the app uses from role, without clobbering any already present.
                for c in t.get("columns", []):
                    role = (c.get("role") or "").lower()
                    c.setdefault("is_metric", role == "measure")
                    c.setdefault("is_dimension", role == "dimension")
                    c.setdefault("is_date", role == "date")
                tables.append(t)

            def _shared(name, key):
                p = os.path.join(split_dir, name)
                if os.path.exists(p):
                    with open(p, "r", encoding="utf-8") as fh:
                        return json.load(fh).get(key, [])
                return []

            data = {
                "tables": tables,
                "relationships": _shared("relationships.json", "relationships"),
                "glossary": _shared("glossary.json", "glossary"),
                "measures": _shared("measures.json", "measures"),
                "rlspolicies": [],
            }
            catalog = self._parse_catalog(data)
            logger.info(
                f"Loaded metadata from split files ({split_dir}): {len(catalog.tables)} tables, "
                f"{len(catalog.relationships)} relationships, {len(catalog.glossary)} glossary, "
                f"{len(catalog.measures)} measures"
            )
            return catalog
        except Exception as e:
            logger.error(f"Error loading split metadata files, falling back to catalog: {e}")
            return None

    # ---------------------- OneLake source (single physical source) --------------------------
    def _onelake_cache_dir(self) -> str:
        base = getattr(settings, "METADATA_SPLIT_DIR", None) or "output/metadata"
        return os.path.join(base, ".onelake_cache")

    def _load_onelake_or_fallback(self) -> MetadataCatalog:
        """Download the split files from OneLake and parse them; if OneLake is unreachable,
        fall back to the local split files, then to the monolithic catalog. Never hard-fails."""
        cache_dir = self._onelake_cache_dir()
        if self._download_from_onelake(cache_dir):
            cat = self._load_from_split_files(cache_dir)
            if cat is not None:
                return cat
        logger.warning("Loading metadata from OneLake failed — falling back to local split files.")
        cat = self._load_from_split_files()
        if cat is not None:
            return cat
        return self._build_from_schema_jsons()

    def _download_from_onelake(self, dest: str) -> bool:
        """Download the per-table (*-schema.json) + shared files from OneLake into `dest`
        (dest/tables/*.json + dest/<shared>.json) so _load_from_split_files can read them.
        Read-only. Returns False on any failure so the caller falls back to local files."""
        try:
            from azure.identity import DefaultAzureCredential
            from azure.storage.filedatalake import DataLakeServiceClient
        except ImportError:
            logger.warning("azure-identity / azure-storage-file-datalake not installed — "
                           "cannot load metadata from OneLake.")
            return False
        workspace = settings.ONELAKE_WORKSPACE_ID
        lakehouse = settings.ONELAKE_LAKEHOUSE_ID
        files_path = settings.ONELAKE_FILES_PATH            # e.g. Files/metadata-docs
        account_url = settings.ONELAKE_ACCOUNT_URL
        if not (workspace and lakehouse):
            logger.warning("ONELAKE_WORKSPACE_ID / ONELAKE_LAKEHOUSE_ID not set — "
                           "cannot load metadata from OneLake.")
            return False
        ref_path = (os.path.dirname(files_path) or "Files") + "/metadata-reference"
        try:
            cred = DefaultAzureCredential(exclude_interactive_browser_credential=False)
            svc = DataLakeServiceClient(account_url=account_url, credential=cred)
            fs = svc.get_file_system_client(workspace)
            tables_dest = os.path.join(dest, "tables")
            os.makedirs(tables_dest, exist_ok=True)
            n = 0
            for p in fs.get_paths(path=f"{lakehouse}/{files_path}", recursive=False):
                name = str(p.name)
                if getattr(p, "is_directory", False) or not name.endswith("-schema.json"):
                    continue
                data = fs.get_file_client(name).download_file().readall()
                with open(os.path.join(tables_dest, os.path.basename(name)), "wb") as fh:
                    fh.write(data)
                n += 1
            for shared in ("relationships.json", "glossary.json", "measures.json"):
                try:
                    data = fs.get_file_client(f"{lakehouse}/{ref_path}/{shared}").download_file().readall()
                    with open(os.path.join(dest, shared), "wb") as fh:
                        fh.write(data)
                except Exception:
                    pass  # shared files are optional
            logger.info(f"Downloaded {n} table docs + shared files from OneLake ({files_path}).")
            return n > 0
        except Exception as e:
            logger.warning(f"OneLake metadata download failed: {e}")
            return False

    def refresh(self) -> bool:
        """Re-pull metadata from OneLake and hot-swap the shared catalog IN PLACE (so live
        services see it without a restart). Only active in onelake mode. On ANY failure it keeps
        the current catalog — it never overwrites good data with a stale/partial load."""
        if self._explicit_path or settings.METADATA_SOURCE.lower() != "onelake":
            return False
        cache_dir = self._onelake_cache_dir()
        if not self._download_from_onelake(cache_dir):
            logger.warning("Metadata refresh skipped: OneLake download failed; keeping current catalog.")
            return False
        fresh = self._load_from_split_files(cache_dir)
        if fresh is None:
            logger.warning("Metadata refresh skipped: parse failed; keeping current catalog.")
            return False
        with MetadataRepository._shared_lock:
            if MetadataRepository._shared_catalog is None:
                MetadataRepository._shared_catalog = fresh
            else:
                MetadataRepository._shared_catalog.replace_contents(fresh)
            self._catalog = MetadataRepository._shared_catalog
        logger.info(f"Metadata refreshed from OneLake: {len(fresh.tables)} tables, "
                    f"{len(fresh.relationships)} relationships, {len(fresh.glossary)} glossary")
        return True

    def _parse_catalog(self, data: dict) -> MetadataCatalog:
        tables = []
        for t in data.get("tables", []):
            columns = [
                MetadataColumn(
                    table_name=t["table_name"],
                    column_name=c["column_name"],
                    data_type=c.get("data_type", "unknown"),
                    column_description=c.get("column_description", ""),
                    business_name=c.get("business_name"),
                    is_primary_key=c.get("is_primary_key", False),
                    is_foreign_key=c.get("is_foreign_key", False),
                    is_metric=c.get("is_metric", False),
                    is_dimension=c.get("is_dimension", False),
                    is_date=c.get("is_date", False),
                    is_sensitive=c.get("is_sensitive", False),
                    domain=c.get("domain"),
                    workspace=c.get("workspace"),
                    status=EntityStatus(c.get("status", "active")),
                    glossary_terms=c.get("glossary_terms", []),
                    synonyms=c.get("synonyms", []),
                    sample_values=c.get("sample_values", []),
                    role=c.get("role"),
                )
                for c in t.get("columns", [])
            ]
            tables.append(MetadataTable(
                table_name=t["table_name"],
                table_description=t.get("table_description", ""),
                domain=t.get("domain"),
                workspace=t.get("workspace"),
                department=t.get("department"),
                source_system=t.get("source_system"),
                grain=t.get("grain"),
                key_dimensions=t.get("key_dimensions", []),
                key_metrics=t.get("key_metrics", []),
                status=EntityStatus(t.get("status", "active")),
                columns=columns,
                glossary_terms=t.get("glossary_terms", []),
                last_synced=(
                    datetime.fromisoformat(t["last_synced"])
                    if t.get("last_synced") else None
                ),
                synonyms=t.get("synonyms", []),
                sample_questions=t.get("sample_questions", []),
                fully_qualified_name=t.get("fully_qualified_name"),
            ))

        relationships = [
            MetadataRelationship(
                relationship_id=r.get("relationship_id", f"rel_{i}"),
                parent_table=r["parent_table"],
                child_table=r["child_table"],
                join_condition=r["join_condition"],
                join_type=r.get("join_type", "LEFT JOIN"),
                parent_column=r.get("parent_column"),
                child_column=r.get("child_column"),
                business_validated=r.get("business_validated", False),
                description=r.get("description", ""),
                domain=r.get("domain"),
                cross_domain=r.get("cross_domain", False),
                parent_workspace=r.get("parent_workspace"),
                child_workspace=r.get("child_workspace"),
                status=EntityStatus(r.get("status", "active")),
                validated_by=r.get("validated_by"),
                validation_date=(
                    datetime.fromisoformat(r["validation_date"])
                    if r.get("validation_date") else None
                ),
            )
            for i, r in enumerate(data.get("relationships", []))
        ]

        glossary = [
            MetadataGlossaryEntry(
                term=g["term"],
                definition=g.get("definition", ""),
                synonyms=g.get("synonyms", []),
                mapped_tables=g.get("mapped_tables", []),
                mapped_columns=g.get("mapped_columns", []),
                domain=g.get("domain"),
                status=EntityStatus(g.get("status", "active")),
            )
            for g in data.get("glossary", [])
        ]

        measures = [
            MetadataMeasure(
                measure_name=m["measure_name"],
                table_name=m["table_name"],
                definition=m.get("definition", ""),
                measure_type=m.get("measure_type", ""),
                grain=m.get("grain"),
                domain=m.get("domain"),
                workspace=m.get("workspace"),
                description=m.get("description", ""),
                is_calculated=m.get("is_calculated", False),
                status=EntityStatus(m.get("status", "active")),
            )
            for m in data.get("measures", [])
        ]

        rls_policies = [
            RLSPolicy(
                policy_id=p.get("policy_id", f"rls_{i}"),
                table_name=p["table_name"],
                column_name=p.get("column_name"),
                filter_predicate=p.get("filter_predicate", ""),
                applies_to_roles=p.get("applies_to_roles", []),
                applies_to_departments=p.get("applies_to_departments", []),
                applies_to_regions=p.get("applies_to_regions", []),
                mask_behavior=p.get("mask_behavior", ""),
                priority=p.get("priority", 100),
                status=EntityStatus(p.get("status", "active")),
                description=p.get("description", ""),
            )
            for i, p in enumerate(data.get("rlspolicies", []))
        ]

        return MetadataCatalog(tables=tables, relationships=relationships, glossary=glossary,
                               measures=measures, rls_policies=rls_policies)

    def _build_from_schema_jsons(self) -> MetadataCatalog:
        """Fallback: build catalog from legacy Schema-JSONs files"""
        import glob
        catalog_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        schema_folder = os.path.join(catalog_path, settings.SCHEMA_FOLDER)
        tables = []
        relationships_list = []
        glossary = []

        relationship_file = os.path.join(schema_folder, "table-relationships.json")
        rel_data = {}
        if os.path.exists(relationship_file):
            try:
                with open(relationship_file, "r", encoding="utf-8") as f:
                    rel_data = json.load(f)
                for i, r in enumerate(rel_data.get("relationships", [])):
                    relationships_list.append(MetadataRelationship(
                        relationship_id=f"rel_{i}",
                        parent_table=r["parent_table"],
                        child_table=r["child_table"],
                        join_condition=r.get("join_condition",
                            f"[gold].[{r['parent_table']}].{r.get('join_column', 'AckID')} = "
                            f"[gold].[{r['child_table']}].{r.get('join_column', 'AckID')}"),
                        join_type=r.get("join_type", "LEFT JOIN"),
                        parent_column=r.get("join_column", "AckID"),
                        child_column=r.get("join_column", "AckID"),
                        business_validated=True,
                        description=f"Auto-imported relationship: {r['parent_table']} -> {r['child_table']}",
                    ))
                logger.info(f"Built {len(relationships_list)} relationships from legacy file")
            except Exception as e:
                logger.error(f"Error loading legacy relationships: {e}")

        pattern = os.path.join(schema_folder, "*-schema.json")
        for file in glob.glob(pattern):
            try:
                with open(file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                columns = [
                    MetadataColumn(
                        table_name=data["table_name"],
                        column_name=c["column_name"],
                        data_type=c.get("data_type", "unknown"),
                        column_description=c.get("column_description", ""),
                        is_primary_key=c.get("is_primary_key", False),
                        business_name=c.get("business_name"),
                    )
                    for c in data.get("column_details", [])
                ]
                tables.append(MetadataTable(
                    table_name=data["table_name"],
                    table_description=data.get("table_description", ""),
                    columns=columns,
                ))
            except Exception as e:
                logger.error(f"Error loading legacy schema {file}: {e}")

        logger.info(f"Built metadata catalog from {len(tables)} legacy schema files")
        return MetadataCatalog(tables=tables, relationships=relationships_list, glossary=glossary)

    def get_catalog(self) -> MetadataCatalog:
        if self._catalog is None:
            return self.load_catalog()
        return self._catalog

    def save_catalog(self, catalog: MetadataCatalog, path: Optional[str] = None) -> str:
        """Persist a MetadataCatalog to JSON in the same shape _parse_catalog expects,
        so save_catalog() -> load_catalog() round-trips losslessly."""
        target_path = path or self.catalog_path
        os.makedirs(os.path.dirname(os.path.abspath(target_path)) or ".", exist_ok=True)

        data = {
            "tables": [
                {
                    "table_name": t.table_name,
                    "table_description": t.table_description,
                    "domain": t.domain,
                    "workspace": t.workspace,
                    "department": t.department,
                    "source_system": t.source_system,
                    "grain": t.grain,
                    "key_dimensions": t.key_dimensions,
                    "key_metrics": t.key_metrics,
                    "status": t.status.value,
                    "glossary_terms": t.glossary_terms,
                    "last_synced": t.last_synced.isoformat() if t.last_synced else None,
                    "synonyms": t.synonyms,
                    "sample_questions": t.sample_questions,
                    "fully_qualified_name": t.fully_qualified_name,
                    "columns": [
                        {
                            "column_name": c.column_name,
                            "data_type": c.data_type,
                            "column_description": c.column_description,
                            "business_name": c.business_name,
                            "is_primary_key": c.is_primary_key,
                            "is_foreign_key": c.is_foreign_key,
                            "is_metric": c.is_metric,
                            "is_dimension": c.is_dimension,
                            "is_date": c.is_date,
                            "is_sensitive": c.is_sensitive,
                            "domain": c.domain,
                            "workspace": c.workspace,
                            "status": c.status.value,
                            "glossary_terms": c.glossary_terms,
                            "synonyms": c.synonyms,
                            "sample_values": c.sample_values,
                            "role": c.role,
                        }
                        for c in t.columns
                    ],
                }
                for t in catalog.tables
            ],
            "relationships": [
                {
                    "relationship_id": r.relationship_id,
                    "parent_table": r.parent_table,
                    "child_table": r.child_table,
                    "join_condition": r.join_condition,
                    "join_type": r.join_type,
                    "parent_column": r.parent_column,
                    "child_column": r.child_column,
                    "business_validated": r.business_validated,
                    "description": r.description,
                    "domain": r.domain,
                    "cross_domain": r.cross_domain,
                    "parent_workspace": r.parent_workspace,
                    "child_workspace": r.child_workspace,
                    "status": r.status.value,
                    "validated_by": r.validated_by,
                    "validation_date": r.validation_date.isoformat() if r.validation_date else None,
                }
                for r in catalog.relationships
            ],
            "glossary": [
                {
                    "term": g.term,
                    "definition": g.definition,
                    "synonyms": g.synonyms,
                    "mapped_tables": g.mapped_tables,
                    "mapped_columns": g.mapped_columns,
                    "domain": g.domain,
                    "status": g.status.value,
                }
                for g in catalog.glossary
            ],
            "measures": [
                {
                    "measure_name": m.measure_name,
                    "table_name": m.table_name,
                    "definition": m.definition,
                    "measure_type": m.measure_type,
                    "grain": m.grain,
                    "domain": m.domain,
                    "workspace": m.workspace,
                    "description": m.description,
                    "is_calculated": m.is_calculated,
                    "status": m.status.value,
                }
                for m in catalog.measures
            ],
            "rlspolicies": [
                {
                    "policy_id": p.policy_id,
                    "table_name": p.table_name,
                    "column_name": p.column_name,
                    "filter_predicate": p.filter_predicate,
                    "applies_to_roles": p.applies_to_roles,
                    "applies_to_departments": p.applies_to_departments,
                    "applies_to_regions": p.applies_to_regions,
                    "mask_behavior": p.mask_behavior,
                    "priority": p.priority,
                    "status": p.status.value,
                    "description": p.description,
                }
                for p in catalog.rls_policies
            ],
        }

        with open(target_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        logger.info(f"Saved metadata catalog to {target_path}: {len(catalog.tables)} tables")
        self._catalog = catalog
        return target_path
