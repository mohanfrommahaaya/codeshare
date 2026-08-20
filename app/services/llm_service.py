"""LLM service for AI operations"""
import json
import re
from typing import List, Dict, Optional
from openai import AzureOpenAI
from app.config import settings
from app.core.prompts import PromptManager
from app.services.retrieval_pipeline import RetrievalPipeline
import logging

logger = logging.getLogger(__name__)


class LLMService:
    """Service for LLM operations"""

    def __init__(self, retrieval_pipeline: Optional[RetrievalPipeline] = None):
        self.prompts = PromptManager()

        try:
            prompt_list = self.prompts.load_prompts()
            logger.info(f"Prompts loaded: {list(prompt_list.keys())}")
        except Exception as e:
            logger.error(f"Failed to load prompts: {e}")
            raise

        self.client_a = AzureOpenAI(
            azure_endpoint=settings.ENDPOINT_URL_A,
            api_key=settings.AZURE_OPENAI_API_KEY_A,
            api_version="2025-01-01-preview",
        )
        self.deployment_a = settings.DEPLOYMENT_NAME_A

        self.client_b = AzureOpenAI(
            azure_endpoint=settings.ENDPOINT_URL_B,
            api_key=settings.AZURE_OPENAI_API_KEY_B,
            api_version="2025-01-01-preview",
        )
        self.deployment_b = settings.DEPLOYMENT_NAME_B

        # Share the app-scoped pipeline so retrieve() cache is visible to generate_sql()
        self.retrieval_pipeline = retrieval_pipeline or RetrievalPipeline()

    def identify_tables(self, user_query: str, schemas: Optional[List[Dict]] = None) -> List[str]:
        """
        Identify relevant tables using multi-stage retrieval pipeline.
        Falls back to LLM-based identification if needed.
        """
        # Try pipeline retrieval first
        try:
            result = self.retrieval_pipeline.retrieve_tables_only(user_query, top_k=5)
            if result:
                logger.info(f"Pipeline identified tables: {result}")
                return result
        except Exception as e:
            logger.warning(f"Pipeline table retrieval failed: {e}, falling back to LLM")

        # Fallback: LLM-based identification from Azure Search table list
        if schemas:
            schema_summaries = "\n".join(
                s.get("table_name", str(s)) if isinstance(s, dict) else str(s)
                for s in schemas
            )

            system_prompt = self.prompts.get_prompt(
                "table_identification",
                schema_summaries=schema_summaries,
                user_query=user_query
            )

            messages = [{"role": "system", "content": system_prompt}]

            completion = self.client_a.chat.completions.create(
                model=self.deployment_a,
                messages=messages,
                max_tokens=16000,
                temperature=0,
                top_p=1,
            )

            content = completion.choices[0].message.content.strip()

            if content.startswith("```python"):
                content = content[len("```python"):].strip()
            if content.startswith("```"):
                content = content[len("```"):].strip()
            if content.endswith("```"):
                content = content[:-len("```")].strip()

            try:
                relevant_tables = eval(content)
                if not isinstance(relevant_tables, list):
                    raise ValueError("Response is not a list")
            except Exception as e:
                logger.error(f"Failed to parse table list: {content}")
                raise ValueError(f"LLM did not return a valid list: {e}")

            logger.info(f"LLM identified tables: {relevant_tables}")
            return relevant_tables

        return []

    def generate_sql(
        self,
        user_query: str,
        relevant_schemas: List[Dict],
        correction_hint: Optional[str] = None,
        previous_sql: Optional[str] = None,
        conversation_context: Optional[str] = None,
    ) -> str:
        """Generate SQL query using LLM with compact context from Azure Search."""
        table_names = [s['table_name'] for s in relevant_schemas]

        # Build compact context from metadata catalog (includes schemas, relationships, columns)
        compact_context = self.retrieval_pipeline.retrieve_context_for_sql(
            query=user_query,
            table_names=table_names,
        )

        system_prompt = self.prompts.get_prompt(
            "sql_generation",
            schema_desc=compact_context,
            user_query=user_query
        )
        if conversation_context:
            system_prompt += f"\n\n{conversation_context}"
        aggregate_hint = self._aggregate_intent_hint(user_query)
        if aggregate_hint:
            system_prompt += aggregate_hint
        if correction_hint:
            system_prompt += (
                "\n\nIMPORTANT: A previous SQL attempt failed schema validation.\n"
                f"Validation errors:\n{correction_hint}\n"
            )
            if previous_sql:
                system_prompt += f"Previous SQL:\n{previous_sql}\n"
            system_prompt += (
                "Rewrite the SQL using ONLY columns that appear in the schema context above. "
                "Do not invent column names. If 'status' is needed, use the table that actually has it."
            )

        logger.info("=== SQL Generation Prompt ===")
        logger.info(system_prompt)
        logger.info("=" * 50)

        messages = [{"role": "system", "content": system_prompt}]

        completion = self.client_b.chat.completions.create(
            model=self.deployment_b,
            messages=messages,
            max_tokens=4096,
            temperature=0,
            top_p=1,
        )

        sql_query = completion.choices[0].message.content.strip()

        if sql_query.startswith("```sql"):
            sql_query = sql_query[6:].strip()
        elif sql_query.startswith("```"):
            sql_query = sql_query[3:].strip()
        if sql_query.endswith("```"):
            sql_query = sql_query[:-3].strip()

        # Normalize "TOP n DISTINCT" → "DISTINCT TOP n" (T-SQL requires this order)
        sql_query = re.sub(
            r'\bTOP\s+(\d+)\s+DISTINCT\b',
            r'DISTINCT TOP \1',
            sql_query,
            flags=re.IGNORECASE,
        )

        sql_query = self._ensure_top_clause(sql_query, user_query)

        logger.info(f"Generated SQL: {sql_query}")

        if len(table_names) > 1:
            if "JOIN" not in sql_query.upper():
                logger.warning("Multiple tables identified but no JOIN in generated SQL!")
            else:
                logger.info("SQL includes JOIN statement for multiple tables")

        return sql_query

    @staticmethod
    def _aggregate_intent_hint(user_query: str) -> str:
        """Remind the model to aggregate when the question is clearly summary-oriented."""
        if not user_query:
            return ""
        q = user_query.lower()
        patterns = (
            " how many ", "how many ", "count ", " by ", " vs ", " versus ",
            " per ", "distribution", "top ", "average ", "avg ",
        )
        # pad so start-of-string "how many" matches
        padded = f" {q} "
        if not any(p in padded for p in patterns):
            return ""
        return (
            "\n\nINTENT HINT: This question asks for a summary/aggregate answer. "
            "Use GROUP BY with COUNT/SUM/AVG (and SELECT TOP N when the user asks for top N). "
            "When the question says 'by <dimension>' / 'for each <dimension>' (e.g. by work state), "
            "the SELECT list must be that dimension plus aggregate(s) only — "
            "do NOT return a raw row-level detail listing of every matching record. "
            "Prefer columns listed under QUERY DIMENSION MATCHES for the GROUP BY. "
            "Do NOT also GROUP BY JSON/text blob or opaque payload columns "
            "(names containing EmployeeData, JSON, payload, etc.) when a real dimension exists. "
            "If you need a subquery, alias it explicitly (FROM (SELECT ...) AS sub). "
            "Use exact column names from the schema (including underscores).\n"
        )

    @staticmethod
    def _requested_top_n(user_query: str) -> Optional[int]:
        """Parse 'top N' / 'top-N' from the user question when present."""
        if not user_query:
            return None
        match = re.search(r'\btop[\s-]+(\d+)\b', user_query, flags=re.IGNORECASE)
        if not match:
            return None
        try:
            n = int(match.group(1))
        except ValueError:
            return None
        return n if 1 <= n <= 10000 else None

    def _ensure_top_clause(self, sql_query: str, user_query: str) -> str:
        """Ensure SELECT has a TOP clause; honor user-requested Top N over default 10000."""
        if "SELECT" not in sql_query.upper():
            return sql_query

        requested = self._requested_top_n(user_query)
        existing = re.search(r'\bTOP\s+(\d+)\b', sql_query, flags=re.IGNORECASE)

        if existing:
            current_n = int(existing.group(1))
            # If user asked for Top N and model/default used a large TOP, shrink to N
            if requested and (current_n > requested or current_n >= 1000):
                sql_query = re.sub(
                    r'\bTOP\s+\d+\b',
                    f'TOP {requested}',
                    sql_query,
                    count=1,
                    flags=re.IGNORECASE,
                )
                logger.info(f"Adjusted TOP clause to user-requested TOP {requested}")
            return sql_query

        n = requested if requested else 10000
        select_pos = sql_query.upper().find("SELECT")
        if select_pos == -1:
            return sql_query
        after_select = sql_query[select_pos + 6:].strip()
        if after_select.upper().startswith("DISTINCT"):
            # SELECT DISTINCT ... → SELECT DISTINCT TOP n ...
            distinct_pos = sql_query.upper().find("DISTINCT", select_pos)
            insert_at = distinct_pos + len("DISTINCT")
            sql_query = sql_query[:insert_at] + f" TOP {n}" + sql_query[insert_at:]
        else:
            sql_query = (
                sql_query[: select_pos + 6]
                + f" TOP {n}"
                + sql_query[select_pos + 6 :]
            )
        logger.info(f"Added TOP {n} to limit query results")
        return sql_query

    def explain_sql(self, user_query: str, sql_query: str) -> str:
        """Explain SQL query in natural language"""
        system_prompt = self.prompts.get_prompt(
            "sql_explanation",
            user_query=user_query,
            sql_query=sql_query
        )
        
        messages = [{"role": "system", "content": system_prompt}]
        
        completion = self.client_a.chat.completions.create(
            model=self.deployment_a,
            messages=messages,
            max_tokens=180,
            temperature=0,
            top_p=1,
            frequency_penalty=0,
            presence_penalty=0,
        )
        
        explanation = completion.choices[0].message.content.strip()
        logger.info(f"SQL Explanation: {explanation}")
        return explanation
    
    def generate_nlp_response(
        self, user_query: str, json_results: List[Dict], max_rows: int = 50
    ) -> str:
        """Generate natural language response"""
        from app.utils.helpers import convert_json_safe
        
        total_rows = len(json_results) if isinstance(json_results, list) else 0
        truncated = json_results[:max_rows] if total_rows > max_rows else json_results
        
        system_prompt = self.prompts.get_prompt(
            "nlp_response",
            user_query=user_query,
            json_rows=json.dumps(convert_json_safe(truncated), ensure_ascii=False)
        )
        
        messages = [{"role": "system", "content": system_prompt}]
        
        try:
            completion = self.client_a.chat.completions.create(
                model=self.deployment_a,
                messages=messages,
                max_tokens=4096,
                temperature=0,
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
            )
            response = completion.choices[0].message.content.strip()
            logger.info(f"NLP Response: {response}")
            return response
        except Exception as e:
            logger.error(f"Error generating NLP response: {e}")
            return f"Could not generate summary due to LLM error: {e}"
    
    def generate_graph_code(self, user_query: str, df) -> str:
        """Generate graph code using LLM"""
        if df.empty:
            df_overview = "The DataFrame is empty."
            df_head = "[]"
        else:
            df_overview = (
                f"DataFrame shape: {df.shape}\n"
                f"Columns and types: {df.dtypes.to_dict()}\n"
            )
            df_head = df.head(5).to_dict(orient="records")
        
        system_prompt = self.prompts.get_prompt(
            "graph_code",
            user_query=user_query,
            df_overview=df_overview,
            df_head=df_head
        )
        
        messages = [{"role": "system", "content": system_prompt}]
        
        completion = self.client_b.chat.completions.create(
            model=self.deployment_b,
            messages=messages,
            max_tokens=500,
            temperature=0,
            top_p=1,
            frequency_penalty=0,
            presence_penalty=0,
        )
        
        code = completion.choices[0].message.content.strip()
        logger.info(f"Generated graph code:\n{code}")
        return code
    
    def suggest_graph_type_and_config(
        self, 
        user_query: str, 
        df,
        sample_size: int = 5
    ) -> dict:
        """
        Suggest best graph type and configuration using LLM.
        Returns structured config instead of code.
        
        Args:
            user_query: User's question
            df: pandas DataFrame with query results
            sample_size: Number of sample rows to send to LLM
        
        Returns:
            Dictionary with chart_type, x_axis, y_axis, title, reasoning
        """
        
        if df.empty:
                logger.warning("Empty DataFrame for graph generation")
                return {
                    "chart_type": "bar",
                    "x_axis": None,
                    "y_axis": None,
                    "title": "No Data Available",
                    "reasoning": "DataFrame is empty"
                }
        
        # Prepare data overview for LLM
        df_overview = (
            f"DataFrame has {len(df)} rows and {len(df.columns)} columns.\n\n"
            f"Column Information:\n"
        )
        
        # Add column details with type classification
        for col in df.columns:
            dtype = str(df[col].dtype)
            unique_count = df[col].nunique()
            
            # Classify column type for LLM
            if 'int' in dtype or 'float' in dtype:
                if unique_count < 20 or any(keyword in col.lower() for keyword in ['id', 'code', 'cd', 'type', 'status']):
                    col_type = f"numeric (but categorical - {unique_count} unique values)"
                else:
                    col_type = f"numeric (continuous)"
            else:
                col_type = "categorical"
            
            df_overview += f"  - {col}: {dtype} [{col_type}]\n"
        
        # Add sample data
        df_head = df.head(sample_size).to_dict(orient="records")
        sample_json = json.dumps(df_head, indent=2, default=str)
        
        # Create comprehensive prompt
        system_prompt = f"""You are a data visualization expert. Analyze the user's question and data to recommend the BEST chart type.

    User Question: "{user_query}"

    {df_overview}

    Sample Data (first {sample_size} rows):
    {sample_json}

    **Chart Selection Rules:**

    1. **BAR CHART** - Best for:
    - Comparing values across categories
    - Keywords: "distribution", "breakdown", "by category", "comparison"
    - Example: ID/Code columns on X-axis, Count/Total on Y-axis

    2. **PIE CHART** - Best for:
    - Showing parts of a whole (percentages)
    - Limited categories (< 10)
    - Keywords: "proportion", "share", "percentage"

    3. **LINE CHART** - Best for:
    - Trends over time
    - Sequential data
    - Keywords: "trend", "over time", "timeline"

    4. **SCATTER PLOT** - Best for:
    - Relationship between two continuous numeric variables
    - Correlation analysis
    - Keywords: "relationship", "correlation"

    5. **HISTOGRAM** - Best for:
    - Distribution of a single numeric variable
    - Frequency analysis

    **IMPORTANT:**
    - Columns with "Code", "Cd", "Type", "Id", "Status" in name are CATEGORICAL (even if numeric) and should be on X-axis
    - Columns with "Count", "Total", "Amount", "Sum" in name are MEASURES and should be on Y-axis
    - Column names are case-sensitive - use EXACT names from the data
    - For "distribution" questions, BAR chart is usually best

    **Your Task:**
    Analyze the question and data, then return ONLY valid JSON:

    {{
        "chart_type": "bar|pie|line|scatter|histogram",
        "x_axis": "exact_column_name_here",
        "y_axis": "exact_column_name_here",
        "title": "Clear and Descriptive Chart Title",
        "reasoning": "Brief explanation why this chart type is best (one sentence)"
    }}

    Return ONLY the JSON object, no additional text."""

        logger.info("Requesting graph type recommendation from LLM")
        
        messages = [{"role": "system", "content": system_prompt}]
        
        try:
            completion = self.client_b.chat.completions.create(
                model=self.deployment_b,
                messages=messages,
                max_tokens=500,
                temperature=0.2,
                top_p=1,
                frequency_penalty=0,
                presence_penalty=0,
                response_format={"type": "json_object"}
            )
            
            response_content = completion.choices[0].message.content.strip()
            logger.info(f"LLM Graph Response: {response_content}")
            
            # Parse JSON response
            result = json.loads(response_content)
            
            # Validate required fields
            if "chart_type" not in result:
                logger.warning("Missing chart_type in LLM response, defaulting to bar")
                result["chart_type"] = "bar"
            
            logger.info(f"Chart Type: {result.get('chart_type')}")
            logger.info(f"Reasoning: {result.get('reasoning', 'Not provided')}")
            
            return result
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse LLM response as JSON: {e}")
            return self._get_fallback_config(df)
        
        except Exception as e:
            logger.error(f"Error generating graph suggestion: {e}", exc_info=True)
            return self._get_fallback_config(df)

    def _get_fallback_config(self, df) -> dict:
        """
        Fallback configuration when LLM fails.
        Uses simple heuristics based on DataFrame structure.
        """
        try:
            columns = list(df.columns)
            
            if not columns:
                return {
                    "chart_type": "bar",
                    "x_axis": None,
                    "y_axis": None,
                    "title": "No Data",
                    "reasoning": "No columns available"
                }
            
            # Find categorical and numeric columns
            numeric_cols = df.select_dtypes(include=['number']).columns.tolist()
            categorical_cols = df.select_dtypes(include=['object', 'category']).columns.tolist()
            
            # Default: first column as X, second as Y
            x_axis = columns[0]
            y_axis = columns[1] if len(columns) > 1 else columns[0]
            
            # Prefer categorical X and numeric Y
            if categorical_cols and numeric_cols:
                x_axis = categorical_cols[0]
                y_axis = numeric_cols[0]
            elif len(numeric_cols) >= 2:
                x_axis = numeric_cols[0]
                y_axis = numeric_cols[1]
            
            logger.info(f"Using fallback config: X={x_axis}, Y={y_axis}")
            
            return {
                "chart_type": "bar",
                "x_axis": x_axis,
                "y_axis": y_axis,
                "title": "Data Visualization",
                "reasoning": "Fallback configuration due to LLM error"
            }
            
        except Exception as e:
            logger.error(f"Even fallback config failed: {e}")
            return {
                "chart_type": "bar",
                "x_axis": None,
                "y_axis": None,
                "title": "Error",
                "reasoning": "Complete failure"
            }