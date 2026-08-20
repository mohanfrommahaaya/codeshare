"""Row-Level Security (RLS) Service — Fabric UserSecurity / OrgId based"""
import re
import logging
from typing import Optional, List, Tuple
from app.config import settings
from app.services.database_service import DatabaseService
# --- Catalog-based RLS (commented out; Azure Search path does not use local JSON) ---
# from app.metadata.metadata_repository import MetadataRepository
# from app.metadata.metadata_catalog import MetadataCatalog, RLSPolicy

logger = logging.getLogger(__name__)


class RLSService:
    """Service for Row-Level Security using Fabric user context (OrgId).

    Catalog / multi-dimensional policy helpers are kept below as comments
    so they can be re-enabled later without rewriting.
    """

    def __init__(self, db_service: DatabaseService):
        self.db_service = db_service
        self.rls_enabled = settings.RLS_ENABLED
        self.admin_users = settings.get_admin_users_list()
        self.user_security_table = settings.USER_SECURITY_TABLE
        self.main_table = settings.MAIN_TABLE_WITH_ORGID
        self.policy_source = "fabric"
        logger.info(
            f"RLS Service initialized - Enabled: {self.rls_enabled}, "
            f"Source: Fabric ({self.user_security_table})"
        )

        # --- Catalog-based RLS init (commented out) ---
        # self.policy_source = settings.RLS_POLICY_SOURCE
        # self._catalog: Optional[MetadataCatalog] = None
        # if self.policy_source == "catalog":
        #     try:
        #         repo = MetadataRepository()
        #         self._catalog = repo.get_catalog()
        #         policy_count = len(self._catalog.rls_policies)
        #         logger.info(
        #             f"RLS Service initialized - Enabled: {self.rls_enabled}, "
        #             f"Policies loaded: {policy_count}"
        #         )
        #     except Exception as e:
        #         logger.warning(f"RLS catalog load failed (non-fatal): {e}")
        # else:
        #     logger.info(
        #         f"RLS Service initialized - Enabled: {self.rls_enabled}, "
        #         f"Source: {self.policy_source}"
        #     )

    # --- Catalog-based RLS helper (commented out) ---
    # def _get_catalog(self) -> Optional[MetadataCatalog]:
    #     if self._catalog is None and self.policy_source == "catalog":
    #         try:
    #             repo = MetadataRepository()
    #             self._catalog = repo.get_catalog()
    #         except Exception as e:
    #             logger.warning(f"Catalog reload failed: {e}")
    #     return self._catalog

    def _is_db_available(self) -> bool:
        try:
            return self.db_service.test_connection()
        except Exception:
            return False

    def get_user_org_id(self, user_email: str) -> Optional[int]:
        if not self._is_db_available():
            logger.warning(f"Database unavailable - using default org for {user_email}")
            return None
        try:
            query = f"""
                SELECT TOP 1 OrgId, OrgName, UserName, UserRole, UserDepartment, UserRegion
                FROM {self.user_security_table} 
                WHERE LOWER(UserEmail) = LOWER('{user_email}')
            """
            logger.debug(f"Looking up OrgId for user: {user_email}")
            columns, rows, json_rows = self.db_service.execute_query(query)
            if json_rows and len(json_rows) > 0:
                org_id = json_rows[0].get('OrgId')
                org_name = json_rows[0].get('OrgName', 'Unknown')
                logger.info(f"User '{user_email}' belongs to OrgId: {org_id} ({org_name})")
                return org_id
            else:
                logger.warning(f"No organization found for user: {user_email}")
                return None
        except Exception as e:
            logger.error(f"Error fetching OrgId for {user_email}: {str(e)}")
            return None

    def get_user_org_ids(self, user_email: str) -> List[int]:
        if not self._is_db_available():
            logger.warning(f"Database unavailable for org lookup - {user_email}")
            return []
        try:
            query = f"""
                SELECT OrgId 
                FROM {self.user_security_table} 
                WHERE LOWER(UserEmail) = LOWER('{user_email}')
            """
            columns, rows, json_rows = self.db_service.execute_query(query)
            org_ids = [row['OrgId'] for row in json_rows if row.get('OrgId')]
            if org_ids:
                logger.info(f"User '{user_email}' has access to OrgIds: {org_ids}")
            else:
                logger.warning(f"No organizations found for user: {user_email}")
            return org_ids
        except Exception as e:
            logger.error(f"Error fetching OrgIds for {user_email}: {str(e)}")
            return []

    def get_user_context(self, user_email: str) -> dict:
        if not self._is_db_available():
            logger.warning(f"Database unavailable - user context fallback for {user_email}")
            return {
                "user_email": user_email,
                "org_id": 1,
                "org_name": "Default Org (DB unavailable)",
                "user_name": user_email,
                "is_admin": self.is_admin_user(user_email),
                "role": "analyst",
                "department": "retirement_services",
                "region": "US",
                "db_unavailable": True,
            }
        try:
            query = f"""
                SELECT TOP 1 OrgId, OrgName, UserName, UserRole, UserDepartment, UserRegion
                FROM {self.user_security_table} 
                WHERE LOWER(UserEmail) = LOWER('{user_email}')
            """
            columns, rows, json_rows = self.db_service.execute_query(query)
            if json_rows and len(json_rows) > 0:
                return {
                    "user_email": user_email,
                    "org_id": json_rows[0].get('OrgId'),
                    "org_name": json_rows[0].get('OrgName'),
                    "user_name": json_rows[0].get('UserName'),
                    "is_admin": self.is_admin_user(user_email),
                    "role": json_rows[0].get('UserRole'),
                    "department": json_rows[0].get('UserDepartment'),
                    "region": json_rows[0].get('UserRegion'),
                }
            else:
                return {
                    "user_email": user_email,
                    "org_id": None,
                    "org_name": None,
                    "user_name": None,
                    "is_admin": self.is_admin_user(user_email),
                    "role": None,
                    "department": None,
                    "region": None,
                }
        except Exception as e:
            logger.error(f"Error fetching user context for {user_email}: {str(e)}")
            return {
                "user_email": user_email,
                "org_id": 1,
                "org_name": "Fallback Org",
                "user_name": user_email,
                "is_admin": self.is_admin_user(user_email),
                "role": "analyst",
                "department": "retirement_services",
                "region": "US",
                "db_unavailable": True,
            }

    def get_user_organizations(self, user_email: str) -> dict:
        if not self._is_db_available():
            raise ValueError(f"User '{user_email}' not found in the system (database unavailable)")
        try:
            query = f"""
                SELECT OrgId, OrgName, UserName
                FROM {self.user_security_table} 
                WHERE LOWER(UserEmail) = LOWER('{user_email}')
            """
            logger.debug(f"Fetching organization details for user: {user_email}")
            columns, rows, json_rows = self.db_service.execute_query(query)
            if not json_rows or len(json_rows) == 0:
                logger.warning(f"User '{user_email}' not found in UserSecurity table")
                raise ValueError(f"User '{user_email}' not found in the system")
            user_name = json_rows[0].get('UserName', 'Unknown User')
            organizations = [
                {
                    "org_id": row.get('OrgId'),
                    "org_name": row.get('OrgName')
                }
                for row in json_rows
                if row.get('OrgId') is not None
            ]
            logger.info(f"Found {len(organizations)} organization(s) for user '{user_email}'")
            return {
                "user_email": user_email,
                "user_name": user_name,
                "organizations": organizations
            }
        except ValueError as ve:
            raise
        except Exception as e:
            logger.error(f"Error fetching organizations for {user_email}: {str(e)}")
            raise Exception(f"Failed to fetch user organizations: {str(e)}")

    def is_admin_user(self, user_email: str) -> bool:
        is_admin = user_email.lower() in self.admin_users
        if is_admin:
            logger.info(f"User '{user_email}' is an ADMIN - RLS will be bypassed")
        return is_admin

    def apply_rls_filter(self, sql_query: str, user_email: str) -> Tuple[str, bool]:
        """Apply Fabric OrgId-based Row-Level Security filter to SQL query."""
        try:
            if not self.rls_enabled:
                logger.info("RLS is disabled globally - no filtering applied")
                return sql_query, False

            if self.is_admin_user(user_email):
                logger.info(f"Admin user '{user_email}' - RLS bypassed")
                return sql_query, False

            # --- Catalog-based multi-dimensional RLS (commented out) ---
            # user_context = self.get_user_context(user_email)
            # catalog = self._get_catalog()
            # all_filters = []
            # column_masks = []
            #
            # if catalog and catalog.rls_policies:
            #     queried_tables = self._extract_queried_tables(sql_query)
            #     for table_name in queried_tables:
            #         policies = catalog.get_rls_policies_for_user(
            #             table_name=table_name,
            #             role=user_context.get("role"),
            #             department=user_context.get("department"),
            #             region=user_context.get("region"),
            #         )
            #         for policy in policies:
            #             if policy.column_name and policy.mask_behavior:
            #                 column_masks.append(policy)
            #             elif policy.filter_predicate:
            #                 alias = self._extract_table_alias(sql_query, table_name)
            #                 resolved = policy.filter_predicate.replace(
            #                     "{alias}", alias
            #                 ).replace(
            #                     "{user_email}", f"'{user_email}'"
            #                 ).replace(
            #                     "{org_id}", str(user_context.get("org_id", "NULL"))
            #                 ).replace(
            #                     "{role}", f"'{user_context.get('role', '')}'"
            #                 ).replace(
            #                     "{department}", f"'{user_context.get('department', '')}'"
            #                 ).replace(
            #                     "{region}", f"'{user_context.get('region', '')}'"
            #                 )
            #                 all_filters.append(resolved)
            #
            #     if all_filters:
            #         combined = " AND ".join(all_filters)
            #         enhanced = self._inject_where_clause(sql_query, combined)
            #         if column_masks:
            #             enhanced = self._apply_column_masks(enhanced, column_masks, user_context)
            #         logger.info(f"Multi-dimensional RLS applied for '{user_email}': {combined}")
            #         if column_masks:
            #             masked = [f"{p.column_name}->{p.mask_behavior}" for p in column_masks]
            #             logger.info(f"Column masking applied: {', '.join(masked)}")
            #         return enhanced, True
            # --- end catalog-based RLS ---

            # Active path: Fabric OrgId-based RLS
            if self.main_table.lower() not in sql_query.lower():
                logger.debug(f"Query doesn't involve '{self.main_table}' - no RLS applied")
                return sql_query, False

            org_ids = self.get_user_org_ids(user_email)
            if not org_ids:
                if not self._is_db_available():
                    logger.warning(f"Database unavailable - bypassing RLS for {user_email}")
                    return sql_query, False
                raise ValueError(
                    f"User '{user_email}' has no organization access. "
                    "Please contact administrator."
                )

            alias = self._extract_table_alias(sql_query, self.main_table)
            if len(org_ids) == 1:
                org_filter = f"{alias}.OrgId = {org_ids[0]}"
            else:
                org_filter = f"{alias}.OrgId IN ({','.join(map(str, org_ids))})"

            enhanced = self._inject_where_clause(sql_query, org_filter)
            logger.info(f"RLS applied for '{user_email}': {org_filter}")
            return enhanced, True

        except ValueError as ve:
            logger.error(f"RLS validation failed: {str(ve)}")
            raise
        except Exception as e:
            logger.error(f"Error applying RLS filter: {str(e)}")
            raise Exception(f"Failed to apply RLS filter: {str(e)}")

    # --- Catalog-based RLS helpers (commented out) ---
    # def _extract_queried_tables(self, sql_query: str) -> List[str]:
    #     """Extract table names referenced in FROM and JOIN clauses."""
    #     tables = []
    #     for match in re.finditer(
    #         r'(?:FROM|JOIN)\s+(?:\[(?:\w+)\]\.)?\[(\w+)\]', sql_query, re.IGNORECASE
    #     ):
    #         tables.append(match.group(1))
    #     for match in re.finditer(r'(?:FROM|JOIN)\s+(\w+)', sql_query, re.IGNORECASE):
    #         name = match.group(1)
    #         if name.upper() not in {
    #             'SELECT', 'WHERE', 'AND', 'OR', 'ON', 'INNER', 'LEFT',
    #             'RIGHT', 'OUTER', 'JOIN', 'CROSS', 'APPLY',
    #         }:
    #             tables.append(name)
    #     return list(set(tables))
    #
    # def _apply_column_masks(self, sql_query: str, masks: List[RLSPolicy],
    #                         user_context: dict) -> str:
    #     """Apply column masking for sensitive columns based on user role."""
    #     modified = sql_query
    #     for policy in masks:
    #         col = policy.column_name
    #         if not col:
    #             continue
    #         if policy.mask_behavior == "redact":
    #             modified = re.sub(
    #                 rf'\b{re.escape(col)}\b',
    #                 f"'***REDACTED***' AS {col}",
    #                 modified
    #             )
    #         elif policy.mask_behavior == "null":
    #             modified = re.sub(
    #                 rf'\b{re.escape(col)}\b',
    #                 f"NULL AS {col}",
    #                 modified
    #             )
    #         elif policy.mask_behavior == "hide":
    #             modified = re.sub(
    #                 rf',?\s*\b{re.escape(col)}\b[^,]*',
    #                 '',
    #                 modified
    #             )
    #     return modified
    # --- end catalog-based RLS helpers ---

    def _extract_table_alias(self, sql_query: str, table_name: str) -> str:
        clean_table_name = table_name.split('.')[-1].replace('[', '').replace(']', '')
        logger.debug(f"Searching for alias of table: '{clean_table_name}' in SQL")
        words = re.split(r'\s+', sql_query)
        keywords = {
            'WHERE', 'JOIN', 'ON', 'AND', 'OR', 'INNER', 'LEFT', 'RIGHT', 'OUTER',
            'FROM', 'SELECT', 'GROUP', 'ORDER', 'HAVING', 'AS', 'BY', 'UNION',
            'WITH', 'CASE', 'WHEN', 'THEN', 'ELSE', 'END', 'IN', 'NOT', 'NULL',
            'ASC', 'DESC', 'LIMIT', 'OFFSET', 'FETCH', 'TOP', 'DISTINCT'
        }
        for i in range(len(words)):
            word = words[i].strip('[](),;')
            if clean_table_name.lower() in word.lower():
                if i + 1 < len(words):
                    next_word = words[i + 1].strip('[](),;')
                    next_word_upper = next_word.upper()
                    if (next_word and
                        next_word_upper not in keywords and
                        not next_word.startswith('(') and
                        len(next_word) <= 10 and
                        next_word[0].isalpha()):
                        logger.debug(f"Found alias '{next_word}' for table '{clean_table_name}'")
                        return next_word
        logger.debug(f"No alias found, using table name: '{clean_table_name}'")
        return clean_table_name

    def _inject_where_clause(self, sql_query: str, filter_clause: str) -> str:
        where_match = re.search(r'\bWHERE\b', sql_query, re.IGNORECASE)
        if where_match:
            where_pos = where_match.end()
            enhanced = (
                sql_query[:where_pos] +
                f" {filter_clause} AND" +
                sql_query[where_pos:]
            )
            logger.debug("Injected RLS filter after existing WHERE clause")
        else:
            insert_pos = self._find_where_insertion_point(sql_query)
            enhanced = (
                sql_query[:insert_pos] +
                f" WHERE {filter_clause}" +
                sql_query[insert_pos:]
            )
            logger.debug("Added new WHERE clause with RLS filter")
        return enhanced.strip()

    def _find_where_insertion_point(self, sql_query: str) -> int:
        keywords = [
            'GROUP BY', 'ORDER BY', 'HAVING', 'LIMIT', 'OFFSET',
            'UNION', 'INTERSECT', 'EXCEPT', 'FOR XML', 'OPTION'
        ]
        min_pos = len(sql_query)
        for keyword in keywords:
            match = re.search(rf'\b{keyword}\b', sql_query, re.IGNORECASE)
            if match and match.start() < min_pos:
                min_pos = match.start()
        if min_pos < len(sql_query):
            logger.debug(f"Inserting WHERE before position {min_pos}")
            return min_pos
        sql_stripped = sql_query.rstrip()
        if sql_stripped.endswith(';'):
            return len(sql_stripped) - 1
        return len(sql_query)

    def validate_rls_applied(self, sql_query: str, user_email: str) -> bool:
        if not self.rls_enabled or self.is_admin_user(user_email):
            return True

        # Check for any RLS filter (OrgId or policy-based)
        has_orgid = bool(re.search(r'\bOrgId\s*(?:=|IN)\s*', sql_query, re.IGNORECASE))

        # Check for common policy-based filter patterns
        policy_filter_patterns = [
            r'\bDepartment\s*=', r'\bRegion\s*=', r'\bRole\s*=',
            r'\bOrgId\s*(?:=|IN)', r'\bUserEmail\s*=',
        ]
        has_policy = any(
            bool(re.search(p, sql_query, re.IGNORECASE))
            for p in policy_filter_patterns
        )

        if not has_orgid and not has_policy:
            # --- Catalog check (commented out) ---
            # catalog = self._get_catalog()
            # if catalog and catalog.rls_policies:
            #     logger.warning(
            #         "RLS validation: No applicable filter found despite RLS policies configured"
            #     )
            #     return False
            # --- end catalog check ---

            # If main table not in query, skip
            if self.main_table.lower() not in sql_query.lower():
                return True
            logger.warning("RLS validation failed: No RLS filter found in query")
            return False

        logger.debug("RLS validation passed")
        return True
